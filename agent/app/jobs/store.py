"""In-memory job store with TTL purge. Nothing is persisted."""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from pydantic import BaseModel

from app.models.brief import TripBrief
from app.models.common import (
    AgentErrorCode,
    AgentName,
    AgentStatus,
    JobStatus,
    Section,
    SectionStatus,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.models.status import AgentProgress, PendingQuestion, PlanAccepted, PlanStatus, QuestionChoice
from app.services.link_policy import Provenance
from app.services.usage import UsageTracker

if TYPE_CHECKING:  # not imported at runtime: hybrid pulls in the whole visa stack
    from app.models.sections import BudgetSection, FlightChoice
    from app.orchestration.hybrid import VisaBuildInputs
    from app.tools.entry_research import ResearchedEntry

logger = logging.getLogger(__name__)

SPECIALIST_SECTIONS: tuple[Section, ...] = (
    Section.VISA,
    Section.FLIGHTS,
    Section.HOTELS,
    Section.ITINERARY,
    Section.DINING,
    Section.ESSENTIALS,
)
SECTION_AGENT: dict[Section, AgentName] = {s: AgentName(s.value) for s in SPECIALIST_SECTIONS}
WEIGHTS: dict[AgentName, int] = {
    AgentName.PLANNER: 10,
    **{a: 12 for a in SECTION_AGENT.values()},
    AgentName.BUDGET: 3,
    AgentName.SYNTHESIZER: 15,
}
DONE = {AgentStatus.SUCCEEDED, AgentStatus.FAILED, AgentStatus.SKIPPED, AgentStatus.FALLBACK}


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


@dataclass
class Job:
    job_id: UUID
    request: PlanRequest | None
    status: JobStatus
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    agents: dict[AgentName, AgentProgress]
    usage: UsageTracker
    result: PlanResult | None = None
    error: dict[str, Any] | None = None
    task: asyncio.Task | None = None
    # workspace (used by the orchestrator, also for timeout recovery)
    brief: TripBrief | None = None
    sections: dict[Section, BaseModel] = field(default_factory=dict)
    section_status: dict[Section, SectionStatus] = field(default_factory=dict)
    warnings: list[Warning_] = field(default_factory=list)
    provenance: Provenance = field(default_factory=Provenance)
    # A13 Part 2 (in memory only, scrubbed with the request)
    question: PendingQuestion | None = None
    answer: tuple[str, str] | None = None  # (question_id, choice_id)
    answer_event: asyncio.Event = field(default_factory=asyncio.Event)
    hitl_asked: bool = False
    hitl_gap: Any = None  # orchestration.gaps.Gap
    hitl_result: str | None = None  # CHOSEN | DEFAULT, set by the runner for the notice
    scan_notice: str | None = None  # code of the flight date scan INFO notice (FLIGHT_SCAN_*); set when added, once per job
    # Pasted entry rule (in memory only). The visa build inputs and a copy of the request and brief are kept after the
    # job finishes so one pasted rule can rebuild the visa section offline; all of it goes at expiry or "Delete my data".
    fare_offers: dict[str, str] = field(default_factory=dict)  # pick id -> Duffel offer id (memory only, milestone 2)
    visa_inputs: VisaBuildInputs | None = None
    visa_context: tuple[PlanRequest, TripBrief] | None = None
    pasted: dict[str, ResearchedEntry] = field(default_factory=dict)
    paste_lock: threading.Lock = field(default_factory=threading.Lock)  # one paste at a time per job
    visa_warnings: list[Warning_] = field(default_factory=list)  # the visa warnings now shown (replaced by each paste)
    budget_original: BudgetSection | None = None  # the budget before any paste; every paste derives from it; memory only
    replan_context: tuple[PlanRequest, TripBrief] | None = None  # kept only with FLIGHT_REPLAN_ENABLED; memory only
    based_on_job_id: UUID | None = None  # the plan this one was started from by a flight pick
    pinned_choice: FlightChoice | None = None  # the picked flight choice a re-plan must keep; memory only

    def progress_pct(self) -> int:
        if self.status in (JobStatus.SUCCEEDED, JobStatus.PARTIAL):
            return 100
        total = sum(WEIGHTS[a] for a in self.agents)
        done = sum(WEIGHTS[a] for a, p in self.agents.items() if p.status in DONE)
        return min(99, int(round(100 * done / total))) if total else 0

    def to_status(self) -> PlanStatus:
        return PlanStatus(
            job_id=self.job_id,
            status=self.status,
            progress_pct=self.progress_pct(),
            created_at=self.created_at,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            result_available=self.result is not None,
            agents=list(self.agents.values()),
            error=self.error,
            question=self.question if self.status == JobStatus.AWAITING_INPUT else None,
        )

    def to_accepted(self) -> PlanAccepted:
        return PlanAccepted(job_id=self.job_id, status=self.status, created_at=self.created_at, expires_at=self.expires_at)


class JobStore:
    def __init__(self, ttl_seconds: int, max_tokens_per_job: int, keep_request: bool = False) -> None:
        self._keep_request = keep_request
        self._ttl = ttl_seconds
        self._max_tokens = max_tokens_per_job
        self._jobs: dict[UUID, Job] = {}
        self._lock = threading.RLock()

    def create(self, request: PlanRequest) -> Job:
        created = now()
        agents: dict[AgentName, AgentProgress] = {AgentName.PLANNER: AgentProgress(name=AgentName.PLANNER)}
        for sec in SPECIALIST_SECTIONS:
            if sec in request.options.sections:
                agents[SECTION_AGENT[sec]] = AgentProgress(name=SECTION_AGENT[sec])
        if Section.BUDGET in request.options.sections:
            agents[AgentName.BUDGET] = AgentProgress(name=AgentName.BUDGET)
        agents[AgentName.SYNTHESIZER] = AgentProgress(name=AgentName.SYNTHESIZER)
        job = Job(
            job_id=uuid4(),
            request=request,
            status=JobStatus.QUEUED,
            created_at=created,
            updated_at=created,
            expires_at=created + timedelta(seconds=self._ttl),
            agents=agents,
            usage=UsageTracker(self._max_tokens),
        )
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def get(self, job_id: UUID) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.expires_at <= now():
                self._drop(job_id)
                return None
            return job

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.AWAITING_INPUT))

    def update_agent(
        self,
        job: Job,
        name: AgentName,
        status: AgentStatus | None = None,
        message: str | None = None,
        error_code: AgentErrorCode | None = None,
    ) -> None:
        with self._lock:
            p = job.agents.get(name)
            if p is None:
                return
            t = now()
            if status is not None and status != p.status:
                p.status = status
                if status == AgentStatus.RUNNING and p.started_at is None:
                    p.started_at = t
                if status in DONE:
                    p.finished_at = t
            if message is not None:
                p.message = message[:80]  # fixed server strings only
            if error_code is not None:
                p.error_code = error_code
            job.updated_at = t

    def set_status(self, job: Job, status: JobStatus) -> None:
        job.status = status
        job.updated_at = now()

    def set_awaiting(self, job: Job, gap: Any, timeout_s: float) -> None:
        """Park the job on one question (A13.P2.4). The semaphore is released by the runner while waiting."""
        with self._lock:
            job.hitl_gap = gap
            job.hitl_asked = True
            job.answer = None
            job.answer_event = asyncio.Event()
            job.question = PendingQuestion(
                question_id=uuid4(),
                code=str(gap.code),  # type: ignore[arg-type]  # closed GapCode values, validated by the model
                traveler_ref=gap.traveler_ref,
                choices=[self._choice(c) for c in gap.choices],
                default_choice=gap.default_choice,
                expires_at=now() + timedelta(seconds=timeout_s),
                dates_checked=getattr(gap, "dates_checked", None),
                dates_priced=getattr(gap, "dates_priced", None),
            )
            job.status = JobStatus.AWAITING_INPUT
            job.updated_at = now()

    @staticmethod
    def _choice(c: Any) -> QuestionChoice:
        o = getattr(c, "date_option", None)
        if o is None:
            return QuestionChoice(id=c.id, country=c.country)
        p = o.price
        return QuestionChoice(
            id=c.id, country=c.country, start_date=p.start, end_date=p.end, price=p.price, figure_basis="OBSERVED",
            stops=p.stops, carriers=list(p.carriers), tags=[str(t) for t in o.tags],  # type: ignore[misc]
        )

    def choice_offered(self, job: Job, choice_id: str) -> bool:
        with self._lock:
            return job.question is not None and any(c.id == choice_id for c in job.question.choices)

    def submit_answer(self, job: Job, question_id: UUID, choice_id: str) -> bool:
        """First valid answer wins; any later call returns False."""
        with self._lock:
            q = job.question
            if job.status != JobStatus.AWAITING_INPUT or q is None or q.question_id != question_id:
                return False
            if not any(c.id == choice_id for c in q.choices):
                return False
            job.answer = (str(question_id), choice_id)
            job.status = JobStatus.RUNNING
            job.question = None
            job.updated_at = now()
            job.answer_event.set()
            return True

    def expire_question(self, job: Job) -> None:
        """No answer in time: continue with today's behaviour (the default choice changes nothing)."""
        with self._lock:
            if job.status == JobStatus.AWAITING_INPUT:
                job.status = JobStatus.RUNNING
                job.question = None
                job.answer = None
                job.updated_at = now()

    def set_result(self, job: Job, result: PlanResult, status: JobStatus) -> None:
        with self._lock:
            job.result = result
            job.status = status
            job.updated_at = now()
            self._scrub(job)

    def set_failed(self, job: Job, code: str, message: str, status: JobStatus = JobStatus.FAILED) -> None:
        with self._lock:
            job.status = status
            job.error = {"code": code, "message": message}
            job.updated_at = now()
            self._scrub(job)
            job.visa_inputs, job.visa_context, job.pasted, job.visa_warnings = None, None, {}, []  # a failed plan takes no paste
            job.budget_original = None
            job.replan_context, job.pinned_choice = None, None

    def _scrub(self, job: Job) -> None:
        """Drop request data (PII-adjacent) and the workspace once the job is finished."""
        if self._keep_request and job.request is not None and job.brief is not None:
            job.replan_context = (job.request, job.brief)
        job.request = None
        job.sections = {}
        job.brief = None
        job.question = None
        job.answer = None
        job.hitl_gap = None

    def delete(self, job_id: UUID) -> bool:
        with self._lock:
            return self._drop(job_id)

    def _drop(self, job_id: UUID) -> bool:
        job = self._jobs.pop(job_id, None)
        if job is None:
            return False
        if job.task is not None and not job.task.done():
            job.task.cancel()
        job.request = None
        job.result = None
        job.visa_inputs = None
        job.visa_context = None
        job.pasted = {}
        job.visa_warnings = []
        job.budget_original = None
        job.replan_context = None
        job.pinned_choice = None
        return True

    def purge_expired(self) -> int:
        with self._lock:
            expired = [jid for jid, j in self._jobs.items() if j.expires_at <= now()]
            for jid in expired:
                self._drop(jid)
            return len(expired)

    async def purge_loop(self, interval: float = 60.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                n = self.purge_expired()
                if n:
                    logger.info("jobs_purged", extra={"event": "jobs_purged", "status": str(n)})
            except Exception as exc:  # noqa: BLE001
                logger.warning("purge_failed", extra={"event": "purge_failed", "reason": type(exc).__name__})
