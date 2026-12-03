"""T38': runtime behaviour of the graph orchestrator: timeout mid-enrichment, cancellation, unexpected errors, logs."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from app.config import PipelineMode
from app.jobs.runner import JobRunner
from app.logging_setup import ALLOWED_EXTRA, JsonFormatter
from app.models.common import AgentStatus, ContentOrigin, JobStatus
from app.models.request import PlanRequest
from app.orchestration import enrich as enrich_mod
from app.orchestration import orchestrator as orch_mod

from .conftest import ORCHESTRATOR_UNDER_TEST, load_example
from .tabs_fixtures import SENTINELS
from .test_enrich_tabs import TabLLM, example_dining, example_hotels, example_itin
from .test_orchestrator_hybrid import FakeLLM, down, make_env

KNOWN_NODES = {
    "start", "brief_det", "brief_llm", "spec_visa", "spec_flights", "spec_hotels", "spec_itinerary", "spec_dining",
    "spec_essentials", "budget", "overview_rule", "usd_rate", "enrich_prepare", "enrich_gate", "enrich_itinerary",
    "enrich_visa_explain", "enrich_dining", "enrich_hotels", "enrich_synth", "enrich_flights_summary", "enrich_lean_text",
    "enrich_dining_deep", "enrich_finalize", "synth_llm", "assemble_agentic", "assemble_hybrid", "finish",
}  # fmt: skip


@pytest.fixture(autouse=True)
def _graph(monkeypatch):
    monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", "graph")


@pytest.fixture
def req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))


async def test_job_timeout_mid_enrichment_keeps_the_tabs_published_before_the_cut(settings, monkeypatch, req):
    async def hook(step):
        if step == "HOTELS":
            await asyncio.sleep(30)  # the job times out while this node's call is in flight

    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels(), hook=hook)
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    # the runner's timeout is short (real seconds); the orchestrator's scheduler keeps the normal 900 s deadline
    runner = JobRunner(svc.settings.model_copy(update={"job_timeout_seconds": 2}), store, orch)
    job = store.create(req)
    try:
        await asyncio.wait_for(runner._run(job), 20)
    finally:
        await http.aclose()
    assert job.status == JobStatus.PARTIAL and job.result is not None
    r = job.result
    assert r.itinerary.content_origin == ContentOrigin.AI_DRAFT and r.dining.content_origin == ContentOrigin.AI_DRAFT
    assert r.hotels.content_origin == ContentOrigin.RULES
    codes = {w.code for w in r.overview.warnings}
    assert {"ITINERARY_AI_WRITTEN", "DINING_AI_WRITTEN", "JOB_TIMEOUT"} <= codes and "HOTELS_AI_WRITTEN" not in codes


async def test_job_timeout_during_the_dining_depth_node_keeps_the_tabs_published_before(settings, monkeypatch, req):
    async def hang(self, *a, **kw):
        await asyncio.sleep(30)  # the job times out inside enrich_dining_deep

    monkeypatch.setattr(enrich_mod.Enricher, "_dining_deep", hang)
    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels())
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    runner = JobRunner(svc.settings.model_copy(update={"job_timeout_seconds": 2}), store, orch)
    job = store.create(req)
    try:
        await asyncio.wait_for(runner._run(job), 20)
    finally:
        await http.aclose()
    assert job.status == JobStatus.PARTIAL and job.result is not None
    r = job.result
    assert r.itinerary.content_origin == ContentOrigin.AI_DRAFT and r.dining.content_origin == ContentOrigin.AI_DRAFT
    assert r.hotels.content_origin == ContentOrigin.AI_DRAFT  # published before the depth stage started
    codes = {w.code for w in r.overview.warnings}
    assert {"ITINERARY_AI_WRITTEN", "DINING_AI_WRITTEN", "HOTELS_AI_WRITTEN", "JOB_TIMEOUT"} <= codes


async def test_cancellation_during_the_prepare_node_leaves_no_task(settings, monkeypatch, req):
    reached = asyncio.Event()

    async def slow(self, *a, **kw):
        reached.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(enrich_mod.Enricher, "_find_nearby", slow)
    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels())
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    runner = JobRunner(svc.settings, store, orch)
    job = store.create(req)
    before = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
    task = asyncio.create_task(runner._run(job))
    job.task = task
    try:
        await asyncio.wait_for(reached.wait(), 20)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)
        leftover = {t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()} - before
        assert leftover == set()
        assert llm.calls == []  # the prepare stage runs before any LLM step
    finally:
        await http.aclose()
    assert job.status == JobStatus.CANCELLED and job.result is None


async def test_cancellation_stops_every_node_and_sets_cancelled(settings, monkeypatch, req):
    reached = asyncio.Event()
    calls_after_cancel: list[str] = []
    state = {"cancelled": False}

    async def hook(step):
        if step == "DINING":
            reached.set()
            await asyncio.sleep(60)
        if state["cancelled"]:
            calls_after_cancel.append(step)

    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels(), hook=hook)
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    runner = JobRunner(svc.settings, store, orch)
    job = store.create(req)
    before = {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}
    task = asyncio.create_task(runner._run(job))
    job.task = task
    try:
        await asyncio.wait_for(reached.wait(), 20)
        task.cancel()
        state["cancelled"] = True
        with pytest.raises(asyncio.CancelledError):
            await task
        n_calls = len(llm.calls)
        await asyncio.sleep(0.3)  # a node that kept running would make further LLM calls or leave a task behind
        assert len(llm.calls) == n_calls and calls_after_cancel == []
        leftover = {t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()} - before
        assert leftover == set()
    finally:
        await http.aclose()
    assert job.status == JobStatus.CANCELLED and job.error == {"code": "CANCELLED", "message": "Cancelled"}
    assert job.result is None


async def test_unexpected_node_exception_becomes_internal_with_the_class_name_only(settings, monkeypatch, req, caplog):
    secret = "SECRET_PII_TEXT_IN_EXCEPTION_" + SENTINELS["diet_notes"]

    async def boom(self, job, req_):
        raise RuntimeError(secret)

    monkeypatch.setattr(orch_mod.Orchestrator, "_budget", boom)
    svc, store, orch, http = await make_env(settings, monkeypatch, FakeLLM(error=down()))
    runner = JobRunner(svc.settings, store, orch)
    job = store.create(req)
    try:
        with caplog.at_level(logging.DEBUG):
            await asyncio.wait_for(runner._run(job), 20)
    finally:
        await http.aclose()
    assert job.status == JobStatus.FAILED
    assert job.error == {"code": "INTERNAL", "message": "Internal error"}
    failed = [r for r in caplog.records if getattr(r, "event", "") == "job_failed"]
    assert len(failed) == 1 and failed[0].reason == "RuntimeError"  # type: ignore[attr-defined]
    assert secret not in JsonFormatter().format(failed[0])
    assert all(secret not in JsonFormatter().format(r) for r in caplog.records)


async def test_graph_node_log_lines_carry_no_values(settings, monkeypatch, req, caplog):
    d = load_example("plan-request.json")
    d["preferences"]["notes"] = SENTINELS["prefs_notes"]
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [SENTINELS["allergy"]], "notes": SENTINELS["diet_notes"]}
    request = PlanRequest.model_validate(d)
    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels())
    svc, store, orch, http = await make_env(settings, monkeypatch, llm, pipeline_mode=PipelineMode.HYBRID)
    job = store.create(request)
    try:
        with caplog.at_level(logging.DEBUG):
            await orch.run(job)
    finally:
        await http.aclose()
    lines = [r for r in caplog.records if getattr(r, "event", "") == "graph_node"]
    assert len(lines) >= 12
    allowed_status = {s.value for s in AgentStatus}
    for r in lines:
        payload = json.loads(JsonFormatter().format(r))
        assert set(payload) <= {"ts", "level", "logger", "message", "event", "node", "outcome", "seconds", "error_code"}
        assert payload["node"] in KNOWN_NODES and payload["outcome"] in allowed_status
        assert isinstance(payload["seconds"], float)
    # the app's own loggers (httpx request logging is silenced by setup_logging in production)
    everything = "\n".join(JsonFormatter().format(r) for r in caplog.records if r.name.startswith("app."))
    for needle in (*SENTINELS.values(), str(job.job_id), "http", "Hotel Fictif"):
        assert needle not in everything, needle
    assert {"node", "outcome"} <= set(ALLOWED_EXTRA)
