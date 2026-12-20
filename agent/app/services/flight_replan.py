"""Contract 1.21: a flight choice picked on a finished plan makes a new, linked plan; the original never changes.

Same dates: the plan is copied and re-priced by fixed rules (no LLM call, no fare request, no runner).
Different dates: a new job runs on EXACT dates from the pick, with the pick pinned (no fare request, no question).
The one `flight_replan` log line carries a status code and a job id only (never dates, prices, airports or refs)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Protocol

from pydantic import ValidationError

from app.jobs.store import Job, JobStore
from app.models.common import AgentName, AgentStatus, DatesMode, Severity, Warning_
from app.models.request import Dates, PlanRequest
from app.models.sections import BudgetStatus, FlightChoice
from app.orchestration import fallbacks
from app.services.budget import BudgetCalculator
from app.services.flight_figure import CHOSEN_LEAD, best_balance_pick_text, chosen_pick
from app.services.flight_pin import CHOSEN_NEW_DATES_TEXT, CHOSEN_SAME_DATES_TEXT, FLIGHT_CHOSEN, pinned
from app.services.lean_plan import LeanParams
from app.services.visa_checklist import W_FUNDS
from app.services.visa_checklist import apply_budget as apply_visa_budget

if TYPE_CHECKING:
    from app.config import Settings
    from app.services.fx import FxService

logger = logging.getLogger(__name__)

__all__ = [
    "CHOSEN_NEW_DATES_TEXT", "CHOSEN_SAME_DATES_TEXT", "REPLAN_PER_HOUR", "REPLAN_PER_JOB_PER_HOUR", "ReplanError",
    "find_choice", "log_replan", "pick_dates", "replan_request", "reprice", "resolve", "start_new_dates",
]

REPLAN_PER_JOB_PER_HOUR = 10
REPLAN_PER_HOUR = 60
MAX_TRIP_DAYS = 60  # the request rule for EXACT dates

REUSED_MSG = "Reused from the earlier plan"
BUDGET_MSG = "Costs recalculated"
BUDGET_OVER_TEXT = "The estimated in-scope cost exceeds the budget."
OVERVIEW_RULE_TEXT = "The trip overview is rule-based (no AI text)."
FLIGHTS_RULE_TEXT = "The flight explanation is rule-based (no AI text)."
_DROP_CODES = frozenset({
    "BUDGET_OVER", "BUDGET_INCOMPLETE", W_FUNDS, "BUDGET_INTERCITY_MAY_NOT_FIT", "BUDGET_INTERCITY_MISSING",
    "OVERVIEW_RULE_BASED", "FLIGHTS_SUMMARY_RULE_BASED", FLIGHT_CHOSEN,
})
_SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2, Severity.INFO: 3}
_FUNDS_TIP_ID = "g.funds_plan_mismatch"
_LEAD_HEAD = CHOSEN_LEAD.split("{", 1)[0]  # "Your chosen flight: "


class ReplanError(Exception):
    def __init__(self, code: str = "NOT_FOUND") -> None:
        super().__init__(code)
        self.code = code


class RunnerLike(Protocol):
    def submit(self, request: PlanRequest, *, prepare: Callable[[Job], None] | None = None) -> Job: ...


def log_replan(status: str, job_id: object) -> None:
    """The one log line per re-plan request: a status code and a job id only."""
    logger.info("flight_replan", extra={"event": "flight_replan", "status": status, "job_id": str(job_id)})


def find_choice(job: Job, pick_id: str) -> FlightChoice | None:
    """The multi-airport choice with this id on the job's finished result (fare picks are not offered)."""
    flights = job.result.flights if job.result is not None else None
    if flights is None:
        return None
    return next((c for c in flights.flight_choices if c.pick.id == pick_id), None)


def _departure_day(value: str | None) -> date | None:
    """The local departure day of a leg; None unless the value is a full date and time."""
    if not value or len(value) < 16 or value[10] != "T":
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def pick_dates(choice: FlightChoice, today: date) -> tuple[date, date] | None:
    """The trip dates of a pick: the departure day of each leg. None when they cannot make a valid EXACT request."""
    pick = choice.pick
    if pick.inbound is None:
        return None
    start, end = _departure_day(pick.outbound.depart_at_local), _departure_day(pick.inbound.depart_at_local)
    if start is None or end is None or end <= start or start < today or (end - start).days > MAX_TRIP_DAYS:
        return None
    return start, end


def replan_request(req: PlanRequest, start: date, end: date) -> PlanRequest:
    """The old request on EXACT dates from the pick (window fields None, skip dates cleared), re-validated."""
    try:
        dates = Dates(mode=DatesMode.EXACT, start_date=start, end_date=end, skip_dates=[])
        data = req.model_copy(deep=True).model_dump()
        data["dates"] = dates.model_dump()
        return PlanRequest.model_validate(data)
    except (ValidationError, ValueError) as exc:
        raise ReplanError("NOT_FOUND") from exc


def resolve(job: Job, pick_id: str, today: date) -> tuple[FlightChoice, tuple[date, date] | None]:
    """The choice and, for a nearby-dates pick, its dates. Everything unusable is NOT_FOUND (no job is created)."""
    if job.replan_context is None or job.result is None:
        raise ReplanError("NOT_FOUND")
    choice = find_choice(job, pick_id)
    if choice is None:
        raise ReplanError("NOT_FOUND")
    req = job.replan_context[0]
    flights = job.result.flights
    assert flights is not None  # find_choice found a choice in it
    probe = flights.model_copy(update={"chosen_flight_id": pick_id})  # shallow: only the id differs
    if chosen_pick(probe, req.budget.currency) is None:  # the chosen-figure logic would ignore this pick
        raise ReplanError("NOT_FOUND")
    if not choice.dates_differ:
        return choice, None
    dates = pick_dates(choice, today)
    if dates is None:
        raise ReplanError("NOT_FOUND")
    replan_request(req, *dates)  # a request that would not validate is NOT_FOUND before any limiter slot
    return choice, dates


def _strip_lead(text: str | None) -> str:
    """The old summary without a leading chosen-flight sentence (a re-price of a re-priced copy keeps one lead)."""
    text = (text or "").strip()
    if text.startswith(_LEAD_HEAD):
        cut = text.find("). ")
        text = text[cut + 3:] if cut >= 0 else ""
    return text.strip()


async def reprice(old: Job, choice: FlightChoice, *, store: JobStore, fx: FxService, settings: Settings) -> Job:
    """Same dates: a stored, finished copy of the old plan with the choice as the one flight figure, the budget, the
    visa funds note and the overview recalculated by fixed rules. The old job is never changed."""
    if old.replan_context is None or old.result is None or old.result.flights is None:
        raise ReplanError("NOT_FOUND")
    req, brief = deepcopy(old.replan_context)
    new = store.create(req)
    try:
        for name in new.agents:
            msg = BUDGET_MSG if name == AgentName.BUDGET else REUSED_MSG
            store.update_agent(new, name, AgentStatus.SUCCEEDED, msg)
        result = old.result.model_copy(deep=True)
        result.job_id = new.job_id
        result.generated_at = datetime.now(UTC).replace(microsecond=0)
        result.based_on_job_id = old.job_id
        new.based_on_job_id = old.job_id
        flights = result.flights
        assert flights is not None
        flights.chosen_flight_id = choice.pick.id
        lead = best_balance_pick_text(flights, req.budget.currency)
        if "FLIGHTS_SUMMARY_RULE_BASED" in {w.code for w in old.result.overview.warnings}:
            tail = _strip_lead(flights.picks_summary)  # already rule-based text: keep it
        else:  # AI-written text must not carry the rule-based label: rebuild the tail by fixed rules
            from app.agents.flights import _deterministic_summary  # local: agents import services

            tail = _deterministic_summary(flights, with_prices=False) or ""
        flights.picks_summary = f"{lead or ''} {tail}".strip()[:600] or None

        warnings: list[Warning_] = []
        if result.budget is not None:
            calc = BudgetCalculator(fx, lean=LeanParams.from_settings(settings))
            budget, budget_warns = await calc.compute_with_warnings(
                req, brief, visa=result.visa, flights=flights, hotels=result.hotels, itinerary=result.itinerary,
                dining=result.dining, essentials=result.essentials,
            )
            result.budget = budget
            warnings.extend(budget_warns)
            if result.visa is not None:
                visa = result.visa.model_copy(update={"tips": [t for t in result.visa.tips if t.id != _FUNDS_TIP_ID]})
                result.visa, funds_warns = apply_visa_budget(visa, budget)
                warnings.extend(funds_warns)
            if budget.status == BudgetStatus.OVER:
                warnings.append(Warning_(severity=Severity.MEDIUM, code="BUDGET_OVER", message=BUDGET_OVER_TEXT))

        ov = result.overview
        _title, ov.summary = fallbacks.deterministic_overview(req, brief, flights=flights, budget=result.budget)
        ov.highlights = fallbacks.deterministic_highlights(req, brief, flights=flights, budget=result.budget)
        warnings += [
            Warning_(severity=Severity.INFO, code="OVERVIEW_RULE_BASED", message=OVERVIEW_RULE_TEXT),
            Warning_(severity=Severity.INFO, code="FLIGHTS_SUMMARY_RULE_BASED", message=FLIGHTS_RULE_TEXT),
            Warning_(severity=Severity.INFO, code=FLIGHT_CHOSEN, message=CHOSEN_SAME_DATES_TEXT),
        ]
        kept = [w for w in ov.warnings if w.code not in _DROP_CODES]
        ov.warnings = sorted([*kept, *warnings], key=lambda w: _SEVERITY_ORDER[w.severity])

        ids = {p.id for p in flights.fare_picks} | {c.pick.id for c in flights.flight_choices}
        new.fare_offers = {k: v for k, v in old.fare_offers.items() if k in ids}
        store.set_result(new, result, result.status)
        new.replan_context = (req, brief)  # its own copies: a re-plan of this copy works too
    except BaseException:
        store.delete(new.job_id)  # never leave a half-built copy behind
        raise
    log_replan("SAME_DATES", old.job_id)
    return new


def start_new_dates(old: Job, choice: FlightChoice, dates: tuple[date, date], *, runner: RunnerLike) -> Job:
    """Different dates: a new job on EXACT dates from the pick, the pick pinned, no question and no flight scan."""
    if old.replan_context is None:
        raise ReplanError("NOT_FOUND")
    request = replan_request(old.replan_context[0], *dates)
    pin = pinned(choice)
    offer = old.fare_offers.get(choice.pick.id)
    old_id = old.job_id

    def prepare(job: Job) -> None:
        job.based_on_job_id = old_id
        job.pinned_choice = pin
        job.hitl_asked = True  # _hitl_detect returns None in both orchestrators: no question, no flight scan
        if offer is not None:
            job.fare_offers[choice.pick.id] = offer

    new = runner.submit(request, prepare=prepare)
    log_replan("NEW_DATES", old_id)
    return new
