"""T38': the graph state carries control data only (A3.2.1). The key allowlist is fixed, and every intermediate state
(`stream_mode="values"`) is serialized and searched for sentinel strings planted in the request and in LLM output."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.config import PipelineMode
from app.models.request import PlanRequest
from app.orchestration.graph.build import RECURSION_LIMIT
from app.orchestration.graph.context import GraphContext
from app.orchestration.graph.state import STATE_KEYS, PlanGraphState

from .conftest import ORCHESTRATOR_UNDER_TEST, load_example
from .tabs_fixtures import SENTINELS, dining_json, idea
from .test_enrich_tabs import TabLLM, example_hotels, example_itin
from .test_orchestrator_hybrid import FakeLLM, down, make_env

ALLOWED_KEYS = {
    "hitl_code",
    "mode",
    "selected",
    "outcomes",
    "use_llm",
    "enrich_queue",
    "enrich_current",
    "invalid_streak",
    "llm_unreachable",
    "model_unreliable",
    "steps_run",
    "steps_skipped",
    "tab_reasons",
    "ai_tabs",
    "ai_overview",
    "ai_flights_summary",
    "last_model",
    "deep_done",
    "fallback",
    "ai_visa_explain",
    "ai_lean_text",
    "has_visa_docs",
    "enrich_kind",
}
OUTPUT_SENTINEL = "ZZOUTPUTSENTINELXQ"
REQUEST_SENTINEL = "ZZSENTINELFREEXQ"
CITY_SENTINEL = "Zzcitysentinelburg"  # planted as a destination city: place names never enter the graph state


@pytest.fixture(autouse=True)
def _graph(monkeypatch):
    monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", "graph")


def sentinel_request() -> PlanRequest:
    d = load_example("plan-request.json")
    d["preferences"]["notes"] = SENTINELS["prefs_notes"]
    d["preferences"]["interests"] = [SENTINELS["interest"]]
    d["preferences"]["accessibility"] = {**d["preferences"].get("accessibility", {}), "notes": SENTINELS["a11y_notes"]}
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [SENTINELS["allergy"]], "notes": SENTINELS["diet_notes"]}
    d["residence"]["permit_type"] = SENTINELS["permit"]
    d["destination"]["cities"] = [*d["destination"]["cities"], CITY_SENTINEL]
    return PlanRequest.model_validate(d)


def test_state_keys_equal_the_allowlist():
    assert set(STATE_KEYS) == ALLOWED_KEYS
    assert set(PlanGraphState.__annotations__) == ALLOWED_KEYS


async def collect_states(settings, monkeypatch, llm, mode: PipelineMode) -> tuple[list[dict[str, Any]], Any, str]:
    req = sentinel_request()
    svc, store, orch, http = await make_env(settings, monkeypatch, llm, pipeline_mode=mode)
    job = store.create(req)
    gctx = GraphContext(job=job, req=req, ctx=orch._ctx(job), svc=svc, orch=orch)
    states: list[dict[str, Any]] = []
    try:
        async for st in orch.graph.astream(
            {"outcomes": []}, {"callbacks": [], "recursion_limit": RECURSION_LIMIT}, context=gctx, stream_mode="values"
        ):
            states.append(json.loads(json.dumps(st, default=str)))  # what any serializer would see
    finally:
        await http.aclose()
    return states, job, str(job.job_id)


def assert_clean(states: list[dict[str, Any]], job_id: str) -> None:
    assert len(states) > 5
    blob = json.dumps(states, ensure_ascii=False)
    for name, needle in {**SENTINELS, "output": OUTPUT_SENTINEL, "free": REQUEST_SENTINEL, "city": CITY_SENTINEL}.items():
        assert needle not in blob, name
    assert job_id not in blob
    for st in states:
        assert set(st) <= ALLOWED_KEYS, set(st) - ALLOWED_KEYS
    # nothing that looks like a URL, a place or free text from the brief or the model either
    for needle in ("http", "Paris", "Nice", "Hotel Fictif", "peanut"):
        assert needle not in blob, needle


async def test_hybrid_states_never_contain_request_or_model_text(settings, monkeypatch):
    dining = dining_json([idea(title=OUTPUT_SENTINEL), idea(city="Nice", title=OUTPUT_SENTINEL + "B")])
    llm = TabLLM(itin=example_itin(), dining=dining, hotels=example_hotels(), flights_text=f"{OUTPUT_SENTINEL} text")
    states, job, jid = await collect_states(settings, monkeypatch, llm, PipelineMode.HYBRID)
    assert_clean(states, jid)
    # the scenario is not vacuous: the model text really went into the job's data plane (the AI tabs), not into state
    assert job.result is not None
    assert OUTPUT_SENTINEL in job.result.model_dump_json()
    final = states[-1]
    assert final["ai_tabs"] and final["mode"] == "hybrid"
    assert {"ITINERARY", "DINING", "HOTELS"} <= set(final["ai_tabs"])
    assert final["last_model"] == "qwen3:4b-instruct-2507-q4_K_M"  # a model tag is control data, not PII


async def test_deterministic_and_llm_down_states_are_clean(settings, monkeypatch):
    states, _job, jid = await collect_states(settings, monkeypatch, FakeLLM(error=down()), PipelineMode.HYBRID)
    assert_clean(states, jid)
    assert states[-1]["llm_unreachable"] is True
    states, _job, jid = await collect_states(settings, monkeypatch, FakeLLM(error=AssertionError("no LLM")), PipelineMode.DETERMINISTIC)
    assert_clean(states, jid)
    assert states[-1]["use_llm"] is False


async def test_agentic_states_are_clean(settings, monkeypatch):
    states, _job, jid = await collect_states(settings, monkeypatch, FakeLLM(error=down()), PipelineMode.AGENTIC)
    assert_clean(states, jid)
    assert states[-1]["mode"] == "agentic"


async def test_node_outcomes_hold_only_enums_names_and_seconds(settings, monkeypatch):
    states, _job, _ = await collect_states(settings, monkeypatch, FakeLLM(error=down()), PipelineMode.HYBRID)
    outcomes = states[-1]["outcomes"]
    assert outcomes
    for o in outcomes:
        assert set(o) == {"node", "status", "error_code", "seconds"}
        assert isinstance(o["seconds"], float) and isinstance(o["node"], str) and isinstance(o["status"], str)
