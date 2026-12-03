"""A8.8: intercity legs, the transfer item, the Between cities budget line, the open-jaw suggestion."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.models.common import BudgetItem
from app.models.sections import BudgetLineKind, ItemKind
from app.services import cost_levels as cl
from app.services import transfers as tr
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains

from .test_budget import FakeFx
from .test_budget_incomplete import make_req
from .test_budget_tier import r1_brief

OFF = load_official_domains()


def two_city_brief(c1=("Berlin", "DE", "BER"), c2=("Munich", "DE", "MUC"), req=None):
    req = req or make_req(amount=Decimal(8000))
    b = r1_brief(req, country="DE", nights=8)
    d0 = b.resolved_dates.start_date
    s1 = b.city_plan[0].model_copy(update={"city": c1[0], "country": c1[1], "airport_iata": c1[2], "nights": 4, "check_in": d0, "check_out": d0 + dt.timedelta(days=4)})
    s2 = b.city_plan[0].model_copy(update={"city": c2[0], "country": c2[1], "airport_iata": c2[2], "nights": 4, "check_in": d0 + dt.timedelta(days=4), "check_out": d0 + dt.timedelta(days=8)})
    return req, b.model_copy(update={"city_plan": [s1, s2]})


def test_berlin_munich_leg():
    _, brief = two_city_brief()
    (leg,) = tr.intercity_legs(brief, 1.25)
    assert 550 <= leg.distance_km <= 650 and leg.date == brief.city_plan[1].check_in


def test_rail_item_links_bahn_without_a_date_in_the_url():
    _, brief = two_city_brief()
    (leg,) = tr.intercity_legs(brief)
    urls: list[str] = []
    item = tr.transfer_item(leg, OFF, urls, rail_max_km=900, tier=cl.Tier.MID, day=5)
    assert item.item_kind is ItemKind.TRANSFER and item.booking_link.url == "https://www.bahn.de/" and urls == ["https://www.bahn.de/"]
    assert "Berlin" in item.title and "km" in item.title and "Rough planning figure" in item.description
    assert item.estimated_cost is None  # DE has no sourced rate: nothing invented
    assert item.booking_link.trust.value == "COMMERCIAL" and item.booking_link.kind.value == "TICKETS"


def test_no_rail_operator_search_link():
    _, brief = two_city_brief(("Paris", "FR", "CDG"), ("Lyon", "FR", "LYS"))
    (leg,) = tr.intercity_legs(brief)
    item = tr.transfer_item(leg, OFF, [], rail_max_km=900)
    assert "compare train, bus and flights" in item.title and item.booking_link.kind.value == "SEARCH"
    assert "google.com/search" in item.booking_link.url and item.item_kind is ItemKind.TRANSFER
    far = tr.Leg("Berlin", "Rome", "DE", "IT", dt.date(2027, 4, 16), 1500)
    assert "compare" in tr.transfer_item(far, OFF, [], rail_max_km=900).title


def test_unknown_coordinates_give_no_distance():
    _, brief = two_city_brief(("Nowhereville", "ZZ", None), ("Elsewhere", "ZZ", None))
    (leg,) = tr.intercity_legs(brief)
    assert leg.distance_km is None
    assert "compare" in tr.transfer_item(leg, OFF, [], rail_max_km=900).title


async def test_intercity_budget_line_with_a_table_rate(monkeypatch):
    from app.services import cost_levels

    monkeypatch.setattr(cost_levels, "intercity_rail_rate", lambda c, t, data_dir=None: Decimal("0.10") if c == "DE" else None)
    req, brief = two_city_brief()
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief)
    (line,) = [ln for ln in b.lines if ln.line_kind is BudgetLineKind.INTERCITY]
    assert line.category is BudgetItem.LOCAL_TRANSPORT and line.in_scope and "Between cities" in line.description
    assert Decimal(100) <= line.amount.amount <= Decimal(140)  # 0.10 x ~580 km x 2 riders (the example party)


async def test_missing_rate_gives_no_line_and_a_low_warning_not_incomplete():
    req, brief = two_city_brief()
    from .test_budget_incomplete import priced_flights

    b, warns = await BudgetCalculator(FakeFx(1.0)).compute_with_warnings(req, brief, flights=priced_flights())
    assert not [ln for ln in b.lines if ln.line_kind is BudgetLineKind.INTERCITY]
    codes = {w.code: w for w in warns}
    assert codes["BUDGET_INTERCITY_MISSING"].severity.value == "LOW" and "BUDGET_INCOMPLETE" not in codes
    assert b.not_estimated == [] and "Travel between cities is not included." == codes["BUDGET_INTERCITY_MISSING"].message


async def test_transfer_item_cost_is_not_counted_twice(monkeypatch):
    from app.models.common import Money
    from app.models.sections import ItineraryDay, ItineraryItem, ItinerarySection

    req, brief = two_city_brief()
    it = ItineraryItem(id="tr5", title="Train", item_kind=ItemKind.TRANSFER, estimated_cost=Money(amount=Decimal(60), currency="USD"))
    sec = ItinerarySection(days=[ItineraryDay(day_number=5, date=brief.city_plan[1].check_in, city="Munich", items=[it])])
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, itinerary=sec)
    assert not any(ln.description == "Itinerary activities" for ln in b.lines)


def test_open_jaw_suggestion_only_round_trip():
    from app.models.sections import FlightSearchParams, FlightSection, TripType
    from app.orchestration import fallbacks

    req, brief = two_city_brief(("Berlin", "DE", None), ("Munich", "DE", None))
    brief = brief.model_copy(update={"arrival_airport_iata": "BER"})
    rt = FlightSection(search_params=FlightSearchParams(origin_iata="BEY", destination_iata="BER", depart_date=brief.city_plan[0].check_in,
                                                         return_date=brief.city_plan[1].check_out, trip_type=TripType.ROUND_TRIP))
    text = fallbacks.open_jaw_suggestion(brief, rt)
    assert text and text.startswith("Suggestion: an open-jaw ticket (into Berlin, home from Munich) avoids going back to Berlin.") and text.endswith("Not priced or checked.")
    oj = rt.model_copy(update={"search_params": rt.search_params.model_copy(update={"trip_type": TripType.OPEN_JAW})})
    assert fallbacks.open_jaw_suggestion(brief, oj) is None
    single = brief.model_copy(update={"city_plan": brief.city_plan[:1]})
    assert fallbacks.open_jaw_suggestion(single, rt) is None
