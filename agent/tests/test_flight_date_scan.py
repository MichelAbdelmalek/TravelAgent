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
    MonthLow,
    OptionTag,
    candidate_starts,
    month_hint,
    month_low,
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


# ----------------------------------------------------------------------------- runner (Task 3)

import json  # noqa: E402
import logging  # noqa: E402
from pathlib import Path  # noqa: E402

import app.services.flight_date_scan as fds  # noqa: E402
from app.config import Settings  # noqa: E402
from app.services.flight_date_scan import scan_dates  # noqa: E402
from app.tools.flight_research import ResearchRequest, date_label  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "flight_scan"


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    @property
    def elapsed(self) -> float:
        return self.t


class FixtureWeb:
    """Serves the recorded search result whose date label appears in the query; no network."""

    def __init__(self, *, dated: bool = True, cost_s: float = 0.0, clock: FakeClock | None = None,
                 raises: bool = False) -> None:
        self.by_label: dict[str, list[dict]] = {}
        if dated:
            for f in sorted(FIXTURES.glob("LHR-CDG-*.json")):
                y, m, d = f.stem.removeprefix("LHR-CDG-").split("-")
                self.by_label[date_label(date(int(y), int(m), int(d)))] = json.loads(f.read_text())["results"]
        self.undated = not dated
        self.cost_s, self.clock, self.raises = cost_s, clock, raises
        self.queries: list[str] = []

    async def search_results(self, query: str, *, site=None, max_results=10):
        self.queries.append(query)
        if self.raises:
            raise RuntimeError("boom")
        labelled = any(lbl in query for lbl in self._all_labels())
        if labelled and self.clock is not None:
            self.clock.t += self.cost_s
        if self.undated and labelled:
            return [{"title": "London to Paris", "url": "https://ota.example.org/u",
                     "snippet": "London to Paris round trip from $199 in March"}]
        for lbl, res in self.by_label.items():
            if lbl in query:
                return res
        return []

    async def fetch_raw(self, *a, **k):
        return None

    @staticmethod
    def _all_labels() -> list[str]:
        return [date_label(date(2027, 3, d)) for d in (1, 7, 13, 18, 24)]

    def searches_per_date(self) -> list[int]:
        counts: list[int] = []
        for q in self.queries:
            if any(lbl in q for lbl in self._all_labels()):
                counts.append(0)
            if counts:
                counts[-1] += 1
        return counts


def base_rr() -> ResearchRequest:
    return ResearchRequest(origin_iata="LHR", dest_iata="CDG", month="2027-03", target_currency="USD",
                           alt_dest_iata="AMS")


def scan_cfg(settings: Settings | None = None, **kw) -> Settings:
    s = settings or Settings(agent_hmac_secret="x" * 40, flight_research_host_spacing_s=1.0)
    return s.model_copy(update={"flight_scan_enabled": True, **kw})


def window():
    return flex(date(2027, 3, 1), date(2027, 3, 30), 7)


async def test_scan_prices_each_candidate_once():
    web = FixtureWeb()
    out = await scan_dates(base_rr(), window(), web=web, settings=scan_cfg(), fx=None, cache=None)
    assert out.checked == 5 and len(out.priced) == 3 and 2 <= len(out.options) <= 4
    assert out.options[0].price.start == date(2027, 3, 13)
    assert all(n <= 3 for n in web.searches_per_date()) and len(web.searches_per_date()) == 5


async def test_scan_no_price_anywhere():
    out = await scan_dates(base_rr(), window(), web=FixtureWeb(dated=False), settings=scan_cfg(), fx=None, cache=None)
    assert out.priced == () and out.options == () and out.checked == 5


async def test_scan_deadline_returns_partial():
    clock = FakeClock()
    web = FixtureWeb(cost_s=4.0, clock=clock)
    out = await scan_dates(base_rr(), window(), web=web, settings=scan_cfg(flight_scan_deadline_s=10), fx=None,
                           cache=None, clock=clock)
    assert out.checked < 5 and clock.elapsed <= 10.5


async def test_scan_research_error_counts_as_unpriced():
    out = await scan_dates(base_rr(), window(), web=FixtureWeb(raises=True), settings=scan_cfg(), fx=None, cache=None)
    assert out.priced == () and out.checked == 5


async def test_scan_not_flexible_checks_nothing():
    d = load_example("plan-request.json")
    d["dates"] = {"mode": "EXACT", "start_date": "2027-05-01", "end_date": "2027-05-09"}
    out = await scan_dates(base_rr(), PlanRequest.model_validate(d), web=FixtureWeb(), settings=scan_cfg(), fx=None,
                           cache=None)
    assert out.checked == 0 and out.priced == () and out.options == ()


async def test_scan_logs_counts_only(caplog):
    caplog.set_level(logging.INFO)
    await scan_dates(base_rr(), window(), web=FixtureWeb(), settings=scan_cfg(), fx=None, cache=None)
    rec = [r for r in caplog.records if getattr(r, "event", "") == "flight_scan"][0]
    assert (rec.items_kept, rec.items_dropped) == (3, 2) and rec.status == "PRICED"
    assert "2027" not in caplog.text and "LHR" not in caplog.text and "London" not in caplog.text
    assert rec.months_priced == 1
    assert "2027-03" not in caplog.text and "2027-03" not in str(rec.__dict__)


def test_settings_scan_bounds():
    s = Settings(agent_hmac_secret="x" * 40)
    assert s.flight_scan_enabled is False and s.flight_scan_max_dates == 5 and s.flight_scan_searches_per_date == 3
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_max_dates=1)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_max_dates=8)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_deadline_s=400, job_timeout_seconds=300)  # outside 10..300
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_deadline_s=5)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_enabled=True, flight_scan_searches_per_date=9,
                 flight_research_max_searches=8)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_searches_per_date=0)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_good_price_pct=101)


def test_small_research_cap_constructs_with_scan_off():
    Settings(agent_hmac_secret="x" * 40, flight_research_max_searches=2)
    Settings(agent_hmac_secret="x" * 40, flight_research_max_searches=0)
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, flight_scan_enabled=True, flight_research_max_searches=2)


async def test_scan_clamps_searches_to_research_cap():
    web = FixtureWeb()
    cfg = scan_cfg(flight_research_max_searches=2)  # per date 3 > cap 2, flag turned on after construction
    await scan_dates(base_rr(), window(), web=web, settings=cfg, fx=None, cache=None)
    assert all(n <= 2 for n in web.searches_per_date())


def test_deadline_below_job_timeout_only_checked_when_scan_on():
    off = Settings(agent_hmac_secret="x" * 40, job_timeout_seconds=60)  # default deadline 90 >= 60, scan off
    assert off.flight_scan_enabled is False
    with pytest.raises(ValidationError):
        Settings(agent_hmac_secret="x" * 40, job_timeout_seconds=60, flight_scan_enabled=True)


async def test_scan_late_last_call_keeps_earlier_priced_dates(monkeypatch):
    import asyncio

    import app.services.flight_date_scan as mod

    clock = FakeClock()
    monkeypatch.setattr(mod, "_MIN_REMAINING_S", 0.01)
    calls: list[date] = []

    async def fake_research(rr, **kw):
        calls.append(rr.depart_date)
        if len(calls) == 5:
            await asyncio.sleep(3)  # the last call overruns its remaining time
        if len(calls) == 4:
            clock.t = 9.98  # leaves 0.02 s of the 10 s deadline for the last date
        d = rr.depart_date
        return result(obs(100 + d.day, "USD", dates=f"Mar {d.day} - Mar {d.day + 7}", stops=0))

    monkeypatch.setattr(mod, "research_flights", fake_research)
    out = await scan_dates(base_rr(), window(), web=FixtureWeb(), settings=scan_cfg(flight_scan_deadline_s=10),
                           fx=None, cache=None, clock=clock)
    assert len(calls) == 5 and out.checked == 5
    assert len(out.priced) == 4 and out.options


def test_month_low_reads_month_level_dated_text_without_a_day():
    r = result(obs(460, "USD", dates=None), obs(520, "USD", dates=None))
    assert month_low(r, "USD") == Money(amount=Decimal(460), currency="USD")


def test_month_low_skips_uncounted():
    r = result(obs(100, "USD", kind=ObservedTripKind.ONE_WAY), obs(110, "USD", scope=PriceScope.TOTAL_ALL_TRAVELERS),
               obs(120, "USD", outlier=True), obs(130, "USD", dated=False), obs(140, "EUR"))
    assert month_low(r, "USD") is None
    assert month_low(result(obs(140, "EUR", converted=Money(amount=Decimal(150), currency="USD"))), "USD").amount == 150


def low(m, a):
    return MonthLow(m, Money(amount=Decimal(a), currency="USD"))


def test_month_hint_needs_two_months_and_15_pct():
    assert month_hint([low("2027-03", 460)], good_pct=15) is None
    assert month_hint([], good_pct=15) is None
    assert month_hint([low("2027-03", 460), low("2027-04", 520)], good_pct=15) is None  # 13 %
    c, o = month_hint([low("2027-03", 460), low("2027-04", 529)], good_pct=15)  # exactly 15 %
    assert (c.month, o.month) == ("2027-03", "2027-04")
    assert month_hint([low("2027-03", 460), low("2027-04", 460)], good_pct=0) is None  # equal never hints


def test_month_hint_compares_cheapest_with_second_cheapest():
    c, o = month_hint([low("2027-03", 600), low("2027-04", 400), low("2027-05", 480)], good_pct=15)
    assert (c.month, o.month) == ("2027-04", "2027-05")


async def test_scan_collects_month_lows_before_day_filter_across_year(monkeypatch):
    prices = {"2027-12": 700, "2028-01": 500}

    async def fake(rr, **kw):
        return result(obs(prices[rr.month], "USD", dates=None))

    monkeypatch.setattr(fds, "research_flights", fake)
    out = await scan_dates(base_rr(), flex(date(2027, 12, 20), date(2028, 1, 20), 7), web=None,
                           settings=scan_cfg(), fx=None, cache=None)
    assert out.priced == () and out.options == ()
    assert [(m.month, m.price.amount) for m in out.month_lows] == [("2027-12", 700), ("2028-01", 500)]


async def test_scan_one_month_window_has_one_month_low():
    out = await scan_dates(base_rr(), window(), web=FixtureWeb(), settings=scan_cfg(), fx=None, cache=None)
    assert [m.month for m in out.month_lows] == ["2027-03"]


# ---- one snippet that names several months must not give every month the cheapest price
from app.tools.flight_extract import extract_from_snippet  # noqa: E402

_MULTI = ("Cheapest month to fly London to New York: April 2027 round trip from $400 per person. "
          "March 2027 round trip from $520.")


def _extracted(text: str, month: str) -> FlightResearchResult:
    res = extract_from_snippet(text, Source(url="https://example.com/x"), month=month)
    return FlightResearchResult(observations=list(res.observations))


def test_month_low_multi_month_snippet_gives_each_month_its_own_price():
    assert month_low(_extracted(_MULTI, "2027-03"), "USD") == Money(amount=Decimal(520), currency="USD")
    assert month_low(_extracted(_MULTI, "2027-04"), "USD") == Money(amount=Decimal(400), currency="USD")


def test_month_low_single_month_snippet_still_counts():
    r = _extracted("Flights London to New York, $460 return in March 2027", "2027-03")
    assert month_low(r, "USD") == Money(amount=Decimal(460), currency="USD")


def test_month_low_ambiguous_nearby_month_is_left_out():
    r = _extracted("April 2027 from $400 per person.", "2027-03")
    assert month_low(r, "USD") is None


def test_price_for_date_ignores_the_month_flag():
    o = obs(400, "USD", dates="Mar 12 - Mar 19").model_copy(update={"names_other_month": True})
    assert price_for_date(result(o), date(2027, 3, 12), 7, "USD").price.amount == 400
