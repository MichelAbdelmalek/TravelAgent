"""Job status models (contracts/openapi.yaml: PlanAccepted, PlanStatus, AgentProgress)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.common import AgentErrorCode, AgentName, AgentStatus, JobStatus


class PlanAccepted(BaseModel):
    job_id: UUID
    status: JobStatus
    created_at: datetime
    expires_at: datetime


class AgentProgress(BaseModel):
    name: AgentName
    status: AgentStatus = AgentStatus.PENDING
    message: str | None = None  # fixed server-chosen strings only
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: AgentErrorCode | None = None


class PlanStatus(BaseModel):
    job_id: UUID
    status: JobStatus
    progress_pct: int = Field(ge=0, le=100)
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    result_available: bool
    agents: list[AgentProgress]
    error: dict[str, Any] | None = None


class Capabilities(BaseModel):
    amadeus_enabled: bool
    places_enabled: bool
    web_fetch_enabled: bool
    models: dict[str, str]
    contract_version: str = "1.0"
