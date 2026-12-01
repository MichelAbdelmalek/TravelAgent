"""JobRunner: queue limit, concurrency semaphore, job timeout, cancellation."""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol

from app.config import Settings
from app.errors import ApiError
from app.jobs.store import Job, JobStore
from app.models.common import JobStatus
from app.models.request import PlanRequest

logger = logging.getLogger(__name__)


class OrchestratorLike(Protocol):
    async def run(self, job: Job) -> None: ...

    async def finalize_after_timeout(self, job: Job) -> None: ...


class JobRunner:
    def __init__(self, settings: Settings, store: JobStore, orchestrator: OrchestratorLike) -> None:
        self.settings = settings
        self.store = store
        self.orchestrator = orchestrator
        self._sem = asyncio.Semaphore(settings.max_concurrent_jobs)

    def submit(self, request: PlanRequest) -> Job:
        if self.store.active_count() >= self.settings.max_queued_jobs:
            raise ApiError(503, "QUEUE_FULL", "The service is busy, please retry later")
        job = self.store.create(request)
        job.task = asyncio.create_task(self._run(job), name=f"job-{job.job_id}")
        return job

    async def _run(self, job: Job) -> None:
        jid = str(job.job_id)
        try:
            async with self._sem:
                await asyncio.wait_for(self.orchestrator.run(job), self.settings.job_timeout_seconds)
        except TimeoutError:
            logger.warning("job_timeout", extra={"event": "job_timeout", "job_id": jid})
            try:
                await self.orchestrator.finalize_after_timeout(job)
            except Exception as exc:  # noqa: BLE001
                logger.error("job_finalize_failed", extra={"event": "job_failed", "job_id": jid, "reason": type(exc).__name__})
                self.store.set_failed(job, "INTERNAL", "Internal error")
        except asyncio.CancelledError:
            self.store.set_failed(job, "CANCELLED", "Cancelled", status=JobStatus.CANCELLED)
            raise
        except Exception as exc:  # noqa: BLE001 - only the class name is logged (no PII)
            logger.error("job_failed", extra={"event": "job_failed", "job_id": jid, "reason": type(exc).__name__})
            self.store.set_failed(job, "INTERNAL", "Internal error")
