"""Deterministic budget calculation. All money math uses Decimal with ROUND_HALF_UP."""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.config import get_settings
from app.models.brief import TripBrief
from app.models.common import (
    AccommodationType,
    AgeGroup,
    Basis,
    BudgetItem,
    BudgetScope,
    DataSource,
    Money,
    Pace,
    Severity,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.sections import (
    BudgetLine,
    BudgetLineKind,
    BudgetSection,
    BudgetStatus,
    CostTier,
    DiningSection,
    EssentialsSection,
    EstimateKind,
    FarePickLabel,
    FigureBasis,
    FlightOption,
    FlightSection,
    FxRate,
    HotelSection,
    ItemKind,
    ItinerarySection,
    LeanDay,
    LeanPlan,
    LeanTradeOff,
    LeanTradeOffCode,
    PriceBasis,
    PriceScope,
    Requirement,
    TierReason,
    UserBudget,
    VisaSection,
)
from app.services import cost_levels as cl
from app.services import country_facts, flight_data, lean_plan, transfers
from app.services.budget_tier import resolve_tier
from app.services.day_plan import day_infos, skip_days_by_stop
from app.services.flight_figure import (  # noqa: F401  (re-exported: older imports keep working)
    CABIN_MULTIPLIERS,
    FLIGHT_MIN_USD,
    FLIGHT_USD_PER_KM,
    distance_floor_usd,
    fare_pick_option,
    flight_figure,
    lean_flight_figure,
    only_route_minimum,
    pick_cheapest_option,
    pick_flight_option,
)
from app.services.fx import FxService
from app.services.interest_tags import map_interests
from app.services.link_policy import load_official_domains

CENT = Decimal("0.01")
REQUIRED_CATS = (BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT)
PACE_MULT = {Pace.RELAXED: Decimal("0.7"), Pace.BALANCED: Decimal(1), Pace.PACKED: Decimal("1.3")}
TABLE_DESC = "Typical cost level for {where} (rough estimate, not a quote)"
VISA_FEE_REQ = {Requirement.VISA_REQUIRED, Requirement.EVISA, Requirement.ETA_REQUIRED, Requirement.VISA_ON_ARRIVAL}


def q2(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


logger = logging.getLogger(__name__)


class CostProfile(StrEnum):
    AS_PLANNED = "AS_PLANNED"
    LEAN = "LEAN"


def _flight_desc_tail(opt: FlightOption) -> str:
    parts: list[str] = []
    if opt.stops is not None:
        parts.append("nonstop" if opt.stops == 0 else f"{opt.stops} stop{'s' if opt.stops > 1 else ''}")
    names = [a.name for c in opt.carriers if (a := flight_data.get_airline(c)) is not None]
    parts.append(", ".join(names) if names else "carrier not stated")
    return ", ".join(parts)


_LOWER_TIER = {cl.Tier.HIGH: cl.Tier.MID, cl.Tier.MID: cl.Tier.BUDGET}
_CAT_LABEL = {
    BudgetItem.FLIGHTS: "flights", BudgetItem.ACCOMMODATION: "accommodation", BudgetItem.FOOD: "food",
    BudgetItem.ACTIVITIES: "activities", BudgetItem.LOCAL_TRANSPORT: "local transport", BudgetItem.VISA_FEES: "visa fees",
    BudgetItem.INSURANCE: "insurance", BudgetItem.CONNECTIVITY: "connectivity", BudgetItem.SHOPPING_MISC: "shopping and extras",
}
MAX_SAVINGS_TIPS = 4
FIGURES_NOTE = "rough planning figures"


def _fmt(amount: Decimal, ccy: str) -> str:
    return f"{q2(amount):,.0f} {ccy}"


def status_for(total_scope: Decimal, budget_total: Decimal, not_estimated: list[BudgetItem], mixed: bool) -> BudgetStatus | None:
    """The budget status rule (one place: the calculator and the after-paste recompute both use it)."""
    if mixed or budget_total <= 0:
        return None
    if not_estimated:
        # Never UNDER/WITHIN while a required category is missing; already over stays OVER.
        return BudgetStatus.OVER if total_scope > budget_total else BudgetStatus.INCOMPLETE
    ratio = total_scope / budget_total
    return BudgetStatus.UNDER if ratio < Decimal("0.9") else BudgetStatus.WITHIN if ratio <= 1 else BudgetStatus.OVER


def _fee_may_cover_an_unknown_traveller(visa: VisaSection) -> bool:
    """A traveller whose answer is still UNKNOWN may yet need a fee: keep the line while a fee row covers them."""
    unknown = [t.traveler_ref for t in visa.per_traveler if t.requirement is Requirement.UNKNOWN]
    return any(
        "ALL" in f.applies_to or not f.applies_to or any(r in f.applies_to for r in unknown)
        for f in visa.fees if f.fee and unknown
    )


def _usd_per_unit_from(section: BudgetSection) -> Decimal | None:
    """USD per unit of the budget currency from the rates the calculator already recorded (None when it recorded none)."""
    if section.currency == "USD":
        return Decimal(1)
    for f in section.fx_rates_used:
        if f.from_ == "USD" and f.to == section.currency and f.rate:
            return Decimal(1) / Decimal(str(f.rate))
    return None


def without_visa_fee(
    section: BudgetSection, visa: VisaSection, *, req: PlanRequest | None = None, brief: TripBrief | None = None
) -> BudgetSection:
    """After a pasted entry rule: when nobody needs a visa fee any more (and no unknown traveller may still need one), the "Visa fees" line leaves the budget and the totals,
    difference, status and share are recomputed. Same object back when nothing applies. Offline, no new figure is made up.
    The lean plan and the fit explanation quote the old totals, so they are cleared; the savings tips go only when the
    plan is no longer over budget."""
    if any(t.requirement in VISA_FEE_REQ for t in visa.per_traveler) or _fee_may_cover_an_unknown_traveller(visa):
        return section
    kept = [ln for ln in section.lines if ln.category is not BudgetItem.VISA_FEES]
    if len(kept) == len(section.lines):
        return section
    cur = section.currency
    converted = [ln for ln in kept if ln.amount.currency == cur]
    total_est = sum((ln.amount.amount for ln in converted), Decimal(0))
    total_scope = sum((ln.amount.amount for ln in converted if ln.in_scope), Decimal(0))
    budget_total = section.budget_total.amount
    status = status_for(total_scope, budget_total, section.not_estimated, len(converted) != len(kept))
    update: dict[str, object] = {
        "lines": kept, "total_estimated": Money(amount=q2(total_est), currency=cur),
        "total_in_scope": Money(amount=q2(total_scope), currency=cur),
        "difference": Money(amount=q2(budget_total - total_scope), currency=cur), "status": status,
        "share_of_budget_pct": lean_plan.pct(total_scope, budget_total) if budget_total > 0 and len(converted) == len(kept) else None,
        "fit_explanation": None, "lean_plan": None, "minimum_estimate": None, "minimum_note": None, "intercity_at_risk": False,
    }
    if status is not BudgetStatus.OVER:
        update["savings_tips"] = []
    out = section.model_copy(update=update)
    if (
        req is not None and brief is not None and out.cost_tier is not None
        and status in (BudgetStatus.WITHIN, BudgetStatus.UNDER) and BudgetItem.LOCAL_TRANSPORT in out.user_budget.covers
    ):  # the margin changed: ask the same question the calculator asks (USD per unit from the rates it used, else the 90% rule)
        usd_unit = _usd_per_unit_from(out)
        riders = sum(1 for t in req.travelers if t.age_group != AgeGroup.INFANT)
        out.intercity_at_risk = BudgetCalculator._intercity_at_risk(out, brief, cl.Tier[out.cost_tier.name], riders, usd_unit)
    return out


def savings_tips_for(
    section: BudgetSection,
    *,
    stops: list | None = None,
    tier: cl.Tier = cl.Tier.MID,
    rooms: int = 1,
    usd_rate: Decimal | None = None,
    food_weight: Decimal = Decimal(1),
    act_weight: Decimal = Decimal(1),
    pace_mult: Decimal = Decimal(1),
    riders: int = 1,
    cheaper_flight_saving: Decimal | None = None,
    tier_reason: TierReason | None = None,
    bed_used: bool = False,
) -> list[str]:
    """Deterministic advice for an OVER budget, at most 4 tips. Numbers come only from the section's own lines and
    the cost table (labelled rough planning figures); nothing is invented when the table or a rate is missing.
    `usd_rate` converts the table's USD figures into the budget currency (None = no table-based tips)."""
    tips: list[str] = []
    ccy = section.currency
    in_scope = [ln for ln in section.lines if ln.in_scope and ln.amount.currency == ccy]
    total = sum((ln.amount.amount for ln in in_scope), Decimal(0))
    if in_scope and total > 0:
        by_cat: dict[BudgetItem, Decimal] = {}
        for ln in in_scope:
            by_cat[ln.category] = by_cat.get(ln.category, Decimal(0)) + ln.amount.amount
        top, amount = max(by_cat.items(), key=lambda kv: (kv[1], kv[0].value))
        share = int((amount / total * 100).to_integral_value(rounding=ROUND_HALF_UP))
        tips.append(f"The biggest cost is {_CAT_LABEL[top]}: about {share}% of the estimate ({_fmt(amount, ccy)}). Start there.")
    lower = _LOWER_TIER.get(tier)
    if stops and usd_rate is not None and lower is not None:
        saving = Decimal(0)
        ok = True
        for st in stops:
            hi, lo = cl.lookup(st.country, tier), cl.lookup(st.country, lower)
            if hi is None or lo is None:
                ok = False
                break
            saving += (hi.hotel_room_night - lo.hotel_room_night) * rooms * st.nights
        if ok and saving > 0:
            label = "budget (2-star or hostel)" if lower is cl.Tier.BUDGET else "mid-range (3-star)"
            if tier_reason == TierReason.STARS:
                what = "instead of your chosen star level"
            else:
                what = f"instead of the {'mid-range' if tier is cl.Tier.MID else 'upper'} level used for this estimate"
            tips.append(
                f"Choosing {label} stays {what} could save about {_fmt(saving * usd_rate, ccy)} "
                f"on hotels ({FIGURES_NOTE})."
            )
    if cheaper_flight_saving is not None and cheaper_flight_saving > 0:
        tips.append(f"Picking the cheapest flight option instead of the current pick could save about {_fmt(cheaper_flight_saving, ccy)}.")
    if stops and usd_rate is not None:
        last = cl.lookup(stops[-1].country, tier)
        if last is not None:
            bed = last.hostel_bed_night if bed_used else None  # A10.9a: a dorm bed was priced, not a room
            day = (
                (bed * riders if bed is not None else cl.hotel_cost(last, rooms, 1)) + cl.food_cost(last, food_weight, 1)
                + cl.activities_cost(last, act_weight, pace_mult, 1) + cl.transport_cost(last, riders, 1)
            )
            if day > 0:
                tips.append(f"Shortening the trip by one night saves roughly {_fmt(day * usd_rate, ccy)} on the ground ({FIGURES_NOTE}).")
    tips.append("Shoulder-season dates (just before or after the busy months) often lower flight and hotel prices.")
    return tips[:MAX_SAVINGS_TIPS]


def incomplete_warning(missing: list[BudgetItem]) -> Warning_:
    return Warning_(
        severity=Severity.MEDIUM,
        code="BUDGET_INCOMPLETE",
        message=f"Some costs could not be estimated: {', '.join(c.value for c in missing)}. The total is lower than the real cost.",
    )


def _intercity_cfg() -> tuple[float, int] | None:
    """(detour factor, max km) when the Between cities line is enabled."""
    try:
        st = get_settings()
        return (float(st.rail_detour_factor), int(st.rail_max_km)) if st.intercity_enabled else None
    except Exception:  # noqa: BLE001 - settings need secrets; direct callers (tests) use the documented defaults
        return (1.25, 900)


def unpriced_legs(brief: TripBrief, tier: cl.Tier) -> list[tuple[transfers.Leg, dict[str, str] | None]]:
    """Legs between stay cities with no rail figure (no operator row, no rate or no distance), with their operator row."""
    cfg = _intercity_cfg()
    if cfg is None:
        return []
    off = load_official_domains()
    out: list[tuple[transfers.Leg, dict[str, str] | None]] = []
    for leg in transfers.intercity_legs(brief, cfg[0]):
        op = transfers.rail_operator(leg, off, cfg[1])
        if op is None or transfers.rail_rate_usd_per_km(leg, tier) is None or leg.distance_km is None:
            out.append((leg, op))
    return out


def intercity_may_not_fit_warning(brief: TripBrief, section: BudgetSection, tier: cl.Tier) -> Warning_ | None:
    """A9.8b. MEDIUM, replaces the LOW BUDGET_INTERCITY_MISSING when the margin may not cover the unpriced leg."""
    legs = unpriced_legs(brief, tier)
    if not legs:
        return None
    leg, op = legs[0]
    km = f", about {leg.distance_km} km" if leg.distance_km else ""
    where = op["name"] if op and op.get("name") else "the operator site"
    return Warning_(
        severity=Severity.MEDIUM, code="BUDGET_INTERCITY_MAY_NOT_FIT",
        message=(
            f"Within budget before travel between cities ({leg.from_city}\u2013{leg.to_city}{km}): the "
            f"{_fmt(section.difference.amount, section.currency)} left may not cover a flexible fare. Check fares on {where}."
        ),
    )


def intercity_missing_warning(brief: TripBrief, tier: cl.Tier) -> Warning_ | None:
    """LOW warning (never INCOMPLETE) when a multi-city trip has a leg without a rail figure in the cost table."""
    cfg = _intercity_cfg()
    if cfg is None:
        return None
    off = load_official_domains()
    for leg in transfers.intercity_legs(brief, cfg[0]):
        if transfers.rail_operator(leg, off, cfg[1]) is None or transfers.rail_rate_usd_per_km(leg, tier) is None:
            return Warning_(
                severity=Severity.LOW, code="BUDGET_INTERCITY_MISSING", message="Travel between cities is not included."
            )
    return None


def intercity_warning(brief: TripBrief, section: BudgetSection) -> Warning_ | None:
    """The one between-cities budget warning a computed budget implies (may-not-fit, else missing, else none)."""
    if section.cost_tier is None:
        return None
    tier_ = cl.Tier[section.cost_tier.name]
    w = intercity_may_not_fit_warning(brief, section, tier_) if section.intercity_at_risk else None
    return w or intercity_missing_warning(brief, tier_)


def budget_warnings(section: BudgetSection) -> list[Warning_]:
    """Warnings implied by a computed budget (currently only BUDGET_INCOMPLETE)."""
    return [incomplete_warning(section.not_estimated)] if section.not_estimated else []


class BudgetCalculator:
    def __init__(self, fx: FxService, *, distance_estimate: bool = True, lean: lean_plan.LeanParams | None = None) -> None:
        self.fx = fx
        self.distance_estimate = distance_estimate
        self.lean = lean  # None: never build a lean plan (the default for direct callers)

    async def compute_with_warnings(self, *args, **kwargs) -> tuple[BudgetSection, list[Warning_]]:  # type: ignore[no-untyped-def]
        section = await self.compute(*args, **kwargs)
        warnings = budget_warnings(section)
        brief = args[1] if len(args) > 1 else kwargs.get("brief")
        if brief is not None:
            w = intercity_warning(brief, section)
            if w is not None:
                warnings.append(w)
        return section, warnings

    async def usd_per_unit(self, target: str) -> Decimal | None:
        """USD per 1 unit of the budget currency (None without FX). Feeds the one tier decision."""
        if target == "USD":
            return Decimal(1)
        fx = await self.fx.rate(target, "USD")
        return Decimal(str(fx.rate)) if fx is not None else None

    async def compute(
        self,
        req: PlanRequest,
        brief: TripBrief,
        *,
        visa: VisaSection | None = None,
        flights: FlightSection | None = None,
        hotels: HotelSection | None = None,
        itinerary: ItinerarySection | None = None,
        dining: DiningSection | None = None,
        essentials: EssentialsSection | None = None,
        profile: CostProfile = CostProfile.AS_PLANNED,
        itinerary_override: list[LeanDay] | None = None,
        flight_override: FlightOption | None = None,
    ) -> BudgetSection:
        """One calculator, two profiles. AS_PLANNED prices the plan as written and, when the budget is tight, attaches
        the lean plan; LEAN reuses the same lines, FX, scope and status logic with the cheapest sensible rule per line
        (A7.2) and never attaches a lean plan."""
        section, _ctx, _chosen = await self._compute(
            req, brief, visa=visa, flights=flights, hotels=hotels, itinerary=itinerary, dining=dining,
            essentials=essentials, profile=profile, itinerary_override=itinerary_override, flight_override=flight_override,
        )
        if profile is CostProfile.AS_PLANNED:
            await self._attach_lean(
                section, req, brief, visa=visa, flights=flights, hotels=hotels, itinerary=itinerary, dining=dining,
                essentials=essentials, planned_flight=pick_flight_option(flights, req.budget.currency) if flights else None,
            )
        return section

    async def _compute(
        self,
        req: PlanRequest,
        brief: TripBrief,
        *,
        visa: VisaSection | None,
        flights: FlightSection | None,
        hotels: HotelSection | None,
        itinerary: ItinerarySection | None,
        dining: DiningSection | None,
        essentials: EssentialsSection | None,
        profile: CostProfile,
        itinerary_override: list[LeanDay] | None,
        flight_override: FlightOption | None,
    ) -> tuple[BudgetSection, dict[str, object], FlightOption | None]:
        lean = profile is CostProfile.LEAN
        target = req.budget.currency
        n = len(req.travelers)
        nights = brief.resolved_dates.nights
        rates: dict[str, FxRate] = {}
        mixed = False
        lines: list[BudgetLine] = []
        partial: set[BudgetItem] = set()  # table covers only some cities
        usd_unit = await self.usd_per_unit(target)
        tier, tier_reason = resolve_tier(req, brief, float(usd_unit) if usd_unit is not None else None, flights)
        if lean:
            tier = cl.Tier.BUDGET
        cost_tier = CostTier[tier.name]
        lean_ctx: dict[str, object] = {"bed_used": False, "cheap_food": False, "trip_transport_missing": False}

        async def add(category: BudgetItem, desc: str, amount: Decimal, ccy: str, basis: Basis,
                      kind: EstimateKind = EstimateKind.SECTION, *, tier_: CostTier | None = None,
                      unit_note: str | None = None, line_kind: BudgetLineKind | None = None) -> None:
            nonlocal mixed
            ccy = ccy.upper()
            if ccy != target:
                fx = await self.fx.rate(ccy, target)
                if fx is None:
                    mixed = True
                    lines.append(
                        BudgetLine(category=category, description=desc + " (currency conversion unavailable)",
                                   amount=Money(amount=q2(amount), currency=ccy), basis=Basis.ESTIMATED,
                                   in_scope=category in req.budget.covers, estimate_kind=kind, tier=tier_, unit_note=unit_note, line_kind=line_kind)
                    )
                    return
                rates[ccy] = fx
                amount = amount * Decimal(str(fx.rate))
                ccy = target
            lines.append(
                BudgetLine(category=category, description=desc, amount=Money(amount=q2(amount), currency=ccy),
                           basis=basis, in_scope=category in req.budget.covers, estimate_kind=kind, tier=tier_,
                           unit_note=unit_note, line_kind=line_kind)
            )

        async def to_target(amount: Decimal, ccy: str) -> Decimal | None:
            ccy = ccy.upper()
            if ccy == target:
                return amount
            fx = await self.fx.rate(ccy, target)
            return amount * Decimal(str(fx.rate)) if fx is not None else None

        def has(cat: BudgetItem) -> bool:
            return any(ln.category == cat for ln in lines)

        acc = req.preferences.accommodation
        hostel_only = bool(acc.types) and all(t == AccommodationType.HOSTEL for t in acc.types)
        stops = list(brief.city_plan)
        # Days per stop: nights, plus the departure day on the first stop. Sums to nights + 1.
        days_by_stop = [st.nights + (1 if i == 0 else 0) for i, st in enumerate(stops)]
        if sum(days_by_stop) != nights + 1 and stops:
            days_by_stop = [0] * len(stops)
            days_by_stop[0] = nights + 1
        food_weight = sum((Decimal(0) if t.age_group == AgeGroup.INFANT else Decimal("0.6") if t.age_group == AgeGroup.CHILD else Decimal(1)
                           for t in req.travelers), Decimal(0))
        act_weight = sum((Decimal(0) if t.age_group == AgeGroup.INFANT else Decimal("0.5") if t.age_group == AgeGroup.CHILD else Decimal(1)
                          for t in req.travelers), Decimal(0))
        riders = sum(1 for t in req.travelers if t.age_group != AgeGroup.INFANT)
        adults = sum(1 for t in req.travelers if t.age_group in (AgeGroup.ADULT, AgeGroup.SENIOR, AgeGroup.TEEN))
        kids = sum(1 for t in req.travelers if t.age_group in (AgeGroup.CHILD, AgeGroup.INFANT))
        bed_eligible = tier == cl.Tier.BUDGET and (hostel_only or (1 <= adults <= 2 and kids == 0))

        skip_by_stop = skip_days_by_stop(brief) if stops else []

        async def table_category(cat: BudgetItem, cost_fn, *, unit_note: str | None = None, desc_suffix: str = "") -> None:  # type: ignore[no-untyped-def]
            """One summed COST_TABLE line over the stops whose country has rates; partial if some do not.
            ACTIVITIES skips the days the traveller already planned (A14.5.3); food and transport keep all days."""
            total = Decimal(0)
            where: list[str] = []
            for idx, (st, days) in enumerate(zip(stops, days_by_stop, strict=True)):
                if cat == BudgetItem.ACTIVITIES:
                    days = max(0, days - skip_by_stop[idx])
                r = cl.lookup(st.country, tier)
                if r is None:
                    partial.add(cat)
                    continue
                total += cost_fn(r, days, st)
                if r.country not in where:
                    where.append(r.country)
            if total > 0:
                await add(cat, TABLE_DESC.format(where="/".join(where)) + desc_suffix, total, "USD", Basis.ESTIMATED,
                          EstimateKind.COST_TABLE, tier_=cost_tier, unit_note=unit_note)

        # FLIGHTS: best-value pick first, else cheapest (lean: always the cheapest); conservative (upper end of a range).
        chosen: FlightOption | None = None
        if flights and (flights.options or flights.fare_picks or flights.chosen_flight_id):
            opt = flight_override or (pick_cheapest_option(flights, req.budget.currency) if lean else pick_flight_option(flights, req.budget.currency))
            low_end = False
            fig: tuple[Decimal, str] | None
            if opt and lean and (lf := lean_flight_figure(opt)) is not None:
                fig, low_end = (lf[0], lf[1]), lf[2]
                lean_ctx["flight_low_end"] = low_end  # A11.5b
            else:
                fig = flight_figure(opt) if opt else None
            if opt and fig:
                chosen = opt
                amount, ccy = fig
                total = amount * (n if opt.price_scope == PriceScope.PER_PERSON else 1)
                legacy_quote = (
                    flights.data_source == DataSource.AMADEUS and bool(opt.outbound)
                    and opt.price_basis == PriceBasis.OBSERVED_UNVERIFIED and not opt.price_observations
                    and opt.price_low is None and opt.price_high is None
                )
                quoted = opt.price_basis == PriceBasis.QUOTED or legacy_quote
                if lean:
                    desc = f"Cheapest option found: {_flight_desc_tail(opt)}"
                else:
                    prefix = "Your chosen flight, " if opt.id and opt.id == flights.chosen_flight_id else "Best balance fare pick, " if opt.id and opt.id.startswith("fp_") else ""
                    desc = f"Flights: {prefix}{_flight_desc_tail(opt)}"
                if opt.figure_basis == FigureBasis.FLOOR:
                    desc += " (lowest round-trip teaser seen × season factor; not a dated fare)" if low_end else " (distance estimate; no dated fare found)"
                elif only_route_minimum(opt):
                    desc += " (any-date teaser prices only; the figure is not lower than the distance-based estimate)"
                elif opt.figure_basis == FigureBasis.OBSERVED:
                    desc += " (unverified prices seen online)"
                await add(BudgetItem.FLIGHTS, desc, total, ccy, Basis.QUOTED if quoted else Basis.ESTIMATED)

        if not has(BudgetItem.FLIGHTS) and self.distance_estimate:
            dist = flights.route_facts.distance_km if flights and flights.route_facts else None
            if dist is None and brief.origin_iata and brief.arrival_airport_iata:
                dist = flight_data.distance_km(brief.origin_iata, brief.arrival_airport_iata)
            hub_code: str | None = None
            if dist is None and brief.origin_iata and not brief.arrival_airport_iata and brief.city_plan:
                hubs = flight_data.country_hubs(brief.city_plan[0].country)  # country-only destination: the busiest airport
                if hubs:
                    hub_code = hubs[0].iata
                    dist = flight_data.distance_km(brief.origin_iata, hub_code)
            payers = riders
            if dist and payers:
                cabin = CABIN_MULTIPLIERS.get(req.preferences.flights.cabin_class.value.upper(), Decimal(1))
                usd = max(FLIGHT_MIN_USD, FLIGHT_USD_PER_KM * dist * 2) * cabin * payers
                note = ("Distance-based rough estimate" + (f" to {hub_code}" if hub_code else "") + "; no price found")
                if lean and self.lean is not None:
                    dest_rates = cl.lookup(brief.city_plan[-1].country, tier) if brief.city_plan else None
                    if dest_rates and brief.resolved_dates.start_date.month in dest_rates.peak_months:
                        usd *= self.lean.peak_factor
                        note += " (peak-month factor applied)"
                await add(BudgetItem.FLIGHTS, note, usd, "USD", Basis.ESTIMATED, EstimateKind.DISTANCE)

        # ACCOMMODATION
        rooms = req.preferences.accommodation.rooms
        priced_cities: set[str] = set()
        arranged = acc.arranged
        if arranged:  # A14.5.2: one line at 0; ACCOMMODATION counts as estimated and adds nothing to the insurance base
            await add(BudgetItem.ACCOMMODATION, "Accommodation: arranged by you", Decimal(0), target, Basis.ESTIMATED,
                      EstimateKind.COST_TABLE, unit_note="arranged")
        if hotels and not arranged:
            for stay in hotels.city_stays:
                rec = next((r for r in stay.recommendations if r.within_budget), None) or (
                    stay.recommendations[0] if stay.recommendations else None
                )
                if lean:
                    # a priced recommendation is used only when it is a hostel or guest house cheaper than the table
                    rec = next(
                        (r for r in stay.recommendations
                         if r.type in (AccommodationType.HOSTEL, AccommodationType.GUESTHOUSE)),
                        None,
                    )
                if rec is None:
                    continue
                money = rec.total_price
                if money is None and rec.price_per_night is not None:
                    money = Money(amount=rec.price_per_night.amount * stay.nights, currency=rec.price_per_night.currency)
                if money is None:
                    continue
                if lean:
                    stop = next((st for st in stops if st.city.casefold() == stay.city.casefold()), None)
                    r0 = cl.lookup(stop.country, tier) if stop else None
                    rec_t = await to_target(money.amount * rooms, money.currency)
                    tab_t = await to_target(cl.hotel_cost(r0, rooms, stay.nights), "USD") if r0 else None
                    if rec_t is None or tab_t is None or rec_t >= tab_t:
                        continue
                quoted = hotels.data_source == DataSource.AMADEUS
                await add(BudgetItem.ACCOMMODATION, f"{stay.city}: {rec.name}", money.amount * rooms, money.currency,
                          Basis.QUOTED if quoted else Basis.ESTIMATED)
                priced_cities.add(stay.city.casefold())
        for st in stops:
            if arranged or st.city.casefold() in priced_cities or st.nights <= 0:
                continue
            r = cl.lookup(st.country, tier)
            if r is None:
                partial.add(BudgetItem.ACCOMMODATION)
                continue
            room_total = cl.hotel_cost(r, rooms, st.nights)
            if bed_eligible and r.hostel_bed_night is not None and riders > 0:
                bed_total = q2(r.hostel_bed_night * riders * st.nights)
                if bed_total < room_total:
                    lean_ctx["bed_used"] = True
                    await add(
                        BudgetItem.ACCOMMODATION,
                        f"{st.city}: dorm bed, {st.nights} nights × {riders} bed{'s' if riders > 1 else ''} (rough planning figure)",
                        bed_total, "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE, tier_=cost_tier,
                        unit_note="dorm bed, per bed per night (rough planning figure)",
                    )
                    continue
            await add(BudgetItem.ACCOMMODATION, f"{st.city}: " + TABLE_DESC.format(where=r.country),
                      room_total, "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE, tier_=cost_tier,
                      unit_note="room per night (rough planning figure)" if tier == cl.Tier.BUDGET else None)

        # FOOD (lean ignores the dining section's figure: it reflects the planned level)
        if dining and dining.daily_food_cost_per_person and not lean:
            weight = Decimal(0)
            for t in req.travelers:
                weight += {AgeGroup.INFANT: Decimal(0), AgeGroup.CHILD: Decimal("0.6")}.get(t.age_group, Decimal(1))
            f = dining.daily_food_cost_per_person
            await add(BudgetItem.FOOD, f"Food for {n} traveler(s) over {nights + 1} days",
                      f.amount * weight * (nights + 1), f.currency, Basis.ESTIMATED)
        if lean:
            def cheap_food(r: cl.CostRates, d: int, st: object) -> Decimal:
                if r.food_pp_day_cheap is not None:
                    lean_ctx["cheap_food"] = True
                return q2((r.food_pp_day_cheap if r.food_pp_day_cheap is not None else r.food_pp_day) * food_weight * d)

            await table_category(BudgetItem.FOOD, lambda r, d, st: cheap_food(r, d, st),
                                 unit_note="supermarket, bakery and street food (rough planning figure)")

        # ACTIVITIES (item costs are per person)
        if lean:
            by_ccy: dict[str, Decimal] = {}
            if itinerary_override is not None:
                for ld in itinerary_override:
                    # items with an unknown cost share ONE activity-day rate per day, and none when a priced paid item is there (A8.9a)
                    unknown_charged = any(i.estimated_cost and i.estimated_cost.amount > 0 for i in ld.items if not i.neutral)
                    for it in ld.items:
                        if it.neutral:
                            continue  # transfers and meals: never an activity (the INTERCITY line prices legs once, A9.8a)
                        if it.estimated_cost and it.estimated_cost.amount > 0:
                            c = it.estimated_cost.currency
                            by_ccy[c] = by_ccy.get(c, Decimal(0)) + it.estimated_cost.amount * n
                        elif it.estimated_cost is None and it.source_item_id and not unknown_charged:
                            unknown_charged = True
                            stop = next((s_ for s_ in stops if s_.city.casefold() == ld.city.casefold()), stops[0])
                            r1 = cl.lookup(stop.country, tier)
                            if r1 is None:
                                partial.add(BudgetItem.ACTIVITIES)
                            else:
                                by_ccy["USD"] = by_ccy.get("USD", Decimal(0)) + r1.activities_pp_day * n
                for ccy, total in by_ccy.items():
                    if total > 0:
                        await add(BudgetItem.ACTIVITIES, "Activities kept in the lean plan (free or one paid entry per day)",
                                  total, ccy, Basis.ESTIMATED)
                if not has(BudgetItem.ACTIVITIES) and BudgetItem.ACTIVITIES not in partial:
                    await add(BudgetItem.ACTIVITIES, "Free activities only", Decimal(0), target, Basis.ESTIMATED)
            else:
                factor = self.lean.activity_factor if self.lean else Decimal("0.5")
                await table_category(BudgetItem.ACTIVITIES, lambda r, d, st: cl.activities_cost(r, act_weight, factor, d),
                                     unit_note="reduced activity level (rough planning figure)")
        elif itinerary:
            by_ccy_p: dict[str, Decimal] = {}
            for day in itinerary.days:
                for item in day.items:
                    if item.item_kind == ItemKind.TRANSFER:
                        continue  # costed once, as the Between cities line (A8.8)
                    if item.estimated_cost:
                        by_ccy_p[item.estimated_cost.currency] = by_ccy_p.get(item.estimated_cost.currency, Decimal(0)) + item.estimated_cost.amount
            for ccy, total in by_ccy_p.items():
                if total > 0:
                    await add(BudgetItem.ACTIVITIES, "Itinerary activities", total * n, ccy, Basis.ESTIMATED)
            if itinerary.local_transport_daily_estimate:
                e = itinerary.local_transport_daily_estimate
                await add(BudgetItem.LOCAL_TRANSPORT, "Local transport", e.amount * (nights + 1) * riders, e.currency, Basis.ESTIMATED)

        # LOCAL TRANSPORT (lean: table budget level, plus the optional day-trip key per day-trip day)
        if lean:
            trip_days = [ld for ld in (itinerary_override or []) if any(i.day_trip for i in ld.items)]

            def lean_transport(r: cl.CostRates, d: int, st: object) -> Decimal:
                total = cl.transport_cost(r, riders, d)
                city = getattr(st, "city", "")
                k = sum(1 for ld in trip_days if ld.city.casefold() == str(city).casefold())
                if k and r.day_trip_transport_pp is not None:
                    total += q2(r.day_trip_transport_pp * riders * k)
                    lean_ctx["trip_days_used"] = int(lean_ctx.get("trip_days_used", 0)) + k  # type: ignore[call-overload]
                elif k:
                    lean_ctx["trip_transport_missing"] = True
                return total

            await table_category(BudgetItem.LOCAL_TRANSPORT, lambda r, d, st: lean_transport(r, d, st))
            if (used := int(lean_ctx.get("trip_days_used", 0))) > 0:  # type: ignore[call-overload]
                for i, ln in enumerate(lines):
                    if ln.category == BudgetItem.LOCAL_TRANSPORT and ln.estimate_kind == EstimateKind.COST_TABLE:
                        lines[i] = ln.model_copy(update={
                            "description": ln.description + f"; includes {used} day trip(s) (rough planning figure)"
                        })
                        break
            if lean_ctx["trip_transport_missing"]:
                for i, ln in enumerate(lines):
                    if ln.category == BudgetItem.LOCAL_TRANSPORT:
                        lines[i] = ln.model_copy(update={"description": ln.description + "; day-trip transport not included"})

        # TABLE FILL for food, activities and local transport when the sections gave nothing.
        if not has(BudgetItem.FOOD):
            await table_category(BudgetItem.FOOD, lambda r, d, st: cl.food_cost(r, food_weight, d))
        if not has(BudgetItem.ACTIVITIES) and BudgetItem.ACTIVITIES not in partial:
            pace = PACE_MULT.get(req.preferences.pace, Decimal(1))
            await table_category(BudgetItem.ACTIVITIES, lambda r, d, st: cl.activities_cost(r, act_weight, pace, d))
        if not has(BudgetItem.LOCAL_TRANSPORT):
            await table_category(BudgetItem.LOCAL_TRANSPORT, lambda r, d, st: cl.transport_cost(r, riders, d))

        # DAY-TRIP TRANSPORT of the plan as planned (A11.6): the regional return fare per day-trip day, from the cost table
        if not lean and itinerary is not None:
            for st in stops:
                k = sum(
                    1 for day in itinerary.days
                    if day.city.casefold() == st.city.casefold() and any(x.day_trip for x in day.items)
                )
                r = cl.lookup(st.country, tier)
                if k and r is not None and r.day_trip_transport_pp is not None:
                    await add(
                        BudgetItem.LOCAL_TRANSPORT,
                        f"Day-trip transport: {k} day trip(s), regional return fare per adult (rough planning figure)",
                        q2(r.day_trip_transport_pp * riders * k), "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE,
                        tier_=cost_tier,
                    )

        # TRANSIT PASS (A9.8c): a monthly local/regional pass caps the local transport of an adult-only party
        await self._apply_transit_pass(
            lines, add, to_target, brief, req, stops, riders, target, cost_tier, partial
        )

        # BETWEEN CITIES (A8.8): one line per rail leg from the cost table; no figure means no line (never invented)
        icfg = _intercity_cfg()
        if icfg is not None:
            off = load_official_domains()
            for leg in transfers.intercity_legs(brief, icfg[0]):
                if transfers.rail_operator(leg, off, icfg[1]) is None:
                    continue
                rate = transfers.rail_rate_usd_per_km(leg, tier)
                if rate is None or leg.distance_km is None or riders <= 0:
                    continue
                await add(
                    BudgetItem.LOCAL_TRANSPORT,
                    f"Between cities: train {leg.from_city}\u2013{leg.to_city}, about {leg.distance_km} km (rough planning figure)",
                    rate * leg.distance_km * riders, "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE, tier_=cost_tier,
                    unit_note="rail, per adult (rough planning figure)", line_kind=BudgetLineKind.INTERCITY,
                )

        # VISA FEES
        if visa:
            need = sum(1 for t in visa.per_traveler if t.requirement in VISA_FEE_REQ)
            by_ccy2: dict[str, Decimal] = {}
            for fee in visa.fees:
                if not fee.fee:
                    continue
                if "ALL" in fee.applies_to or not fee.applies_to:
                    count = need
                else:
                    count = len([r for r in fee.applies_to if r in {t.ref for t in req.travelers}])
                if fee.per.value == "GROUP":
                    count = 1
                by_ccy2[fee.fee.currency] = by_ccy2.get(fee.fee.currency, Decimal(0)) + fee.fee.amount * count
            for ccy, total in by_ccy2.items():
                if total > 0:
                    await add(BudgetItem.VISA_FEES, "Visa fees", total, ccy, Basis.QUOTED)

        # INSURANCE: 5% of trip cost (target currency lines only)
        base_cats = {BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT}
        base_total = sum((ln.amount.amount for ln in lines if ln.category in base_cats and ln.amount.currency == target), Decimal(0))
        if base_total > 0:
            await add(BudgetItem.INSURANCE, "Travel insurance (5% of trip cost)", base_total * Decimal("0.05"), target, Basis.ESTIMATED)

        # CONNECTIVITY
        if essentials and essentials.connectivity and essentials.connectivity.options:
            opt2 = next((o for o in essentials.connectivity.options if o.approx_cost), None)
            if opt2 and opt2.approx_cost:
                adults_c = sum(1 for t in req.travelers if t.age_group in (AgeGroup.ADULT, AgeGroup.SENIOR, AgeGroup.TEEN))
                await add(BudgetItem.CONNECTIVITY, "Connectivity (eSIM)", opt2.approx_cost.amount * max(1, adults_c), opt2.approx_cost.currency, Basis.ESTIMATED)

        converted = [ln for ln in lines if ln.amount.currency == target]
        total_est = sum((ln.amount.amount for ln in converted), Decimal(0))
        total_scope = sum((ln.amount.amount for ln in converted if ln.in_scope), Decimal(0))
        budget_total = req.budget.amount * (n if req.budget.scope == BudgetScope.PER_PERSON else 1)
        diff = budget_total - total_scope
        target_cats = {ln.category for ln in converted}
        not_estimated = [c for c in REQUIRED_CATS if c in req.budget.covers and (c not in target_cats or c in partial)]
        status = status_for(total_scope, budget_total, not_estimated, mixed)
        savings: list[str] = []
        if status == BudgetStatus.OVER and not lean:
            usd_rate = usd_unit
            gap: Decimal | None = None
            cur: FlightOption | None
            cheap: FlightOption | None
            if flights and (flights.fare_picks or flights.chosen_flight_id) and (cur := fare_pick_option(flights, FarePickLabel.BEST_BALANCE, req.budget.currency)):
                # I1: with a Best balance pick the budget line is the pick; compare only with the Cheapest fare pick,
                # never with a web figure that is not in the budget
                cheap = fare_pick_option(flights, FarePickLabel.CHEAPEST, req.budget.currency)
            elif flights and flights.options and flights.picks and flights.picks.cheapest_id:
                cur, cheap = pick_flight_option(flights, use_fare_picks=False), next((o for o in flights.options if o.id == flights.picks.cheapest_id), None)
            else:
                cur = cheap = None
            if cur and cheap:
                cf, kf = flight_figure(cur), flight_figure(cheap)
                if cf and kf and cf[1] == kf[1] and cur.id != cheap.id:
                    scale = Decimal(n) if cur.price_scope == PriceScope.PER_PERSON else Decimal(1)
                    flight_delta = (cf[0] - kf[0]) * scale  # the saving from the cheapest flight; never the budget difference
                    if cf[1] == target:
                        gap = flight_delta
                    elif (fx_f := await self.fx.rate(cf[1], target)) is not None:
                        gap = flight_delta * Decimal(str(fx_f.rate))
            pace = PACE_MULT.get(req.preferences.pace, Decimal(1))
            tmp = BudgetSection(
                currency=target, user_budget=UserBudget(amount=float(req.budget.amount), currency=target, scope=req.budget.scope),
                travelers_count=n, lines=lines, total_estimated=Money(amount=q2(total_est), currency=target),
                total_in_scope=Money(amount=q2(total_scope), currency=target), budget_total=Money(amount=q2(budget_total), currency=target),
                difference=Money(amount=q2(diff), currency=target),
            )
            savings = savings_tips_for(
                tmp, stops=stops, tier=tier, rooms=rooms, usd_rate=usd_rate, food_weight=food_weight, act_weight=act_weight,
                pace_mult=pace, riders=riders, cheaper_flight_saving=gap,
                tier_reason=tier_reason, bed_used=bool(lean_ctx["bed_used"]),
            )
        section = BudgetSection(
            currency=target,
            user_budget=UserBudget(amount=float(req.budget.amount), currency=target, scope=req.budget.scope, covers=list(req.budget.covers)),
            travelers_count=n,
            lines=lines,
            total_estimated=Money(amount=q2(total_est), currency=target),
            total_in_scope=Money(amount=q2(total_scope), currency=target),
            budget_total=Money(amount=q2(budget_total), currency=target),
            difference=Money(amount=q2(diff), currency=target),
            status=status,
            fx_rates_used=list(rates.values()),
            savings_tips=savings,
            not_estimated=not_estimated,
            cost_tier=cost_tier,
            tier_reason=tier_reason,
            share_of_budget_pct=lean_plan.pct(total_scope, budget_total) if budget_total > 0 and not mixed else None,
        )
        if status == BudgetStatus.OVER and not lean:
            section.fit_explanation = self._fit_explanation(section, converted)
        if not lean and status in (BudgetStatus.WITHIN, BudgetStatus.UNDER) and BudgetItem.LOCAL_TRANSPORT in req.budget.covers:
            section.intercity_at_risk = self._intercity_at_risk(section, brief, tier, riders, usd_unit)
        return section, lean_ctx, chosen

    # ------------------------------------------------------------------ A9.8
    @staticmethod
    def _intercity_at_risk(
        section: BudgetSection, brief: TripBrief, tier: cl.Tier, riders: int, usd_unit: Decimal | None
    ) -> bool:
        """The margin is smaller than an unpriced leg between cities could cost (highest per-km rate of the table, a
        warning threshold only), or, without a rate or distance, the plan already uses 90% of the budget."""
        legs = [leg for leg, _op in unpriced_legs(brief, tier)]
        if not legs:
            return False
        rate = cl.max_rail_rate_usd_per_km()
        if rate is not None and all(leg.distance_km for leg in legs) and riders > 0 and usd_unit:
            threshold_usd = sum((rate * (leg.distance_km or 0) for leg in legs), Decimal(0)) * riders
            return section.difference.amount < threshold_usd / usd_unit
        pct = section.share_of_budget_pct
        return pct is not None and pct >= 90

    @staticmethod
    async def _apply_transit_pass(lines, add, to_target, brief, req, stops, riders, target, cost_tier, partial) -> None:  # type: ignore[no-untyped-def]
        if not stops or riders <= 0 or any(t.age_group not in (AgeGroup.ADULT, AgeGroup.SENIOR) for t in req.travelers):
            return
        rows = {country_facts.transit_pass(st.country, brief.resolved_dates.start_date) for st in stops}
        if len(rows) != 1 or None in rows:
            return
        row = next(iter(rows))
        assert row is not None
        local = [ln for ln in lines if ln.category == BudgetItem.LOCAL_TRANSPORT and ln.amount.currency == target]
        if not local or any(ln.category == BudgetItem.LOCAL_TRANSPORT and ln.amount.currency != target for ln in lines):
            return
        start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        # the higher of the prices valid at the start and at the end of the trip (cautious)
        p1, p2 = country_facts.pass_price_on(row, start), country_facts.pass_price_on(row, end)
        price = max(p1, p2, key=lambda p: p.amount)
        converted = await to_target(price.amount, price.currency)
        if converted is None:
            return
        cap = converted * months * riders
        if sum((ln.amount.amount for ln in local), Decimal(0)) <= cap:
            return
        lines[:] = [ln for ln in lines if ln not in local]
        partial.discard(BudgetItem.LOCAL_TRANSPORT)
        await add(
            BudgetItem.LOCAL_TRANSPORT,
            f"Local transport: {row.name}, {months} calendar month(s) \u00d7 {riders} (local and regional transport; not ICE/IC/EC)",
            cap, target, Basis.ESTIMATED, EstimateKind.COST_TABLE, tier_=cost_tier,
            unit_note="monthly pass, per adult (price as published by the operator)",
        )

    # ------------------------------------------------------------------ lean plan (A7.2)
    @staticmethod
    def _fit_explanation(section: BudgetSection, converted: list[BudgetLine]) -> str | None:
        in_scope = [ln for ln in converted if ln.in_scope]
        total = section.total_in_scope.amount
        if total <= 0:
            return None
        by_cat: dict[BudgetItem, Decimal] = {}
        for ln in in_scope:
            by_cat[ln.category] = by_cat.get(ln.category, Decimal(0)) + ln.amount.amount
        ranked = sorted(by_cat.items(), key=lambda kv: (-kv[1], kv[0].value))[:2]
        top = [(_CAT_LABEL[c], lean_plan.pct(a, total)) for c, a in ranked]
        return lean_plan.fit_explanation(section.budget_total.amount, total, section.currency, top)

    def _lean_wanted(self, section: BudgetSection) -> bool:
        p = self.lean
        if p is None or not p.enabled or section.status is None:
            return False
        if section.status == BudgetStatus.OVER:
            return True
        return p.trigger == "OVER_OR_WITHIN" and section.status == BudgetStatus.WITHIN

    async def _attach_lean(
        self, section: BudgetSection, req: PlanRequest, brief: TripBrief, *, visa: VisaSection | None,
        flights: FlightSection | None, hotels: HotelSection | None, itinerary: ItinerarySection | None,
        dining: DiningSection | None, essentials: EssentialsSection | None, planned_flight: FlightOption | None,
    ) -> None:
        if not self._lean_wanted(section):
            return
        assert self.lean is not None
        infos = day_infos(brief)
        kinds = {d.day: d.kind for d in infos}
        tags: list[str] = list(itinerary.interest_tags) if itinerary and itinerary.interest_tags else []
        if not tags:
            tags = map_interests(req.preferences.interests, [s.value for s in req.preferences.travel_styles])
        ipd = {Pace.RELAXED: 2, Pace.BALANCED: 3, Pace.PACKED: 4}[req.preferences.pace]
        trim = None
        days: list[LeanDay] | None = None
        if itinerary is not None and itinerary.days:
            trim = lean_plan.trim_itinerary(itinerary, kinds, tags, self.lean, ipd)
            days = trim.days
        lean_sec, ctx, chosen = await self._compute(
            req, brief, visa=visa, flights=flights, hotels=hotels, itinerary=itinerary, dining=dining,
            essentials=essentials, profile=CostProfile.LEAN, itinerary_override=days, flight_override=None,
        )
        if lean_sec.status in (None, BudgetStatus.INCOMPLETE):
            return  # not computed like-for-like (a missing table or FX): no lean figure rather than a wrong one
        main_total = section.total_in_scope.amount
        lean_total = lean_sec.total_in_scope.amount
        if lean_total >= main_total:
            return  # nothing to save: a "lean" plan that costs the same or more would mislead
        ccy, budget_total = section.currency, section.budget_total.amount
        fits = lean_sec.status in (BudgetStatus.UNDER, BudgetStatus.WITHIN)
        gap = lean_total - budget_total
        nights = brief.resolved_dates.nights

        def cat_total(sec: BudgetSection, cat: BudgetItem) -> Decimal:
            return sum((ln.amount.amount for ln in sec.lines if ln.category == cat and ln.in_scope and ln.amount.currency == ccy), Decimal(0))

        shorter = None
        if not fits and nights > 0:
            acc, rest = cat_total(lean_sec, BudgetItem.ACCOMMODATION), sum(
                (cat_total(lean_sec, c) for c in (BudgetItem.FOOD, BudgetItem.LOCAL_TRANSPORT, BudgetItem.ACTIVITIES)), Decimal(0)
            )
            per_night = acc / nights + rest / (nights + 1)
            shorter = lean_plan.shorter_trip(
                gap=gap, per_night=per_night, nights=nights, end_date=brief.resolved_dates.end_date, lean_total=lean_total,
                budget_total=budget_total, currency=ccy, min_nights=self.lean.min_nights,
            )
        offs: list[LeanTradeOff] = []
        note = lean_plan.LEAN_FIGURES_NOTE_LOW if ctx.get("flight_low_end") else lean_plan.LEAN_FIGURES_NOTE

        def money(a: Decimal) -> Money:
            return Money(amount=q2(a), currency=ccy)

        if ctx.get("bed_used"):
            saved = cat_total(section, BudgetItem.ACCOMMODATION) - cat_total(lean_sec, BudgetItem.ACCOMMODATION)
            offs.append(lean_plan.trade_off(
                LeanTradeOffCode.HOSTEL_BED,
                f"Dorm bed instead of a hotel room (saves about {lean_plan.money_text(saved, ccy)})." if saved > 0
                else "Dorm bed instead of a hotel room.",
                money(saved) if saved > 0 else None,
            ))
        if chosen is not None and planned_flight is not None and chosen.id != planned_flight.id:
            fsave = cat_total(section, BudgetItem.FLIGHTS) - cat_total(lean_sec, BudgetItem.FLIGHTS)
            alt = "more stops or a longer trip" if (chosen.stops or 0) > (planned_flight.stops or 0) else "fewer extras"
            offs.append(lean_plan.trade_off(
                LeanTradeOffCode.CHEAPEST_FLIGHT, f"Cheapest flight option instead of the best value one: {alt}.",
                money(fsave) if fsave > 0 else None,
            ))
        if trim is not None and trim.dropped_paid_titles:
            kept_note = f"; {trim.unknown_kept} kept with cost unknown" if trim.unknown_kept else ""
            offs.append(lean_plan.trade_off(
                LeanTradeOffCode.ACTIVITIES_DROPPED,
                f"{len(trim.dropped_paid_titles)} paid activities dropped: {lean_plan.titles_text(trim.dropped_paid_titles)}{kept_note}",
            ))
        if ctx.get("cheap_food"):
            offs.append(lean_plan.trade_off(LeanTradeOffCode.CHEAP_FOOD, "Supermarkets, bakeries and street food."))
        if trim is not None and trim.daytrips_limited:
            offs.append(lean_plan.trade_off(
                LeanTradeOffCode.DAY_TRIPS_LIMITED, f"Day trips limited to {self.lean.max_daytrip_days} days."))
        if ctx.get("trip_transport_missing"):
            offs.append(lean_plan.trade_off(
                LeanTradeOffCode.TRANSPORT_EXCLUDED, "Day-trip transport is not included in the lean figure."))
        offs.append(lean_plan.trade_off(LeanTradeOffCode.NO_CHANGE_DATES, "Your dates are unchanged."))
        plan = LeanPlan(
            status=lean_sec.status,
            fits=fits,
            lines=lean_sec.lines,
            total_estimated=lean_sec.total_estimated,
            total_in_scope=lean_sec.total_in_scope,
            difference=lean_sec.difference,
            share_of_budget_pct=lean_sec.share_of_budget_pct,
            flight_option_id=(
                chosen.id if chosen is not None and chosen.id and flights is not None
                and any(o.id == chosen.id for o in flights.options) else None
            ),
            trade_offs=offs,
            days=trim.days if trim is not None else [],
            shorter_trip=shorter,
            true_minimum_statement=None if fits else lean_plan.true_minimum_statement(lean_total, budget_total, ccy, shorter),
            notes=[note],
        )
        plan.intro_text = lean_plan.intro_template(plan, section)  # a fixed template, never AI text (A8.9b)
        plan.intro_ai_generated = False
        section.lean_plan = plan
        section.minimum_estimate = plan.total_in_scope
        section.minimum_note = note
        if cat_total(lean_sec, BudgetItem.LOCAL_TRANSPORT) > cat_total(section, BudgetItem.LOCAL_TRANSPORT):
            logger.info("lean_category_above_planned category=LOCAL_TRANSPORT")  # A11.6: reported, never changed silently
