"""A7.12 wiring: budget refresh after the tab steps, SYNTH after HOTELS, the LEAN_TEXT step and its validator, the
lean plan in the finished job (LLM off, LLM on, scheduler says no)."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest

from app.agents.base import AgentContext
from app.config import PipelineMode
from app.jobs.store import JobStore
from app.models.common import Money, Section
from app.models.sections import BudgetSection, ItinerarySection
from app.orchestration import enrich, fallbacks, lean_text
from app.orchestration.deadline import DeadlineScheduler
from app.orchestration.enrich import Enricher, Overview
from app.orchestration.orchestrator import Services
from app.services.budget import BudgetCalculator
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.lean_plan import LeanParams
from app.services.link_checker import LinkChecker

from .conftest import orchestrator_class
from .tabs_fixtures import OFFICIAL, make_brief, make_req
from .test_enrich_tabs import SYNTH_JSON, Clock, FakeRuntime, good_scripts
from .test_flights_agent_hybrid import option, patch_research, research_result
from .test_lean_plan import lean_budget
from .test_orchestrator_hybrid import FakeLLM, searx_handler
from .test_orchestrator_hybrid import req as hybrid_req  # noqa: F401  (fixture)


async def run_with_budget(settings, rt, budget, *, refresh=None, remaining=900.0, **over):
    s = settings.model_copy(update=over)
    req = make_req()
    brief = make_brief(req)
    clock = Clock()
    rt.clock = clock
    sections = {
        Section.ITINERARY: fallbacks.itinerary_fallback(req, brief, OFFICIAL),
        Section.DINING: fallbacks.dining_fallback(req, brief, OFFICIAL),
        Section.HOTELS: fallbacks.hotels_fallback(req, brief, OFFICIAL),
    }
    ctx = AgentContext(settings=s, runtime=rt, web=None, official=OFFICIAL)  # type: ignore[arg-type]
    sched = DeadlineScheduler(s, deadline=clock() + remaining, clock=clock)
    res = await Enricher(ctx, sched).run(
        req, brief, sections, budget, Overview("T", "S", ["h"]), [], mode_allows_llm=True,
        on_section=lambda *a: None, refresh_budget=refresh,
    )
    return res, sections


def lean_text_script(budget: BudgetSection, extra: str = ""):
    def script(_call):
        facts, _ = lean_text.payload(budget, "en", ["Paris"], "France")
        return json.dumps({"paragraph": f"Your budget is {facts['budget']}; the lean version costs about {facts['lean_total']}.{extra}"})

    return script


# ------------------------------------------------------------------ LEAN_TEXT validator


def test_lean_text_validator_accepts_grounded_numbers_only():
    allowed = {"500", "805", "161"}
    ok = json.dumps({"paragraph": "The lean version costs about USD 805, which is 161% of your USD 500 budget."})
    assert lean_text.validate(ok, allowed) is not None
    for bad in (
        "The lean version costs about USD 806.",  # a number that is not in the payload
        "See https://evil.example.com for USD 805.",  # a URL
        "Visit evil.example.com, USD 805.",  # a domain
        "**USD 805** is the figure.",  # markup
        "<b>USD 805</b>",  # html
        "x" * 401,  # too long
        "",
    ):
        assert lean_text.validate(json.dumps({"paragraph": bad}), allowed) is None, bad
    assert lean_text.validate("not json", allowed) is None


async def test_lean_text_payload_holds_formatted_figures_codes_and_places_only():
    b, *_ = await lean_budget()
    facts, allowed = lean_text.payload(b, "en", ["Amsterdam"], "Netherlands")
    assert set(facts) == {"currency", "budget", "plan_total", "plan_budget_pct", "lean_total", "lean_budget_pct", "lean_fits",
                          "shorter_trip_nights", "trade_off_codes", "destination", "cities", "output_language"}
    assert facts["budget"] == "USD 500" and "500" in allowed and set(facts["trade_off_codes"]) >= {"HOSTEL_BED", "NO_CHANGE_DATES"}
    blob = json.dumps(facts)
    assert "http" not in blob and "traveler" not in blob.lower()


# ------------------------------------------------------------------ the step


async def test_lean_text_step_adds_an_ai_labelled_paragraph_with_one_call(settings):
    b, *_ = await lean_budget()
    rt = FakeRuntime({"LEAN_TEXT": lean_text_script(b)})
    res, _ = await run_with_budget(settings, rt, b, llm_enrich_steps="LEAN_TEXT")
    assert [c.step for c in rt.calls] == ["LEAN_TEXT"] and rt.calls[0].max_tokens == settings.lean_text_max_tokens
    plan = res.budget.lean_plan
    assert plan.intro_ai_generated is True and plan.intro_text.startswith("Your budget is USD 500")
    assert plan.total_in_scope == b.lean_plan.total_in_scope  # deterministic figures untouched


async def test_lean_text_with_a_number_not_in_the_payload_is_dropped_but_the_plan_stays(settings):
    b, *_ = await lean_budget()
    rt = FakeRuntime({"LEAN_TEXT": lean_text_script(b, extra=" It saves USD 987654.")})
    res, _ = await run_with_budget(settings, rt, b, llm_enrich_steps="LEAN_TEXT")
    lp_ = res.budget.lean_plan
    assert lp_ is not None and lp_.intro_text.startswith("A lower-cost version of the same dates") and not lp_.intro_ai_generated  # fixed template (A8.9b)


async def test_lean_text_scheduler_says_no_means_no_intro_but_the_lean_plan_is_present(settings):
    b, *_ = await lean_budget()
    rt = FakeRuntime({"LEAN_TEXT": lean_text_script(b)})
    res, _ = await run_with_budget(settings, rt, b, remaining=1.0, llm_enrich_steps="LEAN_TEXT")
    assert rt.calls == [] and res.budget.lean_plan is not None and not res.budget.lean_plan.intro_ai_generated


async def test_lean_text_is_skipped_without_a_lean_plan_and_adds_at_most_one_call(settings):
    b, *_ = await lean_budget(amount=6000)  # under budget: no lean plan
    rt = FakeRuntime({"LEAN_TEXT": "{}"})
    await run_with_budget(settings, rt, b, llm_enrich_steps="LEAN_TEXT")
    assert rt.calls == []
    lean, *_ = await lean_budget()
    base = FakeRuntime(good_scripts())
    await run_with_budget(settings, base, lean, llm_enrich_steps="ITINERARY,DINING,HOTELS,SYNTH")
    with_lean = FakeRuntime({**good_scripts(), "LEAN_TEXT": lean_text_script(lean)})
    await run_with_budget(settings, with_lean, lean)
    assert len(with_lean.calls) - len(base.calls) <= 1


# ------------------------------------------------------------------ refresh and SYNTH order


async def test_budget_is_refreshed_after_every_validated_tab_and_synth_sees_the_final_one(settings):
    first, *_ = await lean_budget()
    final = first.model_copy(update={"total_in_scope": Money(amount=Decimal("4321.00"), currency="USD")})
    seen: list[int] = []

    async def refresh():
        seen.append(len(seen) + 1)
        return final

    rt = FakeRuntime(good_scripts())
    res, _ = await run_with_budget(settings, rt, first, refresh=refresh)
    assert seen == [1, 2, 3] and res.budget is final  # ITINERARY, DINING, HOTELS
    synth_call = next(c for c in rt.calls if c.step == "SYNTH")
    # A14.T2: the overview gets the budget status only, never an amount
    assert "4321" not in synth_call.user and "\"status\"" in synth_call.user and rt.steps.index("HOTELS") < rt.steps.index("SYNTH")


async def test_ai_overview_with_a_stale_money_figure_falls_back_to_the_rule_based_text(settings):
    first, *_ = await lean_budget()
    x = int(first.total_in_scope.amount)
    final = first.model_copy(update={"total_in_scope": Money(amount=Decimal("7777.00"), currency="USD")})

    async def refresh():
        return final

    overview = json.dumps({"title": "Trip", "summary": f"The estimate is about USD {x} against your budget. Verify visa rules officially.",
                           "highlights": ["Verify visa rules"]})
    rt = FakeRuntime({**good_scripts(), "SYNTH": overview})
    res, _ = await run_with_budget(settings, rt, first, refresh=refresh, llm_enrich_steps="SYNTH,HOTELS")
    assert res.ai_overview is False and str(x) not in res.overview.summary
    assert any(h.startswith("Lean version: about") for h in res.overview.highlights)
    # a consistent AI overview (SYNTH after the refresh) is kept
    rt2 = FakeRuntime({**good_scripts(), "SYNTH": SYNTH_JSON})
    res2, _ = await run_with_budget(settings, rt2, first, refresh=refresh, llm_enrich_steps="HOTELS,SYNTH")
    assert res2.ai_overview is True


async def test_a_failing_refresh_keeps_the_previous_budget(settings):
    first, *_ = await lean_budget()

    async def refresh():
        raise RuntimeError("boom")

    res, sections = await run_with_budget(settings, FakeRuntime(good_scripts()), first, refresh=refresh)
    assert res.budget is first and isinstance(sections[Section.ITINERARY], ItinerarySection)


# ------------------------------------------------------------------ finished jobs


@pytest.fixture
def tight_req(hybrid_req):  # noqa: F811
    hybrid_req.budget.amount = Decimal(900)
    return hybrid_req


def fx_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/latest"):
        to = request.url.params["to"]
        return httpx.Response(200, json={"date": "2026-12-01", "rates": {to: 1.1}})
    return searx_handler(request)


async def run_fx_job(settings, monkeypatch, req, llm, **overrides):
    """Like test_orchestrator_hybrid.run_job, with a working FX endpoint so the budget is not mixed-currency."""
    patch_research(monkeypatch, research_result([option(1, 900, carriers=("EK",), stops=0), option(2, 700, carriers=("AF",), stops=1, dur=640)], observations=2))
    s = settings.model_copy(update={"deterministic_stage_timeout_s": 20.0, **overrides})
    http = httpx.AsyncClient(transport=httpx.MockTransport(fx_handler))
    store = JobStore(3600, 10_000)
    svc = Services(settings=s, store=store, llm=llm, http=http, official=OFFICIAL,  # type: ignore[arg-type]
                   cache=ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
                   fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, s))
    job = store.create(req)
    try:
        await orchestrator_class()(svc).run(job)
    finally:
        pass
    assert job.result is not None
    return job, job.result, svc


async def test_deterministic_job_has_the_lean_plan_equal_to_the_calculator_output(settings, monkeypatch, tight_req, orchestrator_cls):
    llm = FakeLLM(error=AssertionError("LLM must not be called"))
    job, result, svc = await run_fx_job(settings, monkeypatch, tight_req, llm, pipeline_mode=PipelineMode.DETERMINISTIC)
    b = result.budget
    assert b.status.value == "OVER" and b.lean_plan is not None and b.minimum_estimate == b.lean_plan.total_in_scope
    assert any(h.startswith("Lean version: about") for h in result.overview.highlights)
    calc = BudgetCalculator(svc.fx, lean=LeanParams.from_settings(settings))
    again = await calc.compute(
        tight_req, fallbacks.deterministic_brief(tight_req, OFFICIAL), visa=result.visa, flights=result.flights, hotels=result.hotels, itinerary=result.itinerary,
        dining=result.dining, essentials=result.essentials,
    )
    assert again.lean_plan is not None and again.lean_plan.total_in_scope == b.lean_plan.total_in_scope
    assert result.visa.funds_check.plan_estimate == b.total_in_scope  # the visa funds check follows the final budget


async def test_hybrid_job_with_the_scheduler_saying_no_still_has_the_lean_plan_without_intro(settings, monkeypatch, tight_req, orchestrator_cls):
    job, result, _ = await run_fx_job(settings, monkeypatch, tight_req, FakeLLM(), job_timeout_seconds=5)
    assert result.budget.lean_plan is not None and not result.budget.lean_plan.intro_ai_generated and result.budget.lean_plan.intro_text.startswith("A lower-cost version")
    assert "LEAN_TEXT" not in settings.enrich_steps and enrich.STEP_LEAN_TEXT in enrich.KNOWN_STEPS  # A8: off by default


async def test_job_budget_activity_line_matches_the_published_itinerary(settings, monkeypatch, tight_req, orchestrator_cls):
    job, result, _ = await run_fx_job(settings, monkeypatch, tight_req, FakeLLM(), pipeline_mode=PipelineMode.DETERMINISTIC)
    costs = sum((i.estimated_cost.amount for d in result.itinerary.days for i in d.items if i.estimated_cost), Decimal(0))
    act = [ln for ln in result.budget.lines if ln.category.value == "ACTIVITIES"]
    assert act and (costs == 0 or sum(ln.amount.amount for ln in act) >= costs)
