"""Deterministic budget calculation. All money math uses Decimal with ROUND_HALF_UP."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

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
    BudgetSection,
    BudgetStatus,
    DiningSection,
    EssentialsSection,
    EstimateKind,
    FlightLabel,
    FlightOption,
    FlightSection,
    FxRate,
    HotelSection,
    ItinerarySection,
    PriceBasis,
    PriceScope,
    Requirement,
    UserBudget,
    VisaSection,
)
from app.services import cost_levels as cl
from app.services import flight_data
from app.services.fx import FxService
from app.tools.flight_extract import CABIN_MULTIPLIERS

CENT = Decimal("0.01")
REQUIRED_CATS = (BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT)
PACE_MULT = {Pace.RELAXED: Decimal("0.7"), Pace.BALANCED: Decimal(1), Pace.PACKED: Decimal("1.3")}
FLIGHT_USD_PER_KM = Decimal("0.09")
FLIGHT_MIN_USD = Decimal(150)
TABLE_DESC = "Typical cost level for {where} (rough estimate, not a quote)"
VISA_FEE_REQ = {Requirement.VISA_REQUIRED, Requirement.EVISA, Requirement.ETA_REQUIRED, Requirement.VISA_ON_ARRIVAL}


def q2(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_HALF_UP)


def flight_figure(opt: FlightOption) -> tuple[Decimal, str] | None:
    """Conservative budget figure for an option: QUOTED uses the price; otherwise the upper end of the range."""
    if opt.price_basis != PriceBasis.QUOTED:
        for m in (opt.price_high, opt.price, opt.price_low):
            if m is not None:
                return m.amount, m.currency
        return None
    return (opt.price.amount, opt.price.currency) if opt.price else None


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


def incomplete_warning(missing: list[BudgetItem]) -> Warning_:
    return Warning_(
        severity=Severity.MEDIUM,
        code="BUDGET_INCOMPLETE",
        message=f"Some costs could not be estimated: {', '.join(c.value for c in missing)}. The total is lower than the real cost.",
    )


def budget_warnings(section: BudgetSection) -> list[Warning_]:
    """Warnings implied by a computed budget (currently only BUDGET_INCOMPLETE)."""
    return [incomplete_warning(section.not_estimated)] if section.not_estimated else []


class BudgetCalculator:
    def __init__(self, fx: FxService, *, distance_estimate: bool = True) -> None:
        self.fx = fx
        self.distance_estimate = distance_estimate

    async def compute_with_warnings(self, *args, **kwargs) -> tuple[BudgetSection, list[Warning_]]:  # type: ignore[no-untyped-def]
        section = await self.compute(*args, **kwargs)
        return section, budget_warnings(section)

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
    ) -> BudgetSection:
        target = req.budget.currency
        n = len(req.travelers)
        nights = brief.resolved_dates.nights
        rates: dict[str, FxRate] = {}
        mixed = False
        lines: list[BudgetLine] = []
        partial: set[BudgetItem] = set()  # table covers only some cities

        async def add(category: BudgetItem, desc: str, amount: Decimal, ccy: str, basis: Basis,
                      kind: EstimateKind = EstimateKind.SECTION) -> None:
            nonlocal mixed
            ccy = ccy.upper()
            if ccy != target:
                fx = await self.fx.rate(ccy, target)
                if fx is None:
                    mixed = True
                    lines.append(
                        BudgetLine(category=category, description=desc + " (currency conversion unavailable)",
                                   amount=Money(amount=q2(amount), currency=ccy), basis=Basis.ESTIMATED,
                                   in_scope=category in req.budget.covers, estimate_kind=kind)
                    )
                    return
                rates[ccy] = fx
                amount = amount * Decimal(str(fx.rate))
                ccy = target
            lines.append(
                BudgetLine(category=category, description=desc, amount=Money(amount=q2(amount), currency=ccy),
                           basis=basis, in_scope=category in req.budget.covers, estimate_kind=kind)
            )

        def has(cat: BudgetItem) -> bool:
            return any(ln.category == cat for ln in lines)

        acc = req.preferences.accommodation
        tier = cl.tier_for(acc.min_stars, acc.max_stars, hostel_only=bool(acc.types) and all(t == AccommodationType.HOSTEL for t in acc.types))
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

        async def table_category(cat: BudgetItem, cost_fn) -> None:  # type: ignore[no-untyped-def]
            """One summed COST_TABLE line over the stops whose country has rates; partial if some do not."""
            total = Decimal(0)
            where: list[str] = []
            for st, days in zip(stops, days_by_stop, strict=True):
                r = cl.lookup(st.country, tier)
                if r is None:
                    partial.add(cat)
                    continue
                total += cost_fn(r, days)
                if r.country not in where:
                    where.append(r.country)
            if total > 0:
                await add(cat, TABLE_DESC.format(where="/".join(where)), total, "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE)

        # FLIGHTS: best-value pick first, else cheapest; always conservative (upper end of a range).
        if flights and flights.options:
            opt = pick_flight_option(flights)
            fig = flight_figure(opt) if opt else None
            if opt and fig:
                amount, ccy = fig
                total = amount * (n if opt.price_scope == PriceScope.PER_PERSON else 1)
                legacy_quote = (
                    flights.data_source == DataSource.AMADEUS and bool(opt.outbound)
                    and opt.price_basis == PriceBasis.OBSERVED_UNVERIFIED and not opt.price_observations
                    and opt.price_low is None and opt.price_high is None
                )
                quoted = opt.price_basis == PriceBasis.QUOTED or legacy_quote
                await add(BudgetItem.FLIGHTS, f"Flights: option {opt.id}", total, ccy,
                          Basis.QUOTED if quoted else Basis.ESTIMATED)

        if not has(BudgetItem.FLIGHTS) and self.distance_estimate:
            dist = flights.route_facts.distance_km if flights and flights.route_facts else None
            if dist is None and brief.origin_iata and brief.arrival_airport_iata:
                dist = flight_data.distance_km(brief.origin_iata, brief.arrival_airport_iata)
            payers = riders
            if dist and payers:
                cabin = CABIN_MULTIPLIERS.get(req.preferences.flights.cabin_class.value.upper(), Decimal(1))
                usd = max(FLIGHT_MIN_USD, FLIGHT_USD_PER_KM * dist * 2) * cabin * payers
                await add(BudgetItem.FLIGHTS, "Distance-based rough estimate; no price found", usd, "USD", Basis.ESTIMATED,
                          EstimateKind.DISTANCE)

        # ACCOMMODATION
        rooms = req.preferences.accommodation.rooms
        priced_cities: set[str] = set()
        if hotels:
            for stay in hotels.city_stays:
                rec = next((r for r in stay.recommendations if r.within_budget), None) or (
                    stay.recommendations[0] if stay.recommendations else None
                )
                if rec is None:
                    continue
                money = rec.total_price
                if money is None and rec.price_per_night is not None:
                    money = Money(amount=rec.price_per_night.amount * stay.nights, currency=rec.price_per_night.currency)
                if money is None:
                    continue
                quoted = hotels.data_source == DataSource.AMADEUS
                await add(BudgetItem.ACCOMMODATION, f"{stay.city}: {rec.name}", money.amount * rooms, money.currency,
                          Basis.QUOTED if quoted else Basis.ESTIMATED)
                priced_cities.add(stay.city.casefold())
        for st in stops:
            if st.city.casefold() in priced_cities or st.nights <= 0:
                continue
            r = cl.lookup(st.country, tier)
            if r is None:
                partial.add(BudgetItem.ACCOMMODATION)
                continue
            await add(BudgetItem.ACCOMMODATION, f"{st.city}: " + TABLE_DESC.format(where=r.country),
                      cl.hotel_cost(r, rooms, st.nights), "USD", Basis.ESTIMATED, EstimateKind.COST_TABLE)

        # FOOD
        if dining and dining.daily_food_cost_per_person:
            weight = Decimal(0)
            for t in req.travelers:
                weight += {AgeGroup.INFANT: Decimal(0), AgeGroup.CHILD: Decimal("0.6")}.get(t.age_group, Decimal(1))
            f = dining.daily_food_cost_per_person
            await add(BudgetItem.FOOD, f"Food for {n} traveler(s) over {nights + 1} days",
                      f.amount * weight * (nights + 1), f.currency, Basis.ESTIMATED)

        # ACTIVITIES (item costs are per person)
        if itinerary:
            by_ccy: dict[str, Decimal] = {}
            for day in itinerary.days:
                for item in day.items:
                    if item.estimated_cost:
                        by_ccy[item.estimated_cost.currency] = by_ccy.get(item.estimated_cost.currency, Decimal(0)) + item.estimated_cost.amount
            for ccy, total in by_ccy.items():
                if total > 0:
                    await add(BudgetItem.ACTIVITIES, "Itinerary activities", total * n, ccy, Basis.ESTIMATED)
            if itinerary.local_transport_daily_estimate:
                e = itinerary.local_transport_daily_estimate
                riders = sum(1 for t in req.travelers if t.age_group != AgeGroup.INFANT)
                await add(BudgetItem.LOCAL_TRANSPORT, "Local transport", e.amount * (nights + 1) * riders, e.currency, Basis.ESTIMATED)

        # TABLE FILL for food, activities and local transport when the sections gave nothing.
        if not has(BudgetItem.FOOD):
            await table_category(BudgetItem.FOOD, lambda r, d: cl.food_cost(r, food_weight, d))
        if not has(BudgetItem.ACTIVITIES):
            pace = PACE_MULT.get(req.preferences.pace, Decimal(1))
            await table_category(BudgetItem.ACTIVITIES, lambda r, d: cl.activities_cost(r, act_weight, pace, d))
        if not has(BudgetItem.LOCAL_TRANSPORT):
            await table_category(BudgetItem.LOCAL_TRANSPORT, lambda r, d: cl.transport_cost(r, riders, d))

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
                adults = sum(1 for t in req.travelers if t.age_group in (AgeGroup.ADULT, AgeGroup.SENIOR, AgeGroup.TEEN))
                await add(BudgetItem.CONNECTIVITY, "Connectivity (eSIM)", opt2.approx_cost.amount * max(1, adults), opt2.approx_cost.currency, Basis.ESTIMATED)

        converted = [ln for ln in lines if ln.amount.currency == target]
        total_est = sum((ln.amount.amount for ln in converted), Decimal(0))
        total_scope = sum((ln.amount.amount for ln in converted if ln.in_scope), Decimal(0))
        budget_total = req.budget.amount * (n if req.budget.scope == BudgetScope.PER_PERSON else 1)
        diff = budget_total - total_scope
        target_cats = {ln.category for ln in converted}
        not_estimated = [c for c in REQUIRED_CATS if c in req.budget.covers and (c not in target_cats or c in partial)]
        status: BudgetStatus | None = None
        if not mixed and budget_total > 0:
            ratio = total_scope / budget_total
            if not_estimated:
                # Never UNDER/WITHIN while a required category is missing; already over stays OVER.
                status = BudgetStatus.OVER if total_scope > budget_total else BudgetStatus.INCOMPLETE
            else:
                status = BudgetStatus.UNDER if ratio < Decimal("0.9") else BudgetStatus.WITHIN if ratio <= 1 else BudgetStatus.OVER
        return BudgetSection(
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
            savings_tips=[],
            not_estimated=not_estimated,
        )
