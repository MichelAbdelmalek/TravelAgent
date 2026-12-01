"""Optional LLM enrichment steps for hybrid mode (A2.2.5 / A2.2.6 / A2.11): the ITINERARY, DINING and HOTELS tabs,
the SYNTH overview text and FLIGHTS_SUMMARY.

Each step is one short single-shot call: no tools, no fetched page text in the prompt, structured output requested
with the step's JSON schema, output validated, URLs and markup stripped, deterministic content kept on any failure.
Steps run in LLM_ENRICH_STEPS order (default ITINERARY, DINING, SYNTH, FLIGHTS_SUMMARY, HOTELS), each only if the
deadline scheduler says it can finish and the LLM phase cutoff has not passed. After LLMUnreachable the remaining
steps are skipped; two invalid outputs in a row skip the remaining tab steps (MODEL_UNRELIABLE).
A validated tab is handed to `on_section` right away so the orchestrator stores it before the next step starts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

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
    VisaSection,
)
from app.orchestration import fallbacks, tabs
from app.orchestration.deadline import DeadlineScheduler, estimate_tokens
from app.orchestration.synthesizer import (
    build_flights_summary_prompt,
    build_overview_prompt,
    flights_summary_payload,
    parse_overview_json,
    synth_payload_compact,
    validate_flights_summary,
)
from app.services.usage import TokenBudgetExceeded

logger = logging.getLogger(__name__)

STEP_SYNTH = "SYNTH"
STEP_FLIGHTS_SUMMARY = "FLIGHTS_SUMMARY"
STEP_ITINERARY = tabs.STEP_ITINERARY
STEP_DINING = tabs.STEP_DINING
STEP_HOTELS = tabs.STEP_HOTELS
TAB_STEPS = tabs.TAB_STEPS
KNOWN_STEPS = (STEP_ITINERARY, STEP_DINING, STEP_SYNTH, STEP_FLIGHTS_SUMMARY, STEP_HOTELS)

CODE_SYNTH_RULE_BASED = "OVERVIEW_RULE_BASED"
CODE_FLIGHTS_RULE_BASED = "FLIGHTS_SUMMARY_RULE_BASED"
CODE_STEP_SKIPPED = "LLM_STEP_SKIPPED"
CODE_AI_UNAVAILABLE = "AI_SUMMARY_UNAVAILABLE"
CODE_MODEL_UNRELIABLE = "MODEL_UNRELIABLE"
CODE_ITINERARY_PARTIAL = "ITINERARY_PARTIAL_AI"
CODE_MODEL_UNRELIABLE_REASON = "MODEL_UNRELIABLE"  # tab_reasons value for a step skipped because of it

_SKIP_MESSAGES = {
    STEP_SYNTH: "The AI overview was skipped because there was not enough time left; the rule-based overview is shown.",
    STEP_FLIGHTS_SUMMARY: "The AI flight explanation was skipped because there was not enough time left; the rule-based text is shown.",
    STEP_ITINERARY: "The AI itinerary was skipped because there was not enough time left; the search links are shown.",
    STEP_DINING: "The AI food ideas were skipped because there was not enough time left; the search links are shown.",
    STEP_HOTELS: "The AI area suggestions were skipped because there was not enough time left; the search links are shown.",
}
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
_RULE_BASED_TAB = {
    STEP_ITINERARY: ("ITINERARY_RULE_BASED", "itinerary"),
    STEP_DINING: ("DINING_RULE_BASED", "food"),
    STEP_HOTELS: ("HOTELS_RULE_BASED", "hotels"),
}

OUTCOME_VALID, OUTCOME_INVALID, OUTCOME_SKIPPED = "valid", "invalid", "skipped"
OUTCOME_FAILED = "failed"  # run_step only: a swallowed timeout / limit / unreachable / unexpected error
UNRELIABLE_AFTER = 2

SectionCallback = Callable[[Section, Any, list[str], Warning_], None]


def ai_written_warning(step: str) -> Warning_:
    code, msg = _AI_WRITTEN[step]
    return Warning_(severity=Severity.MEDIUM, code=code, message=msg)


def rule_based_warning(step: str) -> Warning_:
    code, tab = _RULE_BASED_TAB[step]
    return Warning_(severity=Severity.INFO, code=code, message=f"The {tab} tab shows search links only (no AI text).")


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
    ai_tabs: set[str] = field(default_factory=set)
    tab_reasons: dict[str, str] = field(default_factory=dict)  # step -> reject reason (enum strings only)
    itinerary_rule_days: list[int] = field(default_factory=list)  # days of a partial AI itinerary that stay rule-based
    model_unreliable: bool = False
    llm_unreachable: bool = False
    steps_run: list[str] = field(default_factory=list)
    steps_skipped: list[str] = field(default_factory=list)


@dataclass
class EnrichRun:
    """Per-run holder for one enrichment pass. Request-derived objects live here (the graph keeps them in its run
    context, never in serializable state); `control()` exposes the control-only view the router reads."""

    req: PlanRequest
    brief: TripBrief
    sections: dict[Section, object]
    budget: BudgetSection | None
    job_warnings: list[Warning_]
    on_section: SectionCallback | None
    usd_per_unit: float | None
    mode_allows_llm: bool
    res: EnrichResult
    queue: list[str]
    flights: FlightSection | None
    has_flights_text: bool
    enabled_tabs: list[str]
    invalid_streak: int = 0

    def control(self) -> dict[str, Any]:
        return {
            "enrich_queue": list(self.queue),
            "llm_unreachable": self.res.llm_unreachable,
            "model_unreliable": self.res.model_unreliable,
            "steps_skipped": list(self.res.steps_skipped),
            "tab_reasons": dict(self.res.tab_reasons),
        }


@dataclass
class GateDecision:
    step: str | None  # the next step to run, or None when the queue is exhausted
    queue: list[str]  # steps still queued after this decision
    steps_skipped: list[str]
    tab_reasons: dict[str, str]


def next_enrich_step(
    state: Mapping[str, Any],
    past_cutoff: Callable[[], bool],
    *,
    enabled_tabs: Collection[str],
    has_flights_text: bool,
) -> GateDecision:
    """The gate of the enrichment loop as a function of control data only (enums, booleans, step names).

    It pops the queue head and, in this order: skips an unknown step; skips a tab the user did not request; marks the
    step skipped when the LLM is unreachable; skips FLIGHTS_SUMMARY when there is no flights text; records
    MODEL_UNRELIABLE as the reason for a tab after two invalid outputs; marks the step skipped once the LLM phase
    cutoff has passed (`past_cutoff`, the job clock); otherwise returns it. Inputs are not modified."""
    queue = list(state["enrich_queue"])
    skipped = list(state["steps_skipped"])
    reasons = dict(state["tab_reasons"])
    unreachable = bool(state["llm_unreachable"])
    unreliable = bool(state["model_unreliable"])
    while queue:
        step = queue.pop(0)
        if step not in KNOWN_STEPS:
            logger.info("enrich_step_unknown", extra={"event": "enrich_step_unknown"})
            continue
        is_tab = step in TAB_STEPS
        if is_tab and step not in enabled_tabs:
            continue  # the user did not ask for this section
        if unreachable:
            skipped.append(step)
            continue
        if step == STEP_FLIGHTS_SUMMARY and not has_flights_text:
            continue  # nothing to explain
        if is_tab and unreliable:
            reasons[step] = CODE_MODEL_UNRELIABLE_REASON
            continue
        if past_cutoff():
            logger.info("llm_step_skipped", extra={"event": "llm_step_skipped", "step": step, "reason": "phase_cutoff"})
            skipped.append(step)
            continue
        return GateDecision(step, queue, skipped, reasons)
    return GateDecision(None, queue, skipped, reasons)


class Enricher:
    def __init__(self, ctx: AgentContext, scheduler: DeadlineScheduler) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self.sched = scheduler
        self._last_usage: tuple[int, int, float] = (0, 0, 0.0)  # input tokens, output tokens, seconds of the last call

    def _past_cutoff(self) -> bool:
        """No new LLM step starts after LLM_PHASE_CUTOFF_S of job time, whatever the estimate says."""
        elapsed = self.settings.job_timeout_seconds - self.sched.remaining()
        return elapsed >= self.settings.llm_phase_cutoff_s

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
    ) -> EnrichRun:
        flights = sections.get(Section.FLIGHTS)
        flights = flights if isinstance(flights, FlightSection) else None
        wanted = req.options.sections
        return EnrichRun(
            req=req,
            brief=brief,
            sections=sections,
            budget=budget,
            job_warnings=job_warnings,
            on_section=on_section,
            usd_per_unit=usd_per_unit,
            mode_allows_llm=mode_allows_llm,
            res=EnrichResult(overview=overview),
            queue=list(self.settings.enrich_steps) if mode_allows_llm else [],
            flights=flights,
            has_flights_text=flights is not None and bool(flights.picks_summary),
            enabled_tabs=[s for s in self.settings.enrich_steps if s in TAB_STEPS and tabs.SECTION_FOR_STEP[s] in wanted],
        )

    def route(self, run: EnrichRun) -> str | None:
        """Pop queued steps until one may run now (the pure `next_enrich_step` rules); None when the queue is done.
        Skip and reason bookkeeping is applied to the run's result exactly as the old inline loop did."""
        decision = next_enrich_step(
            run.control(),
            self._past_cutoff,
            enabled_tabs=run.enabled_tabs,
            has_flights_text=run.has_flights_text,
        )
        self.apply_decision(run, decision)
        return decision.step

    @staticmethod
    def apply_decision(run: EnrichRun, decision: GateDecision) -> None:
        """Write a gate decision back into the run (the graph's gate node decides from state, then calls this)."""
        run.queue = list(decision.queue)
        run.res.steps_skipped[:] = decision.steps_skipped
        run.res.tab_reasons.clear()
        run.res.tab_reasons.update(decision.tab_reasons)

    async def run_step(self, run: EnrichRun, step: str) -> str:
        """Run one routed step. Returns its outcome (valid / invalid / skipped, or `failed` after a swallowed error)
        and updates `run` (invalid streak, MODEL_UNRELIABLE, LLM unreachable) with the table the old loop used."""
        res = run.res
        is_tab = step in TAB_STEPS
        outcome = OUTCOME_SKIPPED
        try:
            if step == STEP_SYNTH:
                outcome = await self._synth(run.req, run.brief, run.sections, run.budget, run.job_warnings, res)
            elif step == STEP_FLIGHTS_SUMMARY:
                assert run.flights is not None
                outcome = await self._flights_summary(run.req, run.flights, res)
            else:
                outcome = await self._tab(step, run.req, run.brief, run.sections, res, run.on_section, run.usd_per_unit)
        except LLMUnreachable:
            res.llm_unreachable = True
            logger.warning("llm_unreachable", extra={"event": "llm_unreachable", "step": step})
            return OUTCOME_FAILED
        except (TimeoutError, TokenBudgetExceeded):
            logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": "limit"})
            if is_tab:
                res.tab_reasons[step] = "TIMEOUT"
            return OUTCOME_FAILED  # a timeout is not an invalid output: it does not count towards MODEL_UNRELIABLE
        except Exception as exc:  # noqa: BLE001 - any LLM failure keeps the rule-based text
            logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": type(exc).__name__})
            return OUTCOME_FAILED
        if outcome == OUTCOME_SKIPPED:
            res.steps_skipped.append(step)
        elif outcome == OUTCOME_VALID:
            run.invalid_streak = 0
        else:
            run.invalid_streak += 1
            if run.invalid_streak >= UNRELIABLE_AFTER:
                res.model_unreliable = True
                logger.warning("model_unreliable", extra={"event": "model_unreliable", "step": step})
        return outcome

    def finalize_warnings(self, run: EnrichRun) -> EnrichResult:
        """The tail of the old `run`: skip, unavailable, MODEL_UNRELIABLE, AI-written and rule-based warnings."""
        res = run.res
        has_flights_text = run.has_flights_text
        enabled_tabs = run.enabled_tabs
        w = res.warnings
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
            w.append(ai_written_warning(step) if step in res.ai_tabs else rule_based_warning(step))
            if step == STEP_ITINERARY and step in res.ai_tabs and res.itinerary_rule_days:
                days = ", ".join(str(d) for d in res.itinerary_rule_days)
                w.append(
                    Warning_(
                        severity=Severity.MEDIUM,
                        code=CODE_ITINERARY_PARTIAL,
                        message=f"Some days of the itinerary are rule-based search links, not AI-written (day {days}).",
                    )
                )
        if not res.ai_overview:
            w.append(
                Warning_(severity=Severity.INFO, code=CODE_SYNTH_RULE_BASED, message="The trip overview is rule-based (no AI text).")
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
    ) -> EnrichResult:
        """`sections` is updated in place with every validated tab. `on_section(section, model, urls, warning)` is
        called right after a tab validates (before the next step) so the caller can persist it.
        `usd_per_unit` (USD per 1 unit of the budget currency) only feeds the budget_level enum sent to the model.
        Composes begin / route / run_step / finalize_warnings, the same pieces the LangGraph nodes call."""
        run = self.begin(
            req,
            brief,
            sections,
            budget,
            overview,
            job_warnings,
            mode_allows_llm=mode_allows_llm,
            on_section=on_section,
            usd_per_unit=usd_per_unit,
        )
        if mode_allows_llm:
            while (step := self.route(run)) is not None:
                await self.run_step(run, step)
        return self.finalize_warnings(run)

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
        decision = self.sched.decide(prompt_tokens, max_tokens, router.primary(step))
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
        self.sched.observe(trace.input_tokens or prompt_tokens, trace.output_tokens, secs, used[-1] if used else None)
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
        level = tabs.budget_level(req, brief, usd_per_unit)
        if step == STEP_ITINERARY:
            iplan = tabs.itinerary_plan(req, brief, self.settings, level)
            return await self._itinerary_chunked(iplan, base if isinstance(base, ItinerarySection) else None, sections, res, on_section)
        plan: tabs.ItineraryPlan | tabs.DiningPlan | tabs.HotelsPlan
        if step == STEP_ITINERARY:
            plan = tabs.itinerary_plan(req, brief, self.settings, level)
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
            return OUTCOME_INVALID
        sections[section] = result.section
        res.ai_tabs.add(step)
        if on_section is not None:
            on_section(section, result.section, list(result.urls), ai_written_warning(step))
        return OUTCOME_VALID

    async def _itinerary_chunked(
        self,
        plan: tabs.ItineraryPlan,
        base: ItinerarySection | None,
        sections: dict[Section, object],
        res: EnrichResult,
        on_section: SectionCallback | None,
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
        reasons: list[str] = []
        timeouts = ran = 0
        tin_sum = tout_sum = 0
        secs_sum = 0.0
        for idx, days in enumerate(chunks):
            if idx > 0 and self._past_cutoff():
                logger.info("llm_step_skipped", extra={"event": "llm_step_skipped", "step": step, "reason": "phase_cutoff", "chunk": idx + 1})
                break
            system, user = tabs.build_itinerary_chunk_prompt(plan, days, tabs.themes_summary(themes))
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
                break
            except TimeoutError:
                logger.warning("enrich_step_failed", extra={"event": "enrich_step_failed", "step": step, "reason": "limit", "chunk": idx + 1})
                timeouts += 1
                continue
            if text is None:
                break  # the scheduler says no: start no new chunk
            ran += 1
            if step not in res.steps_run:
                res.steps_run.append(step)
            p = tabs.parse_itinerary_days(text, plan, official, set(days), tabs.chunk_max_items(plan))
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
        result = tabs.assemble_itinerary(plan, ai_days, official, base, urls=urls, kept=kept, dropped=dropped)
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
                return OUTCOME_INVALID  # one step = one outcome, however many chunks failed
            res.tab_reasons[step] = result.reason  # valid chunks but too few: time ran out, not a model fault
            return OUTCOME_SKIPPED
        assert isinstance(result.section, ItinerarySection)
        res.itinerary_rule_days = [d.day for d in plan.days if d.day not in ai_days]
        sections[Section.ITINERARY] = result.section
        res.ai_tabs.add(step)
        if on_section is not None:
            on_section(Section.ITINERARY, result.section, list(result.urls), ai_written_warning(step))
        return OUTCOME_VALID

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
        system, user, facts = build_overview_prompt(req, payload)
        text = await self._call(STEP_SYNTH, system, user, self.settings.synth_max_tokens, schema=tabs.synth_schema())
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_SYNTH)
        ov = parse_overview_json(text, facts)
        if ov is None:
            logger.info("synth_invalid", extra={"event": "synth_invalid"})
            return OUTCOME_INVALID
        res.overview = Overview(title=ov.title, summary=ov.summary, highlights=list(ov.highlights) or res.overview.highlights)
        res.ai_overview = True
        return OUTCOME_VALID

    async def _flights_summary(self, req, flights: FlightSection, res: EnrichResult) -> str:
        system, user, facts = build_flights_summary_prompt(req, flights_summary_payload(req, flights))
        text = await self._call(STEP_FLIGHTS_SUMMARY, system, user, self.settings.flights_summary_max_tokens)
        if text is None:
            return OUTCOME_SKIPPED
        res.steps_run.append(STEP_FLIGHTS_SUMMARY)
        clean = validate_flights_summary(text, facts)
        if clean is None:
            logger.info("flights_summary_invalid", extra={"event": "flights_summary_invalid"})
            return OUTCOME_INVALID
        flights.picks_summary = clean  # deterministic text stays on any failure above
        res.ai_flights_summary = True
        return OUTCOME_VALID


def _as(value, cls):
    return value if isinstance(value, cls) else None
