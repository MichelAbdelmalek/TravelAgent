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
from app.orchestration.enrich import Enricher
from app.orchestration.graph.context import GraphContext
from app.orchestration.graph.state import NodeOutcome, PlanGraphState
from app.orchestration.orchestrator import SPECIALISTS, _has_tab_step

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


def make_spec_node(cls: type[BaseSpecialist]) -> Callable[[PlanGraphState, GraphContext], Awaitable[NodeResult]]:
    """hybrid / deterministic specialist (rule builder with fallback); the agentic variant is added in T37."""

    async def body(state: PlanGraphState, g: GraphContext) -> NodeResult:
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


def wants_usd_rate(state: PlanGraphState, g: GraphContext) -> bool:
    return bool(state.get("use_llm")) and _has_tab_step(g.orch.settings, g.req)


async def enrich(state: PlanGraphState, g: GraphContext) -> NodeResult:
    """Phase A: the whole enrichment loop as one node (Enricher.run). Replaced by the gate + step nodes in T36."""
    o, h = g.orch, g.holder
    assert h.enricher is not None and h.overview is not None and g.job.brief is not None
    job = g.job
    enriched = await h.enricher.run(
        g.req,
        job.brief,  # type: ignore[arg-type]
        dict(job.sections),
        h.budget,
        h.overview,
        list(job.warnings),
        mode_allows_llm=bool(state.get("use_llm")),
        on_section=lambda section, model, urls, warning: o._publish_tab(job, section, model, urls, warning),  # noqa: SLF001
        usd_per_unit=h.usd,
    )
    h.enriched = enriched
    return NodeResult(
        {
            "llm_unreachable": enriched.llm_unreachable,
            "model_unreliable": enriched.model_unreliable,
            "steps_run": list(enriched.steps_run),
            "steps_skipped": list(enriched.steps_skipped),
            "tab_reasons": dict(enriched.tab_reasons),
            "ai_tabs": sorted(enriched.ai_tabs),
            "ai_overview": enriched.ai_overview,
            "ai_flights_summary": enriched.ai_flights_summary,
            "enrich_queue": [],
        }
    )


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
