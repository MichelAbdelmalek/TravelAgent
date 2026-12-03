"""T26: Enricher tab steps (order, deadline, cutoff, MODEL_UNRELIABLE, warnings, persistence) with a fake runtime,
plus orchestrator-level checks (mocked HTTP, scripted LLM, no real model)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.agents.base import AgentContext
from app.agents.runtime import LLMUnreachable
from app.llm.client import ChatResult, TokenUsage
from app.models.common import ContentOrigin, JobStatus, Section, Severity
from app.models.request import PlanRequest
from app.models.sections import FlightSection, PlaceSource
from app.orchestration import enrich, fallbacks, tabs
from app.orchestration.deadline import DeadlineScheduler, estimate_tokens
from app.orchestration.enrich import Enricher, Overview
from app.services.link_policy import iter_links

from .conftest import load_example
from .tabs_fixtures import (
    OFFICIAL,
    dining_json,
    hotels_json,
    idea,
    itin_json,
    make_brief,
    make_req,
    named_hotels,
)
from .test_orchestrator_hybrid import FakeLLM, down, make_env, run_job

SYNTH_JSON = json.dumps(
    {
        "title": "Paris family trip",
        "summary": "A relaxed trip with a few cultural stops. Verify visa rules at the official source.",
        "highlights": ["Relaxed pace", "Verify the visa rules", "Prices are unverified"],
    }
)
FLIGHTS_TEXT = "A short grounded explanation of the picks, with prices left unverified."


@pytest.fixture
def req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))


def chunk_days(call) -> list[int]:
    """The day numbers the prompt asks for (return_days in the server-built facts)."""
    facts = json.loads(call.user.split("<trip_facts>\n", 1)[1].split("\n</trip_facts>", 1)[0])
    return facts["return_days"]


def valid_itin():
    """Chunk-aware script: every call gets valid days for exactly the day numbers it asked for."""
    return lambda call: itin_json(chunk_days(call), items=3)


def valid_dining() -> str:
    return dining_json([idea(title="Le Potager du Marais"), idea(title="Chez Legume")])


def valid_hotels() -> str:
    return hotels_json([named_hotels("Paris", "Hotel Fictif")])


GARBAGE = "this is not json"


def good_scripts() -> dict[str, Any]:
    return {"ITINERARY": valid_itin(), "DINING": valid_dining(), "SYNTH": SYNTH_JSON, "HOTELS": valid_hotels(), "FLIGHTS_SUMMARY": FLIGHTS_TEXT}


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@dataclass
class Call:
    step: str
    system: str
    user: str
    max_tokens: int
    schema: dict[str, Any] | None


@dataclass
class FakeRuntime:
    scripts: dict[str, Any]
    clock: Clock | None = None
    advance: dict[str, float] = field(default_factory=dict)
    advance_fn: Callable[[Call], float] | None = None
    events: list[tuple[str, str]] | None = None
    calls: list[Call] = field(default_factory=list)

    async def complete_text(self, *, model, system, user_content, max_tokens, trace=None, json_schema=None, schema_name="output"):
        name = schema_name.upper()
        step = name if name in enrich.KNOWN_STEPS else ("FLIGHTS_SUMMARY" if "<flight_facts>" in user_content else "?")
        call = Call(step, system, user_content, max_tokens, json_schema)
        self.calls.append(call)
        if self.events is not None:
            self.events.append(("call", step))
        if self.clock is not None:
            self.clock.now += self.advance_fn(call) if self.advance_fn else self.advance.get(step, 0.0)
        if trace is not None:
            trace.input_tokens, trace.output_tokens = 500, 100
        v = self.scripts.get(step, GARBAGE)
        if isinstance(v, list):
            v = v.pop(0)
        if isinstance(v, BaseException):
            raise v
        return v(call) if callable(v) else v

    @property
    def steps(self) -> list[str]:
        """Steps in call order, consecutive calls of one step (itinerary chunks) collapsed into one entry."""
        out: list[str] = []
        for c in self.calls:
            if not out or out[-1] != c.step:
                out.append(c.step)
        return out


async def run_enrich(
    settings,
    rt: FakeRuntime,
    *,
    req=None,
    clock: Clock | None = None,
    remaining: float = 900.0,
    mode: bool = True,
    flights: bool = False,
    events: list | None = None,
    **over,
):
    s = settings.model_copy(update=over)
    req = req or make_req()
    brief = make_brief(req)
    clock = clock or rt.clock or Clock()
    rt.clock = clock
    rt.events = events
    sections: dict[Section, Any] = {
        Section.ITINERARY: fallbacks.itinerary_fallback(req, brief, OFFICIAL),
        Section.DINING: fallbacks.dining_fallback(req, brief, OFFICIAL),
        Section.HOTELS: fallbacks.hotels_fallback(req, brief, OFFICIAL),
    }
    if flights:
        sections[Section.FLIGHTS] = FlightSection(picks_summary="Rule based text.")
    originals = dict(sections)
    ctx = AgentContext(settings=s, runtime=rt, web=None, official=OFFICIAL)  # type: ignore[arg-type]
    sched = DeadlineScheduler(s, deadline=clock() + remaining, clock=clock)

    def on_section(section, model, urls, warning):
        if events is not None:
            events.append(("section", section.value))
            if warning is not None:
                events.append(("warning", warning.code))

    res = await Enricher(ctx, sched).run(
        req, brief, sections, None, Overview("T", "S", []), [], mode_allows_llm=mode, on_section=on_section
    )
    return res, sections, originals, req, brief


def codes(res) -> set[str]:
    return {w.code for w in res.warnings}


# ------------------------------------------------------------------ order, schema, warnings


async def test_default_order_schema_tokens_and_ai_written_warnings(settings):
    rt = FakeRuntime(good_scripts())
    events: list = []
    res, sections, originals, req, brief = await run_enrich(settings, rt, events=events)
    assert rt.steps == ["ITINERARY", "DINING", "HOTELS", "SYNTH"]  # FLIGHTS_SUMMARY has no flights text here
    # every call asks for structured output with its own schema (SYNTH too)
    assert all(c.schema is not None for c in rt.calls)
    # design change (chunked itinerary): 8 days -> 3 calls of 3, 3 and 2 days, each with its own cap
    assert [c.max_tokens for c in rt.calls[:3]] == [460, 460, 320] and rt.steps == ["ITINERARY", "DINING", "HOTELS", "SYNTH"]
    assert [chunk_days(c) for c in rt.calls[:3]] == [[1, 2, 3], [4, 5, 6], [7, 8]]
    assert rt.calls[3].max_tokens == 420 and rt.calls[4].max_tokens == 190  # A8: 40 + 1 city x 150; DINING, then HOTELS (SYNTH now follows HOTELS)
    # a validated tab is handed over before the next step starts
    assert [e for e in events if e[0] != "warning"] == [
        ("call", "ITINERARY"), ("call", "ITINERARY"), ("call", "ITINERARY"), ("section", "ITINERARY"),  # published once, at the end
        ("call", "DINING"), ("section", "DINING"),
        ("call", "HOTELS"), ("section", "HOTELS"),
        ("call", "SYNTH"),  # A7: the AI overview runs after HOTELS and sees the final budget
    ]
    for sec in (Section.ITINERARY, Section.DINING, Section.HOTELS):
        assert sections[sec] is not originals[sec] and sections[sec].content_origin == ContentOrigin.AI_DRAFT
    by_code = {w.code: w for w in res.warnings}
    for code in ("ITINERARY_AI_WRITTEN", "DINING_AI_WRITTEN", "HOTELS_AI_WRITTEN"):
        assert by_code[code].severity == Severity.MEDIUM
    assert by_code["ITINERARY_AI_WRITTEN"].message == (
        "The day-by-day plan was written by an AI model from your dates and preferences. It is not verified: "
        "check opening days, hours, prices and travel times before you go."
    )
    assert by_code["DINING_AI_WRITTEN"].message == (
        "Food ideas were written by an AI model. They are not verified restaurants: check menus for your diet "
        "and tell staff about allergies."
    )
    assert by_code["HOTELS_AI_WRITTEN"].message == (
        "Area suggestions were written by an AI model. They are not hotel recommendations: compare places and "
        "prices with the search links."
    )
    assert not any(c.endswith("_RULE_BASED") for c in codes(res))
    assert res.ai_overview and res.ai_tabs == {"ITINERARY", "DINING", "HOTELS"}


async def test_flights_summary_runs_fourth_when_present(settings):
    rt = FakeRuntime(good_scripts())
    res, *_ = await run_enrich(settings, rt, flights=True)
    assert rt.steps == ["ITINERARY", "DINING", "FLIGHTS_SUMMARY", "HOTELS", "SYNTH"]
    assert next(c for c in rt.calls if c.step == "FLIGHTS_SUMMARY").schema is None  # plain-text step


async def test_named_dining_item_is_labelled_and_has_server_verify_links(settings):
    rt = FakeRuntime(good_scripts())
    _, sections, _, _, _ = await run_enrich(settings, rt)
    r = sections[Section.DINING].restaurants[0]
    assert r.ai_generated and r.source == PlaceSource.AI_SUGGESTION and r.name == "Le Potager du Marais"
    assert [ln.url.split("/")[2] for ln in r.verify_links] == ["www.google.com", "www.google.com"]
    assert all(ln.from_tool for ln in r.verify_links)


# ------------------------------------------------------------------ fallbacks per tab


@pytest.mark.parametrize(
    ("step", "section", "bad", "code"),
    [
        ("ITINERARY", Section.ITINERARY, GARBAGE, "ITINERARY_RULE_BASED"),
        ("DINING", Section.DINING, GARBAGE, "DINING_RULE_BASED"),
        ("HOTELS", Section.HOTELS, GARBAGE, "HOTELS_RULE_BASED"),
        # valid JSON, rejected by validation
        ("ITINERARY", Section.ITINERARY, itin_json([1, 2]), "ITINERARY_RULE_BASED"),  # too few days
        ("DINING", Section.DINING, dining_json([idea(title="Duck restaurants"), idea(title="Beef places")]), "DINING_RULE_BASED"),
        ("HOTELS", Section.HOTELS, hotels_json([{"city": "Paris", "hotels": [{"name": "X", "area": "Y", "why": "see https://evil.example.com"}]}]), "HOTELS_RULE_BASED"),
    ],
)
async def test_invalid_output_keeps_the_rule_based_tab_with_the_right_warning(settings, step, section, bad, code):
    scripts = {**good_scripts(), step: bad}
    rt = FakeRuntime(scripts)
    res, sections, originals, _, _ = await run_enrich(settings, rt)
    assert sections[section] is originals[section] and sections[section].content_origin == ContentOrigin.RULES
    w = {x.code: x for x in res.warnings}
    assert w[code].severity == Severity.INFO and "search links only" in w[code].message
    others = {"ITINERARY", "DINING", "HOTELS"} - {step}
    for o in others:
        assert f"{o}_AI_WRITTEN" in w and f"{o}_RULE_BASED" not in w
    assert f"{step}_AI_WRITTEN" not in w
    assert step in rt.steps  # it was tried; one invalid output alone does not stop the others
    assert rt.steps.count(step) == 1


async def test_rejected_diet_tab_reports_the_reason(settings):
    rt = FakeRuntime({**good_scripts(), "DINING": dining_json([idea(title="Duck restaurants"), idea(title="Beef places")])})
    res, *_ = await run_enrich(settings, rt)
    assert res.tab_reasons["DINING"] == "DIET_VIOLATION"


async def test_llm_prices_in_itinerary_fall_back(settings):
    pricey = json.dumps({"days": [{"day": d, "theme": "T", "items": [{"time": "MORNING", "title": "Louvre", "place": "", "note": "Costs 20 EUR"}]} for d in range(1, 9)], "transport_tips": []})
    rt = FakeRuntime({**good_scripts(), "ITINERARY": pricey})
    res, sections, originals, _, _ = await run_enrich(settings, rt)
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY] and "ITINERARY_RULE_BASED" in codes(res)


# ------------------------------------------------------------------ MODEL_UNRELIABLE and timeouts


async def test_two_invalid_outputs_in_a_row_skip_remaining_tabs_but_synth_runs(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE, "DINING": GARBAGE})
    res, sections, originals, _, _ = await run_enrich(settings, rt, flights=True)
    assert rt.steps == ["ITINERARY", "DINING", "FLIGHTS_SUMMARY", "SYNTH"]  # HOTELS skipped, SYNTH and FLIGHTS still run
    assert res.ai_overview and res.ai_flights_summary
    c = codes(res)
    assert {"MODEL_UNRELIABLE", "ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED"} <= c
    assert "LLM_STEP_SKIPPED" not in c and "HOTELS_AI_WRITTEN" not in c
    assert sections[Section.HOTELS] is originals[Section.HOTELS]


async def test_a_valid_output_resets_the_invalid_streak(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE, "SYNTH": GARBAGE, "HOTELS": GARBAGE})
    res, *_ = await run_enrich(settings, rt)
    assert rt.steps == ["ITINERARY", "DINING", "HOTELS", "SYNTH"]  # DINING was valid in between: nothing is skipped
    assert "MODEL_UNRELIABLE" not in codes(res)


async def test_timeouts_do_not_count_as_invalid_outputs(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": TimeoutError(), "DINING": TimeoutError()})
    res, sections, originals, _, _ = await run_enrich(settings, rt)
    assert rt.steps == ["ITINERARY", "DINING", "HOTELS", "SYNTH"]
    assert "MODEL_UNRELIABLE" not in codes(res)
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY]
    assert {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_AI_WRITTEN"} <= codes(res)


async def test_llm_down_skips_everything_after_the_first_call(settings):
    rt = FakeRuntime({"ITINERARY": LLMUnreachable("down")})
    res, sections, originals, _, _ = await run_enrich(settings, rt)
    assert rt.steps == ["ITINERARY"]
    c = codes(res)
    assert {"AI_SUMMARY_UNAVAILABLE", "ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED"} <= c
    assert "LLM_STEP_SKIPPED" not in c and not any(x.endswith("_AI_WRITTEN") for x in c)
    assert all(sections[k] is originals[k] for k in originals)


async def test_deterministic_mode_makes_zero_llm_calls(settings):
    rt = FakeRuntime({})
    res, sections, originals, _, _ = await run_enrich(settings, rt, mode=False)
    assert rt.calls == []
    assert {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED"} <= codes(res)
    assert all(sections[k] is originals[k] for k in originals)


async def test_sections_the_user_did_not_request_are_not_generated(settings):
    req = make_req(sections=["ITINERARY", "BUDGET"])
    rt = FakeRuntime(good_scripts())
    res, *_ = await run_enrich(settings, rt, req=req)
    assert rt.steps == ["ITINERARY", "SYNTH"]
    assert not any(c.startswith(("DINING", "HOTELS")) for c in codes(res))


async def test_unknown_and_disabled_steps_are_ignored(settings):
    rt = FakeRuntime(good_scripts())
    res, *_ = await run_enrich(settings, rt, llm_enrich_steps="HOTELS, bogus ,SYNTH")
    assert rt.steps == ["HOTELS", "SYNTH"]
    assert "ITINERARY_RULE_BASED" not in codes(res)  # the step is not enabled: no warning about it


# ------------------------------------------------------------------ deadline scheduler and phase cutoff


def _est(settings, req, step) -> float:
    brief = make_brief(req)
    plan = {"ITINERARY": tabs.itinerary_plan, "DINING": tabs.dining_plan, "HOTELS": tabs.hotels_plan}[step](req, brief, settings)
    if step == "ITINERARY":  # chunked: the scheduler decides on the first chunk call
        days = tabs.itinerary_chunks(plan, settings)[0]
        system, user = tabs.build_itinerary_chunk_prompt(plan, days)
        max_tokens = tabs.chunk_max_tokens(plan, days, settings)
    else:
        system, user = tabs.build_prompt(step, plan)
        max_tokens = plan.max_tokens
    return (estimate_tokens(system) + estimate_tokens(user)) / settings.llm_expected_prompt_tps + max_tokens / settings.llm_expected_gen_tps


@pytest.mark.parametrize("step", ["ITINERARY", "DINING", "HOTELS"])
async def test_a_step_is_skipped_when_1_3_t_reaches_remaining_minus_75(settings, step):
    req = make_req()
    est = _est(settings, req, step)
    rt = FakeRuntime(good_scripts())
    res, sections, originals, _, _ = await run_enrich(settings, rt, req=req, llm_enrich_steps=step, llm_phase_cutoff_s=1e9, remaining=75 + 1.3 * est - 1)
    if step == "ITINERARY":  # A11.4: the refused first chunk is retried as one-day chunks, which are smaller and may fit
        assert all(len(chunk_days(c)) == 1 for c in rt.calls)
    else:
        assert rt.calls == [] and "LLM_STEP_SKIPPED" in codes(res) and f"{step}_RULE_BASED" in codes(res)
    rt2 = FakeRuntime(good_scripts())
    await run_enrich(settings, rt2, req=req, llm_enrich_steps=step, llm_phase_cutoff_s=1e9, remaining=75 + 1.3 * est + 1)
    assert rt2.steps == [step]


async def test_nothing_starts_after_the_phase_cutoff(settings):
    fast = {"llm_expected_gen_tps": 500.0, "llm_expected_prompt_tps": 500.0}
    # 721 s of job time used (179 s left): the estimate would fit, the cutoff does not allow a new step
    rt = FakeRuntime(good_scripts())
    res, *_ = await run_enrich(settings, rt, remaining=900 - 721, **fast)
    assert rt.calls == [] and "LLM_STEP_SKIPPED" in codes(res)
    assert {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED"} <= codes(res)
    # 719 s used: allowed
    rt2 = FakeRuntime(good_scripts())
    await run_enrich(settings, rt2, remaining=900 - 719, llm_enrich_steps="ITINERARY", **fast)
    assert rt2.steps == ["ITINERARY"]


async def test_the_cutoff_applies_between_steps(settings):
    fast = {"llm_expected_gen_tps": 500.0, "llm_expected_prompt_tps": 500.0}
    clock = Clock()
    # the last itinerary chunk (day 8) ends past 720 s; earlier chunks are instant
    rt = FakeRuntime(good_scripts(), clock=clock, advance_fn=lambda c: 725.0 if c.step == "ITINERARY" and chunk_days(c)[-1] == 8 else 0.0)
    res, sections, originals, _, _ = await run_enrich(settings, rt, clock=clock, remaining=900, **fast)
    assert rt.steps == ["ITINERARY"]
    assert sections[Section.ITINERARY] is not originals[Section.ITINERARY]  # that tab still validated and is kept
    assert {"DINING_RULE_BASED", "HOTELS_RULE_BASED", "LLM_STEP_SKIPPED"} <= codes(res)


async def test_worst_case_total_fake_time_fits_the_job_limit(settings):
    req = make_req(cities=("Paris", "Lyon", "Nice", "Lille"), nights=14)
    clock = Clock()

    def advance(call: Call) -> float:  # 25 tok/s prompt, 9 tok/s generation, always the full cap
        return (estimate_tokens(call.system) + estimate_tokens(call.user)) / 25 + call.max_tokens / 9

    # timeouts never trip MODEL_UNRELIABLE, so all five steps are attempted at their full caps
    scripts = {"ITINERARY": TimeoutError(), "DINING": TimeoutError(), "SYNTH": SYNTH_JSON, "FLIGHTS_SUMMARY": FLIGHTS_TEXT, "HOTELS": TimeoutError()}
    rt = FakeRuntime(scripts, clock=clock, advance_fn=advance)
    t0 = clock()
    await run_enrich(settings, rt, req=req, clock=clock, flights=True)
    assert rt.steps == ["ITINERARY", "DINING", "FLIGHTS_SUMMARY", "HOTELS", "SYNTH"]  # all five fit at the worst case
    assert clock() - t0 <= 900
    # 14 nights, 10 AI days -> 4 itinerary chunks (3, 3, 3, 1 days); every timed-out chunk is still tried
    assert [c.max_tokens for c in rt.calls][:5] == [460, 460, 460, 180, 600]


# ------------------------------------------------------------------ orchestrator level


class TabLLM(FakeLLM):
    """FakeLLM that also answers the three tab prompts (routed by the system prompt)."""

    def __init__(self, *, itin=None, dining=None, hotels=None, hook: Callable[[str], Any] | None = None, **kw) -> None:
        super().__init__(**kw)
        self.itin, self.dining, self.hotels, self.hook = itin, dining, hotels, hook
        self.formats: list[Any] = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        user = messages[-1]["content"]
        if "<trip_facts>" not in user:
            return await super().chat(model, messages, tools, response_format, temperature, max_tokens, tool_choice)
        self.calls.append({"messages": messages, "tools": tools, "max_tokens": max_tokens})
        self.formats.append(response_format)
        sysmsg = messages[0]["content"]
        step = "ITINERARY" if "Itinerary Planner" in sysmsg else "DINING" if "Food Guide" in sysmsg else "HOTELS"
        if self.hook:
            await self.hook(step)
        text = {"ITINERARY": self.itin, "DINING": self.dining, "HOTELS": self.hotels}[step]
        return ChatResult(content=text or "{}", usage=TokenUsage(input_tokens=800, output_tokens=80))


def example_itin() -> str:
    return itin_json(range(1, 11))  # the example request: 10 nights, 11 days, N_gen 10


def example_dining() -> str:
    ideas = [idea(city=c, title=t) for c in ("Paris", "Nice") for t in ("Le Potager", "Chez Legume")]
    return dining_json(ideas)


def example_hotels() -> str:
    return hotels_json([named_hotels("Paris", "Hotel Fictif"), named_hotels("Nice", "Hotel Imaginaire")])


async def test_orchestrator_stores_tabs_labels_and_provenance(settings, monkeypatch, req, orchestrator_cls):
    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels(), flights_text="")
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    job = store.create(req)
    seen: dict[str, Any] = {}

    async def hook(step):  # what is already stored when each tab call starts
        seen[step] = {k.value: getattr(v, "content_origin", None) for k, v in job.sections.items() if hasattr(v, "content_origin")}

    llm.hook = hook
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    result = job.result
    assert result.status == JobStatus.SUCCEEDED
    # each validated tab was in job.sections before the next step began
    assert seen["ITINERARY"]["ITINERARY"] == ContentOrigin.RULES
    assert seen["DINING"]["ITINERARY"] == ContentOrigin.AI_DRAFT and seen["DINING"]["DINING"] == ContentOrigin.RULES
    assert seen["HOTELS"]["DINING"] == ContentOrigin.AI_DRAFT and seen["HOTELS"]["HOTELS"] == ContentOrigin.RULES
    for sec in (result.itinerary, result.dining, result.hotels):
        assert sec.content_origin == ContentOrigin.AI_DRAFT
    assert len(result.itinerary.days) == 11 and result.itinerary.days[0].date.isoformat() == "2027-05-01"
    c = {w.code for w in result.overview.warnings}
    assert {"ITINERARY_AI_WRITTEN", "DINING_AI_WRITTEN", "HOTELS_AI_WRITTEN"} <= c
    assert not {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED"} & c
    # provenance: every server-built link of the AI tabs (verify_links included) is known to the job
    for sec in (result.itinerary, result.dining, result.hotels):
        links = list(iter_links(sec))
        assert links and all(ln.url in job.provenance for ln in links)
    assert any(r.verify_links for r in result.dining.restaurants)
    assert any(h.verify_links for s in result.hotels.city_stays for h in s.recommendations)
    # structured output was requested for each tab call
    assert llm.formats and all(f is not None and f["type"] == "json_schema" for f in llm.formats)


async def test_orchestrator_prompts_carry_no_free_text_allergies_or_accessibility(settings, monkeypatch, req, orchestrator_cls):
    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels())
    await run_job(settings, monkeypatch, req, llm)
    tab_calls = [c for c in llm.calls if "<trip_facts>" in c["messages"][-1]["content"]]
    n_itin = sum("return_days" in c["messages"][-1]["content"] for c in tab_calls)
    assert n_itin >= 1 and len(tab_calls) == n_itin + 2  # itinerary chunks + dining + hotels
    forbidden = ["peanuts", "Child does not eat spicy food", "First time in France", "UAE residence visa", '"interests"', '"LB"', '"t1"', '"t2"', "wheelchair", "step_free"]
    for c in tab_calls:
        blob = c["messages"][0]["content"] + c["messages"][-1]["content"]
        for needle in forbidden:
            assert needle not in blob, needle
        assert "http" not in blob and c["tools"] is None
    dining_user = next(c for c in tab_calls if "diet_tags" in c["messages"][-1]["content"])["messages"][-1]["content"]
    assert '"allergies_present":true' in dining_user and '"diet_tags":["HALAL","GLUTEN_FREE"]' in dining_user


async def test_orchestrator_llm_down_is_succeeded_with_rule_based_warnings(settings, monkeypatch, req, orchestrator_cls):
    llm = FakeLLM(error=down())
    job, result = await run_job(settings, monkeypatch, req, llm)
    assert result.status == JobStatus.SUCCEEDED and len(llm.calls) == 1
    c = {w.code for w in result.overview.warnings}
    assert {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED", "AI_SUMMARY_UNAVAILABLE"} <= c
    for sec in (result.itinerary, result.dining, result.hotels):
        assert sec.content_origin == ContentOrigin.RULES


async def test_orchestrator_deterministic_mode_makes_zero_llm_calls(settings, monkeypatch, req, orchestrator_cls):
    from app.config import PipelineMode

    llm = FakeLLM(error=AssertionError("LLM must not be called"))
    _, result = await run_job(settings, monkeypatch, req, llm, pipeline_mode=PipelineMode.DETERMINISTIC)
    assert llm.calls == []
    assert {"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED"} <= {w.code for w in result.overview.warnings}


async def test_finalize_after_timeout_keeps_tabs_written_before_the_cut(settings, monkeypatch, req, orchestrator_cls):
    async def hook(step):
        if step == "HOTELS":
            await asyncio.sleep(30)  # the job times out while this call is in flight

    llm = TabLLM(itin=example_itin(), dining=example_dining(), hotels=example_hotels(), hook=hook)
    svc, store, orch, http = await make_env(settings, monkeypatch, llm)
    job = store.create(req)
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(orch.run(job), 1.5)
        await orch.finalize_after_timeout(job)
    finally:
        await http.aclose()
    result = job.result
    assert result.status == JobStatus.PARTIAL
    assert result.itinerary.content_origin == ContentOrigin.AI_DRAFT and result.dining.content_origin == ContentOrigin.AI_DRAFT
    assert result.hotels.content_origin == ContentOrigin.RULES
    c = {w.code for w in result.overview.warnings}
    assert {"ITINERARY_AI_WRITTEN", "DINING_AI_WRITTEN", "JOB_TIMEOUT"} <= c and "HOTELS_AI_WRITTEN" not in c

