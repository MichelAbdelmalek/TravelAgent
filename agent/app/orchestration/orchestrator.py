"""Orchestrator: planner -> parallel specialists -> budget -> synthesizer -> post-processing."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.agents.base import AgentContext, BaseSpecialist, SpecialistResult
from app.agents.dining import DiningAgent
from app.agents.essentials import EssentialsAgent
from app.agents.flights import FlightAgent
from app.agents.hotels import HotelAgent
from app.agents.itinerary import ItineraryAgent
from app.agents.runtime import AgentError, AgentRuntime
from app.agents.trace import RunTrace
from app.agents.visa import VisaAgent
from app.config import PipelineMode, Settings
from app.jobs.store import Job, JobStore
from app.llm.client import LLMClient
from app.llm.routing import ModelRouter
from app.models.brief import TripBrief
from app.models.common import (
    AgentErrorCode,
    AgentName,
    AgentStatus,
    DatesMode,
    JobStatus,
    Section,
    SectionStatus,
    Severity,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.result import PlanResult, SynthesisDraft, SynthOverview
from app.models.sections import (
    BudgetSection,
    DiningSection,
    EssentialsSection,
    FlightSection,
    HotelSection,
    ItinerarySection,
    VisaSection,
)
from app.orchestration import fallbacks, gaps
from app.orchestration.deadline import DeadlineScheduler, estimate_tokens
from app.orchestration.enrich import TAB_STEPS, Enricher, EnrichResult, Overview
from app.orchestration.hybrid import build_visa_hybrid_with_warnings
from app.orchestration.planner import PlannerAgent
from app.orchestration.postprocess import assemble
from app.orchestration.synthesizer import SynthesizerAgent, synth_payload
from app.orchestration.tabs import SECTION_FOR_STEP
from app.services.budget import BudgetCalculator, budget_warnings
from app.services.cache import ResultCache, cache_key
from app.services.fare_service import FareService
from app.services.flight_date_scan import ScanOutcome, candidate_starts, month_hint, scan_dates
from app.services.fx import FxService
from app.services.lean_plan import LeanParams, money_text
from app.services.link_checker import LinkChecker
from app.services.link_policy import OfficialDomains, iter_links
from app.services.usage import TokenBudgetExceeded
from app.services.visa_checklist import W_FUNDS
from app.services.visa_checklist import apply_budget as apply_visa_budget
from app.tools.amadeus import AmadeusClient
from app.tools.entry_parse import LLM_SCHEMA as ENTRY_LLM_SCHEMA
from app.tools.flight_research import ResearchRequest, month_label
from app.tools.places import PlacesClient
from app.tools.web import WebToolkit

logger = logging.getLogger(__name__)

# Flexible-dates flight scan notices (INFO, fixed text; {n} is the number of dates checked).
SCAN_NOTICES = {
    "FLIGHT_SCAN_ONE_DATE": "Only one date in your window had a flight price we could read, so the plan uses it.",
    "FLIGHT_SCAN_ONE_OPTION": (
        "More than one date in your window had a flight price we could read, but they fall close together, so the "
        "plan uses the cheapest one."
    ),
    "FLIGHT_SCAN_NO_PRICE": (
        "We checked {n} dates in your window but found no flight price tied to a date, so the plan starts at the start "
        "of your window."
    ),
    "FLIGHT_SCAN_DEFAULT_USED": "No answer was given in time, so the plan uses the cheapest dates we found.",
}
MONTH_HINT_CODE = "FLIGHT_MONTH_HINT"
MONTH_HINT_TEXT = (
    "Flight prices by month (web-seen, unverified, month-level, not a price for a specific date): {cheap_month} "
    "looked cheaper than {other_month}, from about {cheap} vs {other} per person. The plan dates were not changed "
    "because of this."
)
_SCAN_OUTER_MARGIN_S = 15.0  # the scan keeps its own deadline; this only guards against a hung research call

SPECIALISTS: tuple[type[BaseSpecialist], ...] = (
    VisaAgent,
    FlightAgent,
    HotelAgent,
    ItineraryAgent,
    DiningAgent,
    EssentialsAgent,
)


@dataclass
class Services:
    settings: Settings
    store: JobStore
    llm: LLMClient
    http: httpx.AsyncClient
    official: OfficialDomains
    cache: ResultCache
    fx: FxService
    link_checker: LinkChecker
    amadeus: AmadeusClient | None = None
    places: PlacesClient | None = None
    router: ModelRouter | None = None  # shared per-task model router (availability cache); None = built per job
    fares: FareService | None = None  # flight fare sources (contract 1.17); None = off


def error_code_for(exc: BaseException) -> AgentErrorCode:
    if isinstance(exc, TimeoutError):
        return AgentErrorCode.TIMEOUT
    if isinstance(exc, TokenBudgetExceeded):
        return AgentErrorCode.COST_LIMIT
    if isinstance(exc, AgentError):
        return exc.code
    return AgentErrorCode.INTERNAL


class Orchestrator:
    def __init__(self, svc: Services) -> None:
        self.svc = svc
        self.settings = svc.settings
        self.store = svc.store

    def _ctx(self, job: Job) -> AgentContext:
        runtime = AgentRuntime(self.svc.llm, self.settings, job.usage)
        web = WebToolkit(self.settings, self.svc.http, job.usage, self.svc.official)
        return AgentContext(
            settings=self.settings,
            runtime=runtime,
            web=web,
            official=self.svc.official,
            amadeus=self.svc.amadeus,
            places=self.svc.places,
            fares=self.svc.fares,
            pinned_choice=job.pinned_choice,
            router=self.svc.router or ModelRouter(self.settings),
        )

    # ------------------------------------------------------------------ main flow
    async def run(self, job: Job) -> None:
        req = job.request
        assert req is not None
        ctx = self._ctx(job)
        self.store.set_status(job, JobStatus.RUNNING)

        if self.settings.pipeline_mode != PipelineMode.AGENTIC:
            await self._run_deterministic_first(job, req, ctx)
            return

        brief = await self._plan(job, req, ctx)
        job.brief = brief

        await asyncio.gather(*(self._run_specialist(cls, ctx, req, job) for cls in self._selected(req)))

        budget = await self._budget_and_visa(job, req)
        synth = await self._synthesize(job, req, ctx, budget)
        result = self._assemble(job, req, synth, budget)
        await self._finish(job, result)

    # ------------------------------------------------------------------ hybrid / deterministic flow
    async def _run_deterministic_first(self, job: Job, req: PlanRequest, ctx: AgentContext) -> None:
        """L0 first (A2.2.6): brief, all sections, budget, rule-based overview, all without the LLM.
        Then the optional LLM enrichment steps (hybrid only), each gated by the deadline scheduler.
        Every stage is its own method below so the LangGraph nodes call exactly the same code."""
        sched = self._start_hybrid(job, ctx)
        brief = self._det_brief(job, req)
        if await self._hitl_gate(job, req, brief):
            return
        brief = job.brief or brief  # a one-date flight scan result re-dates the request and rebuilds the brief
        await asyncio.gather(*(self._run_deterministic_specialist(cls, ctx, req, job) for cls in self._selected(req)))

        budget = await self._budget_and_visa(job, req)
        overview = self._overview_rule(job, req, brief, budget)
        use_llm = self._use_llm()
        self._synth_status_start(job, use_llm)
        usd = await self._usd_rate(req.budget.currency) if use_llm and _has_tab_step(self.settings, req) else None
        enriched = await Enricher(ctx, sched).run(
            req,
            brief,
            dict(job.sections),
            budget,
            overview,
            list(job.warnings),
            mode_allows_llm=use_llm,
            usd_per_unit=usd,
            **self._enrich_kwargs(job, req, budget),
        )
        result = self._assemble_hybrid(job, req, brief, budget, enriched)
        await self._finish(job, result)

    # ------------------------------------------------------------------ A13 Part 2: ask only what is missing
    async def _hitl_detect(self, job: Job, req: PlanRequest, brief: TripBrief) -> gaps.Gap | None:
        """Decide the one question (deterministic, before any specialist or LLM call). None = carry on as today."""
        st = self.settings
        if not st.hitl_enabled or job.hitl_asked or st.pipeline_mode == PipelineMode.AGENTIC:
            return None
        enabled = frozenset(gaps.GapCode(c.strip()) for c in st.hitl_gaps.split(",") if c.strip())
        scan = self._flight_scan_base(job, req, brief)
        if scan is not None:  # eligible, airports included: the scan runs
            scan_gap = await self._flight_scan_gap(job, req, brief, scan=scan)
            if scan_gap is not None:  # DATES_FLIGHT replaces DATES_START and is the one question of this job
                logger.info("hitl_gaps", extra={"event": "hitl_gaps", "reason": str(scan_gap.code)})
                job.hitl_asked = True
                job.hitl_gap = scan_gap
                return scan_gap
            enabled = enabled - {gaps.GapCode.DATES_START}  # the scan decided the dates (or today's window start)
            brief = job.brief or brief
        facts = await gaps.gap_facts(req, brief, self.svc.fx)
        found = gaps.detect_gaps(
            req, facts, enabled=enabled, dates_min_slack_days=st.hitl_dates_min_slack_days, tier_ratio=st.budget_tier_mid_min_ratio
        )
        logger.info("hitl_gaps", extra={"event": "hitl_gaps", "reason": ",".join(g.code for g in found) or "NONE"})
        job.hitl_asked = bool(found)  # at most one question per job
        job.hitl_gap = found[0] if found else None
        return job.hitl_gap

    # ------------------------------------------------------------------ flexible-dates flight scan (Phase 1)
    def _flight_scan_eligible(self, req: PlanRequest) -> bool:
        st = self.settings
        return (
            st.hitl_enabled
            and st.flight_scan_enabled
            and req.dates.mode == DatesMode.FLEXIBLE
            and Section.FLIGHTS in req.options.sections
            and bool(candidate_starts(req, st.flight_scan_max_dates))
        )

    def _flight_scan_base(self, job: Job, req: PlanRequest, brief: TripBrief) -> tuple[AgentContext, ResearchRequest] | None:
        """The scan's context and research request when the scan is eligible; None otherwise (unusable airports
        included), in which case today's questions, DATES_START among them, apply unchanged."""
        if not self._flight_scan_eligible(req):
            return None
        ctx = self._ctx(job)
        try:
            base = FlightAgent(ctx).scan_request(req, brief)
        except Exception:  # noqa: BLE001 - unusable airports: not eligible
            base = None
        if base is None:
            logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "NO_AIRPORTS"})
            return None
        return ctx, base

    async def _flight_scan_gap(
        self, job: Job, req: PlanRequest, brief: TripBrief, *, scan: tuple[AgentContext, ResearchRequest] | None = None
    ) -> gaps.Gap | None:
        """Run the bounded date scan before any specialist. 2+ options: the DATES_FLIGHT gap. One option: applied now
        (request re-dated in place, brief rebuilt) with FLIGHT_SCAN_ONE_DATE (one priced date) or
        FLIGHT_SCAN_ONE_OPTION (several close priced dates). None: today's window start with FLIGHT_SCAN_NO_PRICE.
        A scan error counts as no price; cancellation is never swallowed. Not eligible: None, no notice."""
        scan = scan or self._flight_scan_base(job, req, brief)
        if scan is None:
            return None
        ctx, base = scan
        st = self.settings
        n_candidates = len(candidate_starts(req, st.flight_scan_max_dates))
        try:
            outcome: ScanOutcome = await asyncio.wait_for(
                scan_dates(base, req, web=ctx.web, settings=st, fx=self.svc.fx, cache=self.svc.cache, fares=self.svc.fares),
                st.flight_scan_deadline_s + _SCAN_OUTER_MARGIN_S,
            )
        except Exception as exc:  # noqa: BLE001 - TimeoutError or any failure: no price, never a stuck or failed job
            logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "SCAN_ERROR",
                                                   "error_code": error_code_for(exc).value})
            self._scan_notice(job, "FLIGHT_SCAN_NO_PRICE", n_candidates)
            return None
        gap = gaps.dates_flight_gap(outcome)
        if gap is not None:
            logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "ASK"})
            self._month_hint_notice(job, outcome)
            return gap
        if len(outcome.options) == 1:
            opt = outcome.options[0]
            cid = f"d_{opt.price.start:%Y%m%d}"
            one = gaps.Gap(gaps.GapCode.DATES_FLIGHT, None, (gaps.Choice(cid, date_option=opt),), cid)
            if self._apply_dates_flight(job, req, one, cid):
                code = "FLIGHT_SCAN_ONE_DATE" if len(outcome.priced) == 1 else "FLIGHT_SCAN_ONE_OPTION"
                logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": code.removeprefix("FLIGHT_SCAN_")})
                self._scan_notice(job, code)
                self._month_hint_notice(job, outcome)
            return None
        logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "NO_PRICE"})
        self._scan_notice(job, "FLIGHT_SCAN_NO_PRICE", outcome.checked)
        self._month_hint_notice(job, outcome)
        return None

    def _apply_dates_flight(self, job: Job, req: PlanRequest, gap: gaps.Gap, choice_id: str) -> bool:
        """Apply one dated option to `req` in place (both orchestrators keep this object) and rebuild the brief.
        False, with a closed-value log line and the request unchanged, when the result is not EXACT dates."""
        try:
            new = gaps.apply_answer(req, gap, choice_id)
        except ValueError:
            new = req
        if new.dates.mode != DatesMode.EXACT:
            logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "NOT_APPLIED"})
            return False
        req.dates = new.dates
        job.brief = fallbacks.deterministic_brief(req, self.svc.official)
        return True

    @staticmethod
    def _scan_notice(job: Job, code: str, n: int = 0) -> None:
        """One fixed-text INFO notice per job; `job.scan_notice` records which one was added."""
        if job.scan_notice is not None:
            return
        job.scan_notice = code
        job.warnings.append(Warning_(severity=Severity.INFO, code=code, message=SCAN_NOTICES[code].format(n=n)))

    def _month_hint_notice(self, job: Job, outcome: ScanOutcome) -> None:
        """One INFO notice per job when one scanned month looked clearly cheaper than another. Not a scan notice
        (it never touches `job.scan_notice`); text from the server constant, month_label and money_text only."""
        if any(w.code == MONTH_HINT_CODE for w in job.warnings):
            return
        hint = month_hint(outcome.month_lows, good_pct=self.settings.flight_scan_good_price_pct)
        if hint is None:
            return
        cheap, other = hint
        job.warnings.append(Warning_(severity=Severity.INFO, code=MONTH_HINT_CODE, message=MONTH_HINT_TEXT.format(
            cheap_month=month_label(cheap.month), other_month=month_label(other.month),
            cheap=money_text(cheap.price.amount, cheap.price.currency),
            other=money_text(other.price.amount, other.price.currency))))
        logger.info("flight_scan_hitl", extra={"event": "flight_scan_hitl", "reason": "MONTH_HINT"})

    def _hitl_park(self, job: Job) -> None:
        self.store.set_awaiting(job, job.hitl_gap, self.settings.hitl_answer_timeout_s)

    async def _hitl_gate(self, job: Job, req: PlanRequest, brief: TripBrief) -> bool:
        """Classic flow: True when the job is parked on a question (the run ends; the runner resumes it)."""
        if await self._hitl_detect(job, req, brief) is None:
            return False
        self._hitl_park(job)
        return True

    def apply_hitl(self, job: Job) -> None:
        """Apply the answer (or the default = today's behaviour) to the request and add one fixed INFO notice."""
        gap = job.hitl_gap
        if gap is None or job.request is None:
            return
        chosen = job.answer[1] if job.answer else None
        if gap.code == gaps.GapCode.DATES_FLIGHT:
            self._apply_hitl_dates_flight(job, gap, chosen)
        elif chosen is not None:
            job.request = gaps.apply_answer(job.request, gap, chosen)
            msg = f"This plan uses your answer to the extra question ({gaps.answer_label(gap, chosen)})."
            job.warnings.append(Warning_(severity=Severity.INFO, code="HITL_ANSWER_APPLIED", message=msg))
        else:
            msg = "No answer was given to the extra question in time, so the plan uses what you entered on the form."
            job.warnings.append(Warning_(severity=Severity.INFO, code="HITL_DEFAULT_USED", message=msg))
        job.hitl_gap = None
        job.answer = None

    def _apply_hitl_dates_flight(self, job: Job, gap: gaps.Gap, chosen: str | None) -> None:
        """DATES_FLIGHT: the chosen dates, or on timeout the default (cheapest scanned) dates. If the dates cannot be
        applied as EXACT, the request stays as entered (window start) with a closed-value log line and no notice."""
        req = job.request
        assert req is not None
        if not self._apply_dates_flight(job, req, gap, chosen or gap.default_choice):
            return
        if chosen is not None:
            msg = f"This plan uses your answer to the extra question ({gaps.answer_label(gap, chosen)})."
            job.warnings.append(Warning_(severity=Severity.INFO, code="HITL_ANSWER_APPLIED", message=msg))
        else:
            self._scan_notice(job, "FLIGHT_SCAN_DEFAULT_USED")

    def _scheduler(self, deadline: float) -> DeadlineScheduler:
        return DeadlineScheduler(self.settings, deadline=deadline)

    def _start_hybrid(self, job: Job, ctx: AgentContext) -> DeadlineScheduler:
        """The job deadline and the scheduler shared with the entry-type research LLM fallback (A6.2)."""
        deadline = time.monotonic() + self.settings.job_timeout_seconds
        sched = self._scheduler(deadline)
        ctx.entry_llm = self._entry_llm(ctx, sched) if self.settings.pipeline_mode == PipelineMode.HYBRID else None
        return sched

    def _selected(self, req: PlanRequest) -> list[type[BaseSpecialist]]:
        return [c for c in SPECIALISTS if c.section in req.options.sections]

    def _use_llm(self) -> bool:
        return self.settings.pipeline_mode == PipelineMode.HYBRID and bool(self.settings.enrich_steps)

    def _det_brief(self, job: Job, req: PlanRequest) -> TripBrief:
        st = self.store
        st.update_agent(job, AgentName.PLANNER, AgentStatus.RUNNING, "Planning the trip")
        brief = fallbacks.deterministic_brief(req, self.svc.official)
        job.brief = brief
        st.update_agent(job, AgentName.PLANNER, AgentStatus.SUCCEEDED, "Trip brief ready")
        return brief

    async def _budget_and_visa(self, job: Job, req: PlanRequest) -> BudgetSection | None:
        budget = await self._budget(job, req)
        self._visa_budget_info(job, budget)
        return budget

    def _overview_rule(self, job: Job, req: PlanRequest, brief: TripBrief, budget: BudgetSection | None) -> Overview:
        """L0 overview: rule-based, always available."""
        flights = _as(job.sections.get(Section.FLIGHTS), FlightSection)
        return Overview(
            *fallbacks.deterministic_overview(req, brief, flights=flights, budget=budget),
            fallbacks.deterministic_highlights(req, brief, flights=flights, budget=budget),
        )

    def _synth_status_start(self, job: Job, use_llm: bool) -> None:
        if use_llm:
            self.store.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.RUNNING, "Writing the summary")
        else:
            self.store.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.RUNNING, "Building the summary")

    def _enrich_kwargs(self, job: Job, req: PlanRequest, budget: BudgetSection | None) -> dict[str, Any]:
        return {
            "on_section": lambda section, model, urls, warning: self._publish_tab(job, section, model, urls, warning),
            "fx": self.svc.fx,
            "refresh_budget": (lambda: self._budget(job, req, quiet=True)) if budget is not None else None,
        }

    def _assemble_hybrid(
        self, job: Job, req: PlanRequest, brief: TripBrief, budget: BudgetSection | None, enriched: EnrichResult
    ) -> PlanResult:
        final_budget = enriched.budget or budget
        if final_budget is not budget:
            self._adopt_final_budget(job, budget, final_budget)
        if self.settings.pipeline_mode == PipelineMode.DETERMINISTIC:
            enriched.warnings = [w for w in enriched.warnings if w.code != "AI_SUMMARY_UNAVAILABLE"]
        ov = enriched.overview
        draft = SynthesisDraft(
            overview=SynthOverview(title=ov.title, summary=ov.summary, highlights=ov.highlights, extra_warnings=[]),
            checklist=fallbacks.deterministic_checklist(req, brief),
        )
        self.store.update_agent(
            job,
            AgentName.SYNTHESIZER,
            AgentStatus.SUCCEEDED,
            "Summary ready" if enriched.ai_overview else "Rule-based summary ready",
        )
        if enriched.places_to_visit is not None:
            for ln in iter_links(enriched.places_to_visit):
                job.provenance.add(ln.url)
        return assemble(
            job=job,
            req=req,
            brief=brief,
            sections=job.sections,
            budget=final_budget,
            synth=draft,
            official=self.svc.official,
            extra_warnings=enriched.warnings,
            places_to_visit=enriched.places_to_visit,
        )

    def _entry_llm(self, ctx: AgentContext, sched: DeadlineScheduler):  # type: ignore[no-untyped-def]
        """LLM fallback of the entry-type research (A6.2 Step 3). Returns None (no call) when the switch is off or the job
        deadline does not leave ENTRY_RESEARCH_LLM_TIMEOUT_S plus the reserve; otherwise one short schema-forced call."""
        settings = self.settings

        async def call(system: str, user: str) -> str | None:
            if not settings.entry_research_llm:
                return None
            need = settings.entry_research_llm_timeout_s
            router = ctx.router
            if sched.budget_s() < need or not sched.decide(
                estimate_tokens(system) + estimate_tokens(user), 120, router.sched_model("ENTRY_EXTRACT")
            ).run:
                return None

            async def attempt(model: str) -> str:
                return await ctx.runtime.complete_text(
                    model=model, system=system, user_content=user, max_tokens=120,
                    json_schema=ENTRY_LLM_SCHEMA, schema_name="entry_extract",
                )

            return await asyncio.wait_for(router.call("ENTRY_EXTRACT", attempt), need)

        return call

    def _visa_budget_info(self, job: Job, budget: BudgetSection | None) -> None:
        """The visa funds check shows the plan's own cost estimate next to the declared budget (information only)."""
        visa = job.sections.get(Section.VISA)
        if budget is None or not isinstance(visa, VisaSection):
            return
        try:
            job.sections[Section.VISA], warns = apply_visa_budget(visa, budget)
            job.warnings.extend(warns)
        except Exception as exc:  # noqa: BLE001 - informational only; the visa section stays as built
            logger.info("visa_budget_info_failed", extra={"event": "visa_budget_info_failed", "reason": type(exc).__name__})

    def _publish_tab(self, job: Job, section: Section, model: Any, urls: list[str], warning: Warning_) -> None:
        """Store a validated AI tab right away (before the next LLM step) so a job timeout keeps it.

        Provenance: every server-built URL (maps/search/booking links, including `verify_links`) is registered, so the
        provenance check accepts them while any URL a model might have written is not in the set."""
        job.sections[section] = model
        job.section_status[section] = SectionStatus.OK
        for u in urls:
            job.provenance.add(u)
        for ln in iter_links(model):
            job.provenance.add(ln.url)
        if not any(w.code == warning.code for w in job.warnings):
            job.warnings.append(warning)  # survives finalize_after_timeout; assemble() de-duplicates

    async def _usd_rate(self, currency: str) -> float | None:
        """USD per 1 unit of the budget currency, only used to pick the LOW/MID/HIGH enum sent to the model."""
        try:
            fx = await asyncio.wait_for(self.svc.fx.rate(currency, "USD"), 12)
        except Exception:  # noqa: BLE001 - optional; the budget level then defaults to MID
            return None
        return fx.rate if fx is not None else None

    async def _run_deterministic_specialist(self, cls: type[BaseSpecialist], ctx: AgentContext, req: PlanRequest, job: Job) -> None:
        st, name, section = self.store, cls.agent_name, cls.section
        brief = job.brief
        assert brief is not None
        st.update_agent(job, name, AgentStatus.RUNNING, "Starting")
        progress = lambda m: st.update_agent(job, name, message=m)  # noqa: E731
        try:
            res = await asyncio.wait_for(
                self._build_deterministic(cls, ctx, req, brief, progress, job), self.settings.deterministic_stage_timeout_s
            )
        except Exception as exc:  # noqa: BLE001 - a failing builder degrades to the plain link fallback
            code = error_code_for(exc)
            logger.warning("builder_failed", extra={"event": "builder_failed", "agent": name.value, "error_code": code.value})
            fb = fallbacks.section_fallback(section, req, brief, self.svc.official)
            for ln in iter_links(fb):
                job.provenance.add(ln.url)
            job.sections[section] = fb
            job.section_status[section] = SectionStatus.FALLBACK
            st.update_agent(job, name, AgentStatus.FALLBACK, "Using search links instead", code)
            return
        job.sections[section] = res.section_model
        job.warnings.extend(res.warnings)
        job.provenance.merge(res.trace.seen_urls)
        job.fare_offers.update(res.fare_offer_refs)
        job.section_status[section] = SectionStatus.OK
        st.update_agent(job, name, AgentStatus.SUCCEEDED, "Section ready")

    @staticmethod
    def _keep_visa_inputs(job: Job, req: PlanRequest, brief, inputs) -> None:
        """Memory only: lets one pasted entry rule rebuild the visa section offline (dropped at expiry or delete)."""
        job.visa_inputs = inputs
        job.visa_context = (req, brief)

    async def _build_deterministic(self, cls, ctx: AgentContext, req: PlanRequest, brief, progress, job: Job | None = None):
        official = self.svc.official
        if cls is FlightAgent:
            return await FlightAgent(ctx).build_deterministic(req, brief, fx=self.svc.fx, cache=self.svc.cache, progress=progress)
        trace = RunTrace()
        warnings: list[Warning_] = []
        if cls is VisaAgent:
            progress("Checking the official visa pages")
            model, warnings = await build_visa_hybrid_with_warnings(
                ctx.web, req, brief, official, trace, entry_llm=ctx.entry_llm, cache=self.svc.cache,
                on_inputs=(lambda i: self._keep_visa_inputs(job, req, brief, i)) if job is not None else None,
            )
        else:
            progress("Preparing links")
            model = fallbacks.section_fallback(cls.section, req, brief, official)
        for ln in iter_links(model):
            trace.add_url(ln.url)
        return SpecialistResult(section_model=model, trace=trace, warnings=warnings)

    async def finalize_after_timeout(self, job: Job) -> None:
        """Called by the runner when JOB_TIMEOUT hit: fill gaps with fallbacks and publish a PARTIAL result."""
        req = job.request
        if req is None or job.brief is None:
            self.store.set_failed(job, "TIMEOUT", "Job timed out")
            return
        brief = job.brief
        for cls in SPECIALISTS:
            if cls.section in req.options.sections and cls.section not in job.sections:
                job.sections[cls.section] = fallbacks.section_fallback(cls.section, req, brief, self.svc.official)
                job.section_status[cls.section] = SectionStatus.FALLBACK
                self.store.update_agent(job, cls.agent_name, AgentStatus.FALLBACK, "Using search links instead", AgentErrorCode.TIMEOUT)
        job.warnings.append(
            Warning_(severity=Severity.HIGH, code="JOB_TIMEOUT", message="The job took too long; unfinished sections use search links instead.")
        )
        budget = None
        try:
            budget = await asyncio.wait_for(self._budget(job, req), 30)
        except Exception:  # noqa: BLE001
            budget = None
        self.store.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.FALLBACK, "Basic summary", AgentErrorCode.TIMEOUT)
        result = self._assemble(job, req, None, budget)
        await self._finish(job, result, force_partial=True)

    # ------------------------------------------------------------------ steps
    async def _plan(self, job: Job, req: PlanRequest, ctx: AgentContext):
        st = self.store
        st.update_agent(job, AgentName.PLANNER, AgentStatus.RUNNING, "Planning the trip")
        try:
            brief, warnings, trace = await asyncio.wait_for(
                PlannerAgent(ctx).run(req, progress=lambda m: st.update_agent(job, AgentName.PLANNER, message=m)),
                self.settings.agent_timeout_seconds,
            )
            job.warnings.extend(warnings)
            job.provenance.merge(trace.seen_urls)
            st.update_agent(job, AgentName.PLANNER, AgentStatus.SUCCEEDED, "Trip brief ready")
            return brief
        except Exception as exc:  # noqa: BLE001 - planner failure degrades to a deterministic brief
            code = error_code_for(exc)
            logger.warning("planner_failed", extra={"event": "planner_failed", "agent": "PLANNER", "error_code": code.value})
            job.warnings.append(
                Warning_(severity=Severity.INFO, code="PLANNER_FALLBACK", message="Dates and cities were computed by a deterministic rule.")
            )
            st.update_agent(job, AgentName.PLANNER, AgentStatus.FALLBACK, "Basic trip brief", code)
            return fallbacks.deterministic_brief(req, self.svc.official)

    async def _run_specialist(self, cls: type[BaseSpecialist], ctx: AgentContext, req: PlanRequest, job: Job) -> None:
        st, name, section = self.store, cls.agent_name, cls.section
        brief = job.brief
        assert brief is not None
        spec = cls(ctx)
        st.update_agent(job, name, AgentStatus.RUNNING, "Starting")
        key = None
        ci = spec.cache_inputs(req, brief)
        if ci is not None:
            key = cache_key(section.value, spec.prompt_version, ctx.router.primary(spec.task), ci)
            hit = self.svc.cache.get(section.value, key)
            if hit is not None:
                job.sections[section] = hit
                job.section_status[section] = SectionStatus.OK
                st.update_agent(job, name, AgentStatus.SUCCEEDED, "Reused a recent result")
                return
        try:
            res = await asyncio.wait_for(
                spec.run(req, brief, progress=lambda m: st.update_agent(job, name, message=m)),
                self.settings.agent_timeout_seconds,
            )
        except Exception as exc:  # noqa: BLE001 - any specialist failure degrades to a fallback section
            code = error_code_for(exc)
            logger.warning("specialist_failed", extra={"event": "specialist_failed", "agent": name.value, "error_code": code.value})
            job.sections[section] = fallbacks.section_fallback(section, req, brief, self.svc.official)
            job.section_status[section] = SectionStatus.FALLBACK
            if code == AgentErrorCode.COST_LIMIT and not any(w.code == "COST_LIMIT" for w in job.warnings):
                job.warnings.append(
                    Warning_(severity=Severity.HIGH, code="COST_LIMIT", message="The token budget for this plan was exhausted; some sections use search links instead.")
                )
            st.update_agent(job, name, AgentStatus.FALLBACK, "Using search links instead", code)
            return
        job.sections[section] = res.section_model
        job.warnings.extend(res.warnings)
        job.provenance.merge(res.trace.seen_urls)
        job.section_status[section] = SectionStatus.OK
        if key is not None:
            self.svc.cache.put(section.value, key, res.section_model)
        st.update_agent(job, name, AgentStatus.SUCCEEDED, "Section ready")

    def _adopt_final_budget(self, job: Job, first: BudgetSection | None, final: BudgetSection | None) -> None:
        """The enrichment refreshed the budget from the sections the user will see (A7.12): the visa funds check and the
        budget warnings follow the final figures. Stale ones from the first budget are replaced, never doubled."""
        job.warnings[:] = [w for w in job.warnings if w.code not in ("BUDGET_INCOMPLETE", W_FUNDS)]
        if final is not None:
            job.warnings.extend(budget_warnings(final))
            self._visa_budget_info(job, final)

    async def _budget(self, job: Job, req: PlanRequest, *, quiet: bool = False) -> BudgetSection | None:
        """Costs for the plan as written plus the lean variant. `quiet` (refresh after a tab step) changes no agent
        status and adds no warnings; it does no network beyond the cached FX."""
        if Section.BUDGET not in req.options.sections:
            return None
        assert job.brief is not None
        st = self.store
        if not quiet:
            st.update_agent(job, AgentName.BUDGET, AgentStatus.RUNNING, "Calculating costs")
        s = job.sections
        try:
            calc = BudgetCalculator(self.svc.fx, lean=LeanParams.from_settings(self.settings))
            budget, budget_warns = await calc.compute_with_warnings(
                req,
                job.brief,
                visa=_as(s.get(Section.VISA), VisaSection),
                flights=_as(s.get(Section.FLIGHTS), FlightSection),
                hotels=_as(s.get(Section.HOTELS), HotelSection),
                itinerary=_as(s.get(Section.ITINERARY), ItinerarySection),
                dining=_as(s.get(Section.DINING), DiningSection),
                essentials=_as(s.get(Section.ESSENTIALS), EssentialsSection),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("budget_failed", extra={"event": "budget_failed", "agent": "BUDGET", "reason": type(exc).__name__})
            if quiet:
                return None
            job.section_status[Section.BUDGET] = SectionStatus.FAILED
            st.update_agent(job, AgentName.BUDGET, AgentStatus.FAILED, "Cost estimate unavailable", AgentErrorCode.INTERNAL)
            return None
        if quiet:
            return budget
        job.warnings.extend(budget_warns)
        job.section_status[Section.BUDGET] = SectionStatus.OK
        st.update_agent(job, AgentName.BUDGET, AgentStatus.SUCCEEDED, "Costs calculated")
        return budget

    async def _synthesize(self, job: Job, req: PlanRequest, ctx: AgentContext, budget: BudgetSection | None):
        st = self.store
        assert job.brief is not None
        st.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.RUNNING, "Writing the summary")
        s = job.sections
        payload = synth_payload(
            req,
            job.brief,
            visa=_as(s.get(Section.VISA), VisaSection),
            flights=_as(s.get(Section.FLIGHTS), FlightSection),
            hotels=_as(s.get(Section.HOTELS), HotelSection),
            itinerary=_as(s.get(Section.ITINERARY), ItinerarySection),
            dining=_as(s.get(Section.DINING), DiningSection),
            budget=budget,
            warnings=job.warnings,
        )
        try:
            draft, trace = await asyncio.wait_for(SynthesizerAgent(ctx).run(req, payload), self.settings.agent_timeout_seconds)
        except Exception as exc:  # noqa: BLE001
            code = error_code_for(exc)
            logger.warning("synth_failed", extra={"event": "synth_failed", "agent": "SYNTHESIZER", "error_code": code.value})
            st.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.FALLBACK, "Basic summary", code)
            return None
        job.provenance.merge(trace.seen_urls)
        st.update_agent(job, AgentName.SYNTHESIZER, AgentStatus.SUCCEEDED, "Summary ready")
        return draft

    def _assemble(self, job: Job, req: PlanRequest, synth, budget: BudgetSection | None) -> PlanResult:
        assert job.brief is not None
        return assemble(
            job=job,
            req=req,
            brief=job.brief,
            sections=job.sections,
            budget=budget,
            synth=synth,
            official=self.svc.official,
        )

    async def _finish(self, job: Job, result: PlanResult, force_partial: bool = False) -> None:
        if self.settings.link_check_enabled:
            try:
                await asyncio.wait_for(self.svc.link_checker.verify_result(result), 60)
            except Exception as exc:  # noqa: BLE001 - link checking is best effort
                logger.info("link_check_failed", extra={"event": "link_check_failed", "reason": type(exc).__name__})
        status = JobStatus.PARTIAL if force_partial else result.status
        result.status = status
        self.store.set_result(job, result, status)


def _as(value: Any, cls: type):
    return value if isinstance(value, cls) else None


def _has_tab_step(settings: Settings, req: PlanRequest) -> bool:
    return any(st in TAB_STEPS and SECTION_FOR_STEP[st] in req.options.sections for st in settings.enrich_steps)


class StubOrchestrator:
    """Dev-only (AGENT_STUB_MODE with LOG_LEVEL=DEBUG): returns a canned PlanResult after a short delay."""

    def __init__(self, svc: Services) -> None:
        self.svc = svc
        path = svc.settings.stub_result_path or str(Path(__file__).resolve().parents[3] / "contracts" / "examples" / "plan-result.json")
        self._payload = json.loads(Path(path).read_text(encoding="utf-8"))

    async def run(self, job: Job) -> None:
        st = self.svc.store
        st.set_status(job, JobStatus.RUNNING)
        for name in list(job.agents):
            st.update_agent(job, name, AgentStatus.RUNNING, "Working")
            await asyncio.sleep(0.3)
            st.update_agent(job, name, AgentStatus.SUCCEEDED, "Done")
        data = dict(self._payload)
        data["job_id"] = str(job.job_id)
        st.set_result(job, PlanResult.model_validate(data), JobStatus.SUCCEEDED)

    async def finalize_after_timeout(self, job: Job) -> None:
        self.svc.store.set_failed(job, "TIMEOUT", "Job timed out")
