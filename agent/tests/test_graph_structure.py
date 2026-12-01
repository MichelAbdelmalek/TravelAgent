"""T38: the shape of the compiled graph (A3.2.2 / A3.2.3 / A3.6)."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

import pytest

from app.config import PipelineMode
from app.models.request import PlanRequest
from app.orchestration.graph import build
from app.orchestration.graph import nodes as N
from app.orchestration.graph.build import RECURSION_LIMIT, build_graph

from .conftest import ORCHESTRATOR_UNDER_TEST, load_example
from .test_orchestrator_hybrid import FakeLLM, down, make_env

SNAPSHOT = Path(__file__).parent / "snapshots" / "plan_graph.mmd"

EXPECTED_NODES = {
    "start",
    "brief_det",
    "brief_llm",
    "spec_visa",
    "spec_flights",
    "spec_hotels",
    "spec_itinerary",
    "spec_dining",
    "spec_essentials",
    "budget",
    "overview_rule",
    "usd_rate",
    "enrich_gate",
    "enrich_itinerary",
    "enrich_dining",
    "enrich_hotels",
    "enrich_synth",
    "enrich_flights_summary",
    "enrich_warnings",
    "synth_llm",
    "assemble_agentic",
    "assemble_hybrid",
    "finish",
}


@pytest.fixture(scope="module")
def compiled():
    return build_graph()


@pytest.fixture
def use_graph(monkeypatch):
    monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", "graph")


def edges(compiled) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in compiled.get_graph().edges}


def test_node_set_is_exactly_the_planned_one(compiled):
    names = set(compiled.get_graph().nodes) - {"__start__", "__end__"}
    assert names == EXPECTED_NODES


def test_static_and_conditional_edges(compiled):
    e = edges(compiled)
    assert ("__start__", "start") in e
    assert {("start", "brief_det"), ("start", "brief_llm")} <= e
    for spec in ("spec_visa", "spec_flights", "spec_hotels", "spec_itinerary", "spec_dining", "spec_essentials"):
        assert ("brief_det", spec) in e and ("brief_llm", spec) in e and (spec, "budget") in e
    assert ("brief_det", "budget") in e and ("brief_llm", "budget") in e  # no specialist section requested
    assert {("budget", "overview_rule"), ("budget", "synth_llm")} <= e
    assert {("overview_rule", "usd_rate"), ("overview_rule", "enrich_gate"), ("overview_rule", "enrich_warnings")} <= e
    assert ("usd_rate", "enrich_gate") in e
    for step in ("enrich_itinerary", "enrich_dining", "enrich_hotels", "enrich_synth", "enrich_flights_summary"):
        assert ("enrich_gate", step) in e and (step, "enrich_gate") in e
    assert ("enrich_gate", "enrich_warnings") in e
    assert {("enrich_warnings", "assemble_hybrid"), ("assemble_hybrid", "finish"), ("finish", "__end__")} <= e
    assert {("synth_llm", "assemble_agentic"), ("assemble_agentic", "finish")} <= e
    # the agentic branch has no way into the enrichment loop, and the loop has no way back to the specialists
    assert not any(src in {"brief_llm", "synth_llm", "assemble_agentic"} and dst.startswith("enrich_") for src, dst in e)
    assert not any(src.startswith("enrich_") and dst.startswith("spec_") for src, dst in e)


def test_no_checkpointer_no_store_no_cache(compiled):
    assert compiled.checkpointer is None
    assert getattr(compiled, "store", None) is None
    assert getattr(compiled, "cache", None) is None


def test_no_persistent_checkpoint_savers_are_installed():
    assert importlib.util.find_spec("langgraph.checkpoint.sqlite") is None
    assert importlib.util.find_spec("langgraph.checkpoint.postgres") is None
    assert importlib.util.find_spec("langgraph_cli") is None
    assert importlib.util.find_spec("langchain_community") is None


def test_recursion_limit_is_40_and_covers_the_longest_path():
    assert RECURSION_LIMIT == 40
    # longest path: start, brief, specs (1 superstep), budget, overview, usd, 5 x (gate + step), gate, warnings, assemble, finish
    assert 1 + 1 + 1 + 1 + 1 + 1 + 5 * 2 + 1 + 1 + 1 + 1 == 20 < RECURSION_LIMIT


def test_mermaid_text_matches_the_snapshot(compiled):
    text = compiled.get_graph().draw_mermaid()
    assert "http" not in text  # text rendering only: the PNG renderer calls a remote service and is banned
    assert text.strip() == SNAPSHOT.read_text(encoding="utf-8").strip()


def test_spec_nodes_cover_every_specialist():
    from app.orchestration.orchestrator import SPECIALISTS

    assert set(N.SPEC_NODES.values()) == set(SPECIALISTS)
    assert set(build.N.SELECTED_SECTION_TO_NODE) == {c.section for c in SPECIALISTS}


def _nodes_run(caplog) -> list[str]:
    return [r.node for r in caplog.records if getattr(r, "event", "") == "graph_node"]  # type: ignore[attr-defined]


async def run_mode(settings, monkeypatch, caplog, mode: PipelineMode, llm: FakeLLM, **overrides) -> list[str]:
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    svc, store, orch, http = await make_env(settings, monkeypatch, llm, pipeline_mode=mode, **overrides)
    job = store.create(req)
    try:
        with caplog.at_level(logging.INFO):
            await orch.run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    return _nodes_run(caplog)


async def test_agentic_never_reaches_the_enrichment_nodes(use_graph, settings, monkeypatch, caplog):
    ran = await run_mode(settings, monkeypatch, caplog, PipelineMode.AGENTIC, FakeLLM(error=down()))
    assert "brief_llm" in ran and "synth_llm" in ran and "assemble_agentic" in ran
    assert not any(n.startswith("enrich_") or n in {"brief_det", "overview_rule", "usd_rate", "assemble_hybrid"} for n in ran)


async def test_hybrid_walks_the_enrichment_loop_in_order(use_graph, settings, monkeypatch, caplog):
    ran = await run_mode(settings, monkeypatch, caplog, PipelineMode.HYBRID, FakeLLM(error=down()))
    assert ran[0] == "start" and ran[1] == "brief_det" and ran[-1] == "finish"
    assert "usd_rate" in ran and "enrich_gate" in ran and "enrich_warnings" in ran
    assert not {"brief_llm", "synth_llm", "assemble_agentic"} & set(ran)
    # LLM unreachable at the first step: the gate then skips everything, no further step node runs
    assert [n for n in ran if n.startswith("enrich_") and n not in {"enrich_gate", "enrich_warnings"}] == ["enrich_itinerary"]


async def test_deterministic_makes_zero_llm_calls_and_skips_the_loop(use_graph, settings, monkeypatch, caplog):
    llm = FakeLLM(error=AssertionError("LLM must not be called"))
    ran = await run_mode(settings, monkeypatch, caplog, PipelineMode.DETERMINISTIC, llm)
    assert llm.calls == []
    assert "enrich_gate" not in ran and "usd_rate" not in ran and "enrich_warnings" in ran
    assert not any(n.startswith("enrich_") and n != "enrich_warnings" for n in ran)


async def test_no_enrich_steps_configured_goes_straight_to_the_warnings(use_graph, settings, monkeypatch, caplog):
    llm = FakeLLM(error=AssertionError("LLM must not be called"))
    ran = await run_mode(settings, monkeypatch, caplog, PipelineMode.HYBRID, llm, llm_enrich_steps="")
    assert llm.calls == [] and "enrich_gate" not in ran


async def test_graph_orchestrator_passes_the_limits_and_no_callbacks(use_graph, settings, monkeypatch):
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    svc, store, orch, http = await make_env(settings, monkeypatch, FakeLLM(error=down()), pipeline_mode=PipelineMode.DETERMINISTIC)
    seen: dict = {}
    original = orch.graph.astream

    def spy(state, config=None, **kw):
        seen["config"], seen["kw"] = config, kw
        return original(state, config, **kw)

    object.__setattr__(orch, "graph", type("G", (), {"astream": staticmethod(spy)})())
    job = store.create(req)
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert seen["config"] == {"callbacks": [], "recursion_limit": 40}
    assert seen["kw"]["stream_mode"] == "updates" and "context" in seen["kw"]
    assert set(seen["config"]) == {"callbacks", "recursion_limit"}  # no tags, metadata or configurable data
