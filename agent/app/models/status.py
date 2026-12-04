"""Job status models (contracts/openapi.yaml: PlanAccepted, PlanStatus, AgentProgress)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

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


_ChoiceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,24}$")]


class QuestionChoice(BaseModel):
    id: _ChoiceId
    country: Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")] | None = None


class PendingQuestion(BaseModel):
    question_id: UUID
    code: Literal["PASSPORT_CHOICE", "RESIDENCE_STATUS", "DATES_START", "BUDGET_SCOPE", "DIET_OTHER"]
    traveler_ref: Annotated[str, StringConstraints(pattern=r"^t[1-9]$")] | None = None
    choices: list[QuestionChoice] = Field(min_length=2, max_length=6)
    default_choice: _ChoiceId
    expires_at: datetime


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
    question: PendingQuestion | None = None  # contract 1.10, only while AWAITING_INPUT


class Capabilities(BaseModel):
    amadeus_enabled: bool
    places_enabled: bool
    web_fetch_enabled: bool
    models: dict[str, str]
    hitl_enabled: bool = False  # contract 1.10
    contract_version: str = "1.0"
