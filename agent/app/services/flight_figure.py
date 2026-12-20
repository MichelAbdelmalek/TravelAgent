"""The one flight figure, pure (A8.1). No network, no LLM.

Moved out of `services/budget.py` so that `budget_tier` can use it without a circular import. `budget.py` re-exports
the old names. `distance_floor_usd` is the single distance-based floor (per route, cabin and number of payers).
"""

from __future__ import annotations

from decimal import Decimal

from app.models.sections import (
    DateEvidence,
    FarePick,
    FarePickLabel,
    FareSource,
    FigureBasis,
    FlightLabel,
    FlightOption,
    FlightSection,
    PriceBasis,
    PriceScope,
)

FLIGHT_USD_PER_KM = Decimal("0.09")
FLIGHT_MIN_USD = Decimal(150)
CABIN_MULTIPLIERS: dict[str, Decimal] = {
    "ECONOMY": Decimal(1),
    "PREMIUM_ECONOMY": Decimal("1.8"),
    "BUSINESS": Decimal(4),
    "FIRST": Decimal(6),
}


def distance_floor_usd(dist_km: int | float | Decimal, cabin: str = "ECONOMY", payers: int = 1) -> Decimal:
    """Round-trip distance-based floor in USD: max(min fare, rate x km x 2) x cabin x payers."""
    mult = CABIN_MULTIPLIERS.get(cabin.upper(), Decimal(1))
    d = Decimal(str(dist_km))
    return max(FLIGHT_MIN_USD, FLIGHT_USD_PER_KM * d * 2) * mult * payers


def flight_figure(opt: FlightOption) -> tuple[Decimal, str] | None:
    """THE flight figure of an option (A7.3f). `price_figure` is set once by flight research and read by the summary,
    the card and the budget alike. Without it: QUOTED uses the price, otherwise the upper end of the range."""
    if opt.price_figure is not None:
        return opt.price_figure.amount, opt.price_figure.currency
    if opt.price_basis != PriceBasis.QUOTED:
        for m in (opt.price_high, opt.price, opt.price_low):
            if m is not None:
                return m.amount, m.currency
        return None
    return (opt.price.amount, opt.price.currency) if opt.price else None


def lean_flight_figure(opt: FlightOption) -> tuple[Decimal, str, bool] | None:
    """A10.8b. The figure for the LEAN plan: the low end (`figure_low`, lowest round-trip teaser x season) when it is set
    beside a FLOOR figure, else the shared figure. The third value is True when the low end is used. As-planned uses
    `flight_figure` unchanged (the conservative estimate)."""
    if opt.figure_low is not None and opt.figure_basis == FigureBasis.FLOOR:
        return opt.figure_low.amount, opt.figure_low.currency, True
    base = flight_figure(opt)
    return (base[0], base[1], False) if base is not None else None


def only_route_minimum(opt: FlightOption) -> bool:
    """True when every observation behind the option is an any-date teaser (never a dated price)."""
    obs = [o for o in opt.price_observations if not o.outlier]
    return bool(obs) and all(o.date_evidence == DateEvidence.ROUTE_MINIMUM for o in obs)


def _plan_currency(flights: FlightSection, currency: str | None) -> str | None:
    """The plan currency: given, else read from a converted pick, else from the first web option's figure."""
    if currency:
        return currency.upper()
    for p in (*flights.fare_picks, *(c.pick for c in flights.flight_choices)):
        if p.price_converted is not None:
            return p.price_converted.currency.upper()
    for o in flights.options:
        fig = flight_figure(o)
        if fig:
            return fig[1].upper()
    return None


CHOSEN_LEAD = "Your chosen flight: {who} around {amount} {ccy} per person ({when})."


def chosen_pick(flights: FlightSection, currency: str | None = None) -> FarePick | None:
    """The pick the traveller chose on an earlier plan (`chosen_flight_id`), searched in the fare picks then in the
    flight choices; None when unset, unknown or unusable (another currency than the plan's without a converted
    figure), so an unusable choice changes nothing."""
    cid = flights.chosen_flight_id
    if not cid:
        return None
    for p in (*flights.fare_picks, *(c.pick for c in flights.flight_choices)):
        if p.id == cid:
            plan_ccy = _plan_currency(flights, currency)
            if p.price_converted is None and plan_ccy is not None and p.price_per_person.currency.upper() != plan_ccy:
                return None
            return p
    return None


def fare_pick_option(
    flights: FlightSection, label: FarePickLabel, currency: str | None = None
) -> FlightOption | None:
    """R4. The fare pick with `label` as a transient per-person option (id = the pick's own fp_N); never added to `options`.
    QUOTED for a live Duffel offer, else OBSERVED (unverified). A pick in another currency than the plan currency
    without a converted figure is not used."""
    pick = chosen_pick(flights, currency) or next((p for p in flights.fare_picks if label in p.labels), None)
    if pick is None:
        return None
    money = pick.price_converted or pick.price_per_person
    plan_ccy = _plan_currency(flights, currency)
    if pick.price_converted is None and plan_ccy is not None and money.currency.upper() != plan_ccy:
        return None
    live = pick.source == FareSource.DUFFEL_LIVE
    return FlightOption(
        id=pick.id,
        price=money,
        price_figure=money,
        price_scope=PriceScope.PER_PERSON,
        price_basis=pick.price_basis,
        figure_basis=FigureBasis.QUOTED if live else FigureBasis.OBSERVED,
        stops=pick.outbound.stops,
        carriers=list(pick.outbound.carriers),
    )


def best_balance_pick_text(flights: FlightSection, currency: str | None = None) -> str | None:
    """I1. The one sentence that names THE flight figure when fare picks exist (the Best balance pick), or None.
    Every plan text (summary, LLM facts, highlights) and the budget line read this same pick."""
    opt = fare_pick_option(flights, FarePickLabel.BEST_BALANCE, currency)
    fig = flight_figure(opt) if opt is not None else None
    if opt is None or fig is None:
        return None
    chosen = chosen_pick(flights, currency)
    pick = chosen or next((p for p in flights.fare_picks if p.id == opt.id), None)
    when = "live offer" if pick is not None and pick.source == FareSource.DUFFEL_LIVE else "cached price, may have changed"
    who = ", ".join(opt.carriers) or "carrier not stated"
    if chosen is not None and opt.id == chosen.id:
        return CHOSEN_LEAD.format(who=who, amount=fig[0], ccy=fig[1], when=when)
    return f"Best balance fare pick: {who} around {fig[0]} {fig[1]} per person ({when})."


def pick_flight_option(
    flights: FlightSection, currency: str | None = None, use_fare_picks: bool = True
) -> FlightOption | None:
    """Best-value pick, else the cheapest. Deterministic: ties break on option order. The Best balance fare pick
    comes first when there is one (R4)."""
    if use_fare_picks and (flights.fare_picks or flights.chosen_flight_id) and (fp := fare_pick_option(flights, FarePickLabel.BEST_BALANCE, currency)):
        return fp
    usable = [o for o in flights.options if flight_figure(o)]
    if not usable:
        return None
    by_id = {o.id: o for o in usable if o.id}
    picks = flights.picks
    if picks and picks.best_value_id and picks.best_value_id in by_id:
        return by_id[picks.best_value_id]
    for o in usable:
        if o.label == FlightLabel.BEST_VALUE or FlightLabel.BEST_VALUE in o.labels:
            return o
    if picks and picks.cheapest_id and picks.cheapest_id in by_id:
        return by_id[picks.cheapest_id]
    return min(usable, key=lambda o: flight_figure(o)[0])  # type: ignore[index]


def pick_cheapest_option(flights: FlightSection, currency: str | None = None) -> FlightOption | None:
    """The option with the lowest shared flight figure (lean plan). Ties break on option order. The Cheapest fare
    pick comes first when there is one (R4)."""
    if (flights.fare_picks or flights.chosen_flight_id) and (fp := fare_pick_option(flights, FarePickLabel.CHEAPEST, currency)):
        return fp
    usable = [o for o in flights.options if flight_figure(o)]
    return min(usable, key=lambda o: flight_figure(o)[0]) if usable else None  # type: ignore[index]
