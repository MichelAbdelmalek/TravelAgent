"""Flight pick and re-plan, task 5: same-dates re-price, different-dates re-plan, the runner prepare hook."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.jobs.runner import JobRunner
from app.jobs.store import JobStore
from app.models.common import BudgetItem, DatesMode, JobStatus
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.models.sections import BudgetStatus, FlightChoice
from app.orchestration.fallbacks import deterministic_brief, deterministic_overview
from app.services import flight_replan as fr
from app.services.link_policy import load_official_domains

from .conftest import load_example
from .test_budget import FakeFx
from .test_flight_choices import FakeFares, make_pick
from .test_orchestrator_hybrid import FakeLLM, down, make_env

OFFICIAL = load_official_domains()


def _choice(pid: int, start: date, end: date | None, *, differ: bool, amount: int = 410, out_time: bool = True) -> FlightChoice:
    out_t = f"{start.isoformat()}T07:30" if out_time else start.isoformat()
    in_t = f"{end.isoformat()}T12:00" if end is not None else None
    pick = make_pick(pid, amount, out_t=out_t, in_t=in_t)
    if end is None:
        pick = pick.model_copy(update={"inbound": None})
    return FlightChoice(airport_iata="CDG", airport_city="Paris", pick=pick, rank_reasons=["CHEAPEST"], dates_differ=differ)


def _default_choices() -> list[FlightChoice]:
    t = date.today()
    return [
        _choice(4, t + timedelta(days=60), t + timedelta(days=65), differ=False, amount=410),
        _choice(5, t + timedelta(days=62), t + timedelta(days=70), differ=True, amount=340),
    ]


def _finished(store: JobStore, choices: list[FlightChoice] | None = None, *, fare_picks=None):
    req = PlanRequest.model_validate(load_example("plan-request.json"))  # FLEXIBLE, FR with cities
    job = store.create(req)
    job.brief = deterministic_brief(req, OFFICIAL)
    base = PlanResult.model_validate(load_example("plan_result_1_21.json"))
    flights = base.flights.model_copy(update={
        "chosen_flight_id": None, "fare_picks": list(fare_picks or []),
        "flight_choices": list(_default_choices() if choices is None else choices),
    })
    result = base.model_copy(update={"job_id": job.job_id, "flights": flights, "based_on_job_id": None})
    store.set_result(job, result, JobStatus.SUCCEEDED)
    return job


class FakeRunner:
    """Records what start_new_dates submits; runs `prepare` like the real runner (no task)."""

    def __init__(self, store: JobStore) -> None:
        self.store = store
        self.requests: list[PlanRequest] = []

    def submit(self, request, *, prepare=None):
        self.requests.append(request)
        job = self.store.create(request)
        if prepare is not None:
            prepare(job)
        return job


# ------------------------------------------------------------------ pick_dates and resolve
_T = date.today


@pytest.mark.parametrize(
    "make",
    [
        lambda: _choice(5, _T() + timedelta(days=62), None, differ=True),  # no inbound
        lambda: _choice(5, _T() + timedelta(days=62), _T() + timedelta(days=70), differ=True, out_time=False),  # no time
        lambda: _choice(5, _T() + timedelta(days=62), _T() + timedelta(days=70), differ=True).model_copy(
            update={"pick": make_pick(5, 340, out_t="soon T07:30", in_t="2027-05-22T09:15")}),  # unparseable
        lambda: _choice(5, _T() + timedelta(days=62), _T() + timedelta(days=62), differ=True),  # end equal to start
        lambda: _choice(5, _T() - timedelta(days=1), _T() + timedelta(days=5), differ=True),  # start yesterday
        lambda: _choice(5, _T() + timedelta(days=10), _T() + timedelta(days=71), differ=True),  # 61 days
    ],
)
def test_pick_dates_unusable(make):
    assert fr.pick_dates(make(), date.today()) is None


def test_pick_dates_good():
    t = date.today()
    c = _choice(5, t + timedelta(days=62), t + timedelta(days=70), differ=True)
    assert fr.pick_dates(c, t) == (t + timedelta(days=62), t + timedelta(days=70))
    c60 = _choice(5, t + timedelta(days=10), t + timedelta(days=70), differ=True)
    assert fr.pick_dates(c60, t) == (t + timedelta(days=10), t + timedelta(days=70))


def test_resolve_not_found():
    t = date.today()
    store = JobStore(3600, 10_000, keep_request=True)
    job = _finished(store, fare_picks=[make_pick(1, 300, out_t="2027-05-12T07:30", in_t="2027-05-19T12:00")])
    for pid in ("fp_9", "fp_1"):  # unknown id, a main fare_picks id
        with pytest.raises(fr.ReplanError) as e:
            fr.resolve(job, pid, t)
        assert e.value.code == "NOT_FOUND"
    plain = _finished(JobStore(3600, 10_000))  # no keep_request: no replan_context
    assert plain.replan_context is None
    with pytest.raises(fr.ReplanError) as e:
        fr.resolve(plain, "fp_4", t)
    assert e.value.code == "NOT_FOUND"
    bad = _finished(store, [_choice(5, t + timedelta(days=62), None, differ=True)])  # nearby with unusable dates
    with pytest.raises(fr.ReplanError) as e:
        fr.resolve(bad, "fp_5", t)
    assert e.value.code == "NOT_FOUND"
    # a pick the chosen-figure logic would ignore (another currency, no converted price) is not offered either
    eur = _choice(4, t + timedelta(days=60), t + timedelta(days=65), differ=False)
    eur = eur.model_copy(update={"pick": eur.pick.model_copy(update={
        "price_per_person": eur.pick.price_per_person.model_copy(update={"currency": "EUR"}), "price_converted": None})})
    with pytest.raises(fr.ReplanError):
        fr.resolve(_finished(store, [eur]), "fp_4", t)
    # the good ones
    choice, dates = fr.resolve(job, "fp_4", t)
    assert choice.pick.id == "fp_4" and dates is None
    choice, dates = fr.resolve(job, "fp_5", t)
    assert choice.pick.id == "fp_5" and dates == (t + timedelta(days=62), t + timedelta(days=70))


# ------------------------------------------------------------------ same-dates re-price
async def _reprice(store, old, pid="fp_4"):
    from app.config import get_settings

    choice, dates = fr.resolve(old, pid, date.today())
    assert dates is None
    return await fr.reprice(old, choice, store=store, fx=FakeFx(1.0), settings=get_settings())


async def test_reprice_same_dates():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    before = old.result.model_dump()
    llm, fares = FakeLLM(), FakeFares({})
    new = await _reprice(store, old)
    assert new.job_id != old.job_id and store.get(new.job_id) is new
    assert new.status == JobStatus.SUCCEEDED and new.result.job_id == new.job_id
    assert new.result.based_on_job_id == old.job_id and new.based_on_job_id == old.job_id
    fl = new.result.flights
    assert fl.chosen_flight_id == "fp_4" and fl.picks_summary.startswith("Your chosen flight:")
    ln = next(x for x in new.result.budget.lines if x.category == BudgetItem.FLIGHTS)
    assert ln.amount.amount == Decimal(410) * new.result.budget.travelers_count
    assert ln.description.startswith("Flights: Your chosen flight, ")
    req, brief = old.replan_context
    assert new.result.overview.summary == deterministic_overview(req, brief, flights=fl, budget=new.result.budget)[1]
    assert new.result.overview.title == old.result.overview.title
    codes = [w.code for w in new.result.overview.warnings]
    for c in ("FLIGHT_CHOSEN", "OVERVIEW_RULE_BASED", "FLIGHTS_SUMMARY_RULE_BASED"):
        assert codes.count(c) == 1
    chosen = next(w for w in new.result.overview.warnings if w.code == "FLIGHT_CHOSEN")
    assert chosen.message == fr.CHOSEN_SAME_DATES_TEXT
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "INFO": 3}
    sev = [order[str(w.severity.value)] for w in new.result.overview.warnings]
    assert sev == sorted(sev)
    assert old.result.model_dump() == before
    assert llm.calls == [] and fares.calls == []
    assert new.replan_context is not None and new.replan_context is not old.replan_context
    assert new.replan_context[0] is not old.replan_context[0] and new.replan_context[1] is not old.replan_context[1]
    assert new.request is None and new.visa_inputs is None
    assert all(p.status.value == "SUCCEEDED" for p in new.agents.values())


async def test_reprice_keeps_fare_offers_of_its_picks():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    old.fare_offers = {"fp_4": "off_a", "fp_1": "off_gone"}
    new = await _reprice(store, old)
    assert new.fare_offers == {"fp_4": "off_a"}


async def test_delete_old_keeps_new():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    new = await _reprice(store, old)
    dumped = new.result.model_dump()
    assert store.delete(old.job_id)
    got = store.get(new.job_id)
    assert got is not None and got.result.model_dump() == dumped
    choice, dates = fr.resolve(got, "fp_5", date.today())
    assert choice.pick.id == "fp_5" and dates is not None


async def test_replan_of_copy():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    copy = await _reprice(store, old)
    choice, dates = fr.resolve(copy, "fp_5", date.today())
    runner = FakeRunner(store)
    nxt = fr.start_new_dates(copy, choice, dates, runner=runner)  # type: ignore[arg-type]
    assert nxt.based_on_job_id == copy.job_id
    again = await _reprice(store, copy)  # no depth limit
    assert again.result.based_on_job_id == copy.job_id and again.result.flights.chosen_flight_id == "fp_4"
    assert again.result.flights.picks_summary.count("Your chosen flight:") == 1


# ------------------------------------------------------------------ different-dates re-plan
def test_new_dates_request():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    old.fare_offers = {"fp_5": "off_x", "fp_4": "off_y"}
    choice, dates = fr.resolve(old, "fp_5", date.today())
    runner = FakeRunner(JobStore(3600, 10_000))
    new = fr.start_new_dates(old, choice, dates, runner=runner)  # type: ignore[arg-type]
    (sent,) = runner.requests
    d = sent.dates
    assert d.mode == DatesMode.EXACT and (d.start_date, d.end_date) == dates
    assert d.window_start is None and d.window_end is None and d.skip_dates == []
    oreq = old.replan_context[0]
    assert sent.model_dump(exclude={"dates"}) == oreq.model_dump(exclude={"dates"})
    assert sent is not oreq and oreq.dates.mode == DatesMode.FLEXIBLE
    assert new.hitl_asked is True
    assert new.pinned_choice.pick.id == "fp_5" and new.pinned_choice.dates_differ is False
    assert new.pinned_choice.rank_reasons == []
    assert new.based_on_job_id == old.job_id
    assert new.fare_offers == {"fp_5": "off_x"}
    assert choice.dates_differ is True  # the old plan's choice is untouched


def test_replan_request_invalid_raises():
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    t = date.today()
    with pytest.raises(fr.ReplanError):
        fr.replan_request(req, t - timedelta(days=3), t + timedelta(days=3))


async def test_submit_prepare_runs_before_task(settings):
    class Idle:
        async def run(self, job):
            return None

        async def finalize_after_timeout(self, job):  # pragma: no cover
            return None

    store = JobStore(3600, 10_000)
    runner = JobRunner(settings, store, Idle())
    seen: list = []
    job = runner.submit(PlanRequest.model_validate(load_example("plan-request.json")), prepare=lambda j: seen.append(j.task))
    assert seen == [None] and job.task is not None
    await job.task


class RecordingFares:
    """Records every call to any fare method (picks_for, day_prices, ...)."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        async def call(*args, **kwargs):
            self.calls.append(name)
            return None

        return call


async def test_new_dates_job_runs_without_question_or_fare_calls(settings, monkeypatch, orchestrator_cls):
    flags = {
        "hitl_enabled": True, "hitl_gaps": "DATES_FLIGHT,PASSPORT_CHOICE,RESIDENCE_STATUS,DATES_START,BUDGET_SCOPE,DIET_OTHER",
        "flight_scan_enabled": True, "fare_sources_enabled": True, "flight_hubs_enabled": True,
    }
    svc, store, orch, http = await make_env(settings, monkeypatch, FakeLLM(error=down()), **flags)
    rec = RecordingFares()
    svc.fares = rec  # type: ignore[assignment]
    old = _finished(JobStore(3600, 10_000, keep_request=True))
    choice, dates = fr.resolve(old, "fp_5", date.today())
    runner = JobRunner(svc.settings, store, orch)
    seen: set = set()
    try:
        new = fr.start_new_dates(old, choice, dates, runner=runner)

        async def watch():
            while not new.task.done():
                seen.add(new.status)
                await asyncio.sleep(0.005)
            await new.task

        await asyncio.wait_for(watch(), 120)
    finally:
        await http.aclose()
    seen.add(new.status)
    assert JobStatus.AWAITING_INPUT not in seen and new.question is None
    assert new.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL)
    r = new.result
    assert r.flights.chosen_flight_id == "fp_5" and [c.pick.id for c in r.flights.flight_choices] == ["fp_5"]
    assert (r.overview.resolved_dates.start_date, r.overview.resolved_dates.end_date) == dates
    assert r.based_on_job_id == old.job_id
    assert rec.calls == []
    # control: the same request without the prepare hook would park on a question (so hitl_asked is what skips it)
    svc2, store2, orch2, http2 = await make_env(settings, monkeypatch, FakeLLM(error=down()), **flags)
    svc2.fares = RecordingFares()  # type: ignore[assignment]
    ctrl = store2.create(fr.replan_request(old.replan_context[0], *dates))
    try:
        await orch2.run(ctrl)
    finally:
        await http2.aclose()
    assert ctrl.status == JobStatus.AWAITING_INPUT


# ------------------------------------------------------------------ review fixes: honest labels, warning replacement
AI_TEXT = "AI wrote this sentence about the flights."


async def test_reprice_ai_summary_is_replaced_by_rule_based_text():
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    old.result.flights.picks_summary = AI_TEXT
    assert "FLIGHTS_SUMMARY_RULE_BASED" not in [w.code for w in old.result.overview.warnings]
    new = await _reprice(store, old)
    summary = new.result.flights.picks_summary
    assert AI_TEXT not in summary and summary.startswith("Your chosen flight:")
    assert [w.code for w in new.result.overview.warnings].count("FLIGHTS_SUMMARY_RULE_BASED") == 1


async def test_reprice_keeps_rule_based_tail_when_old_summary_was_rule_based():
    from app.models.common import Severity, Warning_

    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    old.result.flights.picks_summary = "Cheapest seen: Air X."
    old.result.overview.warnings.append(
        Warning_(severity=Severity.INFO, code="FLIGHTS_SUMMARY_RULE_BASED", message=fr.FLIGHTS_RULE_TEXT)
    )
    new = await _reprice(store, old)
    assert new.result.flights.picks_summary.endswith("Cheapest seen: Air X.")


def _fake_calc(old_budget, status):
    class FakeCalc:
        def __init__(self, *a, **k) -> None:
            pass

        async def compute_with_warnings(self, req, brief, **kw):
            return old_budget.model_copy(update={"status": status}), []

    return FakeCalc


def _seed_funds(old):
    from app.models.common import Severity, Warning_
    from app.models.sections import VisaTip

    old.result.overview.warnings.extend([
        Warning_(severity=Severity.MEDIUM, code="BUDGET_OVER", message="old over"),
        Warning_(severity=Severity.MEDIUM, code="FUNDS_PLAN_MISMATCH", message="old funds"),
    ])
    if old.result.visa is not None:
        stale = VisaTip(id="g.funds_plan_mismatch", title="stale", text="stale funds tip")
        old.result.visa = old.result.visa.model_copy(update={"tips": [stale, *old.result.visa.tips]})


async def test_reprice_drops_stale_over_and_funds_warnings_when_budget_fits(monkeypatch):
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    _seed_funds(old)
    monkeypatch.setattr(fr, "BudgetCalculator", _fake_calc(old.result.budget, BudgetStatus.WITHIN))
    new = await _reprice(store, old)
    codes = [w.code for w in new.result.overview.warnings]
    assert "BUDGET_OVER" not in codes and "FUNDS_PLAN_MISMATCH" not in codes
    assert not any(t.id == "g.funds_plan_mismatch" for t in new.result.visa.tips)


async def test_reprice_has_over_and_funds_warnings_exactly_once_when_budget_over(monkeypatch):
    store = JobStore(3600, 10_000, keep_request=True)
    old = _finished(store)
    _seed_funds(old)
    monkeypatch.setattr(fr, "BudgetCalculator", _fake_calc(old.result.budget, BudgetStatus.OVER))
    new = await _reprice(store, old)
    codes = [w.code for w in new.result.overview.warnings]
    assert codes.count("BUDGET_OVER") == 1 and codes.count("FUNDS_PLAN_MISMATCH") == 1
    assert [t.id for t in new.result.visa.tips].count("g.funds_plan_mismatch") == 1
    assert not any(t.text == "stale funds tip" for t in new.result.visa.tips)
