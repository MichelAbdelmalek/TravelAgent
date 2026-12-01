"""Run context (A3.2.1): everything request-derived or object-like lives here, never in the serializable graph state.

`GraphContext` is passed once through LangGraph's `context=` (runtime context). `RunHolder` is the small mutable scratch
area for objects produced by a node and used by a later one (budget, overview, the enrichment run, the result).
The data plane stays in `Job` (sections, status, warnings, provenance), so timeout recovery works unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.agents.base import AgentContext
from app.jobs.store import Job
from app.models.request import PlanRequest
from app.models.result import PlanResult, SynthesisDraft
from app.models.sections import BudgetSection

if TYPE_CHECKING:
    from app.orchestration.deadline import DeadlineScheduler
    from app.orchestration.enrich import Enricher, EnrichResult, EnrichRun, Overview
    from app.orchestration.orchestrator import Orchestrator, Services


@dataclass
class RunHolder:
    scheduler: DeadlineScheduler | None = None
    enricher: Enricher | None = None
    budget: BudgetSection | None = None
    overview: Overview | None = None
    usd: float | None = None
    enrich_run: EnrichRun | None = None
    enriched: EnrichResult | None = None
    draft: SynthesisDraft | None = None
    result: PlanResult | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphContext:
    job: Job
    req: PlanRequest
    ctx: AgentContext
    svc: Services
    orch: Orchestrator
    holder: RunHolder = field(default_factory=RunHolder)
