"""Flexible-dates flight scan: pure rules (candidates, per-date figure, option pick). Offline."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.models.common import Money, Source
from app.models.request import PlanRequest
from app.models.sections import DateEvidence, ObservedTripKind, PriceObservation, PriceScope
from app.services.flight_date_scan import (
    DatePrice,
    OptionTag,
    candidate_starts,
    pick_options,
    price_for_date,
    stated_departure_day,
)
from app.tools.flight_research import FlightResearchResult

from .conftest import load_example


def flex(start: date, end: date, length: int, flex_days: int = 0) -> PlanRequest:
    d = load_example("plan-request.json")
    d["dates"] = {"mode": "FLEXIBLE", "window_start": start.isoformat(), "window_end": end.isoformat(),
                  "length_days": length, "flex_days": flex_days}
    return PlanRequest.model_validate(d)


def obs(amount: int, cur: str, *, dated: bool = True, dates: str | None = None, stops: int | None = None,
        carriers: list[str] | None = None, outlier: bool = False, kind: ObservedTripKind = ObservedTripKind.ROUND_TRIP,
        scope: PriceScope = PriceScope.PER_PERSON, converted: Money | None = None) -> PriceObservation:
    return PriceObservation(
        amount=Money(amount=Decimal(amount), currency=cur), amount_converted=converted, trip_kind=kind, scope=scope,
        source=Source(url="https://example.com/x"), outlier=outlier,
        date_evidence=DateEvidence.DATED if dated else DateEvidence.ROUTE_MINIMUM,
        travel_dates_text=dates, stops=stops, carriers=carriers or [])


def result(*o: PriceObservation) -> FlightResearchResult:
    return FlightResearchResult(observations=list(o))


def dp(day: int, price: int, stops: int | None) -> DatePrice:
    s = date(2027, 3, day)
    return DatePrice(s, date(2027, 3, day + 7), Money(amount=Decimal(price), currency="USD"), stops, ())


def test_candidates_30_day_window_7_days():
    assert candidate_starts(flex(date(2027, 3, 1), date(2027, 3, 30), 7), 5) == [
        date(2027, 3, 1), date(2027, 3, 7), date(2027, 3, 13), date(2027, 3, 18), date(2027, 3, 24)]


def test_candidates_single_start_is_empty():
    assert candidate_starts(flex(date(2027, 3, 1), date(2027, 3, 7), 7), 5) == []


def test_candidates_two_starts():
    assert candidate_starts(flex(date(2027, 3, 1), date(2027, 3, 8), 7), 5) == [date(2027, 3, 1), date(2027, 3, 2)]


def test_candidates_exact_dates_is_empty():
    d = load_example("plan-request.json")
    d["dates"] = {"mode": "EXACT", "start_date": "2027-05-01", "end_date": "2027-05-09"}
    assert candidate_starts(PlanRequest.model_validate(d), 5) == []


def test_window_shorter_than_length_is_invalid():
    with pytest.raises(ValidationError):
        flex(date(2027, 3, 1), date(2027, 3, 3), 7)


def test_stated_departure_day():
    assert stated_departure_day("Mar 14 - 21", "2027-03") == 14
    assert stated_departure_day("Apr 14", "2027-03") is None and stated_departure_day(None, "2027-03") is None


def test_price_for_date_needs_dated_and_same_day():
    res = result(obs(300, "USD", dated=False, dates="Mar 14"), obs(320, "USD", dates="Mar 15"),
                 obs(350, "USD", dates="Mar 14", stops=1, carriers=["Lufthansa"]))
    p = price_for_date(res, date(2027, 3, 14), 7, "USD")
    assert p == DatePrice(date(2027, 3, 14), date(2027, 3, 21), Money(amount=Decimal("350"), currency="USD"), 1, ("LH",))


def test_price_for_date_lowest_wins():
    res = result(obs(400, "USD", dates="Mar 14"), obs(310, "USD", dates="Mar 14"))
    p = price_for_date(res, date(2027, 3, 14), 7, "USD")
    assert p is not None and p.price.amount == Decimal("310")


def test_price_for_date_skips_outlier_one_way_and_total_scope():
    assert price_for_date(result(obs(300, "USD", dates="Mar 14", outlier=True)), date(2027, 3, 14), 7, "USD") is None
    assert price_for_date(result(obs(300, "USD", dates="Mar 14", kind=ObservedTripKind.ONE_WAY)),
                          date(2027, 3, 14), 7, "USD") is None
    assert price_for_date(result(obs(300, "USD", dates="Mar 14", scope=PriceScope.TOTAL_ALL_TRAVELERS)),
                          date(2027, 3, 14), 7, "USD") is None
    # unknown trip kind still counts
    assert price_for_date(result(obs(300, "USD", dates="Mar 14", kind=ObservedTripKind.UNKNOWN)),
                          date(2027, 3, 14), 7, "USD") is not None


def test_price_for_date_other_currency_without_conversion_left_out():
    assert price_for_date(result(obs(280, "EUR", dates="Mar 14")), date(2027, 3, 14), 7, "USD") is None


def test_price_for_date_other_currency_with_conversion_used():
    conv = Money(amount=Decimal("300"), currency="USD")
    p = price_for_date(result(obs(280, "EUR", dates="Mar 14", converted=conv)), date(2027, 3, 14), 7, "USD")
    assert p is not None and p.price == conv


def test_pick_cheapest_and_good_few_stops():
    opts = pick_options([dp(1, 400, 0), dp(7, 300, None), dp(13, 330, 1), dp(18, 500, 0)], max_stops=1, good_pct=15)
    assert [(o.price.start.day, o.tags) for o in opts][:2] == [(7, (OptionTag.CHEAPEST,)), (13, (OptionTag.GOOD_FEW_STOPS,))]


def test_pick_tie_prefers_earlier():
    assert pick_options([dp(13, 300, None), dp(7, 300, None)], max_stops=None, good_pct=15)[0].price.start.day == 7


def test_pick_cheapest_can_also_be_good():
    assert pick_options([dp(7, 300, 0), dp(13, 400, 0)], max_stops=1, good_pct=15)[0].tags == (
        OptionTag.CHEAPEST, OptionTag.GOOD_FEW_STOPS)


def test_pick_stops_unknown_everywhere_has_no_good_tag():
    opts = pick_options([dp(1, 300, None), dp(13, 320, None), dp(24, 350, None)], max_stops=1, good_pct=15)
    assert all(OptionTag.GOOD_FEW_STOPS not in o.tags for o in opts)


def test_pick_extras_need_3_days_apart_and_max_4():
    prices = [dp(7, 300, None), dp(8, 305, None), dp(1, 350, None), dp(24, 360, None), dp(12, 370, None),
              dp(16, 380, None), dp(20, 390, None)]
    opts = pick_options(prices, max_stops=None, good_pct=15)
    days = [o.price.start.day for o in opts]
    assert days[:3] == [7, 1, 24] and 8 not in days and len(opts) <= 4
    assert all(abs(a - b) >= 3 for i, a in enumerate(days) for b in days[i + 1:])
    assert opts[1].tags == (OptionTag.OTHER_DATES,)


def test_pick_two_ends_only():
    assert [o.price.start.day for o in pick_options([dp(1, 300, 0), dp(24, 310, 0)], max_stops=1, good_pct=15)] == [1, 24]


def test_pick_single_and_empty():
    assert len(pick_options([dp(7, 300, 0)], max_stops=1, good_pct=15)) == 1
    assert pick_options([], max_stops=1, good_pct=15) == []
