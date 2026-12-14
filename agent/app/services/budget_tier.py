"""One cost tier for the whole budget (A7.1, reworked in A8.1). Pure: no network, no LLM.

`budget_level` (LOW/MID/HIGH, also sent to the model as an enum) and `resolve_tier` (the cost-table tier the budget
is computed at) share one derivation, so the two can never disagree. Precedence for the tier:

1. only hostels selected  -> BUDGET (HOSTEL_ONLY)
2. a star preference      -> `cost_levels.tier_for` (STARS). This is the only way to reach HIGH.
3. ground budget per person-night (budget minus flights, when flights are in scope) compared with ONE MID ground
   cost per person-night (hotel share only when accommodation is in the budget and not arranged by the
   traveller, plus food, activities, local transport) of the stay countries:
   below `BUDGET_TIER_MID_MIN_RATIO` (default 1.0) -> BUDGET, else MID (BUDGET_LEVEL). HIGH is never derived.
4. nothing to derive from (no FX, no table for any stop) -> MID (DEFAULT)

Hostel-only is checked before stars on purpose: it keeps the pre-A7 behaviour (`tier_for(hostel_only=True)`).
"""

from __future__ import annotations

from decimal import Decimal

from app.config import get_settings
from app.models.brief import TripBrief
from app.models.common import AccommodationType, BudgetItem, BudgetScope
from app.models.request import PlanRequest
from app.models.sections import FlightSection, PriceScope, TierReason
from app.services import cost_levels as cl
from app.services import flight_data
from app.services.flight_figure import distance_floor_usd, flight_figure, pick_flight_option

_LEVEL_TO_TIER = {"LOW": cl.Tier.BUDGET, "MID": cl.Tier.MID, "HIGH": cl.Tier.HIGH}
_TIER_TO_LEVEL = {cl.Tier.BUDGET: "LOW", cl.Tier.MID: "MID", cl.Tier.HIGH: "HIGH"}


def _min_ratio() -> float:
    try:
        return float(get_settings().budget_tier_mid_min_ratio)
    except Exception:  # noqa: BLE001 - settings need secrets; tests without them use the documented default
        return 1.0


def flight_usd_for_tier(
    req: PlanRequest, brief: TripBrief, flights: FlightSection | None, usd_per_unit: float | None
) -> float | None:
    """USD the flights take out of the budget, or None when flights are not in scope or nothing is known."""
    if BudgetItem.FLIGHTS not in req.budget.covers:
        return None
    n = max(1, len(req.travelers))
    opt = pick_flight_option(flights, req.budget.currency) if flights else None
    fig = flight_figure(opt) if opt else None
    if opt is not None and fig is not None:
        amount, ccy = fig
        payers = n if opt.price_scope == PriceScope.PER_PERSON else 1
        if ccy.upper() == "USD":
            return float(amount) * payers
        if ccy.upper() == req.budget.currency.upper() and usd_per_unit:
            return float(amount) * payers * usd_per_unit
    dist = flights.route_facts.distance_km if flights and flights.route_facts else None
    arrival = brief.arrival_airport_iata
    if dist is None and not arrival and brief.city_plan:
        first = brief.city_plan[0]
        ap = flight_data.get_airport(first.airport_iata) or flight_data.airport_for_stay(first.city, first.country)
        arrival = ap.iata if ap else None
    if dist is None and brief.origin_iata and arrival:
        dist = flight_data.distance_km(brief.origin_iata, arrival)
    if dist:
        return float(distance_floor_usd(dist, req.preferences.flights.cabin_class.value, n))
    return None


def mid_daily_ground_usd(req: PlanRequest, brief: TripBrief) -> float | None:
    """Nights-weighted MID ground cost per person per night over the stay countries (None if no stop has a table)."""
    n = max(1, len(req.travelers))
    rooms = req.preferences.accommodation.rooms
    # A14.2: the hotel share counts only when the stay is paid from the budget.
    hotel_in_budget = BudgetItem.ACCOMMODATION in req.budget.covers and not req.preferences.accommodation.arranged
    total = Decimal(0)
    weight = 0
    for st in brief.city_plan:
        r = cl.lookup(st.country, cl.Tier.MID)
        if r is None or st.nights <= 0:
            continue
        hotel = r.hotel_room_night * rooms / n if hotel_in_budget else 0
        per_day = hotel + r.food_pp_day + r.activities_pp_day + r.local_transport_pp_day
        total += per_day * st.nights
        weight += st.nights
    return float(total / weight) if weight else None


def _derive(
    req: PlanRequest, brief: TripBrief, usd_per_unit: float | None, flights: FlightSection | None = None
) -> tuple[str, bool]:
    """(level, derived). `derived` is False when there was nothing to derive it from (defaulted to MID).
    The result is LOW or MID only: HIGH is chosen by stars, never by the size of the budget."""
    if usd_per_unit is None or usd_per_unit <= 0:
        return "MID", False
    mid = mid_daily_ground_usd(req, brief)
    if not mid:
        return "MID", False
    n = max(1, len(req.travelers))
    rd = brief.resolved_dates
    nights = max(1, (rd.end_date - rd.start_date).days)
    total = float(req.budget.amount) * (n if req.budget.scope == BudgetScope.PER_PERSON else 1) * usd_per_unit
    ground = (total - (flight_usd_for_tier(req, brief, flights, usd_per_unit) or 0.0)) / n / nights
    if ground < 0:
        return "LOW", True
    return ("LOW" if ground / mid < _min_ratio() else "MID"), True


def is_hostel_only(req: PlanRequest) -> bool:
    types = req.preferences.accommodation.types
    return bool(types) and all(t == AccommodationType.HOSTEL for t in types)


def resolve_tier(
    req: PlanRequest, brief: TripBrief, usd_per_unit: float | None, flights: FlightSection | None = None
) -> tuple[cl.Tier, TierReason]:
    """The single place that decides the cost tier (see the module docstring for the precedence)."""
    acc = req.preferences.accommodation
    if is_hostel_only(req):
        return cl.Tier.BUDGET, TierReason.HOSTEL_ONLY
    if acc.min_stars is not None or acc.max_stars is not None:
        return cl.tier_for(acc.min_stars, acc.max_stars), TierReason.STARS
    level, derived = _derive(req, brief, usd_per_unit, flights)
    if not derived:
        return cl.Tier.MID, TierReason.DEFAULT
    return _LEVEL_TO_TIER[level], TierReason.BUDGET_LEVEL


def budget_level(
    req: PlanRequest, brief: TripBrief, usd_per_unit: float | None, flights: FlightSection | None = None
) -> str:
    """LOW/MID/HIGH sent to the model: exactly `resolve_tier`, so stars reach the model too."""
    return _TIER_TO_LEVEL[resolve_tier(req, brief, usd_per_unit, flights)[0]]
