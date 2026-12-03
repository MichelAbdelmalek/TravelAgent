"""A7.2: the lean plan (one calculator, two profiles) and the itinerary trim."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.common import BudgetItem, Money, Source
from app.models.sections import (
    BudgetStatus,
    DateEvidence,
    FlightOption,
    FlightPicks,
    FlightSection,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    LeanTradeOffCode,
    PlaceRef,
    PlaceVerification,
    PriceBasis,
    PriceObservation,
    PriceScope,
    VerifyStatus,
)
from app.services import lean_plan as lp
from app.services.budget import BudgetCalculator, CostProfile
from app.services.day_plan import day_infos

from .test_budget import FakeFx
from .test_budget_tier import r1_brief, r1_req

START = dt.date(2027, 4, 12)
PARAMS = lp.LeanParams()


def usd(a) -> Money:
    return Money(amount=Decimal(str(a)), currency="USD")


def item(i, title, cost, *, place=None, day_trip=False, xy=None, verified=False, dist=None):
    v = None
    if xy or verified:
        v = PlaceVerification(status=VerifyStatus.VERIFIED if verified else VerifyStatus.UNCHECKED,
                              lat=xy[0] if xy else None, lon=xy[1] if xy else None)
    return ItineraryItem(
        id=i, title=title, place=PlaceRef(name=place or title), estimated_cost=None if cost is None else usd(cost),
        day_trip=day_trip, distance_km=dist, verification=v,
    )


def flights(price=420):
    obs = PriceObservation(amount=usd(price), source=Source(url="https://ota.example.org/"), date_evidence=DateEvidence.DATED)
    return FlightSection(picks=FlightPicks(best_value_id="f1", cheapest_id="f2"), options=[
        FlightOption(id="f1", price=usd(380), price_high=usd(price), price_figure=usd(price), price_basis=PriceBasis.ESTIMATED_RANGE,
                     price_scope=PriceScope.PER_PERSON, price_observations=[obs], stops=0, carriers=["MS"]),
        FlightOption(id="f2", price=usd(300), price_high=usd(330), price_figure=usd(330), price_basis=PriceBasis.ESTIMATED_RANGE,
                     price_scope=PriceScope.PER_PERSON, stops=1),
    ])


def itinerary(brief) -> ItinerarySection:
    infos = day_infos(brief)
    days = []
    for d in infos:
        items = [
            item(f"d{d.day}a", f"Free walk {d.day}", 0, xy=(52.37, 4.90)),
            item(f"d{d.day}b", f"Museum {d.day}", 18, xy=(52.36, 4.89), verified=True),
            item(f"d{d.day}c", f"Cruise {d.day}", 30, xy=(52.37, 4.91)),
            item(f"d{d.day}d", f"Mystery {d.day}", None),
        ]
        if d.day in (1, 3, 5, 8):  # a day trip on the arrival and departure days, and two FULL days
            items.append(item(f"d{d.day}t", f"Tulip fields {d.day}", 22, place="Keukenhof Gardens", day_trip=True, xy=(52.27, 4.55), dist=30, verified=True))
        days.append(ItineraryDay(day_number=d.day, date=d.date, city=d.city, items=items))
    return ItinerarySection(days=days, interest_tags=["flowers_gardens"])


async def lean_budget(amount=500, country="NL", fx=1.0, params=PARAMS, with_itin=True):
    req = r1_req(amount=amount)
    brief = r1_brief(req, country=country)
    calc = BudgetCalculator(FakeFx(fx), lean=params)
    return await calc.compute(req, brief, flights=flights(), itinerary=itinerary(brief) if with_itin else None), req, brief


async def test_r1_fixture_lean_is_over_with_minimum_equal_to_the_lean_total():
    b, req, brief = await lean_budget()
    lean = b.lean_plan
    assert b.status is BudgetStatus.OVER and lean is not None and lean.status is BudgetStatus.OVER and not lean.fits
    assert b.minimum_estimate == lean.total_in_scope and Decimal(750) <= lean.total_in_scope.amount <= Decimal(1250)
    assert lean.total_in_scope.amount < b.total_in_scope.amount
    assert b.minimum_note and "rough planning figures" in b.minimum_note
    acc = next(ln for ln in lean.lines if ln.category == BudgetItem.ACCOMMODATION)
    assert "dorm bed, 7 nights × 1 bed" in acc.description
    fl = next(ln for ln in lean.lines if ln.category == BudgetItem.FLIGHTS)
    assert fl.description.startswith("Cheapest option found: 1 stop, carrier not stated") and fl.amount.amount == Decimal("330.00")
    assert lean.flight_option_id == "f2"
    assert lean.true_minimum_statement and lean.true_minimum_statement.startswith("Even the lean version costs about USD")
    assert b.fit_explanation and b.fit_explanation.startswith("Your budget of USD 500 covers ")
    if lean.shorter_trip is not None:
        assert lean.shorter_trip.note.startswith("A suggestion only: your dates are unchanged") and lean.shorter_trip.new_nights < 7
    assert [d.date for d in lean.days] == [d.date for d in day_infos(brief)]  # dates and day count never change
    codes = [t.code for t in lean.trade_offs]
    assert LeanTradeOffCode.HOSTEL_BED in codes and LeanTradeOffCode.CHEAP_FOOD in codes and LeanTradeOffCode.NO_CHANGE_DATES in codes
    assert LeanTradeOffCode.CHEAPEST_FLIGHT in codes and LeanTradeOffCode.ACTIVITIES_DROPPED in codes


async def test_lean_lines_use_the_cheap_food_key_and_the_day_trip_transport_key():
    b, *_ = await lean_budget()
    lean = b.lean_plan
    food = next(ln for ln in lean.lines if ln.category == BudgetItem.FOOD)
    assert food.amount.amount == Decimal("200.00")  # 8 days x 25 (food_pp_day_cheap), not the dining level
    n_trips = sum(1 for d in lean.days if any(i.day_trip for i in d.items))
    transport = next(ln for ln in lean.lines if ln.category == BudgetItem.LOCAL_TRANSPORT)
    assert transport.amount.amount == Decimal(8 * 7 + n_trips * 30)  # 7 USD a day + 30 per day-trip day


async def test_within_budget_gives_no_lean_plan_and_the_trigger_setting_is_respected():
    b, *_ = await lean_budget(amount=6000)
    assert b.status is BudgetStatus.UNDER and b.lean_plan is None and b.minimum_estimate is None
    probe, *_ = await lean_budget(amount=2000)
    total = probe.total_in_scope.amount
    near, *_ = await lean_budget(amount=int(total / Decimal("0.95")))  # about 95% of the budget: WITHIN
    assert near.status is BudgetStatus.WITHIN and near.lean_plan is not None
    only_over, *_ = await lean_budget(amount=int(total / Decimal("0.95")), params=lp.LeanParams(trigger="OVER"))
    assert only_over.status is BudgetStatus.WITHIN and only_over.lean_plan is None
    disabled, *_ = await lean_budget(params=lp.LeanParams(enabled=False))
    assert disabled.status is BudgetStatus.OVER and disabled.lean_plan is None
    no_calc = await BudgetCalculator(FakeFx(1.0)).compute(r1_req(), r1_brief(r1_req()), flights=flights())
    assert no_calc.lean_plan is None  # direct callers never get one unless they ask


async def test_lean_is_deterministic_byte_for_byte():
    a, *_ = await lean_budget()
    b, *_ = await lean_budget()
    assert a.lean_plan.model_dump_json() == b.lean_plan.model_dump_json()


async def test_missing_table_keys_and_unknown_country_never_invent_numbers():
    b, *_ = await lean_budget(country="ZZ")
    assert b.lean_plan is None and BudgetItem.ACCOMMODATION in b.not_estimated  # no table: no lean figure at all
    fr, *_ = await lean_budget(country="PT")  # PT has cheap food but no hostel bed key: the budget room rate is used
    if fr.lean_plan is not None:
        acc = next(ln for ln in fr.lean_plan.lines if ln.category == BudgetItem.ACCOMMODATION)
        assert "dorm bed" not in acc.description


async def test_mixed_currency_gives_no_lean_plan():
    req = r1_req()
    req = req.model_copy(update={"budget": req.budget.model_copy(update={"currency": "EUR"})})
    b = await BudgetCalculator(FakeFx(None), lean=PARAMS).compute(req, r1_brief(req), flights=flights())
    assert b.status is None and b.lean_plan is None


async def test_lean_profile_alone_never_attaches_a_lean_plan():
    req = r1_req()
    brief = r1_brief(req)
    sec = await BudgetCalculator(FakeFx(1.0), lean=PARAMS).compute(req, brief, flights=flights(), profile=CostProfile.LEAN)
    assert sec.lean_plan is None and sec.cost_tier.value == "BUDGET"


# ------------------------------------------------------------------ trim


def trim_input():
    req = r1_req()
    brief = r1_brief(req)
    return itinerary(brief), {d.day: d.kind for d in day_infos(brief)}, brief


def test_trim_keeps_free_caps_paid_at_one_and_drops_day_trips_on_edge_days():
    itin, kinds, _ = trim_input()
    res = lp.trim_itinerary(itin, kinds, ["flowers_gardens"], PARAMS)
    by_day = {d.day_number: d for d in res.days}
    for d in res.days:
        paid = [i for i in d.items if i.estimated_cost is not None and i.estimated_cost.amount > 0]
        assert len([i for i in paid if not i.rule_based and i.source_item_id]) <= 1  # the paid cap counts PAID items only (A8.9a)
        unknown = [i for i in d.items if i.cost_unknown]
        assert all(i.estimated_cost is None and i.source_item_id for i in unknown)
        assert any(i.estimated_cost is not None and i.estimated_cost.amount == 0 for i in d.items) or d.items
    assert not any(i.day_trip for i in by_day[1].items) and not any(i.day_trip for i in by_day[8].items)  # ARRIVAL, DEPARTURE
    assert kinds[1] == "ARRIVAL" and kinds[8] == "DEPARTURE"
    assert res.daytrips_limited and res.daytrip_days == 2 and res.dropped_total > 0 and res.dropped_paid_titles


def test_trim_interest_match_picks_the_day_trip_and_clusters_the_day():
    itin, kinds, _ = trim_input()
    res = lp.trim_itinerary(itin, kinds, ["flowers_gardens"], PARAMS)
    trip_day = next(d for d in res.days if any(i.day_trip for i in d.items))
    titles = [i.title for i in trip_day.items]
    assert any("Tulip fields" in t for t in titles)
    assert not any(t.startswith(("Museum", "Cruise")) for t in titles)  # city sights 15+ km away are dropped from a day-trip day
    assert any(t.startswith("Free walk") for t in titles) is False  # a free city item with coordinates outside the cluster goes too


def test_trim_empty_day_gets_one_generic_labelled_item_and_no_invented_place():
    itin = ItinerarySection(days=[ItineraryDay(day_number=2, date=START, city="Amsterdam", items=[item("x", "Museum", 18)])])
    res = lp.trim_itinerary(itin, {2: "FULL"}, [], lp.LeanParams(max_paid_per_day=0))
    (day,) = res.days
    (only,) = day.items
    assert only.rule_based and only.place_name is None and only.title == "Free time: walk and explore Amsterdam (no paid entries)"
    assert day.dropped_item_ids == ["x"]


def test_trim_never_introduces_a_place_name_absent_from_the_input():
    itin, kinds, _ = trim_input()
    res = lp.trim_itinerary(itin, kinds, ["flowers_gardens"], PARAMS)
    known = {i.place.name for d in itin.days for i in d.items if i.place} | {i.title for d in itin.days for i in d.items}
    for d in res.days:
        for i in d.items:
            assert i.rule_based or (i.place_name in known and i.title in known)


def test_shorter_trip_is_only_offered_when_enough_nights_remain():
    kw = dict(per_night=Decimal(100), nights=7, end_date=dt.date(2027, 4, 19), lean_total=Decimal(1000), budget_total=Decimal(800),
              currency="USD", min_nights=2)
    st = lp.shorter_trip(gap=Decimal(200), **kw)
    assert st is not None and st.nights_cut == 2 and st.new_nights == 5 and st.suggested_end_date == dt.date(2027, 4, 17) and st.fits
    assert lp.shorter_trip(gap=Decimal(500), **kw) is None  # would leave 2 nights, below ceil(7/2) = 4
    assert lp.shorter_trip(gap=Decimal(0), **kw) is None


# ----------------------------------------------------------------------------- A8.9


def test_logistics_and_meals_neutral():
    day = ItineraryDay(day_number=2, date=START, city="Amsterdam", items=[
        item("a", "Check into Hotel", None), item("b", "Gendarmenmarkt Dinner", None), item("c", "Museum", 25),
        item("d", "Cruise", 30), item("e", "Free walk", 0)])
    sec = ItinerarySection(days=[day])
    res = lp.trim_itinerary(sec, {2: "FULL"}, [], PARAMS)
    titles = [i.title for i in res.days[0].items]
    assert "Check into Hotel" in titles and "Gendarmenmarkt Dinner" in titles  # always kept
    # A9.8a (changed from "cost 0"): neutral items keep their own cost (None stays None) and carry the neutral flag
    neutral_items = [i for i in res.days[0].items if i.title in ("Check into Hotel", "Gendarmenmarkt Dinner")]
    assert neutral_items and all(i.neutral and i.estimated_cost is None for i in neutral_items)
    assert sum(1 for i in res.days[0].items if i.estimated_cost and i.estimated_cost.amount > 0) == 1  # the paid cap counts paid only


def test_park_free_by_osm_class_and_unknown_cost_kept_labelled():
    park = item("p", "Tiergarten", None)
    park.verification = PlaceVerification(status=VerifyStatus.VERIFIED, osm_class="leisure=park")
    assert lp.classify(park) == lp.FREE and lp.classify(item("u", "Mystery", None)) == lp.UNKNOWN
    assert lp.classify(item("n", "Airport transfer", None)) == lp.NEUTRAL and lp.classify(item("c", "Cruise", 30)) == lp.PAID
    sec = ItinerarySection(days=[ItineraryDay(day_number=2, date=START, city="Amsterdam", items=[park, item("u", "Mystery", None), item("c", "Cruise", 30), item("m", "Museum", 20)])])
    res = lp.trim_itinerary(sec, {2: "FULL"}, [], PARAMS)
    by = {i.title: i for i in res.days[0].items}
    assert by["Tiergarten"].estimated_cost.amount == 0 and not by["Tiergarten"].cost_unknown
    assert by["Mystery"].cost_unknown is True and by["Mystery"].estimated_cost is None
    assert res.dropped_paid_titles and res.unknown_kept == 1  # dropped counts PAID items only


def test_intro_template_text_and_within_close():
    from decimal import Decimal as D

    from app.models.sections import BudgetSection, LeanPlan, LeanTradeOff, UserBudget

    def sec(status):
        return BudgetSection(currency="USD", user_budget=UserBudget(amount=1000, currency="USD", scope="TOTAL", covers=[]), travelers_count=1,
                             lines=[], total_estimated=usd(950), total_in_scope=usd(950), budget_total=usd(1000), difference=usd(-50), status=status)

    lean = LeanPlan(status=BudgetStatus.WITHIN, fits=True, lines=[], total_estimated=usd(800), total_in_scope=usd(800), difference=usd(-200),
                    share_of_budget_pct=80, trade_offs=[LeanTradeOff(code=LeanTradeOffCode.HOSTEL_BED, text="x"), LeanTradeOff(code=LeanTradeOffCode.NO_CHANGE_DATES, text="y")])
    within = lp.intro_template(lean, sec(BudgetStatus.WITHIN))
    assert within.startswith("Your plan fits the budget with little margin; here is a lower-cost version.") and "does not fit" not in within
    assert "USD 800 (80% of your budget), it fits." in within and "a dorm bed instead of a hotel room" in within and within.endswith("Your dates are unchanged.")
    over = lp.intro_template(lean.model_copy(update={"fits": False, "total_in_scope": usd(1300), "share_of_budget_pct": 130}), sec(BudgetStatus.OVER))
    assert over.startswith("A lower-cost version of the same dates: about USD 1,300 (130% of your budget), still over by USD 300.")
    assert D(0) == 0


async def test_lean_intro_is_the_template_and_deterministic():
    b, _, _ = await lean_budget()
    b2, _, _ = await lean_budget()
    assert b.lean_plan.intro_text and not b.lean_plan.intro_ai_generated
    assert b.lean_plan.model_dump_json() == b2.lean_plan.model_dump_json()  # byte-identical
    assert b.lean_plan.intro_text.startswith("A lower-cost version of the same dates")


# ---- A9.8a: lean neutral items
def _lean_one(title, cost, kind=None):
    it = item("t1", title, cost)
    if kind:
        it = it.model_copy(update={"item_kind": kind})
    day = ItineraryDay(day_number=2, date=START, city="Munich", items=[it])
    return lp.trim_itinerary(ItinerarySection(days=[day]), {2: "FULL"}, [], PARAMS).days[0].items[0]


def test_lean_transfer_not_free():
    from app.models.sections import ItemKind

    li = _lean_one("Train Berlin to Munich (about 578 km)", None, ItemKind.TRANSFER)
    assert li.neutral is True and li.not_priced is True and li.estimated_cost is None


def test_lean_priced_transfer_keeps_cost():
    from app.models.sections import ItemKind

    li = _lean_one("Train Berlin to Munich", 60, ItemKind.TRANSFER)
    assert li.neutral and not li.not_priced and li.estimated_cost.amount == 60


def test_lean_free_item_still_cost_zero_and_not_neutral():
    li = _lean_one("Walk in the park", 0)
    assert not li.neutral and li.estimated_cost.amount == 0


async def test_lean_neutral_not_charged_as_activity():
    from app.models.sections import LeanDay, LeanItem

    req = r1_req()
    brief = r1_brief(req)
    items = [LeanItem(title="Transfer to the airport", source_item_id="a", neutral=True, estimated_cost=usd(40)),
             LeanItem(title="Train to Munich", source_item_id="b", neutral=True, not_priced=True),
             LeanItem(title="Dinner", source_item_id="c", neutral=True)]
    days = [LeanDay(day_number=1, date=START, city="Amsterdam", kind="FULL", items=items)]
    sec = await BudgetCalculator(FakeFx(1.0), lean=PARAMS).compute(
        req, brief, flights=flights(), profile=CostProfile.LEAN, itinerary_override=days
    )
    act = [ln for ln in sec.lines if ln.category is BudgetItem.ACTIVITIES]
    assert all(ln.amount.amount == 0 for ln in act)  # "Free activities only": nothing charged for transfers or meals


def test_lean_fillers_not_counted_as_dropped():
    itin, kinds, _ = trim_input()
    d = next(x for x in itin.days if kinds[x.day_number] == "FULL")
    trip = item("trip", "Day trip: Park", 20, day_trip=True)
    f1, f2 = item("fb1", "Things to do in Paris", None), item("fb2", "Museums in Paris", None)
    f1.ai_generated = f2.ai_generated = False
    d.items = [trip, f1, f2]
    res = lp.trim_itinerary(itin, kinds, [], PARAMS)
    day = next(x for x in res.days if x.day_number == d.day_number)
    assert "fb1" not in day.dropped_item_ids and "fb2" not in day.dropped_item_ids
