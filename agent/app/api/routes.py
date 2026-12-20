"""HTTP routes. All /v1 routes require HMAC auth; /healthz does not."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from app.errors import ApiError, details_from_validation_error
from app.models.common import JobStatus
from app.models.fares import FareBookLinkRequest, FlightReplanRequest
from app.models.paste import PasteEntryRequest, PasteVisaRequest, PasteVisaResult
from app.models.request import PlanAnswer, PlanRequest
from app.models.status import Capabilities
from app.security import verify_hmac
from app.services import flight_replan as fr
from app.services.fare_links import FareLinkError, LinkLimiter, create_book_link
from app.services.passport_index import entry_table_status
from app.services.paste_extract import PastedFacts, compare_with_reviewed, extract_pasted
from app.services.visa_kb import get_kb
from app.services.visa_paste_apply import apply_entry_paste
from app.tools.fares.base import shared_fare_gate
from app.tools.fares.duffel import DuffelClient

v1 = APIRouter(prefix="/v1", dependencies=[Depends(verify_hmac)])
health = APIRouter()

_PICK_ID = re.compile(r"fp_[1-9][0-9]?")  # fp_1..fp_3 main picks, fp_4 and up airport choices (contract 1.19)
_LINK_STATUS = {"OFFER_EXPIRED": 409, "FARE_LINK_RATE_LIMITED": 429, "FARE_LINK_UNAVAILABLE": 503, "NOT_FOUND": 404}


def _json(model: BaseModel, status_code: int = 200) -> JSONResponse:
    return JSONResponse(model.model_dump(mode="json", by_alias=True), status_code=status_code)


def _parse_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise ApiError(404, "NOT_FOUND", "Not found") from None


def _job_or_404(request: Request, job_id: str):
    job = request.app.state.store.get(_parse_uuid(job_id))
    if job is None:
        raise ApiError(404, "NOT_FOUND", "Not found")
    return job


@v1.post("/plans", status_code=202)
async def submit_plan(request: Request) -> JSONResponse:
    raw = await request.body()
    try:
        data: Any = json.loads(raw)
        plan = PlanRequest.model_validate(data)
    except (ValueError, ValidationError) as exc:
        details = details_from_validation_error(exc) if isinstance(exc, ValidationError) else [
            {"field": "", "issue": "body must be valid JSON"}
        ]
        raise ApiError(400, "VALIDATION_ERROR", "Request validation failed", details) from None
    job = request.app.state.runner.submit(plan)
    return _json(job.to_accepted(), 202)


@v1.post("/paste/visa")
async def paste_visa(request: Request) -> JSONResponse:
    """Contract 1.13. What a person pasted from an official page, read for THIS response only: nothing is stored,
    cached or logged, no link is built from the text, and the reviewed data is only read (never changed)."""
    raw = await request.body()
    try:
        if len(raw) > 200_000:
            raise ValueError("too large")
        body = PasteVisaRequest.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:
        details = details_from_validation_error(exc) if isinstance(exc, ValidationError) else [
            {"field": "", "issue": "body must be valid JSON of an allowed size"}
        ]
        raise ApiError(400, "VALIDATION_ERROR", "Request validation failed", details) from None
    res, dst = body.residence.upper(), body.destination.upper()
    r = await run_in_threadpool(extract_pasted, body.text, body.source_url, res, dst)  # never on the event loop
    if not isinstance(r, PastedFacts):
        return _json(PasteVisaResult(status="REJECTED", reason=r.reason))
    return _json(PasteVisaResult(
        status="OK", reason=r.reason, channel=r.channel, providers=list(r.providers), quote=r.quote,
        source_host=r.source_host, residence_matched=r.residence_matched,
        comparison=compare_with_reviewed(r, res, dst, get_kb()),
    ))


@v1.post("/plans/{job_id}/visa/paste")
async def paste_visa_entry(request: Request, job_id: str) -> JSONResponse:
    """Contract 1.14. Official page text a person pasted for one nationality's entry rule; it may change the visa answer
    of THIS plan only (labelled, MEDIUM at most). The text and the link are never stored, cached or logged."""
    job = _job_or_404(request, job_id)
    raw = await request.body()
    try:
        if len(raw) > 200_000:
            raise ValueError("too large")
        body = PasteEntryRequest.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:
        details = details_from_validation_error(exc) if isinstance(exc, ValidationError) else [
            {"field": "", "issue": "body must be valid JSON of an allowed size"}
        ]
        raise ApiError(400, "VALIDATION_ERROR", "Request validation failed", details) from None
    if job.result is None or job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.AWAITING_INPUT):
        raise ApiError(409, "NOT_READY", "Result is not ready yet")
    r = await run_in_threadpool(
        apply_entry_paste, job, body.nationality, body.source_url, body.text,
        official=request.app.state.services.official, settings=request.app.state.settings,
    )
    return _json(r)


@v1.post("/plans/{job_id}/fares/{pick_id}/book-link")
async def fare_book_link(request: Request, job_id: str, pick_id: str) -> JSONResponse:
    """Contract 1.18. A click-time Duffel Links session for one fare pick. The body is exactly {}; the URL goes only to
    this signed caller and is never logged."""
    if not _PICK_ID.fullmatch(pick_id):
        raise ApiError(404, "NOT_FOUND", "Not found")
    job = _job_or_404(request, job_id)
    raw = await request.body()
    try:
        if len(raw) > 1_000:
            raise ValueError("too large")
        FareBookLinkRequest.model_validate(json.loads(raw or b"{}"))
    except (ValueError, ValidationError):
        raise ApiError(422, "VALIDATION_ERROR", "Request validation failed") from None
    state = request.app.state
    settings = state.settings
    if getattr(state, "link_limiter", None) is None:
        state.link_limiter = LinkLimiter(settings.fare_link_max_per_job_per_hour, settings.fare_link_max_per_hour)
    http = state.services.http
    duffel = DuffelClient(http, settings, shared_fare_gate(settings))
    try:
        link = await create_book_link(job, pick_id, duffel=duffel, settings=settings, limiter=state.link_limiter, http=http)
    except FareLinkError as exc:
        raise ApiError(_LINK_STATUS[exc.code], exc.code, "Fare link not available") from None
    return _json(link)


@v1.post("/plans/{job_id}/picks/{pick_id}/replan", status_code=202)
async def replan_pick(request: Request, job_id: str, pick_id: str) -> JSONResponse:
    """Contract 1.21. Use one flight choice of a finished plan: same dates re-prices a stored copy, different dates
    starts a new job on those exact dates. The body is exactly {}; the log line carries a status and the old job id."""
    state = request.app.state
    settings = state.settings
    if not settings.flight_replan_enabled or not _PICK_ID.fullmatch(pick_id):
        raise ApiError(404, "NOT_FOUND", "Not found")
    job = _job_or_404(request, job_id)
    raw = await request.body()
    try:
        if len(raw) > 1_000:
            raise ValueError("too large")
        FlightReplanRequest.model_validate(json.loads(raw or b"{}"))
    except (ValueError, ValidationError):
        raise ApiError(422, "VALIDATION_ERROR", "Request validation failed") from None
    if job.result is None or job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.AWAITING_INPUT):
        raise ApiError(409, "NOT_READY", "Result is not ready yet")
    try:
        choice, dates = fr.resolve(job, pick_id, date.today())
    except fr.ReplanError:
        fr.log_replan("NOT_FOUND", job.job_id)
        raise ApiError(404, "NOT_FOUND", "Not found") from None
    if getattr(state, "replan_limiter", None) is None:
        state.replan_limiter = LinkLimiter(fr.REPLAN_PER_JOB_PER_HOUR, fr.REPLAN_PER_HOUR)
    if not state.replan_limiter.allow(job.job_id):
        fr.log_replan("RATE_LIMITED", job.job_id)
        raise ApiError(429, "RATE_LIMITED", "Too many requests")
    try:
        if dates is None:
            new = await asyncio.wait_for(
                fr.reprice(job, choice, store=state.store, fx=state.services.fx, settings=settings), timeout=20
            )
        else:
            new = fr.start_new_dates(job, choice, dates, runner=state.runner)
    except fr.ReplanError:
        fr.log_replan("NOT_FOUND", job.job_id)
        raise ApiError(404, "NOT_FOUND", "Not found") from None
    except ApiError:
        raise
    except Exception:  # noqa: BLE001 - timeout or a budget failure: nothing is stored, nothing from the plan is logged
        raise ApiError(503, "REPLAN_UNAVAILABLE", "Re-plan is not available right now") from None
    return _json(new.to_accepted(), 202)


@v1.get("/plans/{job_id}")
async def get_status(request: Request, job_id: str) -> JSONResponse:
    return _json(_job_or_404(request, job_id).to_status())


@v1.post("/plans/{job_id}/answer", status_code=202)
async def answer(request: Request, job_id: str) -> JSONResponse:
    """A13 Part 2. Closed choice ids only; first answer wins; nothing from the body is logged."""
    job = _job_or_404(request, job_id)
    raw = await request.body()
    try:
        a = PlanAnswer.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:
        details = details_from_validation_error(exc) if isinstance(exc, ValidationError) else [
            {"field": "", "issue": "body must be valid JSON"}
        ]
        raise ApiError(400, "VALIDATION_ERROR", "Request validation failed", details) from None
    store = request.app.state.store
    if not request.app.state.settings.hitl_enabled or job.status != JobStatus.AWAITING_INPUT or job.question is None:
        raise ApiError(409, "NOT_AWAITING_INPUT", "No question is waiting")
    if job.question.question_id == a.question_id and not store.choice_offered(job, a.choice_id):
        raise ApiError(400, "VALIDATION_ERROR", "Request validation failed", [{"field": "choice_id", "issue": "not offered"}])
    if not store.submit_answer(job, a.question_id, a.choice_id):
        raise ApiError(409, "NOT_AWAITING_INPUT", "No question is waiting")
    return _json(job.to_status(), 202)


@v1.get("/plans/{job_id}/result")
async def get_result(request: Request, job_id: str) -> JSONResponse:
    job = _job_or_404(request, job_id)
    if job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.AWAITING_INPUT):
        raise ApiError(409, "NOT_READY", "Result is not ready yet")
    if job.result is None:
        raise ApiError(404, "NOT_FOUND", "Not found")
    return _json(job.result)


@v1.delete("/plans/{job_id}", status_code=204)
async def delete_plan(request: Request, job_id: str) -> Response:
    job = _job_or_404(request, job_id)
    request.app.state.store.delete(job.job_id)
    return Response(status_code=204)


@v1.get("/capabilities")
async def capabilities(request: Request) -> JSONResponse:
    s = request.app.state.settings
    return _json(
        Capabilities(
            amadeus_enabled=s.amadeus_enabled,
            places_enabled=s.places_enabled,
            web_fetch_enabled=s.web_fetch_enabled,
            hitl_enabled=s.hitl_enabled,
            models={"orchestrator": s.llm_model_planner, "specialist": s.llm_model_specialist, "synthesizer": s.llm_model_synth},
        )
    )


@health.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness plus the state of the optional offline entry-type table (missing is expected until the dataset
    licence is approved; entry rules are then researched on official pages)."""
    return {"status": "ok", "entry_table": entry_table_status()}
