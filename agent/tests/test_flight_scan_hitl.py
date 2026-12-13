"""Flexible-dates flight scan wired into HITL (Task 5): both orchestrators, fallbacks, notices, API. Offline."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal

import pytest

from app.agents import flights as fl
from app.models.common import JobStatus, Money, Source
from app.models.request import PlanRequest
from app.models.sections import DateEvidence, ObservedTripKind, PriceObservation, PriceScope
from app.orchestration import gaps
from app.services import flight_date_scan as fds
from app.tools.flight_research import FlightResearchResult

from .conftest import load_example
from .test_orchestrator_hybrid import FakeLLM, codes, down, make_env

MARKER_NAME = "Zebulon Quixote"  # stands in for a traveller name typed into the free-text notes


def flex_req(start: date = date(2027, 3, 1), end: date = date(2027, 3, 30), length: int = 7, sections=None) -> PlanRequest:
    d = load_example("plan-request.json")
    d["dates"] = {"mode": "FLEXIBLE", "window_start": start.isoformat(), "window_end": end.isoformat(),
                  "length_days": length, "flex_days": 0}
    d["preferences"]["notes"] = f"Travelling with {MARKER_NAME}"
    if sections is not None:
        d["options"]["sections"] = sections
    return PlanRequest.model_validate(d)


class FixtureWeb:
    """Fake dated research for the scan (candidates 1, 7, 13, 18, 24 March): a price for the days in `prices`.
    Records the order of scan searches and specialist (Flights section) research."""

    def __init__(self, prices: dict[int, tuple[int, int]] | None = None, *, raises: bool = False,
                 month_prices: dict[str, int] | None = None) -> None:
        self.prices = prices or {}
        self.month_prices = month_prices or {}
        self.raises = raises
        self.events: list[str] = []

    @property
    def searches_before_specialists(self) -> int:
        n = 0
        for e in self.events:
            if e != "scan":
                break
            n += 1
        return n

    @property
    def scan_searches(self) -> int:
        return self.events.count("scan")

    async def research(self, rr, **kw) -> FlightResearchResult:
        self.events.append("scan")
        if self.raises:
            raise RuntimeError("boom")
        start = rr.depart_date
        obs: list[PriceObservation] = []
        if rr.month in self.month_prices:  # a month-level price: dated, per person, round trip, no day stated
            obs.append(PriceObservation(
                amount=Money(amount=Decimal(self.month_prices[rr.month]), currency="USD"),
                trip_kind=ObservedTripKind.ROUND_TRIP, scope=PriceScope.PER_PERSON,
                source=Source(url="https://ota.example.org/m"), date_evidence=DateEvidence.DATED,
                travel_dates_text=None, stops=1, carriers=[],
            ))
        if start is None or start.day not in self.prices:
            return FlightResearchResult(observations=obs)
        amount, stops = self.prices[start.day]
        o = PriceObservation(
            amount=Money(amount=Decimal(amount), currency="USD"), trip_kind=ObservedTripKind.ROUND_TRIP,
            scope=PriceScope.PER_PERSON, source=Source(url="https://ota.example.org/x"),
            date_evidence=DateEvidence.DATED, travel_dates_text=f"Mar {start.day} - Mar {start.day + 7}", stops=stops,
            carriers=[],
        )
        return FlightResearchResult(observations=[*obs, o])


CROSS = dict(start=date(2027, 3, 20), end=date(2027, 4, 20))  # candidates 20, 26 March, 1, 8, 14 April
MONTHS = {"2027-03": 520, "2027-04": 400}
HINT = ("Flight prices by month (web-seen, unverified, month-level, not a price for a specific date): April 2027 "
        "looked cheaper than March 2027, from about USD 400 vs USD 520 per person. The plan dates were not changed "
        "because of this.")
SCAN_ON = {"hitl_enabled": True, "hitl_gaps": "DATES_START", "flight_scan_enabled": True}
ALL_GAPS = "DATES_START,PASSPORT_CHOICE,RESIDENCE_STATUS,BUDGET_SCOPE,DIET_OTHER"  # the example's t2 has two passports
TWO_PRICES = {7: (300, 1), 13: (320, 0)}  # cheapest 7 March; 13 March is the good few-stops option


async def env(settings, monkeypatch, web: FixtureWeb, llm: FakeLLM | None = None, **overrides):
    llm = llm or FakeLLM(error=down())
    svc, store, orch, http = await make_env(settings, monkeypatch, llm, **{**SCAN_ON, **overrides})
    monkeypatch.setattr(fds, "research_flights", web.research)
    specialist = fl.research_flights  # make_env's patched Flights section research

    async def flights_research(rr, **kw):
        web.events.append("flights")
        return await specialist(rr, **kw)

    monkeypatch.setattr(fl, "research_flights", flights_research)
    return svc, store, orch, http, llm


def start_of(job) -> date:
    return job.result.overview.resolved_dates.start_date


# ------------------------------------------------------------------ both orchestrators
async def test_scan_parks_with_dates_question_before_specialists(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    specialists_started = web.events.count("flights")
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_FLIGHT" and len(llm.calls) == 0
    assert specialists_started == 0 and web.scan_searches == 5
    assert [c.id for c in job.question.choices] == ["d_20270307", "d_20270313"]
    assert job.question.default_choice == "d_20270307"
    assert job.question.dates_checked == 5 and job.question.dates_priced == 2


async def test_answer_builds_plan_once_with_exact_dates(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    run_count = 0
    try:
        await orch.run(job)
        run_count += 1
        assert store.submit_answer(job, job.question.question_id, "d_20270313")
        orch.apply_hitl(job)
        await orch.run(job)
        run_count += 1
    finally:
        await http.aclose()
    result = job.result
    assert result.overview.resolved_dates.start_date == date(2027, 3, 13) and run_count == 2
    assert "HITL_ANSWER_APPLIED" in codes(result)
    assert web.scan_searches == 5  # the scan ran once; the second run did not scan again
    assert web.events.count("flights") == 1  # the Flights section research ran exactly once, after the answer
    assert web.events.index("flights") > web.events.index("scan") and "FLIGHT_SCAN_DEFAULT_USED" not in codes(result)


async def test_timeout_uses_cheapest_with_notice(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    try:
        await orch.run(job)
        store.expire_question(job)
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    result = job.result
    assert start_of(job) == date(2027, 3, 7) and "FLIGHT_SCAN_DEFAULT_USED" in codes(result)
    assert "HITL_DEFAULT_USED" not in codes(result)
    assert [w.code for w in result.overview.warnings].count("FLIGHT_SCAN_DEFAULT_USED") == 1


async def test_one_priced_date_no_question(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({13: (320, 0)})
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    result = job.result
    assert job.question is None and start_of(job) == date(2027, 3, 13) and "FLIGHT_SCAN_ONE_DATE" in codes(result)
    assert [w.code for w in result.overview.warnings].count("FLIGHT_SCAN_ONE_DATE") == 1
    w = next(w for w in result.overview.warnings if w.code == "FLIGHT_SCAN_ONE_DATE")
    assert w.severity.value == "INFO"
    assert w.message == "Only one date in your window had a flight price we could read, so the plan uses it."


async def test_no_priced_date_today_behaviour(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({})
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    result = job.result
    assert job.question is None and start_of(job) == date(2027, 3, 1) and "FLIGHT_SCAN_NO_PRICE" in codes(result)
    w = next(w for w in result.overview.warnings if w.code == "FLIGHT_SCAN_NO_PRICE")
    assert w.message == ("We checked 5 dates in your window but found no flight price tied to a date, so the plan "
                         "starts at the start of your window.")
    assert "HITL_DEFAULT_USED" not in codes(result)  # DATES_START was not asked


async def test_scan_error_falls_back_today(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES, raises=True)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.question is None and job.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL)
    assert start_of(job) == date(2027, 3, 1) and "FLIGHT_SCAN_NO_PRICE" in codes(job.result)


async def test_scan_runner_crash_falls_back_today(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)

    async def crash(*a, **k):
        raise RuntimeError("scan crashed")

    import app.orchestration.orchestrator as om

    monkeypatch.setattr(om, "scan_dates", crash)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.question is None and job.status != JobStatus.AWAITING_INPUT
    assert start_of(job) == date(2027, 3, 1) and "FLIGHT_SCAN_NO_PRICE" in codes(job.result)


async def test_hung_scan_hits_outer_deadline_falls_back_today(settings, monkeypatch, orchestrator_cls):
    import asyncio

    import app.orchestration.orchestrator as om

    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web, flight_scan_deadline_s=10)

    async def hang(rr, **kw):
        web.events.append("scan")
        await asyncio.sleep(3600)

    monkeypatch.setattr(fds, "research_flights", hang)
    monkeypatch.setattr(om, "_SCAN_OUTER_MARGIN_S", -9.9)  # outer guard after 0.1 s
    job = store.create(flex_req())
    try:
        await asyncio.wait_for(orch.run(job), 60)
    finally:
        await http.aclose()
    assert job.question is None and job.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL)
    assert start_of(job) == date(2027, 3, 1) and "FLIGHT_SCAN_NO_PRICE" in codes(job.result)


async def test_one_option_from_close_dates_notice(settings, monkeypatch, orchestrator_cls):
    # window 1 to 10 March, 7 days: candidates 1, 2, 3, 4 March. Two dates priced one day apart, neither "good"
    # (2 stops, max_stops 1), so the option rule keeps only the cheapest.
    web = FixtureWeb({1: (300, 2), 2: (310, 2)})
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(date(2027, 3, 1), date(2027, 3, 10), 7))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    result = job.result
    ws = [w.code for w in result.overview.warnings]
    assert job.question is None and start_of(job) == date(2027, 3, 1) and web.scan_searches == 4
    assert ws.count("FLIGHT_SCAN_ONE_OPTION") == 1 and "FLIGHT_SCAN_ONE_DATE" not in ws
    w = next(w for w in result.overview.warnings if w.code == "FLIGHT_SCAN_ONE_OPTION")
    assert w.severity.value == "INFO" and w.message == (
        "More than one date in your window had a flight price we could read, but they fall close together, so the "
        "plan uses the cheapest one.")


@pytest.mark.parametrize("mode", ["none", "raises"])
async def test_unusable_airports_not_eligible_dates_start_kept(settings, monkeypatch, orchestrator_cls, mode):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)

    def scan_request(self, req, brief):
        if mode == "raises":
            raise RuntimeError("no airports")
        return None

    monkeypatch.setattr(fl.FlightAgent, "scan_request", scan_request)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.scan_searches == 0
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_START"
    assert not [w for w in job.warnings if w.code.startswith("FLIGHT_SCAN_")] and job.scan_notice is None


def test_ttl_margin_includes_scan_deadline_when_enabled():
    from pydantic import ValidationError

    from app.config import Settings

    from .conftest import SECRET

    base = dict(agent_hmac_secret=SECRET, hitl_answer_timeout_s=600, job_timeout_seconds=900, job_ttl_seconds=1800)
    assert Settings(**base).job_ttl_seconds == 1800  # scan off: the old margin (600 + 900 + 300 = 1800) holds
    with pytest.raises(ValidationError):
        Settings(**base, flight_scan_enabled=True)  # + 90 + 15 breaks it
    assert Settings(**{**base, "job_ttl_seconds": 1905}, flight_scan_enabled=True).flight_scan_enabled


async def test_flag_off_no_scan_dates_start_as_before(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web, flight_scan_enabled=False)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.searches_before_specialists == 0 and web.scan_searches == 0
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_START"
    assert "FLIGHT_MONTH_HINT" not in [w.code for w in job.warnings]


async def test_single_start_no_scan(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(date(2027, 3, 1), date(2027, 3, 7), 7))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.searches_before_specialists == 0 and web.scan_searches == 0 and job.question is None
    assert not {"FLIGHT_SCAN_NO_PRICE", "FLIGHT_SCAN_ONE_DATE"} & codes(job.result)


async def test_flights_section_off_no_scan(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(sections=["VISA", "HOTELS", "ITINERARY", "BUDGET"]))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.scan_searches == 0
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_START"


async def test_hitl_off_no_scan(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web, hitl_enabled=False)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.scan_searches == 0 and job.question is None and start_of(job) == date(2027, 3, 20)
    assert "FLIGHT_MONTH_HINT" not in codes(job.result)


async def test_dates_flight_outranks_other_gaps(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb(TWO_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web, hitl_gaps=ALL_GAPS)
    job = store.create(flex_req())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_FLIGHT"


async def test_no_price_other_gap_still_asked_notice_once(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({})
    svc, store, orch, http, llm = await env(settings, monkeypatch, web, hitl_gaps=ALL_GAPS)
    job = store.create(flex_req())
    try:
        await orch.run(job)
        assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "PASSPORT_CHOICE"
        store.expire_question(job)
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    assert web.scan_searches == 5 and start_of(job) == date(2027, 3, 1)
    assert [w.code for w in job.result.overview.warnings].count("FLIGHT_SCAN_NO_PRICE") == 1


async def test_scan_logs_no_pii(caplog, settings, monkeypatch, orchestrator_cls):
    caplog.set_level(logging.INFO)
    web = FixtureWeb({20: (300, 1), 26: (320, 0)}, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
        store.expire_question(job)
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    assert "FLIGHT_MONTH_HINT" in codes(job.result)
    text = "\n".join(r.getMessage() + " " + " ".join(str(v) for v in r.__dict__.values()) for r in caplog.records)
    assert "flight_scan" in text
    assert MARKER_NAME not in text and "nationalit" not in text.lower()
    assert "2027-03" not in text and "d_2027" not in text and "20270307" not in text
    # only the scan's own records and their extra fields: line numbers, timestamps and ids elsewhere may hold "400"
    std = set(logging.LogRecord("n", 0, "p", 0, "m", (), None).__dict__) | {"message", "asctime"}
    scan_text = "\n".join(r.getMessage() + " " + " ".join(str(v) for k, v in r.__dict__.items() if k not in std)
                          for r in caplog.records if r.getMessage().startswith("flight_scan"))
    assert "MONTH_HINT" in scan_text and not any(x in scan_text for x in ("400", "520", "April", "March"))


# ------------------------------------------------------------------ month hint
async def test_no_price_with_month_hint_both_shown_plan_unchanged(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({}, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    ws = [w for w in job.result.overview.warnings if w.code.startswith("FLIGHT_")]
    assert [w.code for w in ws] == ["FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT"]
    assert ws[1].severity.value == "INFO" and ws[1].message == HINT
    assert start_of(job) == date(2027, 3, 20)  # window start kept although April looked cheaper
    assert web.scan_searches == 5  # no extra search for the hint


async def test_month_hint_survives_ask_and_answer(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({20: (300, 1), 26: (320, 0)}, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
        assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_FLIGHT"
        assert store.submit_answer(job, job.question.question_id, "d_20270326")
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    assert [w.code for w in job.result.overview.warnings].count("FLIGHT_MONTH_HINT") == 1
    assert start_of(job) == date(2027, 3, 26)
    assert web.scan_searches == 5


async def test_month_hint_beside_one_date_notice(settings, monkeypatch, orchestrator_cls):
    web = FixtureWeb({26: (320, 0)}, month_prices=MONTHS)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(**CROSS))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    ws = [w.code for w in job.result.overview.warnings if w.code.startswith("FLIGHT_")]
    assert ws == ["FLIGHT_SCAN_ONE_DATE", "FLIGHT_MONTH_HINT"] and start_of(job) == date(2027, 3, 26)


@pytest.mark.parametrize("kwargs, months", [
    ({}, {"2027-03": 400}),  # one month only
    (CROSS, {"2027-03": 460, "2027-04": 420}),  # gap below the good-price percentage
])
async def test_month_hint_silent_one_month_or_small_gap(settings, monkeypatch, orchestrator_cls, kwargs, months):
    web = FixtureWeb({}, month_prices=months)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    job = store.create(flex_req(**kwargs))
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert "FLIGHT_MONTH_HINT" not in codes(job.result)


# ------------------------------------------------------------------ API: tampered choice and double submit
def _scan_gap() -> gaps.Gap:
    prices = [fds.DatePrice(date(2027, 3, 7), date(2027, 3, 14), Money(amount=Decimal(300), currency="USD"), 1, ()),
              fds.DatePrice(date(2027, 3, 13), date(2027, 3, 20), Money(amount=Decimal(320), currency="USD"), 0, ())]
    outcome = fds.ScanOutcome(5, tuple(prices), tuple(fds.pick_options(prices, max_stops=1, good_pct=15)))
    gap = gaps.dates_flight_gap(outcome)
    assert gap is not None
    return gap


@pytest.fixture
def hitl_api_scan(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    from .conftest import ImmediateOrchestrator, SignedClient

    app = create_app(settings.model_copy(update={"hitl_enabled": True, "flight_scan_enabled": True}),
                     orchestrator_factory=lambda svc: ImmediateOrchestrator(svc))
    with TestClient(app) as c:
        client = SignedClient(c, app)
        store = app.state.store
        job = store.create(flex_req())
        job.task = None
        store.set_awaiting(job, _scan_gap(), 600)
        path = f"/v1/plans/{job.job_id}/answer"

        def post_answer(choice_id: str = "d_20270313"):
            return client.request("POST", path, {"question_id": str(job.question_id_saved), "choice_id": choice_id})

        job.question_id_saved = job.question.question_id  # type: ignore[attr-defined]
        client.post_answer = post_answer  # type: ignore[attr-defined]
        yield client


def test_dates_flight_tampered_choice_400(hitl_api_scan):
    post_answer = hitl_api_scan.post_answer
    r = post_answer(choice_id="d_20990101")
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_dates_flight_double_answer_second_409(hitl_api_scan):
    post_answer = hitl_api_scan.post_answer
    assert [post_answer().status_code, post_answer().status_code] == [202, 409]
