"""Job status models (contracts/openapi.yaml: PlanAccepted, PlanStatus, AgentProgress)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from app.models.common import AgentErrorCode, AgentName, AgentStatus, JobStatus, Money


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
    # contract 1.15, DATES_FLIGHT only: one dated price option (codes and structured values, no free text)
    start_date: date | None = None
    end_date: date | None = None
    price: Money | None = None
    figure_basis: Literal["OBSERVED", "FLOOR"] | None = None
    stops: int | None = Field(default=None, ge=0, le=5)
    carriers: list[Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2}$")]] = Field(default_factory=list, max_length=3)
    tags: list[Literal["CHEAPEST", "GOOD_FEW_STOPS", "OTHER_DATES"]] = Field(default_factory=list, max_length=3)


class PendingQuestion(BaseModel):
    question_id: UUID
    code: Literal["PASSPORT_CHOICE", "RESIDENCE_STATUS", "DATES_START", "BUDGET_SCOPE", "DIET_OTHER", "DATES_FLIGHT"]
    traveler_ref: Annotated[str, StringConstraints(pattern=r"^t[1-9]$")] | None = None
    choices: list[QuestionChoice] = Field(min_length=2, max_length=6)
    default_choice: _ChoiceId
    expires_at: datetime
    dates_checked: int | None = Field(default=None, ge=0, le=7)  # contract 1.15, DATES_FLIGHT only
    dates_priced: int | None = Field(default=None, ge=0, le=7)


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
