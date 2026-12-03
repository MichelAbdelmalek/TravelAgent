"""The one flight figure, pure (A8.1). No network, no LLM.

Moved out of `services/budget.py` so that `budget_tier` can use it without a circular import. `budget.py` re-exports
the old names. `distance_floor_usd` is the single distance-based floor (per route, cabin and number of payers).
"""

from __future__ import annotations

from decimal import Decimal

from app.models.sections import (
    DateEvidence,
    FigureBasis,
    FlightLabel,
    FlightOption,
    FlightSection,
    PriceBasis,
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


def pick_flight_option(flights: FlightSection) -> FlightOption | None:
    """Best-value pick, else the cheapest. Deterministic: ties break on option order."""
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


def pick_cheapest_option(flights: FlightSection) -> FlightOption | None:
    """The option with the lowest shared flight figure (lean plan). Ties break on option order."""
    usable = [o for o in flights.options if flight_figure(o)]
    return min(usable, key=lambda o: flight_figure(o)[0]) if usable else None  # type: ignore[index]
