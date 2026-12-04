"""A13 Part 2: store, runner, API, both orchestrators and settings for 'ask only what is missing'."""

import asyncio
import logging
import uuid

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.jobs.runner import JobRunner
from app.jobs.store import JobStore
from app.models.common import JobStatus
from app.models.request import PlanRequest
from app.orchestration import gaps
from app.orchestration.graph.build import build_graph

from .conftest import SECRET, load_example
from .test_orchestrator_hybrid import FakeLLM, down, make_env, run_job  # noqa: F401  (req fixture below)

GAP = gaps.Gap(gaps.GapCode.DATES_START, None, (gaps.Choice("start"), gaps.Choice("middle"), gaps.Choice("end")), "start")


@pytest.fixture
def req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))  # FLEXIBLE 1 to 31 May, 10 days, flex 2


def on(settings: Settings, **kw) -> dict:
    return {"hitl_enabled": True, "hitl_gaps": "DATES_START", **kw}


# ------------------------------------------------------------------ store
def test_set_awaiting_sets_status_and_question(req):
    st = JobStore(3600, 1000)
    job = st.create(req)
    st.set_awaiting(job, GAP, 600)
    assert job.status == JobStatus.AWAITING_INPUT and job.hitl_asked
    s = job.to_status()
    assert s.question is not None and [c.id for c in s.question.choices] == ["start", "middle", "end"]
    assert s.question.default_choice == "start"


def test_submit_answer_first_wins_and_wrong_id_rejected(req):
    st = JobStore(3600, 1000)
    job = st.create(req)
    st.set_awaiting(job, GAP, 600)
    qid = job.question.question_id
    assert not st.submit_answer(job, uuid.uuid4(), "middle")
    assert not st.submit_answer(job, qid, "nope")
    assert st.submit_answer(job, qid, "middle") and job.status == JobStatus.RUNNING and job.answer_event.is_set()
    assert not st.submit_answer(job, qid, "end") and job.answer == (str(qid), "middle")
    assert job.to_status().question is None


def test_awaiting_counts_as_active_and_scrub(req):
    st = JobStore(3600, 1000)
    job = st.create(req)
    st.set_awaiting(job, GAP, 600)
    assert st.active_count() == 1
    st.set_failed(job, "X", "x")
    assert job.question is None and job.hitl_gap is None and job.request is None


# ------------------------------------------------------------------ both orchestrators
async def test_flag_off_never_awaits(settings, monkeypatch, req, orchestrator_cls):
    job, result = await run_job(settings, monkeypatch, req, FakeLLM(error=down()))
    assert job.hitl_gap is None and result.overview.resolved_dates is not None
    assert "HITL_ANSWER_APPLIED" not in {w.code for w in result.overview.warnings}


async def test_pause_before_any_llm_call_then_answer(settings, monkeypatch, req, orchestrator_cls):
    llm = FakeLLM(error=down())
    svc, store, orch, http = await make_env(settings, monkeypatch, llm, **on(settings))
    job = store.create(req)
    try:
        await orch.run(job)
        assert job.status == JobStatus.AWAITING_INPUT and job.result is None and llm.calls == []
        assert job.question.code == "DATES_START"
        assert store.submit_answer(job, job.question.question_id, "middle")
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    assert job.result.overview.resolved_dates.start_date.isoformat() == "2027-05-12"
    assert "HITL_ANSWER_APPLIED" in {w.code for w in job.result.overview.warnings}


async def test_timeout_default_keeps_today_plan_with_notice(settings, monkeypatch, req, orchestrator_cls):
    svc, store, orch, http = await make_env(settings, monkeypatch, FakeLLM(error=down()), **on(settings))
    job = store.create(req)
    try:
        await orch.run(job)
        store.expire_question(job)
        orch.apply_hitl(job)
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.result.overview.resolved_dates.start_date.isoformat() == "2027-05-01"
    assert "HITL_DEFAULT_USED" in {w.code for w in job.result.overview.warnings}


async def test_runner_releases_semaphore_and_resumes(settings, monkeypatch, req, orchestrator_cls, caplog):
    svc, store, orch, http = await make_env(
        settings, monkeypatch, FakeLLM(error=down()), **on(settings, max_concurrent_jobs=1, hitl_answer_timeout_s=60)
    )
    runner = JobRunner(svc.settings, store, orch)
    caplog.set_level(logging.INFO)
    try:
        j1 = runner.submit(req)
        for _ in range(400):
            if j1.status == JobStatus.AWAITING_INPUT:
                break
            await asyncio.sleep(0.01)
        assert j1.status == JobStatus.AWAITING_INPUT
        assert runner._sem._value == 1  # released while waiting
        assert store.submit_answer(j1, j1.question.question_id, "end")
        await asyncio.wait_for(j1.task, 120)
    finally:
        await http.aclose()
    assert j1.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL)
    assert j1.result.overview.resolved_dates.start_date.isoformat() == "2027-05-24"
    text = "\n".join(r.getMessage() + str(getattr(r, "reason", "")) for r in caplog.records)
    assert "hitl_asked" in text and "middle" not in text and "2027-05" not in text and str(j1.job_id) not in text.replace("job_id", "")


async def test_cancel_while_waiting(settings, monkeypatch, req):
    svc, store, orch, http = await make_env(settings, monkeypatch, FakeLLM(error=down()), **on(settings))
    runner = JobRunner(svc.settings, store, orch)
    try:
        j = runner.submit(req)
        for _ in range(400):
            if j.status == JobStatus.AWAITING_INPUT:
                break
            await asyncio.sleep(0.01)
        j.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await j.task
    finally:
        await http.aclose()
    assert j.status == JobStatus.CANCELLED


# ------------------------------------------------------------------ graph shape and settings
def test_graph_without_flag_has_no_ask_nodes():
    assert "ask_gate" not in build_graph().get_graph().nodes
    assert {"ask_gate", "ask_pause"} <= set(build_graph(hitl=True).get_graph().nodes)


def test_settings_bounds():
    base = dict(agent_hmac_secret=SECRET)
    with pytest.raises(ValidationError):
        Settings(**base, hitl_enabled=True, pipeline_mode="agentic")
    with pytest.raises(ValidationError):
        Settings(**base, hitl_gaps="NOPE")
    with pytest.raises(ValidationError):
        Settings(**base, hitl_answer_timeout_s=1800, job_ttl_seconds=2000)
    assert Settings(**base).hitl_enabled is False


# ------------------------------------------------------------------ API
def _parked(api):
    store = api.app.state.store
    job = store.create(PlanRequest.model_validate(load_example("plan-request.json")))
    job.task = None
    store.set_awaiting(job, GAP, 600)
    return job


@pytest.fixture
def hitl_api(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    from .conftest import ImmediateOrchestrator, SignedClient

    app = create_app(settings.model_copy(update={"hitl_enabled": True}), orchestrator_factory=lambda svc: ImmediateOrchestrator(svc))
    with TestClient(app) as c:
        yield SignedClient(c, app)


def test_answer_requires_hmac_and_validates(hitl_api):
    job = _parked(hitl_api)
    path = f"/v1/plans/{job.job_id}/answer"
    assert hitl_api.c.post(path, json={"question_id": str(job.question.question_id), "choice_id": "start"}).status_code == 401
    qid = str(job.question.question_id)
    for body in ({"question_id": qid, "choice_id": "bad id"}, {"question_id": qid, "choice_id": "start", "x": 1}, {"question_id": qid, "choice_id": "zzz"}):
        r = hitl_api.request("POST", path, body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_answer_status_carries_question_then_202_then_409(hitl_api):
    job = _parked(hitl_api)
    got = hitl_api.request("GET", f"/v1/plans/{job.job_id}").json()
    assert got["status"] == "AWAITING_INPUT" and got["question"]["code"] == "DATES_START"
    path = f"/v1/plans/{job.job_id}/answer"
    body = {"question_id": got["question"]["question_id"], "choice_id": "middle"}
    r = hitl_api.request("POST", path, body)
    assert r.status_code == 202 and r.json()["status"] == "RUNNING"
    r2 = hitl_api.request("POST", path, body)
    assert r2.status_code == 409 and r2.json()["error"]["code"] == "NOT_AWAITING_INPUT"
    assert hitl_api.request("GET", f"/v1/plans/{job.job_id}").json()["question"] is None


def test_answer_flag_off_409_and_capability(api):
    job = _parked(api)
    r = api.request("POST", f"/v1/plans/{job.job_id}/answer", {"question_id": str(job.question.question_id), "choice_id": "start"})
    assert r.status_code == 409
    assert api.request("GET", "/v1/capabilities").json()["hitl_enabled"] is False
