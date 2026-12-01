import asyncio
import datetime as dt

import time_machine

from app.jobs.store import JobStore
from app.models.common import AgentName, AgentStatus, JobStatus
from app.models.request import PlanRequest
from app.models.result import PlanResult

from .conftest import load_example


def _req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))


def test_ttl_expiry():
    store = JobStore(ttl_seconds=60, max_tokens_per_job=1000)
    job = store.create(_req())
    assert store.get(job.job_id) is job
    with time_machine.travel(dt.datetime(2026, 11, 30, 13, 0, tzinfo=dt.UTC), tick=False):
        assert store.get(job.job_id) is None


def test_request_dropped_after_completion():
    store = JobStore(60, 1000)
    job = store.create(_req())
    assert job.request is not None
    result = PlanResult.model_validate({**load_example("plan-result.json"), "job_id": str(job.job_id)})
    store.set_result(job, result, JobStatus.SUCCEEDED)
    assert job.request is None and job.result is not None


def test_agent_progress_and_weights():
    store = JobStore(60, 1000)
    job = store.create(_req())
    assert AgentName.PLANNER in job.agents and AgentName.SYNTHESIZER in job.agents
    assert job.progress_pct() == 0
    store.update_agent(job, AgentName.PLANNER, AgentStatus.RUNNING, "Planning the trip")
    store.update_agent(job, AgentName.PLANNER, AgentStatus.SUCCEEDED, "Trip brief ready")
    assert 0 < job.progress_pct() < 100
    assert job.agents[AgentName.PLANNER].finished_at is not None


async def test_delete_cancels_task():
    store = JobStore(60, 1000)
    job = store.create(_req())

    async def forever():
        await asyncio.sleep(60)

    job.task = asyncio.create_task(forever())
    assert store.delete(job.job_id) is True
    await asyncio.sleep(0)
    assert job.task.cancelled() or job.task.cancelling() > 0
    assert store.get(job.job_id) is None
