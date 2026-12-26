"""Optional LLM enrichment steps for hybrid mode (A2.2.5 / A2.2.6 / A2.11): the ITINERARY, DINING and HOTELS tabs,
the SYNTH overview text and FLIGHTS_SUMMARY.

Each step is one short single-shot call: no tools, no fetched page text in the prompt, structured output requested
with the step's JSON schema, output validated, URLs and markup stripped, deterministic content kept on any failure.
Steps run in LLM_ENRICH_STEPS order (default ITINERARY, VISA_EXPLAIN, DINING, SYNTH, FLIGHTS_SUMMARY, HOTELS), each only if the
deadline scheduler says it can finish and the LLM phase cutoff has not passed. After LLMUnreachable the remaining
steps are skipped; two invalid outputs in a row skip the remaining tab steps (MODEL_UNRELIABLE).
A validated tab is handed to `on_section` right away so the orchestrator stores it before the next step starts.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP
from enum import StrEnum
from typing import Any, Literal

from app.agents.base import AgentContext
from app.agents.runtime import LLMUnreachable
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import Section, Severity, Warning_
from app.models.request import PlanRequest
from app.models.sections import (
    BudgetSection,
    DiningSection,
    FlightSection,
    HotelSection,
    ItinerarySection,
    PlacesToVisitSection,
    VisaSection,
)
from app.orchestration import fallbacks, lean_text, places, real_places, tabs, visa_explain
from app.orchestration.deadline import DeadlineScheduler, estimate_tokens
from app.orchestration.synthesizer import (
    build_flights_summary_prompt,
    build_overview_prompt,
    cjk_output,
    flights_summary_check,
    flights_summary_payload,
    json_unparseable,
    overview_check,
    synth_payload_compact,
)
from app.services import cost_levels as cl
from app.services import place_match, place_rank, seasonal, transfers
from app.services.cache import ResultCache
from app.services.usage import TokenBudgetExceeded
from app.tools import restaurant_research as rr
from app.tools import veg_candidates, veg_restaurants
from app.tools.nearby_candidates import NearbyOutcome, NearbyResult, find_nearby
from app.tools.place_verify import PlaceVerifier, _Down
from app.tools.veg_candidates import VegWebReason
from app.tools.veg_restaurants import VegOutcome

logger = logging.getLogger(__name__)

_PLACE_CACHE = ResultCache({})  # city boxes only (no traveller data), TTL set by PLACE_VERIFY_CACHE_TTL
MIN_PLACE_BUDGET_S = 15.0


class _UrlCollector:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def add_url(self, url: str | None, title: str | None = None) -> None:
        if url:
            self.urls.append(url)


STEP_SYNTH = "SYNTH"
STEP_FLIGHTS_SUMMARY = "FLIGHTS_SUMMARY"
STEP_VISA_EXPLAIN = visa_explain.STEP_NAME
STEP_ITINERARY = tabs.STEP_ITINERARY
STEP_DINING = tabs.STEP_DINING
STEP_HOTELS = tabs.STEP_HOTELS
TAB_STEPS = tabs.TAB_STEPS
STEP_MENU_READ = "MENU_READ"
STEP_REVIEW_SUMMARY = "REVIEW_SUMMARY"
STEP_LEAN_TEXT = "LEAN_TEXT"
# Default order (config.py): SYNTH after HOTELS so the AI overview sees the final budget; LEAN_TEXT last.
KNOWN_STEPS = (
    STEP_ITINERARY, STEP_VISA_EXPLAIN, STEP_DINING, STEP_FLIGHTS_SUMMARY, STEP_HOTELS, STEP_SYNTH, STEP_MENU_READ,
    STEP_REVIEW_SUMMARY, STEP_LEAN_TEXT,
)
BudgetRefresh = Callable[[], Awaitable[BudgetSection | None]]

CODE_SYNTH_RULE_BASED = "OVERVIEW_RULE_BASED"
CODE_FLIGHTS_RULE_BASED = "FLIGHTS_SUMMARY_RULE_BASED"
CODE_VISA_EXPLAIN_RULE_BASED = "VISA_EXPLAIN_RULE_BASED"
CODE_STEP_SKIPPED = "LLM_STEP_SKIPPED"
CODE_AI_UNAVAILABLE = "AI_SUMMARY_UNAVAILABLE"
CODE_MODEL_UNRELIABLE = "MODEL_UNRELIABLE"
CODE_ITINERARY_PARTIAL = "ITINERARY_PARTIAL_AI"
CODE_MODEL_UNRELIABLE_REASON = "MODEL_UNRELIABLE"  # tab_reasons value for a step skipped because of it

_SKIP_MESSAGES = {
    STEP_SYNTH: "The AI overview was skipped because there was not enough time left; the rule-based overview is shown.",
    STEP_FLIGHTS_SUMMARY: "The AI flight explanation was skipped because there was not enough time left; the rule-based text is shown.",
    STEP_VISA_EXPLAIN: "The AI document-pack summary was skipped because there was not enough time left; the rule-based text is shown.",
    STEP_ITINERARY: "The AI itinerary was skipped because there was not enough time left; the search links are shown.",
    STEP_DINING: "The AI food ideas were skipped because there was not enough time left; the search links are shown.",
    STEP_HOTELS: "The AI area suggestions were skipped because there was not enough time left; the search links are shown.",
    STEP_LEAN_TEXT: "The short AI introduction of the lean plan was skipped because there was not enough time left; the figures are unchanged.",
}
_PLACE_SECTION_LABEL = {STEP_ITINERARY: "the day plan", STEP_DINING: "food ideas", STEP_HOTELS: "stays"}
_MODEL_UNRELIABLE_MESSAGE = (
    "The AI model returned unusable output twice in a row, so the remaining AI-written tabs use search links only."
)

# Fixed texts (A2.11.2). Never built from model output.
_AI_WRITTEN = {
    STEP_ITINERARY: (
        "ITINERARY_AI_WRITTEN",
        "The day-by-day plan was written by an AI model from your dates and preferences. It is not verified: "
        "check opening days, hours, prices and travel times before you go.",
    ),
    STEP_DINING: (
        "DINING_AI_WRITTEN",
        "Food ideas were written by an AI model. They are not verified restaurants: check menus for your diet "
        "and tell staff about allergies.",
    ),
    STEP_HOTELS: (
        "HOTELS_AI_WRITTEN",
        "Area suggestions were written by an AI model. They are not hotel recommendations: compare places and "
        "prices with the search links.",
    ),
}
_AI_WRITTEN[STEP_VISA_EXPLAIN] = (
    "VISA_EXPLAIN_AI_WRITTEN",
    "The document-pack summary was written by an AI model from the checklist facts. It is not verified: "
    "confirm every item on the official source. The consulate decides and nothing here promises a visa.",
)
_RULE_BASED_TAB = {
    STEP_ITINERARY: ("ITINERARY_RULE_BASED", "itinerary"),
    STEP_DINING: ("DINING_RULE_BASED", "food"),
    STEP_HOTELS: ("HOTELS_RULE_BASED", "hotels"),
}

OUTCOME_VALID, OUTCOME_INVALID, OUTCOME_SKIPPED = "valid", "invalid", "skipped"
# A10.3: a well-formed answer that failed a content check (diet, too few days, ungrounded number ...) is REJECTED: the
# rule-based text stays, but it neither counts towards nor resets the unreliable streak. Only parse failures are INVALID.
OUTCOME_REJECTED = "rejected"
OUTCOME_FAILED = "failed"  # a swallowed exception (graph node status only; never counted as invalid)
PARSE_REASONS = frozenset({tabs.R_INVALID_JSON, tabs.R_SHAPE, tabs.R_TOO_LONG, "NOT_JSON"})
UNRELIABLE_AFTER = 2

SectionCallback = Callable[[Section, Any, list[str], Warning_], None]


_VEG_WEB_NONE_TEXT = {
    VegWebReason.NO_TIME: "The vegetarian list from web search could not run this time (not enough time left). Use the search links in the dining tab.",
    VegWebReason.FAILED: "The vegetarian list from web search could not run this time (not enough time left). Use the search links in the dining tab.",
    VegWebReason.SEARCH_UNAVAILABLE: "The vegetarian list from web search could not run this time (the search service did not answer).",
    VegWebReason.NO_OWN_SITE_RESULTS: "Web search found no vegetarian restaurant on its own website this time, only guides and review sites.",
    VegWebReason.NO_MAP_MATCH: "Web search found vegetarian restaurants, but none could be confirmed on OpenStreetMap this time, so none is listed.",
}


def ai_written_warning(step: str) -> Warning_:
    code, msg = _AI_WRITTEN[step]
    return Warning_(severity=Severity.MEDIUM, code=code, message=msg)


class FallbackCode(StrEnum):
    """A12.6. Internal (no contract field): why an AI step fell back to the rule-based text."""

    TIMEOUT = "TIMEOUT"
    NO_TIME = "NO_TIME"
    UNREADABLE = "UNREADABLE"
    FAILED_CHECKS = "FAILED_CHECKS"
    MODEL_UNRELIABLE = "MODEL_UNRELIABLE"
    AI_UNAVAILABLE = "AI_UNAVAILABLE"
    ERROR = "ERROR"
    NOT_RUN = "NOT_RUN"


FALLBACK_STEPS = (STEP_ITINERARY, STEP_DINING, STEP_HOTELS, STEP_SYNTH)
# Fixed user text per cause. NO_TIME, AI_UNAVAILABLE and NOT_RUN have none: the LLM_STEP_SKIPPED / AI_SUMMARY_UNAVAILABLE
# notices already explain them.
_FALLBACK_SUFFIX = {
    FallbackCode.TIMEOUT.value: " Reason: the AI model took too long.",
    FallbackCode.UNREADABLE.value: " Reason: the AI reply could not be read.",
    FallbackCode.FAILED_CHECKS.value: " Reason: the AI text failed our checks.",
    FallbackCode.MODEL_UNRELIABLE.value: " Reason: the AI model gave unusable replies earlier in this plan.",
    FallbackCode.ERROR.value: " Reason: an internal error in the AI step.",
}


def rule_based_warning(step: str, code: str | None = None) -> Warning_:
    wcode, tab = _RULE_BASED_TAB[step]
    suffix = _FALLBACK_SUFFIX.get(code or "", "")
    return Warning_(severity=Severity.INFO, code=wcode, message=f"The {tab} tab shows search links only (no AI text).{suffix}")


@dataclass
class Overview:
    title: str
    summary: str
    highlights: list[str]


@dataclass
class EnrichResult:
    overview: Overview
    warnings: list[Warning_] = field(default_factory=list)
    ai_overview: bool = False
    ai_flights_summary: bool = False
    ai_visa_explain: bool = False
    ai_tabs: set[str] = field(default_factory=set)
    tab_reasons: dict[str, str] = field(default_factory=dict)  # step -> reject reason (enum strings only)
    itinerary_rule_days: list[int] = field(default_factory=list)  # days of a partial AI itinerary that stay rule-based
    model_unreliable: bool = False
    llm_unreachable: bool = False
    steps_run: list[str] = field(default_factory=list)
    steps_skipped: list[str] = field(default_factory=list)
    budget: BudgetSection | None = None  # the final budget (refreshed after the tab steps), A7.12
    ai_lean_text: bool = False
    fallback: dict[str, tuple[str, str]] = field(default_factory=dict)  # A12.6: step -> (code, closed detail)
    places_to_visit: PlacesToVisitSection | None = None  # 1.23: Google top attractions and hidden gems, never LLM text



def _note_into(fallback: dict[str, tuple[str, str]], step: str, code: FallbackCode, detail: str) -> None:
    """First record wins (A12.6). The detail is a closed value (a reason enum or an exception class name)."""
    if step in FALLBACK_STEPS and step not in fallback:
        fallback[step] = (code.value, detail)


@dataclass
class EnrichRun:
    """Run-scoped objects of one enrichment pass (A13.P1.3). Lives in memory only (and in the graph run context, never
    in serialisable graph state); `control()` is the control-only view the pure gate reads."""

    req: PlanRequest
    brief: TripBrief
    sections: dict[Section, object]
    job_warnings: list[Warning_]
    on_section: SectionCallback | None
    usd_per_unit: float | None
    mode_allows_llm: bool
    res: EnrichResult
    queue: list[str]
    flights: FlightSection | None
    has_flights_text: bool
    has_visa_docs: bool
    enabled_tabs: list[str]
    invalid_streak: int = 0
    deep_done: bool = False

    def control(self, *, has_lean_plan: bool = False) -> dict[str, Any]:
        return {
            "enrich_queue": list(self.queue),
            "llm_unreachable": self.res.llm_unreachable,
            "model_unreliable": self.res.model_unreliable,
            "steps_skipped": list(self.res.steps_skipped),
            "tab_reasons": dict(self.res.tab_reasons),
            "fallback": {k: (v[0], v[1]) for k, v in self.res.fallback.items()},
            "deep_done": self.deep_done,
            "has_lean_plan": has_lean_plan,
        }


@dataclass
class GateDecision:
    step: str | None  # the step to run (kind "llm"), the dining-depth trigger step (kind "deep"), or None (kind "done")
    kind: Literal["llm", "deep", "done"]
    queue: list[str]  # steps still queued after this decision
    steps_skipped: list[str]
    tab_reasons: dict[str, str]
    fallback: dict[str, tuple[str, str]]
    deep_done: bool


def next_enrich_step(
    state: Mapping[str, Any],
    past_cutoff: Callable[[], bool],
    *,
    enabled_tabs: Collection[str],
    has_flights_text: bool,
    has_visa_docs: bool,
) -> GateDecision:
    """The gate of the enrichment loop as a function of control data only (enums, booleans, step names). It pops the
    queue head and applies the eleven rules in the order the inline loop used (A13.P1.3). Inputs are not modified."""
    queue = list(state["enrich_queue"])
    skipped = list(state["steps_skipped"])
    reasons = dict(state["tab_reasons"])
    fallback = {k: (v[0], v[1]) for k, v in dict(state.get("fallback") or {}).items()}
    deep_done = bool(state.get("deep_done", False))
    unreachable = bool(state["llm_unreachable"])
    unreliable = bool(state["model_unreliable"])
    has_lean_plan = bool(state.get("has_lean_plan", False))
    while queue:
        step = queue.pop(0)
        if step not in KNOWN_STEPS:
            logger.info("enrich_step_unknown", extra={"event": "enrich_step_unknown"})
            continue
        if step in (STEP_MENU_READ, STEP_REVIEW_SUMMARY):
            # dining depth: one stage serves both steps (network once, then the capped LLM calls)
            if not deep_done and not unreachable and not unreliable:
                return GateDecision(step, "deep", queue, skipped, reasons, fallback, True)
            continue
        is_tab = step in TAB_STEPS
        if is_tab and step not in enabled_tabs:
            continue  # the user did not ask for this section
        if unreachable:
            skipped.append(step)
            _note_into(fallback, step, FallbackCode.AI_UNAVAILABLE, "UNREACHABLE")
            continue
        if step == STEP_FLIGHTS_SUMMARY and not has_flights_text:
            continue  # nothing to explain
        if step == STEP_VISA_EXPLAIN and not has_visa_docs:
            continue  # nothing to explain (no checklist items)
        if step == STEP_VISA_EXPLAIN and unreliable:
            continue
        if step == STEP_LEAN_TEXT and (not has_lean_plan or unreliable):
            continue  # nothing to introduce
        if is_tab and unreliable:
            reasons[step] = CODE_MODEL_UNRELIABLE_REASON
            _note_into(fallback, step, FallbackCode.MODEL_UNRELIABLE, "MODEL_UNRELIABLE")
            continue
        if past_cutoff():
            logger.info("llm_step_skipped", extra={"event": "llm_step_skipped", "step": step, "reason": "phase_cutoff"})
            skipped.append(step)
            _note_into(fallback, step, FallbackCode.NO_TIME, "PHASE_CUTOFF")
            continue
        return GateDecision(step, "llm", queue, skipped, reasons, fallback, deep_done)
    return GateDecision(None, "done", queue, skipped, reasons, fallback, deep_done)


class Enricher:
    def __init__(self, ctx: AgentContext, scheduler: DeadlineScheduler) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self.sched = scheduler
        self._last_usage: tuple[int, int, float] = (0, 0, 0.0)  # input tokens, output tokens, seconds of the last call
        self._last_model: str | None = None  # model tag of the last finished call (control data; scheduler key only when routed)
        self._place_spent = 0.0  # seconds of PLACE_VERIFY_DEADLINE_S used so far (shared by the three tabs)
        self._places_used = 0
        self._place_unavailable: set[str] = set()  # steps whose places were ALL unchecked (per section, A7.8-1)
        self._budget: BudgetSection | None = None
        self._refresh: BudgetRefresh | None = None
        self._nearby = NearbyResult()
        self._tags: list[str] = []
        self._synth_seen: tuple[str | None, str] | None = None
        self._city_centers: dict[str, tuple[float, float]] = {}
        self._diets: list[str] = []
        self._fx: Any = None
        self._deep_partial = False
        self._veg_done = False
        self.real_places: list[real_places.CityResults] = []  # Google results of this job, for the dining and itinerary steps
        self._level = "MID"  # budget_level enum of this job (A9.5 stars check)
        self._moved = 0  # A9.3: suggestions moved to another stay city of the trip (counts only)
        self._dropped_wrong_city = 0
        self._osm_down: set[str] = set()  # A9.1: which OSM-backed parts could not run ("day trips", ...)
        self._extra_warnings: list[Warning_] = []
        # A10.7: curated seasonal rows matched to this trip, each with its geocoded point (None = not looked up)
        self._seasonal_found: list[tuple[seasonal.SeasonalMatch, tuple[float, float] | None]] = []
        self._seasonal_centers: dict[str, tuple[float, float]] = {}
        self._urls_seasonal: list[str] = []
        self._seasonal_geo: dict[str, str] = {}  # A11.2a: row id -> HIT | MISS | CAP | NO_TIME | DOWN | OFF
        self._seasonal_outcome: dict[str, str] = {}  # A11.2a: row id -> DAYTRIP_QUEUED (placement outcomes come later)
        self._seasonal_trips: list[tuple[seasonal.SeasonalRow, str]] = []  # (row, stay city key) of day-trip candidates added
        self._invalid_reason: dict[str, str] = {}  # enum reason of the last INVALID outcome per step (log only)

    @staticmethod
    def _note_fallback(res: EnrichResult, step: str, code: FallbackCode, detail: str) -> None:
        """First record wins. The detail is a closed value (a reason enum or an exception class name), never model text."""
        _note_into(res.fallback, step, code, detail)

    def _past_cutoff(self) -> bool:
        """No new LLM step starts after LLM_PHASE_CUTOFF_S of job time, whatever the estimate says."""
        elapsed = self.settings.job_timeout_seconds - self.sched.remaining()
        return elapsed >= self.settings.llm_phase_cutoff_s

    @property
    def last_model(self) -> str | None:
        """Model tag of the previous LLM call (the graph projects it as control data)."""
        return self.sched.last_model or self._last_model

    # ------------------------------------------------------------------ composable pieces (also called by the graph)
    def begin(
        self,
        req: PlanRequest,
        brief: TripBrief,
        sections: dict[Section, object],
        budget: BudgetSection | None,
        overview: Overview,
        job_warnings: list[Warning_],
        *,
        mode_allows_llm: bool = True,
        on_section: SectionCallback | None = None,
        usd_per_unit: float | None = None,
        fx: Any = None,
        refresh_budget: BudgetRefresh | None = None,
    ) -> EnrichRun:
        """No I/O. Sets the job-scoped fields of this Enricher and returns the run holder."""
        res = EnrichResult(overview=overview)
        self._diets = [t.value for t in req.dietary.tags]
        self._fx = fx
        self._budget = budget
        self._refresh = refresh_budget
        res.budget = budget
        flights = sections.get(Section.FLIGHTS)
        flights = flights if isinstance(flights, FlightSection) else None
        visa0 = sections.get(Section.VISA)
        wanted = req.options.sections
        return EnrichRun(
            req=req,
            brief=brief,
            sections=sections,
            job_warnings=job_warnings,
            on_section=on_section,
            usd_per_unit=usd_per_unit,
            mode_allows_llm=mode_allows_llm,
            res=res,
            queue=list(self.settings.enrich_steps) if mode_allows_llm else [],
            flights=flights,
            has_flights_text=flights is not None and bool(flights.picks_summary),
            has_visa_docs=Section.VISA in wanted and isinstance(visa0, VisaSection) and bool(visa0.documents),
            enabled_tabs=[
                s for s in self.settings.enrich_steps
                if s in TAB_STEPS and tabs.SECTION_FOR_STEP[s] in wanted
                and not (s == STEP_HOTELS and req.preferences.accommodation.arranged)  # A14.5.2: skipped, not failed
            ],
        )

    async def prepare(self, run: EnrichRun) -> None:
        """Pre stage (runs even when the LLM is off): nearby day-trip candidates and curated seasonal rows."""
        await self._find_nearby(run.req, run.brief)
        await self._seasonal(run.req, run.brief)

    def route(self, run: EnrichRun) -> GateDecision:
        """Pop queued steps until one may run now (the pure `next_enrich_step` rules); the decision is applied to `run`."""
        decision = next_enrich_step(
            run.control(has_lean_plan=self._budget is not None and self._budget.lean_plan is not None),
            self._past_cutoff,
            enabled_tabs=run.enabled_tabs,
            has_flights_text=run.has_flights_text,
            has_visa_docs=run.has_visa_docs,
        )
        self.apply_decision(run, decision)
        return decision

    @staticmethod
    def apply_decision(run: EnrichRun, decision: GateDecision) -> None:
        """Write a gate decision back into the run (the graph's gate node decides from state, then calls this)."""
        run.queue = list(decision.queue)
        run.res.steps_skipped[:] = decision.steps_skipped
        run.res.tab_reasons.clear()
        run.res.tab_reasons.update(decision.tab_reasons)
        run.res.fallback.clear()
        run.res.fallback.update(decision.fallback)
        run.deep_done = decision.deep_done

    async def run_deep(self, run: EnrichRun) -> None:
        """The dining-depth stage: map-based vegetarian list, menus and review points, dining order."""
        await self._veg_osm(run.req, run.brief, run.sections, run.res, run.on_section)
        await self._dining_deep(run.req, run.brief, run.sections, run.res, run.on_section)
        self._order_dining(run.sections, run.res, run.on_section)

    async def run_step(self, run: EnrichRun, step: str) -> str:
        """Run one routed step. Returns valid / invalid / rejected / skipped, or `failed` after a swallowed error."""
        req, brief, sections, res = run.req, run.brief, run.sections, run.res
        is_tab = step in TAB_STEPS
        outcome = OUTCOME_SKIPPED
        try:
            if step == STEP_SYNTH:
                outcome = await self._synth(req, brief, sections, self._budget, run.job_warnings, res)
            elif step == STEP_LEAN_TEXT:
                outcome = await self._lean_text(req, brief, res)
            elif step == STEP_FLIGHTS_SUMMARY:
                assert run.flights is not None
                outcome = await self._flights_summary(req, run.flights, res)
            elif step == STEP_VISA_EXPLAIN:
                outcome = await self._visa_explain(req, sections, run.job_warnings, res, run.on_section)
            else:
                outcome = await self._tab(step, req, brief, sections, res, run.on_section, run.usd_per_unit)
        except LLMUnreachable:
            res.llm_unreachable = True
            logger.warning("llm_unreachable", extra={"event": "llm_unreachable", "step": step})
            self._note_fallback(res, step, FallbackCode.AI_UNAVAILABLE, "UNREACHABLE")
            return OUTCOME_FAILED
        except (TimeoutError, TokenBudgetExceeded) as exc:
            logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": "limit"})
            if is_tab:
                res.tab_reasons[step] = "TIMEOUT"
            self._note_fallback(
                res, step, FallbackCode.TIMEOUT, "TOKEN_BUDGET" if isinstance(exc, TokenBudgetExceeded) else "TIMEOUT"
            )
            return OUTCOME_FAILED  # a timeout is not an invalid output: it does not count towards MODEL_UNRELIABLE
        except Exception as exc:  # noqa: BLE001 - any LLM failure keeps the rule-based text
            logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": type(exc).__name__})
            self._note_fallback(res, step, FallbackCode.ERROR, type(exc).__name__)
            return OUTCOME_FAILED
        if outcome == OUTCOME_SKIPPED:
            res.steps_skipped.append(step)
            self._note_fallback(res, step, FallbackCode.NO_TIME, res.tab_reasons.get(step) or "SCHEDULER")
        elif outcome == OUTCOME_VALID:
            run.invalid_streak = 0
        elif outcome in (OUTCOME_INVALID, OUTCOME_REJECTED):
            self._note_fallback(
                res, step,
                FallbackCode.UNREADABLE if outcome == OUTCOME_INVALID else FallbackCode.FAILED_CHECKS,
                res.tab_reasons.get(step) or self._invalid_reason.get(step) or "UNKNOWN",
            )
        if outcome == OUTCOME_INVALID:
            run.invalid_streak += 1
            if run.invalid_streak >= UNRELIABLE_AFTER:
                res.model_unreliable = True
                last_reason = res.tab_reasons.get(step) or self._invalid_reason.get(step) or "NOT_JSON"
                logger.warning(
                    "model_unreliable", extra={"event": "model_unreliable", "step": step, "reason": last_reason}
                )
        # OUTCOME_REJECTED: neither increments nor resets the streak (A10.3)
        return outcome

    async def finalize(self, run: EnrichRun) -> EnrichResult:
        """The post stage: fallback back-fill and log lines, dining order, meals, nearby, itinerary finalisation, final
        budget, overview title and every warning."""
        req, brief, sections, res, on_section = run.req, run.brief, run.sections, run.res, run.on_section
        mode_allows_llm, enabled_tabs = run.mode_allows_llm, run.enabled_tabs
        has_visa_docs, has_flights_text = run.has_visa_docs, run.has_flights_text

        for step in FALLBACK_STEPS:  # A12.6: a wanted AI step that neither ran nor recorded a cause
            wanted_step = (step in enabled_tabs) if step in TAB_STEPS else (step in self.settings.enrich_steps)
            is_ai = res.ai_overview if step == STEP_SYNTH else step in res.ai_tabs
            if wanted_step and not is_ai and step not in res.fallback:
                self._note_fallback(res, step, FallbackCode.NOT_RUN, "NOT_REACHED" if mode_allows_llm else "RULES_MODE")
        for step, (fcode, detail) in res.fallback.items():
            logger.info(
                "ai_fallback step=%s code=%s detail=%s", step, fcode, detail, extra={"event": "ai_fallback", "step": step, "reason": fcode}
            )
        await self._veg_osm(req, brief, sections, res, on_section)  # no-op when it already ran (or is disabled)
        await self._real_places(req, brief, sections, res, on_section)
        self._order_dining(sections, res, on_section)
        if mode_allows_llm:
            self._place_meals(req, sections, res, on_section)
        await self._l0_nearby(req, brief, sections, res, on_section)
        await self._finalize_itinerary(req, brief, sections, res, on_section)
        res.budget = self._budget
        self._finalize_overview(req, brief, sections, res)
        w = res.warnings
        for step_ in (STEP_ITINERARY, STEP_DINING, STEP_HOTELS):
            if step_ in self._place_unavailable:
                w.append(Warning_(
                    severity=Severity.INFO, code=f"PLACE_VERIFY_UNAVAILABLE_{step_}",
                    message=f"Places for {_PLACE_SECTION_LABEL[step_]} could not be checked against OpenStreetMap this time, "
                    "so they keep the 'AI-suggested, may not exist, verify' label. Check them with the search links.",
                ))
        w.extend(self._extra_warnings)
        w.extend(self.osm_and_wrong_city_warnings())
        if self._deep_partial:
            w.append(Warning_(
                severity=Severity.INFO, code="DINING_DEEP_PARTIAL",
                message="Menus and review summaries were researched for only some restaurants (time or call limits); "
                "the others show review links only.",
            ))
        for step in res.steps_skipped:
            if not res.llm_unreachable:
                w.append(Warning_(severity=Severity.INFO, code=CODE_STEP_SKIPPED, message=_SKIP_MESSAGES[step]))
        if res.llm_unreachable:
            w.append(
                Warning_(
                    severity=Severity.INFO,
                    code=CODE_AI_UNAVAILABLE,
                    message="The AI summary is unavailable right now. All sections were built from rules and "
                    "official links; verify details at the official sources.",
                )
            )
        if res.model_unreliable and CODE_MODEL_UNRELIABLE_REASON in res.tab_reasons.values():
            w.append(Warning_(severity=Severity.INFO, code=CODE_MODEL_UNRELIABLE, message=_MODEL_UNRELIABLE_MESSAGE))
        for step in enabled_tabs:
            w.append(ai_written_warning(step) if step in res.ai_tabs else rule_based_warning(step, _fb(res, step)))
            if step == STEP_ITINERARY and step in res.ai_tabs and res.itinerary_rule_days:
                days = ", ".join(str(d) for d in res.itinerary_rule_days)
                w.append(
                    Warning_(
                        severity=Severity.MEDIUM,
                        code=CODE_ITINERARY_PARTIAL,
                        message=f"Some days of the itinerary are rule-based search links, not AI-written (day {days}).",
                    )
                )
        if has_visa_docs and STEP_VISA_EXPLAIN in self.settings.enrich_steps:
            if res.ai_visa_explain:
                w.append(ai_written_warning(STEP_VISA_EXPLAIN))
            else:
                w.append(
                    Warning_(
                        severity=Severity.INFO, code=CODE_VISA_EXPLAIN_RULE_BASED,
                        message="The document-pack summary is rule-based (no AI text).",
                    )
                )
        if not res.ai_overview:
            w.append(
                Warning_(
                    severity=Severity.INFO, code=CODE_SYNTH_RULE_BASED,
                    message="The trip overview is rule-based (no AI text)." + _FALLBACK_SUFFIX.get(_fb(res, STEP_SYNTH) or "", ""),
                )
            )
        if has_flights_text and not res.ai_flights_summary:
            w.append(
                Warning_(severity=Severity.INFO, code=CODE_FLIGHTS_RULE_BASED, message="The flight explanation is rule-based (no AI text).")
            )
        return res

    async def run(
        self,
        req: PlanRequest,
        brief: TripBrief,
        sections: dict[Section, object],
        budget: BudgetSection | None,
        overview: Overview,
        job_warnings: list[Warning_],
        *,
        mode_allows_llm: bool = True,
        on_section: SectionCallback | None = None,
        usd_per_unit: float | None = None,
        fx: Any = None,
        refresh_budget: BudgetRefresh | None = None,
    ) -> EnrichResult:
        """`sections` is updated in place with every validated tab. `on_section(section, model, urls, warning)` is
        called right after a tab validates (before the next step) so the caller can persist it.
        `usd_per_unit` (USD per 1 unit of the budget currency) only feeds the budget_level enum sent to the model.
        Composes begin / prepare / route / run_step / run_deep / finalize, the same pieces the LangGraph nodes call."""
        run = self.begin(
            req, brief, sections, budget, overview, job_warnings,
            mode_allows_llm=mode_allows_llm, on_section=on_section, usd_per_unit=usd_per_unit,
            fx=fx, refresh_budget=refresh_budget,
        )
        await self.prepare(run)
        if mode_allows_llm:
            while True:
                d = self.route(run)
                if d.kind == "done":
                    break
                if d.kind == "deep":
                    await self.run_deep(run)
                else:
                    assert d.step is not None
                    await self.run_step(run, d.step)
        return await self.finalize(run)



    # ------------------------------------------------------------------ steps
    async def _call(
        self,
        step: str,
        system: str,
        user: str,
        max_tokens: int,
        *,
        schema: dict[str, Any] | None = None,
    ) -> str | None:
        """Deadline check, one call, EWMA update. Returns None if the step was skipped.
        The model comes from the router (task = step name): the first available rung of the step's ladder; with the
        default config that is `LLM_MODEL_SYNTH`, as before routing existed."""
        router = self.ctx.router
        await router.refresh_if_due()
        prompt_tokens = estimate_tokens(system) + estimate_tokens(user)
        sm = router.sched_model(step)  # None with the default single-model config: the legacy scheduler path
        decision = self.sched.decide(prompt_tokens, max_tokens) if sm is None else self.sched.decide(prompt_tokens, max_tokens, sm)
        if not decision.run:
            logger.info(
                "llm_step_skipped",
                extra={"event": "llm_step_skipped", "step": step, "estimate_s": round(decision.estimate_s), "remaining_s": round(decision.remaining_s)},
            )
            return None
        trace = RunTrace()
        started = time.monotonic()
        timeout = max(1.0, min(self.sched.budget_s(), 2 * decision.estimate_s + 15.0, self.settings.llm_timeout_s))
        used: list[str] = []

        async def attempt(model: str) -> str:
            used.append(model)
            return await self.ctx.runtime.complete_text(
                model=model,
                system=system,
                user_content=user,
                max_tokens=max_tokens,
                trace=trace,
                json_schema=schema,
                schema_name=step.lower(),
            )

        text = await asyncio.wait_for(router.call(step, attempt), timeout)
        secs = time.monotonic() - started
        self._last_model = used[-1] if used else self._last_model
        self.sched.observe(
            trace.input_tokens or prompt_tokens, trace.output_tokens, secs, (used[-1] if used else None) if sm is not None else None
        )
        self._last_usage = (trace.input_tokens or prompt_tokens, trace.output_tokens, secs)
        return text

    async def _tab(
        self,
        step: str,
        req: PlanRequest,
        brief: TripBrief,
        sections: dict[Section, object],
        res: EnrichResult,
        on_section: SectionCallback | None,
        usd_per_unit: float | None,
    ) -> str:
        official = self.ctx.official
        section = tabs.SECTION_FOR_STEP[step]
        base = sections.get(section)
        if base is None:
            base = fallbacks.section_fallback(section, req, brief, official)
        flights = sections.get(Section.FLIGHTS)
        level = tabs.budget_level(
            req, brief, usd_per_unit, flights=flights if isinstance(flights, FlightSection) else None
        )
        self._level = str(level)
        if step == STEP_ITINERARY:
            iplan = tabs.itinerary_plan(req, brief, self.settings, level, nearby=self._nearby.by_city)
            return await self._itinerary_chunked(
                iplan, base if isinstance(base, ItinerarySection) else None, sections, res, on_section, req, brief
            )
        plan: tabs.ItineraryPlan | tabs.DiningPlan | tabs.HotelsPlan
        if step == STEP_ITINERARY:
            plan = tabs.itinerary_plan(req, brief, self.settings, level, nearby=self._nearby.by_city)
        elif step == STEP_DINING:
            plan = tabs.dining_plan(req, brief, self.settings, level)
        else:
            plan = tabs.hotels_plan(req, brief, self.settings, level)
        system, user = tabs.build_prompt(step, plan)
        named = bool(getattr(plan, "named", False))
        text = await self._call(step, system, user, plan.max_tokens, schema=tabs.schema_for(step, named))
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(step)
        if step == STEP_ITINERARY:
            assert isinstance(plan, tabs.ItineraryPlan)
            result = tabs.validate_itinerary(text, plan, official, base if isinstance(base, ItinerarySection) else None)
        elif step == STEP_DINING:
            assert isinstance(plan, tabs.DiningPlan)
            result = tabs.validate_dining(text, plan, official, base if isinstance(base, DiningSection) else None)
        else:
            assert isinstance(plan, tabs.HotelsPlan)
            result = tabs.validate_hotels(text, plan, official, base if isinstance(base, HotelSection) else None)
        tin, tout, secs = self._last_usage
        # Never log prompt or output text: only the step, the verdict, counts, an enum reason, tokens and seconds.
        logger.info(
            "tab_generated",
            extra={
                "event": "tab_generated",
                "step": step,
                "ok": result.ok,
                "items_kept": result.kept,
                "items_dropped": result.dropped,
                "reason": result.reason,
                "input_tokens": tin,
                "output_tokens": tout,
                "seconds": round(secs, 1),
            },
        )
        if not result.ok:
            res.tab_reasons[step] = result.reason
            return OUTCOME_INVALID if result.reason in PARSE_REASONS else OUTCOME_REJECTED
        urls = list(result.urls)
        if isinstance(result.section, DiningSection) and named:
            for r_ in result.section.restaurants:  # deep links to review platforms (never fetched), name + city only
                if r_.ai_generated:
                    r_.review_links = rr.review_links(r_.name, r_.city, self.ctx.official)
                    urls.extend(ln.url for ln in r_.review_links)
        await self._verify_places(step, result.section, req, brief, named, urls)
        sections[section] = result.section
        res.ai_tabs.add(step)
        if on_section is not None:
            on_section(section, result.section, urls, ai_written_warning(step))
        await self._refresh_budget(res)
        return OUTCOME_VALID

    async def _itinerary_chunked(
        self,
        plan: tabs.ItineraryPlan,
        base: ItinerarySection | None,
        sections: dict[Section, object],
        res: EnrichResult,
        on_section: SectionCallback | None,
        req: PlanRequest,
        brief: TripBrief,
    ) -> str:
        """ITINERARY in sequential short calls of at most ITINERARY_CHUNK_DAYS days. Valid chunks are kept, days of
        failed or skipped chunks get the rule-based day; the section is published once at the end. The whole step is
        one outcome (valid / invalid / skipped) for MODEL_UNRELIABLE, however many chunks failed."""
        official = self.ctx.official
        step = STEP_ITINERARY
        chunks = tabs.itinerary_chunks(plan, self.settings)
        ai_days: dict[int, Any] = {}
        urls: list[str] = []
        kept = dropped = 0
        themes: list[tuple[int, str]] = []
        used = tabs.UsedPlaces()
        reasons: list[str] = []
        timeouts = ran = 0
        tin_sum = tout_sum = 0
        secs_sum = 0.0
        queue = [list(c) for c in chunks]
        shrunk = stopped_for_time = False  # A11.4: one retry with one-day chunks when the scheduler refuses a chunk
        idx = -1
        while queue:
            days = queue.pop(0)
            idx += 1
            if idx > 0 and self._past_cutoff():
                logger.info("llm_step_skipped", extra={"event": "llm_step_skipped", "step": step, "reason": "phase_cutoff", "chunk": idx + 1})
                stopped_for_time = True
                break
            system, user = tabs.build_itinerary_chunk_prompt(plan, days, tabs.themes_summary(themes), earlier_places=used.earlier_text())
            max_tokens = tabs.chunk_max_tokens(plan, days, self.settings)
            schema = tabs.itinerary_chunk_schema(len(days), tabs.chunk_max_items(plan))
            try:
                text = await self._call(step, system, user, max_tokens, schema=schema)
            except LLMUnreachable:
                res.llm_unreachable = True
                logger.warning("llm_unreachable", extra={"event": "llm_unreachable", "step": step, "chunk": idx + 1})
                break
            except TokenBudgetExceeded:
                logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": "limit", "chunk": idx + 1})
                timeouts += 1
                stopped_for_time = True
                break
            except TimeoutError:
                logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": "limit", "chunk": idx + 1})
                timeouts += 1
                continue
            if text is None:
                if not shrunk and len(days) > 1:
                    shrunk = True
                    queue = [[d] for d in days] + [[d] for c in queue for d in c]
                    logger.info("llm_chunk_shrunk chunk=%d days=1", idx + 1)
                    idx -= 1  # the first one-day chunk takes this chunk's place
                    continue
                stopped_for_time = True
                break  # the scheduler says no: start no new chunk
            ran += 1
            if step not in res.steps_run:
                res.steps_run.append(step)
            p = tabs.parse_itinerary_days(text, plan, official, set(days), tabs.chunk_max_items(plan), used)
            tin, tout, secs = self._last_usage
            tin_sum, tout_sum, secs_sum = tin_sum + tin, tout_sum + tout, secs_sum + secs
            logger.info(
                "tab_chunk_generated",
                extra={
                    "event": "tab_chunk_generated",
                    "step": step,
                    "chunk": idx + 1,
                    "chunks": len(chunks),
                    "ok": bool(p.days),
                    "items_kept": p.kept,
                    "items_dropped": p.dropped,
                    "reason": p.reason if p.reason != tabs.R_OK else (tabs.R_NO_ITEMS if not p.days else tabs.R_OK),
                    "input_tokens": tin,
                    "output_tokens": tout,
                    "seconds": round(secs, 1),
                },
            )
            if not p.days:
                reasons.append(p.reason if p.reason != tabs.R_OK else tabs.R_NO_ITEMS)
                dropped += p.dropped
                continue  # an invalid chunk does not abort the rest
            ai_days.update(p.days)
            urls.extend(p.urls)
            kept += p.kept
            dropped += p.dropped
            themes.extend((d, day.theme) for d, day in sorted(p.days.items()) if day.theme)
        # A11.4: only when the step stopped for time and no chunk was invalid, any AI day is published (the rest stay rule-based)
        min_present = 0.0 if stopped_for_time and not reasons and ai_days else tabs.MIN_DAYS_PRESENT
        result = tabs.assemble_itinerary(
            plan, ai_days, official, base, urls=urls, kept=kept, dropped=dropped, min_present=min_present
        )
        logger.info(
            "tab_generated",
            extra={
                "event": "tab_generated",
                "step": step,
                "ok": result.ok,
                "items_kept": result.kept,
                "items_dropped": result.dropped,
                "reason": result.reason,
                "chunks_ok": len({(d - 1) // max(1, self.settings.itinerary_chunk_days) for d in ai_days}),
                "chunks": len(chunks),
                "input_tokens": tin_sum,
                "output_tokens": tout_sum,
                "seconds": round(secs_sum, 1),
            },
        )
        if not result.ok:
            if ran == 0:
                if timeouts and not res.llm_unreachable:
                    raise TimeoutError  # one TIMEOUT outcome; not an invalid output
                return OUTCOME_SKIPPED
            if reasons:
                res.tab_reasons[step] = reasons[-1]
                # one step = one outcome, however many chunks failed; REJECTED unless every failure was a parse failure
                return OUTCOME_INVALID if all(r in PARSE_REASONS for r in reasons) else OUTCOME_REJECTED
            res.tab_reasons[step] = result.reason  # valid chunks but too few: time ran out, not a model fault
            return OUTCOME_SKIPPED
        assert isinstance(result.section, ItinerarySection)
        res.itinerary_rule_days = [d.day for d in plan.days if d.day not in ai_days and d.kind != "SKIP"]
        urls2 = list(result.urls)
        await self._verify_places(step, result.section, req, brief, True, urls2)
        sections[Section.ITINERARY] = result.section
        res.ai_tabs.add(step)
        if on_section is not None:
            on_section(Section.ITINERARY, result.section, urls2, ai_written_warning(step))
        await self._refresh_budget(res)
        return OUTCOME_VALID

    # ------------------------------------------------------------------ place verification (A6.5), no LLM
    async def _verify_places(
        self, step: str, model: Any, req: PlanRequest, brief: TripBrief, named: bool, urls: list[str]
    ) -> None:
        """Look the AI-written places up on OpenStreetMap / their own site before the tab is published. NOT_FOUND places
        are kept and flagged; nothing is removed. Never raises; skipped when disabled or when too little time is left."""
        s = self.settings
        if not s.place_verify_enabled or step not in TAB_STEPS:
            return
        dest = req.destination.country
        if isinstance(model, ItinerarySection):
            places.mark_districts(model)
            qs = places.itinerary_queries(model, brief, dest)
        elif isinstance(model, DiningSection):
            qs = places.dining_queries(model, brief, dest, named)
        elif isinstance(model, HotelSection):
            places.mark_districts(model)
            qs = places.hotel_queries(model, brief, dest, named)
        else:
            return
        # A9.4: a per-section time cap and place-count share, so a long itinerary check cannot starve the hotels
        section_s = {STEP_ITINERARY: s.place_verify_itinerary_s, STEP_DINING: s.place_verify_dining_s, STEP_HOTELS: s.place_verify_hotels_s}[step]
        share = {STEP_ITINERARY: 0.6, STEP_DINING: 0.2, STEP_HOTELS: 0.2}[step]
        total_left = s.place_verify_deadline_s - self._place_spent
        allowance = min(section_s, total_left, self.sched.budget_s() - MIN_PLACE_BUDGET_S)
        if not qs or allowance < 3:
            return
        section_max = min(s.place_verify_max_places - self._places_used, math.ceil(share * s.place_verify_max_places))
        collector = _UrlCollector()
        started = time.monotonic()
        others: list[tuple[str, str]] = []
        for st in brief.city_plan:
            if (st.city, st.country) not in others:
                others.append((st.city, st.country))
        v: PlaceVerifier | None = None
        try:
            eff = s.model_copy(update={
                "place_verify_deadline_s": allowance,
                "place_verify_max_places": max(0, section_max),
            })
            v = PlaceVerifier(self.ctx.web, eff, self.ctx.official, trace=collector, cache=_PLACE_CACHE)
            results = await v.verify(qs, others)
        except Exception as exc:  # noqa: BLE001 - verification is best effort; the AI labels stay
            logger.info("place_verify_failed", extra={"event": "place_verify_failed", "reason": type(exc).__name__})
            if v is not None and v.overpass_down:
                self._osm_down.add("place checks")
            return
        self._place_spent += time.monotonic() - started
        self._places_used += len(results)
        if v.overpass_down:
            self._osm_down.add("place checks")
        for (city, _c), geo in v.cities.items():
            if geo is not None:
                self._city_centers[city] = (geo.lat, geo.lon)
        if results and all(r.verification.status.value == "UNCHECKED" for r in results.values()):
            self._place_unavailable.add(step)  # this section only: other sections may well have been checked
        if isinstance(model, ItinerarySection):
            places.apply_itinerary(model, results)
            mv, dr = tabs.relocate_wrong_city(model, tabs.day_infos(brief), results, self.ctx.official, urls)
            self._moved += mv
            self._dropped_wrong_city += dr
            per = max(1, s.itinerary_chunk_days)  # A8.7e: counts per chunk (no names), so a place check that ran out of time shows
            chunks: dict[int, list[int]] = {}
            for d_ in model.days:
                row = chunks.setdefault((d_.day_number - 1) // per + 1, [0, 0])
                for it_ in d_.items:
                    if it_.ai_generated and it_.place is not None:
                        checked = it_.verification is not None and it_.verification.status.value != "UNCHECKED"
                        row[0 if checked else 1] += 1
            for idx_, (ok_, un_) in sorted(chunks.items()):
                logger.info("itinerary_places places_checked=%d places_unchecked=%d chunk=%d", ok_, un_, idx_)
            if mv or dr:
                logger.info("itinerary_wrong_city moved=%d dropped=%d", mv, dr)
        elif isinstance(model, DiningSection):
            mv, dr = places.relocate_restaurants(model, results, urls)
            self._moved += mv
            self._dropped_wrong_city += dr
            places.apply_dining(model, results, self._diets, urls)
            if mv or dr:
                logger.info("restaurants_wrong_city moved=%d dropped=%d", mv, dr)
        else:
            mv, dr = places.relocate_hotels(model, results, urls)
            self._moved += mv
            self._dropped_wrong_city += dr
            places.apply_hotels(model, results, urls)
            acc = req.preferences.accommodation
            tier_dropped = places.drop_overtier_hotels(model, results, self._level, acc.min_stars, acc.max_stars)
            if tier_dropped:
                logger.info("hotels_tier_dropped n=%d", tier_dropped)
            if mv or dr:
                logger.info("hotels_wrong_city moved=%d dropped=%d", mv, dr)
            if mv or dr or tier_dropped:  # a stay never ends up empty (postprocess repeats this idempotently)
                cov_urls, cov_warns = tabs.ensure_hotel_coverage(model, self.ctx.official)
                urls.extend(cov_urls)
                self._extra_warnings.extend(cov_warns)
        urls.extend(collector.urls)

    # ------------------------------------------------------------------ dining depth (A6.5b)
    async def _usd_rates(self, currencies: set[str]) -> dict[str, Any]:
        from decimal import Decimal

        out: dict[str, Decimal] = {}
        if self._fx is None:
            return out
        for c in sorted(currencies):
            if c == "USD":
                continue
            try:
                fx = await asyncio.wait_for(self._fx.rate(c, "USD"), 6)
            except Exception as exc:  # noqa: BLE001 - optional: no rate means no price level
                logger.info("fx_rate_unavailable", extra={"event": "fx_rate_unavailable", "reason": type(exc).__name__})
                continue
            if fx is not None:
                out[c] = Decimal(str(fx.rate))
        return out

    async def _dining_deep(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> None:
        s = self.settings
        dining = sections.get(Section.DINING)
        if not s.dining_deep_enabled or not isinstance(dining, DiningSection) or s.dining_deep_max_restaurants <= 0:
            return
        verified = [r for r in dining.restaurants if r.verification is not None and r.verification.status.value == "VERIFIED"
                    and r.verification.lat is not None]
        if not verified or self.sched.budget_s() < 20:
            return
        itin = sections.get(Section.ITINERARY)
        stops = [
            (it.verification.lat, it.verification.lon)
            for d in (itin.days if isinstance(itin, ItinerarySection) else []) for it in d.items
            if it.verification is not None and it.verification.lat is not None and it.verification.lon is not None
        ]
        from app.services.place_match import haversine_km

        def dist(r: Any) -> float:
            v = r.verification
            return min((haversine_km(v.lat, v.lon, a, b) for a, b in stops), default=1e9)

        targets = [
            rr.Target(r.id, r.name, r.city, places.country_of(brief, r.city, req.destination.country), r.website.url if r.website else None)
            for r in verified
        ]
        by_id = {r.id: r for r in verified}
        ranked = rr.rank_targets(
            targets, {r.id: places.has_diet_evidence(r, self._diets) for r in verified}, {r.id: dist(r) for r in verified},
            s.dining_deep_max_restaurants,
        )
        trace = _UrlCollector()
        eff = s.model_copy(update={"dining_deep_deadline_s": max(10.0, min(s.dining_deep_deadline_s, self.sched.budget_s() - 20))})
        try:
            data = await rr.gather(ranked, web=self.ctx.web, settings=eff, official=self.ctx.official, trace=trace)
        except Exception as exc:  # noqa: BLE001
            logger.info("dining_deep_failed", extra={"event": "dining_deep_failed", "reason": type(exc).__name__})
            return
        # deterministic part: menu lines, price range and level
        menus: dict[str, Any] = {}
        ccys: set[str] = set()
        for t in ranked:
            r_ = data.get(t.rid)
            if r_ is None:
                continue
            for _a, c in rr.mp.price_tokens(r_.menu_text):
                ccys.add(c)
        rates = await self._usd_rates(ccys)
        for t in ranked:
            r_ = data.get(t.rid)
            rest = by_id[t.rid]
            if r_ is None:
                continue
            menu = rr.deterministic_menu(r_, self.ctx.official)
            if menu is not None:
                rest.menu = menu
                menus[t.rid] = menu
                if rest.price_level.value == "UNKNOWN":
                    lvl, _lo, _hi = rr.price_level_for(rr.mp.price_tokens(r_.menu_text), t.country, rates)
                    rest.price_level = lvl
        # LLM part: capped calls, menu first, scheduler-gated; invalid output twice in a row stops the step
        calls = 0
        cap = s.dining_deep_llm_max_calls
        steps = s.enrich_steps
        for step in (STEP_MENU_READ, STEP_REVIEW_SUMMARY):
            if step not in steps:
                continue
            invalid = 0
            for t in ranked:
                r_ = data.get(t.rid)
                rest = by_id[t.rid]
                if r_ is None or calls >= cap or res.llm_unreachable or invalid >= UNRELIABLE_AFTER:
                    if r_ is not None and (calls >= cap):
                        self._deep_partial = True
                    continue
                prompt = rr.menu_prompt(r_, self._diets) if step == STEP_MENU_READ else rr.review_prompt(r_)
                if prompt is None:
                    continue
                schema = rr.menu_schema(self._diets) if step == STEP_MENU_READ else rr.review_schema(len(r_.sources))
                try:
                    text = await self._call(step, prompt[0], prompt[1], 180 if step == STEP_MENU_READ else 160, schema=schema)
                except LLMUnreachable:
                    res.llm_unreachable = True
                    break
                except (TimeoutError, TokenBudgetExceeded):
                    self._deep_partial = True
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": type(exc).__name__})
                    break
                if text is None:
                    self._deep_partial = True
                    break  # the scheduler says there is no time: no further call of this step
                calls += 1
                res.steps_run.append(step)
                if step == STEP_MENU_READ:
                    dishes = rr.validate_menu(text, r_.menu_text, self._diets)
                    ok = dishes is not None
                    if dishes and rest.menu is not None:
                        rest.menu = rest.menu.model_copy(update={"dishes": dishes, "method": rr.MenuMethod.LLM})
                else:
                    pts = rr.validate_reviews(text, r_.sources, self.ctx.official)
                    ok = bool(pts)
                    if pts:
                        rest.review_points = pts
                logger.info(  # counts and verdict only
                    "dining_deep_call", extra={"event": "dining_deep_call", "step": step, "ok": ok},
                )
                invalid = 0 if ok else invalid + 1
        if len(ranked) < len(verified) or any(
            data.get(t.rid) is None or (not data[t.rid].menu_url and not data[t.rid].sources) for t in ranked
        ):
            self._deep_partial = True
        urls = [*trace.urls, *(ln.url for r in dining.restaurants for ln in r.review_links)]
        urls += [r.menu.source.url for r in dining.restaurants if r.menu is not None]
        urls += [p.source.url for r in dining.restaurants for p in r.review_points]
        sections[Section.DINING] = dining
        if on_section is not None:
            on_section(Section.DINING, dining, urls, ai_written_warning(STEP_DINING))

    # ------------------------------------------------------------------ nearby candidates (A7.5), no LLM
    async def _real_places(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> None:
        """Real Google places per stay city, no LLM, never raises. Hotels now; restaurants and attractions are kept in
        self.real_places for later steps. Flag off: nothing happens."""
        try:
            results, warns = await real_places.fetch_real_places(
                self.ctx.places, self.settings, req, brief, {k for k, v in sections.items() if v is not None}
            )
        except Exception:  # noqa: BLE001
            logger.info("real_places_failed")
            return
        self.real_places = results
        res.warnings.extend(warns)
        if not results:
            return
        try:  # Google can never fail a plan: on any error the sections stay as they were (log the class name only)
            self._apply_real(req, brief, sections, res, results, on_section)
        except Exception as exc:  # noqa: BLE001
            logger.info("real_places_apply_failed reason=%s", type(exc).__name__)

    def _apply_real(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        results: list[real_places.CityResults], on_section: SectionCallback | None,
    ) -> None:
        hotels = sections.get(Section.HOTELS)
        if isinstance(hotels, HotelSection):
            urls: list[str] = []
            if real_places.apply_hotels(hotels, results, req, brief, self.ctx.official, urls) and on_section is not None:
                warn = ai_written_warning(STEP_HOTELS) if STEP_HOTELS in res.ai_tabs else rule_based_warning(STEP_HOTELS, _fb(res, STEP_HOTELS))
                on_section(Section.HOTELS, hotels, urls, warn)
        dining = sections.get(Section.DINING)
        if isinstance(dining, DiningSection):
            durls: list[str] = []
            diet = place_rank.diet_word(req.dietary.tags)
            if real_places.apply_dining(dining, results, diet, self.ctx.official, durls) and on_section is not None:
                dwarn = ai_written_warning(STEP_DINING) if STEP_DINING in res.ai_tabs else rule_based_warning(STEP_DINING, _fb(res, STEP_DINING))
                on_section(Section.DINING, dining, durls, dwarn)
        if sections.get(Section.ITINERARY) is not None:
            res.places_to_visit = real_places.build_places_to_visit(results, self.ctx.official, [])

    async def _veg_osm(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> None:
        """Vegetarian/vegan rows per stay city, no LLM. First the map list (OpenStreetMap via Overpass), then (A10.5) the
        web rows: restaurants found by search on their own sites, each confirmed by one named map lookup. Both go first
        in the dining tab; AI-suggested names stay (kept and flagged by the place check). Never raises; runs once. The web
        part uses only SearXNG and Nominatim, so it runs whether or not Overpass answered."""
        s = self.settings
        dining = sections.get(Section.DINING)
        if self._veg_done or not isinstance(dining, DiningSection):
            return
        self._veg_done = True
        if not s.place_verify_enabled or not veg_restaurants.wanted_tags(self._diets):
            return
        urls: list[str] = []
        taken = {(r.city.casefold(), place_match.fold(r.name)) for r in dining.restaurants}
        today = date.today()
        osm_rows = await self._veg_osm_rows(brief, taken, urls, today) if s.veg_osm_enabled else []
        web_rows: list[Any] = []
        if s.veg_web_enabled:
            web_rows, reason = await self._veg_web_rows(brief, taken, urls, today)
            if reason is not None:
                logger.info("veg_web_reason reason=%s", reason.value)
            if not web_rows and reason is not None and reason is not VegWebReason.ALREADY_SHOWN:  # A11.8
                self._extra_warnings.append(
                    Warning_(severity=Severity.INFO, code="VEG_WEB_NONE", message=_VEG_WEB_NONE_TEXT[reason])
                )
        rows = [*osm_rows, *web_rows]
        if not rows:
            return
        dining.restaurants = [*rows, *dining.restaurants]
        if on_section is not None:
            warn = ai_written_warning(STEP_DINING) if STEP_DINING in res.ai_tabs else rule_based_warning(STEP_DINING, _fb(res, STEP_DINING))
            on_section(Section.DINING, dining, urls, warn)

    async def _veg_osm_rows(
        self, brief: TripBrief, taken: set[tuple[str, str]], urls: list[str], today: date
    ) -> list[Any]:
        s = self.settings
        if self.sched.budget_s() <= MIN_PLACE_BUDGET_S:
            return []
        collector = _UrlCollector()
        try:
            v = PlaceVerifier(self.ctx.web, s, self.ctx.official, trace=collector, cache=_PLACE_CACHE)
            found = await veg_restaurants.find_veg_restaurants(
                v, [(st.city, st.country) for st in brief.city_plan], self._diets, s, cache=_PLACE_CACHE,
                time_budget_s=self.sched.budget_s() - MIN_PLACE_BUDGET_S,
            )
        except Exception as exc:  # noqa: BLE001 - optional enrichment; the dining tab stays as it was
            logger.info("veg_osm_failed", extra={"event": "veg_osm_failed", "reason": type(exc).__name__})
            return []
        if found.outcome is VegOutcome.DOWN:
            self._osm_down.add("the vegetarian list")
        for (city, _c), geo in v.cities.items():
            if geo is not None:
                self._city_centers.setdefault(city, (geo.lat, geo.lon))
        rows: list[Any] = []
        for st in brief.city_plan:
            cands = [
                c for c in found.by_city.get(st.city.casefold(), [])
                if (st.city.casefold(), place_match.fold(c.name)) not in taken
            ]
            new = veg_restaurants.to_restaurants(st.city, cands, self._diets, self.ctx.official, urls, today, start=len(rows) + 1)
            rows.extend(new)
            taken.update((st.city.casefold(), place_match.fold(r.name)) for r in new)
            found.by_city[st.city.casefold()] = []  # a city listed twice in the plan is filled once
        urls.extend(collector.urls)
        return rows

    async def _veg_web_rows(
        self, brief: TripBrief, taken: set[tuple[str, str]], urls: list[str], today: date
    ) -> tuple[list[Any], VegWebReason | None]:
        """A10.5 / A10.11. At most VEG_WEB_MAX_PER_CITY confirmed web rows per stay city, `web_r{n}` ids. A name the tab
        already shows (OSM row or AI name) is not added again: the existing row stays and the place check handles it."""
        s = self.settings
        if self.sched.budget_s() - MIN_PLACE_BUDGET_S <= 5 or s.veg_web_max_per_city <= 0:
            return [], VegWebReason.NO_TIME
        stays = [(st.city, st.country) for st in brief.city_plan]
        n_cities = len({(c.casefold(), k.upper()) for c, k in stays})
        collector = _UrlCollector()
        try:
            eff = s.model_copy(update={
                "place_verify_max_nominatim": min(s.place_verify_max_nominatim, s.veg_web_max_per_city * n_cities),
            })
            v = PlaceVerifier(self.ctx.web, eff, self.ctx.official, trace=collector, cache=_PLACE_CACHE)
            found = await veg_candidates.find_web_veg(
                v, self.ctx.web, stays, self._diets, eff, self.ctx.official,
                min(s.veg_web_deadline_s, self.sched.budget_s() - MIN_PLACE_BUDGET_S),
                skip=lambda city, folded: (city.casefold(), folded) in taken,
            )
        except Exception as exc:  # noqa: BLE001 - optional enrichment
            logger.info("veg_web_failed", extra={"event": "veg_web_failed", "reason": type(exc).__name__})
            return [], VegWebReason.FAILED
        rows: list[Any] = []
        for st in brief.city_plan:
            pairs = [
                p for p in found.by_city.get(st.city.casefold(), [])
                if (st.city.casefold(), place_match.fold(p[0].name)) not in taken
            ]
            new = veg_candidates.to_web_restaurants(st.city, pairs, self._diets, self.ctx.official, urls, today, start=len(rows) + 1)
            rows.extend(new)
            taken.update((st.city.casefold(), place_match.fold(r.name)) for r in new)
            found.by_city[st.city.casefold()] = []
        urls.extend(collector.urls)
        return rows, veg_candidates.web_veg_reason(found)

    def osm_and_wrong_city_warnings(self) -> list[Warning_]:
        """A9.1 / A9.3: at most one INFO line each, counts and part names only (never place names)."""
        out: list[Warning_] = []
        if self._osm_down:
            parts = [p for p in ("day trips", "the vegetarian list", "place checks") if p in self._osm_down]
            joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
            out.append(Warning_(
                severity=Severity.INFO, code="OSM_BUSY",
                message=f"The map service was busy, so {joined} could not be fully checked this time.",
            ))
        if self._moved or self._dropped_wrong_city:
            clauses = []
            if self._moved:
                clauses.append(f"{self._moved} suggestion(s) belonged to another city of your trip and were moved there")
            if self._dropped_wrong_city:
                clauses.append(
                    f"{self._dropped_wrong_city} were removed" if self._moved
                    else f"{self._dropped_wrong_city} suggestion(s) belonged to another city of your trip and were removed"
                )
            out.append(Warning_(severity=Severity.INFO, code="PLACES_WRONG_CITY", message="; ".join(clauses) + "."))
        return out

    def _order_dining(self, sections: dict[Section, object], res: EnrichResult, on_section: SectionCallback | None) -> None:
        """A9.6: OSM `only` rows first, verified names before unverified ones; re-published only when the order changed."""
        dining = sections.get(Section.DINING)
        if not isinstance(dining, DiningSection) or not tabs.order_restaurants(dining, self._diets):
            return
        if on_section is not None:
            warn = ai_written_warning(STEP_DINING) if STEP_DINING in res.ai_tabs else rule_based_warning(STEP_DINING, _fb(res, STEP_DINING))
            on_section(Section.DINING, dining, [], warn)

    async def _finalize_itinerary(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> None:
        """A8.7/A8.8: one guaranteed day trip per long stay, and the server's own transfer item on each transfer day. Runs
        after the itinerary is final (AI or rule-based); the budget is refreshed so the Between cities line follows."""
        itin = sections.get(Section.ITINERARY)
        if not isinstance(itin, ItinerarySection):
            return
        s = self.settings
        infos = tabs.day_infos(brief)
        urls: list[str] = []
        changed = 0
        n_event = n_anchor = 0
        outcomes: dict[str, str] = {}
        if self._seasonal_found:  # A10.7a: before the day trip and the transfers, for AI and rule-based itineraries alike
            try:
                if len(itin.days) != len(infos):
                    itin.days = [fallbacks.rule_day(i, self.ctx.official, urls, self._tags) for i in infos]
                for m, pt in self._seasonal_found:
                    one = seasonal.place_in_city(
                        itin, [(m, pt)], infos, self._seasonal_centers, self.ctx.official, urls, min_km=s.nearby_min_km,
                        currency=req.budget.currency, outcomes=outcomes,
                    )
                    n_event += one if m.row.kind == "EVENT" else 0
                    n_anchor += one if m.row.kind == "ANCHOR" else 0
                changed += n_event + n_anchor
                for row, key in self._seasonal_trips:  # an item that already names the place replaces the day trip
                    if seasonal.already_in(itin, row):
                        self._nearby.by_city[key] = [c for c in self._nearby.by_city.get(key, []) if c.name != row.name]
            except Exception as exc:  # noqa: BLE001
                logger.info("seasonal_insert_failed reason=%s", type(exc).__name__)
        if self._nearby.by_city:
            changed += tabs.ensure_day_trip(itin, infos, self._nearby.by_city, s.nearby_daytrip_min_nights, self.ctx.official, urls, self._tags)
        if s.intercity_enabled:
            legs = transfers.intercity_legs(brief, s.rail_detour_factor)
            tier = cl.Tier.MID
            if self._budget is not None and self._budget.cost_tier is not None:
                tier = cl.Tier[self._budget.cost_tier.name]
            changed += tabs.insert_transfers(itin, infos, legs, self.ctx.official, urls, rail_max_km=s.rail_max_km, tier=tier, tags=self._tags)
        changed += tabs.sort_day_items(itin)  # A11.3a: Morning to Night, transfers first
        n_trip = sum(1 for d in itin.days for x in d.items if x.day_trip and x.event_source is not None)
        for m, _pt in self._seasonal_found:  # A11.2a: one line per matched row (curated id, enums only)
            out = outcomes.get(m.row.id, "NOT_PLACED")
            if m.row.id in self._seasonal_outcome and out in ("OUTSIDE_CITY", "NOT_PLACED"):
                out = self._seasonal_outcome[m.row.id]
            logger.info("seasonal_row id=%s outcome=%s geo=%s", m.row.id, out, self._seasonal_geo.get(m.row.id, "OFF"))
        if self._seasonal_found:
            logger.info(
                "seasonal_insert n_event=%d n_anchor=%d n_daytrip=%d base_hint=%d", n_event, n_anchor, n_trip,
                sum(1 for w in self._extra_warnings if w.code == "SEASONAL_BASE_HINT"),
            )
        if not changed:
            return
        urls.extend(self._urls_seasonal)
        if on_section is not None:
            warn = ai_written_warning(STEP_ITINERARY) if STEP_ITINERARY in res.ai_tabs else rule_based_warning(STEP_ITINERARY, _fb(res, STEP_ITINERARY))
            on_section(Section.ITINERARY, itin, urls, warn)
        await self._refresh_budget(res)

    async def _find_nearby(self, req: PlanRequest, brief: TripBrief) -> None:
        """One Overpass query per stay city for day-trip candidates that fit the interest tags. Never raises."""
        s = self.settings
        self._tags = tabs.interest_tags_for(req)
        if Section.ITINERARY not in req.options.sections or not self._tags:
            return
        if not (s.nearby_candidates_enabled and s.place_verify_enabled) or self.sched.budget_s() <= MIN_PLACE_BUDGET_S:
            return
        collector = _UrlCollector()
        try:
            v = PlaceVerifier(self.ctx.web, s, self.ctx.official, trace=collector, cache=_PLACE_CACHE)
            self._nearby = await find_nearby(
                v, [(st.city, st.country) for st in brief.city_plan], self._tags, s, cache=_PLACE_CACHE,
                time_budget_s=self.sched.budget_s() - MIN_PLACE_BUDGET_S,
            )
            if self._nearby.outcome is NearbyOutcome.DOWN:
                self._osm_down.add("day trips")
            for (c_, _k), geo in v.cities.items():
                if geo is not None:
                    self._city_centers.setdefault(c_, (geo.lat, geo.lon))
        except Exception as exc:  # noqa: BLE001 - optional enrichment; the job behaves as before
            logger.info("nearby_failed", extra={"event": "nearby_failed", "reason": type(exc).__name__})

    async def _seasonal(self, req: PlanRequest, brief: TripBrief) -> None:
        """A10.7: match the curated seasonal rows to this trip (dates, stay cities, interest tags), geocode the matched
        rows with a few Nominatim lookups (curated place names only, capped by SEASONAL_MAX_LOOKUPS) and queue the day-trip
        candidates and the base hint. Does not depend on the LLM. Never raises."""
        s = self.settings
        if not s.seasonal_highlights_enabled or Section.ITINERARY not in req.options.sections:
            return
        rows: list[seasonal.SeasonalRow] = []
        try:  # A11.2c: pure, no network, so it runs before the budget gate
            rows = seasonal.load()
            hints = seasonal.near_misses(rows, brief)[:2]
            for nm in hints:
                self._extra_warnings.append(Warning_(severity=Severity.INFO, code="SEASONAL_NEAR_MISS", message=(
                    f"{nm.row.name} is in {nm.row.city} on {nm.day.day} {nm.day:%B %Y}; your plan has you in "
                    f"{nm.other_city} that day. Visiting {nm.first_city} first and {nm.second_city} second would "
                    "include it. This is a suggestion only; your plan keeps your order."
                )))
            if hints:
                logger.info("seasonal_near_miss n=%d", len(hints))
        except Exception as exc:  # noqa: BLE001
            logger.info("seasonal_failed reason=%s", type(exc).__name__)
        if self.sched.budget_s() <= MIN_PLACE_BUDGET_S:
            return
        try:
            infos = tabs.day_infos(brief)
            stays = [(st.city, st.country) for st in brief.city_plan]
            ms = seasonal.matches(rows, infos, stays, self._tags) if rows else []
            matched_ids = {m.row.id for m in ms}
            stay_countries = {c.upper() for _city, c in stays}
            for row in rows:  # A11.2a: a row of a stay country that did not match is logged once
                if row.country in stay_countries and row.id not in matched_ids:
                    logger.info("seasonal_row id=%s outcome=NOT_MATCHED geo=NONE", row.id)
            if not ms:
                return
            points: dict[str, tuple[float, float] | None] = {m.row.id: None for m in ms}
            osm_urls: dict[str, str | None] = {}
            centers = {c.casefold(): v for c, v in self._city_centers.items()}
            hint_center: tuple[float, float] | None = None
            lookups_on = s.place_verify_enabled and s.seasonal_max_lookups > 0
            self._seasonal_geo = {m.row.id: ("DOWN" if lookups_on else "OFF") for m in ms}
            if lookups_on:
                collector = _UrlCollector()
                v = PlaceVerifier(self.ctx.web, s, self.ctx.official, trace=collector, cache=_PLACE_CACHE)
                budget_left = min(s.nearby_deadline_s, self.sched.budget_s() - MIN_PLACE_BUDGET_S)
                started = time.monotonic()
                lookups = 0

                async def geocode(text: str, country: str):
                    nonlocal lookups
                    left = budget_left - (time.monotonic() - started)
                    if lookups >= s.seasonal_max_lookups:
                        return None, "CAP"
                    if left <= 1:
                        return None, "NO_TIME"
                    lookups += 1
                    got = await v.city_geo(text, country, left)
                    return got, "HIT" if got is not None else "MISS"

                try:
                    for m in ms:
                        geo, self._seasonal_geo[m.row.id] = await geocode(m.row.geocode, m.row.country)
                        if geo is not None:
                            points[m.row.id], osm_urls[m.row.id] = (geo.lat, geo.lon), geo.osm_url
                    for m in ms:  # the stay city's centre, when the other steps did not already find it
                        ck = m.row.city.casefold()
                        if points[m.row.id] is not None and ck not in centers:
                            geo, _st = await geocode(m.row.city, m.row.country)
                            if geo is not None:
                                centers[ck] = (geo.lat, geo.lon)
                    base_row = next((m for m in ms if m.row.suggested_base and points[m.row.id] is not None), None)
                    same = [m for m in ms if base_row is not None and m.row.country == base_row.row.country and points[m.row.id] is not None]
                    if base_row is not None and len(same) >= 2 and base_row.row.suggested_base:
                        geo, _st = await geocode(base_row.row.suggested_base, base_row.row.country)
                        hint_center = (geo.lat, geo.lon) if geo is not None else None
                except _Down:
                    self._osm_down.add("day trips")
                self._urls_seasonal = list(collector.urls)
            self._seasonal_centers = centers
            self._seasonal_found = [(m, points[m.row.id]) for m in ms]
            self._city_centers.update({k: v_ for k, v_ in centers.items() if k not in self._city_centers})
            n_trip = 0
            for m in ms:
                p, c = points[m.row.id], centers.get(m.row.city.casefold())
                if p is None or c is None or m.row.in_city:
                    continue
                cand = seasonal.daytrip_candidate(m, p, c, osm_urls.get(m.row.id), min_km=s.nearby_min_km, radius_km=s.nearby_radius_km)
                if cand is not None:
                    key = m.row.city.casefold()
                    self._nearby.by_city[key] = [cand, *self._nearby.by_city.get(key, [])]
                    self._seasonal_trips.append((m.row, key))
                    self._seasonal_outcome[m.row.id] = "DAYTRIP_QUEUED"
                    n_trip += 1
            hint = 0
            if hint_center is not None:
                base_m = next((m for m in ms if m.row.suggested_base and points[m.row.id] is not None), None)
                if base_m is not None and base_m.row.suggested_base:
                    same = [m for m in ms if m.row.country == base_m.row.country and points[m.row.id] is not None]
                    sc = centers.get(base_m.row.city.casefold())
                    msg = (
                        seasonal.base_hint(
                            [m.row.name for m in same], base_m.row.city, base_m.row.suggested_base, sc, hint_center,
                            [p for p in (points[m.row.id] for m in same) if p is not None],
                        )
                        if sc is not None else None
                    )
                    if msg:
                        self._extra_warnings.append(Warning_(severity=Severity.INFO, code="SEASONAL_BASE_HINT", message=msg))
                        hint = 1
            logger.info("seasonal_match n_rows=%d n_daytrip_candidates=%d base_hint=%d", len(ms), n_trip, hint)
        except Exception as exc:  # noqa: BLE001 - optional enrichment; the itinerary stays as it was
            logger.info("seasonal_failed reason=%s", type(exc).__name__)

    async def _l0_nearby(
        self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> None:
        """Deterministic mode (or an itinerary step that did not run): the top candidate goes on the first FULL day of
        the rule-based itinerary, so the plan benefits from the nearby lookup without any model."""
        itin = sections.get(Section.ITINERARY)
        if STEP_ITINERARY in res.ai_tabs or not isinstance(itin, ItinerarySection) or not self._nearby.by_city:
            return
        urls: list[str] = []
        if tabs.add_nearby_to_rule_itinerary(itin, tabs.day_infos(brief), self._nearby.by_city, self._tags, self.ctx.official, urls):
            if on_section is not None:
                on_section(Section.ITINERARY, itin, urls, rule_based_warning(STEP_ITINERARY, _fb(res, STEP_ITINERARY)))
            await self._refresh_budget(res)

    # ------------------------------------------------------------------ budget refresh and final checks (A7.12)
    async def _refresh_budget(self, res: EnrichResult) -> None:
        """Recompute the budget (as planned and lean) from the sections the user will actually see. No network beyond
        the cached FX. A failure keeps the previous budget."""
        if self._refresh is None or self._budget is None:
            return
        try:
            new = await self._refresh()
        except Exception as exc:  # noqa: BLE001
            logger.info("budget_refresh_failed", extra={"event": "budget_refresh_failed", "reason": type(exc).__name__})
            return
        if new is not None:
            self._budget = new
            res.budget = new

    def _finalize_overview(self, req: PlanRequest, brief: TripBrief, sections: dict[Section, object], res: EnrichResult) -> None:
        """Rule-based highlights always use the final budget (with the lean line). An AI overview written against
        different budget figures falls back to the rule-based text when it quotes a money figure the final budget lacks."""
        b = self._budget
        flights = _as(sections.get(Section.FLIGHTS), FlightSection)
        det_highlights = fallbacks.deterministic_highlights(req, brief, flights=flights, budget=b)
        if res.ai_overview and b is not None and _quotes_budget_figure(res.overview, b):
            # A14.4: the model is told never to state budget amounts; any figure equal to a budget amount rejects the text.
            rule = fallbacks.deterministic_overview(req, brief, flights=flights, budget=b)
            res.overview = Overview(rule[0], rule[1], det_highlights)
            res.ai_overview = False
            logger.info("synth_budget_mismatch", extra={"event": "synth_budget_mismatch"})
            logger.info("ai_fallback step=%s code=%s detail=%s", "SYNTH", "BUDGET_FIGURE", "budget amount in text",
                        extra={"event": "ai_fallback", "step": "SYNTH", "reason": "BUDGET_FIGURE"})
            return
        if not res.ai_overview:
            res.overview = Overview(res.overview.title, res.overview.summary, det_highlights)

    async def _lean_text(self, req: PlanRequest, brief: TripBrief, res: EnrichResult) -> str:
        """At most one short call: a paragraph introducing the lean plan. Every number must come from the payload."""
        b = self._budget
        if b is None or b.lean_plan is None:
            return OUTCOME_SKIPPED
        facts, allowed = lean_text.payload(b, req.preferences.output_language, [c.city for c in brief.city_plan][:4],
                                           fallbacks.country_name(req.destination.country))
        system, user = lean_text.build_prompt(facts, date.today().isoformat(), req.preferences.output_language)
        text = await self._call(STEP_LEAN_TEXT, system, user, self.settings.lean_text_max_tokens, schema=lean_text.schema())
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_LEAN_TEXT)
        clean = lean_text.validate(text, allowed, facts)
        tin, tout, secs = self._last_usage
        logger.info(
            "lean_text_generated",
            extra={"event": "lean_text_generated", "step": STEP_LEAN_TEXT, "ok": clean is not None, "input_tokens": tin,
                   "output_tokens": tout, "seconds": round(secs, 1)},
        )
        if clean is None:
            self._invalid_reason[STEP_LEAN_TEXT] = "NOT_JSON"
            return OUTCOME_INVALID if json_unparseable(text) else OUTCOME_REJECTED
        plan = b.lean_plan.model_copy(update={"intro_text": clean, "intro_ai_generated": True})
        self._budget = b.model_copy(update={"lean_plan": plan})
        res.budget = self._budget
        res.ai_lean_text = True
        return OUTCOME_VALID

    # ------------------------------------------------------------------ meals in the day plan (A6.5b step 3), no LLM
    def _place_meals(
        self, req: PlanRequest, sections: dict[Section, object], res: EnrichResult, on_section: SectionCallback | None
    ) -> None:
        s = self.settings
        itin, dining = sections.get(Section.ITINERARY), sections.get(Section.DINING)
        if not s.dining_deep_enabled or not isinstance(itin, ItinerarySection) or not isinstance(dining, DiningSection):
            return
        try:
            n = places.place_meals(
                itin, dining, self._diets, self._city_centers, max_walk_min=s.dining_max_walk_min,
                walk_kmh=s.dining_walk_kmh, detour=s.dining_detour_factor,
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("meal_placement_failed", extra={"event": "meal_placement_failed", "reason": type(exc).__name__})
            return
        if any(d.meals for d in itin.days) and on_section is not None:
            for sec, obj, step in ((Section.ITINERARY, itin, STEP_ITINERARY), (Section.DINING, dining, STEP_DINING)):
                warn = ai_written_warning(step) if step in res.ai_tabs else rule_based_warning(step, _fb(res, step))  # A11.1b
                on_section(sec, obj, [], warn)
        logger.info("meals_placed", extra={"event": "meals_placed", "restaurants": n})

    async def _synth(self, req, brief, sections, budget, job_warnings, res: EnrichResult) -> str:
        payload = synth_payload_compact(
            req,
            brief,
            visa=_as(sections.get(Section.VISA), VisaSection),
            flights=_as(sections.get(Section.FLIGHTS), FlightSection),
            hotels=_as(sections.get(Section.HOTELS), HotelSection),
            itinerary=_as(sections.get(Section.ITINERARY), ItinerarySection),
            dining=_as(sections.get(Section.DINING), DiningSection),
            budget=budget,
            warnings=job_warnings,
            max_tokens=self.settings.synth_max_prompt_tokens,
        )
        self._synth_seen = (budget.status.value if budget is not None and budget.status else None,
                            f"{budget.total_in_scope.amount:.0f}" if budget is not None else "")
        system, user, facts = build_overview_prompt(req, payload)
        text = await self._call(STEP_SYNTH, system, user, self.settings.synth_max_tokens, schema=tabs.synth_schema())
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_SYNTH)
        ov, why = overview_check(text, facts, keep_cjk=cjk_output(req.preferences.output_language))
        if ov is None:
            logger.info("synth_invalid", extra={"event": "synth_invalid"})
            self._invalid_reason[STEP_SYNTH] = why
            return OUTCOME_INVALID if json_unparseable(text) else OUTCOME_REJECTED
        res.overview = Overview(title=ov.title, summary=ov.summary, highlights=list(ov.highlights) or res.overview.highlights)
        res.ai_overview = True
        return OUTCOME_VALID

    async def _visa_explain(
        self, req: PlanRequest, sections: dict[Section, object], job_warnings: list[Warning_], res: EnrichResult,
        on_section: SectionCallback | None,
    ) -> str:
        """One short JSON-schema call: 'Your document pack' from server-built facts. Any failed check keeps the rule text."""
        visa = sections.get(Section.VISA)
        if not isinstance(visa, VisaSection):
            return OUTCOME_SKIPPED
        facts = visa_explain.explain_facts(visa, req, [w.code for w in job_warnings])
        if facts is None:
            return OUTCOME_SKIPPED
        system, user = visa_explain.build_prompt(req, facts, date.today().isoformat())
        text = await self._call(
            STEP_VISA_EXPLAIN, system, user, self.settings.visa_explain_max_tokens, schema=visa_explain.explain_schema()
        )
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_VISA_EXPLAIN)
        verdict = visa_explain.validate(text, facts, keep_cjk=cjk_output(req.preferences.output_language))
        tin, tout, secs = self._last_usage
        logger.info(  # enum reason and counts only: never the prompt or the output
            "visa_explain_generated",
            extra={"event": "visa_explain_generated", "step": STEP_VISA_EXPLAIN, "ok": verdict.ok, "reason": verdict.reason,
                   "input_tokens": tin, "output_tokens": tout, "seconds": round(secs, 1)},
        )
        if not verdict.ok:
            self._invalid_reason[STEP_VISA_EXPLAIN] = verdict.reason
            return OUTCOME_INVALID if verdict.reason in PARSE_REASONS else OUTCOME_REJECTED
        new = visa_explain.apply(visa, verdict)
        sections[Section.VISA] = new
        res.ai_visa_explain = True
        if on_section is not None:
            on_section(Section.VISA, new, [], ai_written_warning(STEP_VISA_EXPLAIN))
        return OUTCOME_VALID

    async def _flights_summary(self, req, flights: FlightSection, res: EnrichResult) -> str:
        if flights.search_params is not None and flights.search_params.destination_iata is None:
            return OUTCOME_SKIPPED  # A14.3: the fixed "no airport known" text stays; the model never guesses a route
        system, user, facts = build_flights_summary_prompt(req, flights_summary_payload(req, flights))
        text = await self._call(STEP_FLIGHTS_SUMMARY, system, user, self.settings.flights_summary_max_tokens)
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_FLIGHTS_SUMMARY)
        clean, why = flights_summary_check(text, facts, keep_cjk=cjk_output(req.preferences.output_language))
        if clean is None:
            logger.info("flights_summary_invalid", extra={"event": "flights_summary_invalid"})
            self._invalid_reason[STEP_FLIGHTS_SUMMARY] = why
            return OUTCOME_INVALID if not text.strip() else OUTCOME_REJECTED
        flights.picks_summary = clean  # deterministic text stays on any failure above
        res.ai_flights_summary = True
        return OUTCOME_VALID


def _fb(res: EnrichResult, step: str) -> str | None:
    rec = res.fallback.get(step)
    return rec[0] if rec else None


def _as(value, cls):
    return value if isinstance(value, cls) else None


def _quotes_budget_figure(ov: Overview, b: BudgetSection) -> bool:
    """A14.4 strict check: True when the AI overview states ANY figure equal to a budget amount (total, difference, a
    line, the lean total), rounded to whole units. A figure is a number next to a currency code or symbol, or any
    bare number of 100 or more (small bare numbers are day or night counts)."""
    text = f"{ov.summary} {' '.join(ov.highlights)}"
    quoted: set[int] = set()
    for pair in re.findall(r"(?:[$€£]\s?|\b[A-Z]{3}\s)(\d[\d,]*)|(\d[\d,]*)\s?(?:[A-Z]{3}\b|[$€£])", text):
        quoted |= {int(x.replace(",", "")) for x in pair if x}
    for tok in re.findall(r"\d[\d,]*", text):
        n = int(tok.replace(",", "").rstrip(",") or 0)
        if n >= 100:
            quoted.add(n)
    if not quoted:
        return False
    have: set[int] = set()
    for m in (b.total_in_scope, b.total_estimated, b.budget_total, b.difference, *(ln.amount for ln in b.lines)):
        have.add(int(abs(m.amount).to_integral_value(rounding=ROUND_HALF_UP)))
    if b.lean_plan is not None:
        have.add(int(b.lean_plan.total_in_scope.amount.to_integral_value(rounding=ROUND_HALF_UP)))
    return bool(quoted & have)
