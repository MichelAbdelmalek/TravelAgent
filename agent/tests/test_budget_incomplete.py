from decimal import Decimal

from app.models.common import BudgetItem, CabinClass, DataSource, Money, Severity
from app.models.sections import (
    BudgetStatus,
    EstimateKind,
    FlightOption,
    FlightSection,
    PriceBasis,
    PriceScope,
    RouteFacts,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.budget import BudgetCalculator, budget_warnings
from app.services.link_policy import load_official_domains

from .test_budget import FakeFx, req_with

ALL5 = [BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT]


def make_req(**budget):
    req = req_with(**budget)
    prefs = req.preferences.model_copy(update={"accommodation": req.preferences.accommodation.model_copy(
        update={"min_stars": None, "max_stars": None, "types": [], "rooms": 1})})
    return req.model_copy(update={"preferences": prefs})


def make_brief(req, country="FR", cities=("Paris",)):
    b = deterministic_brief(req, load_official_domains())
    stops = [b.city_plan[0].model_copy(update={"city": c, "country": country, "nights": 10 // len(cities)}) for c in cities]
    return b.model_copy(update={"city_plan": stops, "origin_iata": None, "arrival_airport_iata": None})


def priced_flights(per_person=213):
    return FlightSection(data_source=DataSource.AMADEUS, options=[FlightOption(
        id="f1", price=Money(amount=Decimal(per_person), currency="USD"),
        price_basis=PriceBasis.QUOTED, price_scope=PriceScope.PER_PERSON)])


def kinds(b):
    return {ln.category: ln.estimate_kind for ln in b.lines}


async def test_paris_table_fills_every_category_exactly():
    # example travellers: 1 adult + 1 child. food weight 1.6, activities weight 1.5, 2 riders, 11 days, mid tier.
    req = make_req(amount=Decimal(5000))
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req), flights=priced_flights())
    amt = {ln.category: ln.amount.amount for ln in b.lines}
    assert amt[BudgetItem.FLIGHTS] == Decimal("426.00")
    assert amt[BudgetItem.ACCOMMODATION] == Decimal("1600.00")
    assert amt[BudgetItem.FOOD] == Decimal("1056.00")
    assert amt[BudgetItem.ACTIVITIES] == Decimal("495.00")
    assert amt[BudgetItem.LOCAL_TRANSPORT] == Decimal("264.00")
    assert amt[BudgetItem.INSURANCE] == Decimal("192.05")  # 5% of 3841
    k = kinds(b)
    assert k[BudgetItem.FLIGHTS] == EstimateKind.SECTION
    for c in (BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT):
        assert k[c] == EstimateKind.COST_TABLE
    assert "rough estimate, not a quote" in next(ln for ln in b.lines if ln.category == BudgetItem.FOOD).description
    assert b.total_in_scope.amount == Decimal("4033.05")
    assert b.not_estimated == [] and b.status == BudgetStatus.UNDER  # complete, 80.7% of 5000: honest UNDER
    assert budget_warnings(b) == []


async def test_real_run_unknown_country_is_incomplete_not_under():
    req = make_req(amount=Decimal(5000))
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req, country="ZZ"), flights=priced_flights(213))
    assert b.total_in_scope.amount == Decimal("447.30")  # flights 426 + insurance 21.30 only
    assert b.status == BudgetStatus.INCOMPLETE
    assert b.not_estimated == [BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT]
    (w,) = budget_warnings(b)
    assert w.code == "BUDGET_INCOMPLETE" and w.severity == Severity.MEDIUM
    assert w.message == ("Some costs could not be estimated: ACCOMMODATION, FOOD, ACTIVITIES, LOCAL_TRANSPORT. "
                         "The total is lower than the real cost.")


async def test_compute_with_warnings_returns_both():
    req = make_req(amount=Decimal(5000))
    b, warns = await BudgetCalculator(FakeFx()).compute_with_warnings(req, make_brief(req, country="ZZ"), flights=priced_flights())
    assert b.status == BudgetStatus.INCOMPLETE and [w.code for w in warns] == ["BUDGET_INCOMPLETE"]


async def test_already_over_stays_over_when_incomplete():
    req = make_req(amount=Decimal(400))
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req, country="ZZ"), flights=priced_flights(213))
    assert b.not_estimated and b.status == BudgetStatus.OVER


async def test_partial_multi_city_marks_category_not_estimated():
    req = make_req(amount=Decimal(9000))
    # a 3-star preference pins the MID tier (a budget this large would otherwise derive HIGH, A7.1)
    acc = req.preferences.accommodation.model_copy(update={"min_stars": 3, "max_stars": 3})
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={"accommodation": acc})})
    brief = make_brief(req, cities=("Paris", "Nowhere"))
    brief = brief.model_copy(update={"city_plan": [brief.city_plan[0], brief.city_plan[1].model_copy(update={"country": "ZZ"})]})
    b = await BudgetCalculator(FakeFx()).compute(req, brief, flights=priced_flights())
    # Paris 5 nights known (800); the ZZ stay has no rates
    assert next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION).amount.amount == Decimal("800.00")
    assert set(b.not_estimated) == {BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT}
    assert b.status == BudgetStatus.INCOMPLETE


async def test_distance_flight_estimate_only_without_price():
    req = make_req(amount=Decimal(9000))
    brief = make_brief(req)
    nofl = FlightSection(options=[], route_facts=RouteFacts(distance_km=3000))
    b = await BudgetCalculator(FakeFx()).compute(req, brief, flights=nofl)
    fl = next(ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS)
    assert fl.amount.amount == Decimal("1080.00")  # 0.09 * 3000 * 2 = 540 USD x 2 paying travellers
    assert fl.estimate_kind == EstimateKind.DISTANCE and fl.description == "Distance-based rough estimate; no price found"
    # a priced option wins over the distance estimate
    b2 = await BudgetCalculator(FakeFx()).compute(req, brief, flights=priced_flights())
    assert next(ln for ln in b2.lines if ln.category == BudgetItem.FLIGHTS).estimate_kind == EstimateKind.SECTION


async def test_country_only_destination_estimates_to_the_main_airport():
    from app.services import flight_data as fd
    from app.services.budget import FLIGHT_MIN_USD, FLIGHT_USD_PER_KM

    req = make_req(amount=Decimal(9000))
    brief = make_brief(req).model_copy(update={"origin_iata": "CAI"})  # origin known, no arrival airport (country-only)
    nofl = FlightSection(options=[])
    b = await BudgetCalculator(FakeFx()).compute(req, brief, flights=nofl)
    fl = next(ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS)
    hub = fd.country_hubs("FR")[0].iata
    dist = fd.distance_km("CAI", hub)
    assert fl.estimate_kind == EstimateKind.DISTANCE and BudgetItem.FLIGHTS not in b.not_estimated
    assert fl.amount.amount == (max(FLIGHT_MIN_USD, FLIGHT_USD_PER_KM * dist * 2) * 2).quantize(Decimal("0.01"))
    assert hub in fl.description and "no price found" in fl.description


async def test_country_only_destination_without_hubs_stays_not_estimated():
    req = make_req(amount=Decimal(9000))
    brief = make_brief(req, country="ZZ").model_copy(update={"origin_iata": "CAI"})
    b = await BudgetCalculator(FakeFx()).compute(req, brief, flights=FlightSection(options=[]))
    assert BudgetItem.FLIGHTS in b.not_estimated


async def test_distance_floor_cabin_multiplier_and_switch():
    base = make_req(amount=Decimal(9000))
    prefs = base.preferences.model_copy(update={"flights": base.preferences.flights.model_copy(update={"cabin_class": CabinClass.BUSINESS})})
    req = base.model_copy(update={"preferences": prefs})
    nofl = FlightSection(options=[], route_facts=RouteFacts(distance_km=500))
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req), flights=nofl)
    # 0.09*500*2 = 90 -> floor 150, business x4, 2 travellers
    assert next(ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS).amount.amount == Decimal("1200.00")
    off = await BudgetCalculator(FakeFx(), distance_estimate=False).compute(req, make_brief(req), flights=nofl)
    assert BudgetItem.FLIGHTS in off.not_estimated and off.status == BudgetStatus.INCOMPLETE


async def test_out_of_scope_categories_are_not_required():
    req = make_req(amount=Decimal(9000), covers=[BudgetItem.FLIGHTS])
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req, country="ZZ"), flights=priced_flights())
    assert b.not_estimated == [] and b.status == BudgetStatus.UNDER


async def test_conversion_applies_to_table_lines_and_currency_mix_wins():
    req = make_req(amount=Decimal(8000), currency="EUR")  # A8: MID only when the ground budget fits a MID day
    b = await BudgetCalculator(FakeFx(0.5)).compute(req, make_brief(req), flights=None)
    assert next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION).amount == Money(amount=Decimal("800.00"), currency="EUR")
    b2 = await BudgetCalculator(FakeFx(None)).compute(req, make_brief(req), flights=None)
    assert b2.status is None
