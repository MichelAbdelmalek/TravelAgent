"""Graph nodes (A3.2.2): thin wrappers that call the existing orchestrator step methods.

A node reads the run context (`runtime.context`), calls the same function the classic orchestrator calls, and returns a
partial state update of control data only. Every node also appends one `NodeOutcome` (node name, agent status, enum
error code, seconds) used for the `graph_node` log line. No values, no text, no URLs, no exception messages.

(No `from __future__ import annotations`: LangGraph inspects the node signatures at runtime.)
"""

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from langgraph.runtime import Runtime

from app.agents.base import BaseSpecialist
from app.models.common import AgentErrorCode, AgentName, AgentStatus, JobStatus, Section
from app.orchestration.enrich import (
    OUTCOME_FAILED,
    OUTCOME_INVALID,
    OUTCOME_SKIPPED,
    OUTCOME_VALID,
    STEP_DINING,
    STEP_FLIGHTS_SUMMARY,
    STEP_HOTELS,
    STEP_ITINERARY,
    STEP_SYNTH,
    Enricher,
    EnrichRun,
    next_enrich_step,
)
from app.orchestration.graph.context import GraphContext
from app.orchestration.graph.state import NodeOutcome, PlanGraphState
from app.orchestration.orchestrator import SPECIALISTS

logger = logging.getLogger(__name__)

Ctx = Runtime[GraphContext]
NodeFn = Callable[..., Awaitable[dict[str, Any]]]


@dataclass
class NodeResult:
    update: dict[str, Any] = field(default_factory=dict)
    status: AgentStatus = AgentStatus.SUCCEEDED
    error_code: AgentErrorCode | None = None


def _agent_outcome(g: GraphContext, name: AgentName) -> tuple[AgentStatus, AgentErrorCode | None]:
    p = g.job.agents.get(name)
    if p is None:
        return AgentStatus.SUCCEEDED, None
    return p.status, p.error_code


def timed(name: str, fn: Callable[[PlanGraphState, GraphContext], Awaitable[NodeResult]]) -> NodeFn:
    """Wrap a node body: measure it and attach the NodeOutcome. The body never sees LangGraph types."""

    async def node(state: PlanGraphState, *, runtime: Ctx) -> dict[str, Any]:
        started = time.monotonic()
        res = await fn(state, runtime.context)
        update = dict(res.update)
        outcome: NodeOutcome = {
            "node": name,
            "status": res.status.value,
            "error_code": res.error_code.value if res.error_code else None,
            "seconds": round(time.monotonic() - started, 3),
        }
        update["outcomes"] = [outcome]
        return update

    node.__name__ = f"node_{name}"
    return node


# ------------------------------------------------------------------ nodes


async def start(state: PlanGraphState, g: GraphContext) -> NodeResult:
    o = g.orch
    o.store.set_status(g.job, JobStatus.RUNNING)
    deadline = time.monotonic() + o.settings.job_timeout_seconds
    g.holder.scheduler = o._scheduler(deadline)  # noqa: SLF001 - shared with the classic orchestrator
    g.holder.enricher = Enricher(g.ctx, g.holder.scheduler)
    use_llm = o._use_llm()  # noqa: SLF001
    return NodeResult(
        {
            "mode": o.settings.pipeline_mode.value,
            "selected": sorted(s.value for s in g.req.options.sections),
            "use_llm": use_llm,
            "enrich_queue": list(o.settings.enrich_steps) if use_llm else [],
            "enrich_current": None,
            "invalid_streak": 0,
            "llm_unreachable": False,
            "model_unreliable": False,
            "steps_run": [],
            "steps_skipped": [],
            "tab_reasons": {},
            "ai_tabs": [],
            "ai_overview": False,
            "ai_flights_summary": False,
            "last_model": None,
        }
    )


async def brief_det(state: PlanGraphState, g: GraphContext) -> NodeResult:
    g.orch._det_brief(g.job, g.req)  # noqa: SLF001
    return NodeResult(status=AgentStatus.SUCCEEDED)


async def brief_llm(state: PlanGraphState, g: GraphContext) -> NodeResult:
    """Agentic planner (deterministic fallback inside `_plan`)."""
    g.job.brief = await g.orch._plan(g.job, g.req, g.ctx)  # noqa: SLF001
    status, code = _agent_outcome(g, AgentName.PLANNER)
    return NodeResult(status=status, error_code=code)


def make_spec_node(cls: type[BaseSpecialist]) -> Callable[[PlanGraphState, GraphContext], Awaitable[NodeResult]]:
    """hybrid / deterministic: the rule builder with fallback; agentic: cache, tool loop, fallback."""

    async def body(state: PlanGraphState, g: GraphContext) -> NodeResult:
        if state.get("mode") == "agentic":
            await g.orch._run_specialist(cls, g.ctx, g.req, g.job)  # noqa: SLF001
        else:
            await g.orch._run_deterministic_specialist(cls, g.ctx, g.req, g.job)  # noqa: SLF001
        status, code = _agent_outcome(g, cls.agent_name)
        return NodeResult(status=status, error_code=code)

    return body


async def budget(state: PlanGraphState, g: GraphContext) -> NodeResult:
    g.holder.budget = await g.orch._budget(g.job, g.req)  # noqa: SLF001
    status, code = _agent_outcome(g, AgentName.BUDGET)
    return NodeResult(status=status, error_code=code)


async def overview_rule(state: PlanGraphState, g: GraphContext) -> NodeResult:
    o = g.orch
    assert g.job.brief is not None
    g.holder.overview = o._overview_rule(g.job, g.req, g.job.brief, g.holder.budget)  # noqa: SLF001
    o._synth_status_start(g.job, bool(state.get("use_llm")))  # noqa: SLF001
    return NodeResult()


async def usd_rate(state: PlanGraphState, g: GraphContext) -> NodeResult:
    g.holder.usd = await g.orch._usd_rate(g.req.budget.currency)  # noqa: SLF001
    return NodeResult()


def _run_for(state: PlanGraphState, g: GraphContext) -> EnrichRun:
    """The enrichment run (request-derived objects) lives in the run context, created at the first gate visit."""
    h = g.holder
    if h.enrich_run is None:
        assert h.enricher is not None and h.overview is not None and g.job.brief is not None
        job, o = g.job, g.orch
        h.enrich_run = h.enricher.begin(
            g.req,
            g.job.brief,
            dict(job.sections),
            h.budget,
            h.overview,
            list(job.warnings),
            mode_allows_llm=bool(state.get("use_llm")),
            on_section=lambda section, model, urls, warning: o._publish_tab(job, section, model, urls, warning),  # noqa: SLF001
            usd_per_unit=h.usd,
        )
    return h.enrich_run


def _project(run: EnrichRun, last_model: str | None) -> dict[str, Any]:
    """Control-only projection of the run into graph state (enums, booleans, step names)."""
    res = run.res
    return {
        "llm_unreachable": res.llm_unreachable,
        "model_unreliable": res.model_unreliable,
        "invalid_streak": run.invalid_streak,
        "steps_run": list(res.steps_run),
        "steps_skipped": list(res.steps_skipped),
        "tab_reasons": dict(res.tab_reasons),
        "ai_tabs": sorted(res.ai_tabs),
        "ai_overview": res.ai_overview,
        "ai_flights_summary": res.ai_flights_summary,
        "enrich_queue": list(run.queue),
        "last_model": last_model,  # model tag of the previous LLM call (swap estimate)
    }


def gate_control(state: PlanGraphState) -> dict[str, Any]:
    return {
        "enrich_queue": list(state.get("enrich_queue", [])),
        "llm_unreachable": bool(state.get("llm_unreachable")),
        "model_unreliable": bool(state.get("model_unreliable")),
        "steps_skipped": list(state.get("steps_skipped", [])),
        "tab_reasons": dict(state.get("tab_reasons", {})),
    }


async def enrich_gate(state: PlanGraphState, g: GraphContext) -> NodeResult:
    """Router node: decides the next enrichment step from control state alone (`next_enrich_step`, in today's order)."""
    run = _run_for(state, g)
    enricher = g.holder.enricher
    assert enricher is not None
    decision = next_enrich_step(
        gate_control(state),
        enricher._past_cutoff,  # noqa: SLF001 - same clock and scheduler as the classic loop
        enabled_tabs=run.enabled_tabs,
        has_flights_text=run.has_flights_text,
    )
    enricher.apply_decision(run, decision)
    return NodeResult(
        {
            "enrich_current": decision.step,
            "enrich_queue": list(decision.queue),
            "steps_skipped": list(decision.steps_skipped),
            "tab_reasons": dict(decision.tab_reasons),
        }
    )


_OUTCOME_STATUS = {
    OUTCOME_VALID: AgentStatus.SUCCEEDED,
    OUTCOME_INVALID: AgentStatus.FALLBACK,
    OUTCOME_SKIPPED: AgentStatus.SKIPPED,
    OUTCOME_FAILED: AgentStatus.FAILED,
}


def make_enrich_step_node(step: str) -> Callable[[PlanGraphState, GraphContext], Awaitable[NodeResult]]:
    """One node per LLM step: `Enricher.run_step` (deadline decision, one call, validator, publish) and a projection."""

    async def body(state: PlanGraphState, g: GraphContext) -> NodeResult:
        run = _run_for(state, g)
        enricher = g.holder.enricher
        assert enricher is not None
        outcome = await enricher.run_step(run, step)
        update = _project(run, enricher.sched.last_model)
        update["enrich_current"] = None
        return NodeResult(update, status=_OUTCOME_STATUS.get(outcome, AgentStatus.FAILED))

    return body


async def enrich_warnings(state: PlanGraphState, g: GraphContext) -> NodeResult:
    """Tail of the enrichment: skip / unavailable / MODEL_UNRELIABLE / AI-written / rule-based warnings."""
    run = _run_for(state, g)
    enricher = g.holder.enricher
    assert enricher is not None
    g.holder.enriched = enricher.finalize_warnings(run)
    update = _project(run, enricher.sched.last_model)
    update["enrich_current"] = None
    return NodeResult(update)


STEP_NODES: dict[str, str] = {
    STEP_ITINERARY: "enrich_itinerary",
    STEP_DINING: "enrich_dining",
    STEP_HOTELS: "enrich_hotels",
    STEP_SYNTH: "enrich_synth",
    STEP_FLIGHTS_SUMMARY: "enrich_flights_summary",
}


async def synth_llm(state: PlanGraphState, g: GraphContext) -> NodeResult:
    """Agentic synthesizer (returns None on failure: the basic summary is used)."""
    g.holder.draft = await g.orch._synthesize(g.job, g.req, g.ctx, g.holder.budget)  # noqa: SLF001
    status, code = _agent_outcome(g, AgentName.SYNTHESIZER)
    return NodeResult(status=status, error_code=code)


async def assemble_agentic(state: PlanGraphState, g: GraphContext) -> NodeResult:
    h = g.holder
    h.result = g.orch._assemble(g.job, g.req, h.draft, h.budget)  # noqa: SLF001
    return NodeResult()


async def assemble_hybrid(state: PlanGraphState, g: GraphContext) -> NodeResult:
    h = g.holder
    assert h.enriched is not None and g.job.brief is not None
    h.result = g.orch._assemble_hybrid(g.job, g.req, g.job.brief, h.budget, h.enriched)  # noqa: SLF001
    return NodeResult()


async def finish(state: PlanGraphState, g: GraphContext) -> NodeResult:
    assert g.holder.result is not None
    await g.orch._finish(g.job, g.holder.result)  # noqa: SLF001
    return NodeResult()


def spec_node_name(cls: type[BaseSpecialist]) -> str:
    return f"spec_{cls.section.value.lower()}"


SPEC_NODES: dict[str, type[BaseSpecialist]] = {spec_node_name(c): c for c in SPECIALISTS}
SELECTED_SECTION_TO_NODE: dict[Section, str] = {c.section: spec_node_name(c) for c in SPECIALISTS}
