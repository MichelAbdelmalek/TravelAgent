"""T35/T36/T37: classic vs graph parity (PLAN_AMENDMENT_LANGGRAPH A3.3).

Every scenario runs through BOTH orchestrators with the same scripted LLM, the same fake clock injected into the
DeadlineScheduler and the same mock transports, through the real JobRunner (timeout, cancellation, INTERNAL). The two
runs are compared on the plan's 8 points:

  1. the normalized PlanResult JSON (job_id and generated_at dropped)
  2. job.status
  3. the ORDERED warning codes and messages (result and job workspace)
  4. section_status
  5. the sequence of (agent, status, message, error_code) from a recording JobStore
  6. the job.provenance set
  7. the LLM call sequence (model, max_tokens, sha256 of system+user, response_format name)
  8. the order and sections of the _publish_tab calls

A difference is a bug in the graph, never a reason to change the scenario or a golden file.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from app.config import PipelineMode
from app.jobs.runner import JobRunner
from app.jobs.store import Job, JobStore
from app.llm.client import ChatResult, TokenUsage, ToolCall
from app.models.request import PlanRequest
from app.models.result import SynthesisDraft, SynthOverview
from app.orchestration import fallbacks
from app.orchestration import orchestrator as orch_mod
from app.orchestration.deadline import DeadlineScheduler
from app.orchestration.orchestrator import Services
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains

from .conftest import load_example, orchestrator_class
from .tabs_fixtures import dining_json, hotels_json, idea, itin_json, named_hotels
from .test_flights_agent_hybrid import option, patch_research, research_result
from .test_orchestrator_hybrid import down, searx_handler

# Pre-existing data bug (reported, not fixed here): visa_hints.yaml lists Norway as an unquoted `NO`, which YAML 1.1
# reads as False, so `sorted(official.schengen_members)` raises in the agentic planner (it always fell back). The
# parity harness drops the bogus member so the agentic planner path is really exercised; both orchestrators get it.
_RAW_OFFICIAL = load_official_domains()
OFFICIAL = dataclasses.replace(_RAW_OFFICIAL, schengen_members=frozenset(m for m in _RAW_OFFICIAL.schengen_members if isinstance(m, str)))
SYNTH_JSON = json.dumps(
    {
        "title": "Paris family trip",
        "summary": "A relaxed trip with a few cultural stops. Verify visa rules at the official source.",
        "highlights": ["Relaxed pace", "Verify the visa rules", "Prices are unverified"],
    }
)
FLIGHTS_TEXT = "A short grounded explanation of the picks, with prices left unverified."
GARBAGE = "this is not json"
CLOCK_START = 1000.0


class Clock:
    def __init__(self) -> None:
        self.now = CLOCK_START

    def __call__(self) -> float:
        return self.now


_TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")


def mask_timestamps(v: Any) -> Any:
    """Wall-clock timestamps (accessed_at, ...) differ between two sequential runs; dates without a time stay."""
    if isinstance(v, dict):
        return {k: mask_timestamps(x) for k, x in v.items()}
    if isinstance(v, list):
        return [mask_timestamps(x) for x in v]
    if isinstance(v, str) and _TS.match(v):
        return "<timestamp>"
    return v


def chunk_days(user: str) -> list[int]:
    facts = json.loads(user.split("<trip_facts>\n", 1)[1].split("\n</trip_facts>", 1)[0])
    return facts["return_days"]


def valid_itinerary(user: str) -> str:
    return itin_json(chunk_days(user), items=3)


def valid_dining() -> str:
    return dining_json([idea(city=c, title=t) for c in ("Paris", "Nice") for t in ("Le Potager", "Chez Legume")])


def valid_hotels() -> str:
    return hotels_json([named_hotels("Paris", "Hotel Fictif"), named_hotels("Nice", "Hotel Imaginaire")])


def good_script() -> dict[str, Any]:
    return {
        "ITINERARY": valid_itinerary,
        "DINING": valid_dining(),
        "SYNTH": SYNTH_JSON,
        "FLIGHTS_SUMMARY": FLIGHTS_TEXT,
        "HOTELS": valid_hotels(),
    }


class ScriptLLM:
    """LLMClient stand-in. Routes by prompt, answers from a per-step script, advances the fake clock, records calls
    as (model, max_tokens, sha256(system + user), response_format name) so two runs can be compared."""

    def __init__(self, script: dict[str, Any], clock: Clock, advance: dict[str, float], hook: Callable[[str], Any] | None = None):
        self.script = {k: (list(v) if isinstance(v, list) else v) for k, v in script.items()}
        self.clock = clock
        self.advance = advance
        self.hook = hook
        self.calls: list[tuple] = []

    @staticmethod
    def step_of(messages, tools=None) -> str:
        for t in tools or []:
            name = (t.get("function") or {}).get("name", "")
            if name.startswith("submit_"):
                return name  # agentic call: keyed by the agent's submit tool (submit_trip_brief, submit_visa, ...)
        user, sysmsg = messages[-1]["content"], messages[0]["content"]
        if "<flight_facts>" in user:
            return "FLIGHTS_SUMMARY"
        if "<plan_facts>" in user:
            return "SYNTH"
        if "<trip_facts>" in user:
            return "ITINERARY" if "Itinerary Planner" in sysmsg else "DINING" if "Food Guide" in sysmsg else "HOTELS"
        return "OTHER"

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        step = self.step_of(messages, tools)
        blob = messages[0]["content"] + "\n" + messages[-1]["content"]
        fmt = None
        if response_format:
            fmt = (response_format.get("json_schema") or {}).get("name") or response_format.get("type")
        self.calls.append((model, max_tokens, hashlib.sha256(blob.encode()).hexdigest(), fmt))
        if self.hook is not None:
            await self.hook(step)
        self.clock.now += self.advance.get(step, 0.0)
        v = self.script.get(step, GARBAGE)
        if isinstance(v, list):
            v = v.pop(0) if len(v) > 1 else v[0]
        if isinstance(v, BaseException):
            raise v
        if callable(v):
            v = v(messages[-1]["content"])
        if isinstance(v, ChatResult):
            return v
        return ChatResult(content=v, usage=TokenUsage(input_tokens=800, output_tokens=80))

    async def aclose(self):  # pragma: no cover
        return None


def submit_call(tool: str, payload_fn: Callable[[], dict[str, Any]]) -> Callable[[str], ChatResult]:
    """An agentic model answer: one call of the agent's submit tool with a valid payload."""

    def answer(_user: str) -> ChatResult:
        return ChatResult(
            content="",
            tool_calls=[ToolCall(id="call_1", name=tool, arguments=payload_fn())],
            usage=TokenUsage(input_tokens=800, output_tokens=80),
        )

    return answer


def _example_req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))


def planner_payload() -> dict[str, Any]:
    r = _example_req()
    return fallbacks.deterministic_brief(r, OFFICIAL).model_dump(mode="json")


def synthesis_payload() -> dict[str, Any]:
    r = _example_req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    draft = SynthesisDraft(
        overview=SynthOverview(title="Paris and Nice", summary="A family trip. Verify the visa rules.", highlights=["One", "Two", "Three"], extra_warnings=[]),
        checklist=fallbacks.deterministic_checklist(r, brief),
    )
    return draft.model_dump(mode="json")


class RecordingStore(JobStore):
    def __init__(self, *a, **kw) -> None:
        super().__init__(*a, **kw)
        self.agent_log: list[tuple] = []

    def update_agent(self, job, name, status=None, message=None, error_code=None):
        self.agent_log.append((name.value, status.value if status else None, message, error_code.value if error_code else None))
        super().update_agent(job, name, status, message, error_code)


@dataclass
class Scenario:
    id: str
    mode: PipelineMode = PipelineMode.HYBRID
    script: dict[str, Any] = field(default_factory=good_script)
    advance: dict[str, float] = field(default_factory=dict)
    overrides: dict[str, Any] = field(default_factory=dict)
    sections: list[str] | None = None
    sched_budget: float = 900.0
    max_tokens_per_job: int = 1_000_000
    builder_failure: bool = False
    job_timeout_s: float | None = None  # real seconds, for the timeout scenarios
    hang_on: str | None = None  # step whose LLM call blocks (timeout / cancellation)
    cancel_on: str | None = None
    expect: dict[str, Any] = field(default_factory=dict)  # sanity expectations so a scenario can never pass vacuously


@dataclass
class Trace:
    result: dict[str, Any] | None
    status: str
    result_warnings: list[tuple[str, str]]
    job_warnings: list[tuple[str, str]]
    section_status: dict[str, str]
    agent_log: list[tuple]
    provenance: list[str]
    llm_calls: list[tuple]
    published: list[tuple]
    error: dict[str, Any] | None


def clocked(cls, clock: Clock, budget: float):
    class Clocked(cls):  # type: ignore[valid-type, misc]
        def _scheduler(self, deadline: float) -> DeadlineScheduler:  # same fake clock for both orchestrators
            return DeadlineScheduler(self.settings, deadline=CLOCK_START + budget, clock=clock)

    return Clocked


async def run_scenario(name: str, sc: Scenario, settings, monkeypatch) -> tuple[Trace, ScriptLLM, Job]:
    monkeypatch.setattr(orch_mod, "build_visa_hybrid", orch_mod.build_visa_hybrid)  # restored by monkeypatch
    patch_research(
        monkeypatch,
        research_result([option(1, 900, carriers=("EK",), stops=0), option(2, 700, carriers=("AF",), stops=1, dur=640)], observations=2),
    )
    if sc.builder_failure:

        async def boom(*a, **kw):
            raise RuntimeError("builder blew up")

        monkeypatch.setattr(orch_mod, "build_visa_hybrid", boom)
    data = load_example("plan-request.json")
    if sc.sections is not None:
        data["options"]["sections"] = sc.sections
    req = PlanRequest.model_validate(data)

    clock = Clock()
    hang = asyncio.Event()
    reached = asyncio.Event()

    async def hook(step: str) -> None:
        if sc.hang_on == step or sc.cancel_on == step:
            reached.set()
            await hang.wait()  # never set: blocks until the job times out or is cancelled

    llm = ScriptLLM(sc.script, clock, sc.advance, hook if (sc.hang_on or sc.cancel_on) else None)
    s = settings.model_copy(
        update={
            "deterministic_stage_timeout_s": 20.0,
            "pipeline_mode": sc.mode,
            "job_timeout_seconds": int(sc.job_timeout_s) if sc.job_timeout_s else 900,
            "max_tokens_per_job": sc.max_tokens_per_job,
            **sc.overrides,
        }
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(searx_handler))
    store = RecordingStore(3600, sc.max_tokens_per_job)
    svc = Services(
        settings=s,
        store=store,
        llm=llm,  # type: ignore[arg-type]
        http=http,
        official=OFFICIAL,
        cache=ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
        fx=FxService(http, "http://fx.test"),
        link_checker=LinkChecker(http, s),
    )
    orch = clocked(orchestrator_class(name), clock, sc.sched_budget)(svc)
    published: list[tuple] = []
    original = orch._publish_tab

    def record(job, section, model, urls, warning):
        published.append((section.value, warning.code, tuple(sorted(urls))))
        original(job, section, model, urls, warning)

    orch._publish_tab = record  # type: ignore[method-assign]

    runner = JobRunner(s, store, orch)
    job = store.create(req)
    try:
        task = asyncio.create_task(runner._run(job))
        job.task = task
        if sc.cancel_on:
            await asyncio.wait_for(reached.wait(), 30)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            await asyncio.wait_for(task, 60)
    finally:
        hang.set()
        await http.aclose()

    result = job.result
    norm = None
    rw: list[tuple[str, str]] = []
    if result is not None:
        norm = result.model_dump(mode="json")
        norm.pop("job_id", None)
        norm.pop("generated_at", None)
        norm = mask_timestamps(norm)
        rw = [(w.code, w.message) for w in result.overview.warnings]
    trace = Trace(
        result=norm,
        status=job.status.value,
        result_warnings=rw,
        job_warnings=[(w.code, w.message) for w in job.warnings],
        section_status={k.value: v.value for k, v in job.section_status.items()},
        agent_log=list(store.agent_log),
        provenance=sorted(job.provenance._full),  # noqa: SLF001
        llm_calls=list(llm.calls),
        published=published,
        error=job.error,
    )
    return trace, llm, job


def scenarios() -> list[Scenario]:
    flights_only = ["FLIGHTS"]
    no_itin_dining = ["VISA", "FLIGHTS", "HOTELS", "ESSENTIALS", "BUDGET"]
    return [
        Scenario("hybrid_ok", expect={"status": "SUCCEEDED", "published": 3, "llm_calls_min": 5}),
        Scenario("hybrid_llm_down", script={k: down() for k in good_script()}, expect={"status": "SUCCEEDED", "llm_calls": 1}),
        Scenario(
            "hybrid_invalid_twice",
            script={**good_script(), "ITINERARY": GARBAGE, "DINING": GARBAGE},
            expect={"status": "SUCCEEDED", "codes": {"MODEL_UNRELIABLE"}},
        ),
        Scenario(
            "hybrid_invalid_valid_invalid",
            script={**good_script(), "ITINERARY": GARBAGE, "SYNTH": GARBAGE, "FLIGHTS_SUMMARY": GARBAGE},
            expect={"status": "SUCCEEDED", "codes": {"MODEL_UNRELIABLE", "DINING_AI_WRITTEN"}},
        ),
        Scenario("hybrid_slow_deadline_skip", sched_budget=140.0, expect={"status": "SUCCEEDED", "codes": {"LLM_STEP_SKIPPED"}}),
        Scenario(
            "hybrid_past_cutoff",
            overrides={"llm_phase_cutoff_s": 1.0},
            advance={"ITINERARY": 5.0},
            expect={"status": "SUCCEEDED", "codes": {"LLM_STEP_SKIPPED"}},
        ),
        Scenario(
            "hybrid_token_budget",
            max_tokens_per_job=1000,
            overrides={"max_tokens_per_job": 1000},
            expect={"status": "SUCCEEDED"},
        ),
        Scenario("hybrid_step_unexpected_error", script={**good_script(), "DINING": RuntimeError("boom")}, expect={"status": "SUCCEEDED"}),
        Scenario("hybrid_step_timeout", script={**good_script(), "DINING": TimeoutError()}, expect={"status": "SUCCEEDED"}),
        Scenario(
            "hybrid_unreachable_midway",
            script={**good_script(), "DINING": down()},
            expect={"status": "SUCCEEDED", "codes": {"AI_SUMMARY_UNAVAILABLE"}},
        ),
        Scenario("hybrid_no_itinerary_dining", sections=no_itin_dining, expect={"status": "SUCCEEDED"}),
        Scenario("hybrid_flights_only", sections=flights_only, expect={}),
        Scenario("hybrid_builder_failure", builder_failure=True, expect={}),
        Scenario(
            "hybrid_task_routing_two_models",
            overrides={"llm_task_models": json.dumps({"DINING": ["m2:1b"]}), "llm_approved_models": "qwen3:4b-instruct-2507-q4_K_M,m2:1b", "llm_model_swap_s": 5.0},
            expect={"status": "SUCCEEDED", "models": {"m2:1b", "qwen3:4b-instruct-2507-q4_K_M"}},
        ),
        Scenario(
            "hybrid_task_routing_swap_penalty_skips_a_step",
            overrides={"llm_task_models": json.dumps({"DINING": ["m2:1b"]}), "llm_approved_models": "qwen3:4b-instruct-2507-q4_K_M,m2:1b", "llm_model_swap_s": 800.0},
            expect={"status": "SUCCEEDED", "codes": {"LLM_STEP_SKIPPED"}, "models_absent": {"m2:1b"}},
        ),
        Scenario("hybrid_ok_tabs_disabled_steps", overrides={"llm_enrich_steps": "SYNTH"}, expect={"status": "SUCCEEDED"}),
        Scenario("hybrid_unknown_step_in_config", overrides={"llm_enrich_steps": "BOGUS,SYNTH,ITINERARY"}, expect={"status": "SUCCEEDED"}),
        Scenario("hybrid_no_enrich_steps", overrides={"llm_enrich_steps": ""}, expect={"llm_calls": 0}),
        Scenario(
            "hybrid_timeout_in_enrichment",
            script=good_script(),
            hang_on="HOTELS",
            job_timeout_s=3,
            expect={"status": "PARTIAL", "codes": {"JOB_TIMEOUT"}},
        ),
        Scenario("hybrid_cancelled", cancel_on="DINING", expect={"status": "CANCELLED"}),
        Scenario("agentic_llm_down", mode=PipelineMode.AGENTIC, script={}, expect={"status": "PARTIAL", "codes": {"PLANNER_FALLBACK"}}),
        Scenario(
            "agentic_planner_submits_brief",
            mode=PipelineMode.AGENTIC,
            script={"submit_trip_brief": submit_call("submit_trip_brief", planner_payload)},
            expect={"status": "PARTIAL", "agents": [("PLANNER", "SUCCEEDED")], "codes_absent": {"PLANNER_FALLBACK"}},
        ),
        Scenario(
            "agentic_planner_and_synth_submit",
            mode=PipelineMode.AGENTIC,
            script={
                "submit_trip_brief": submit_call("submit_trip_brief", planner_payload),
                "submit_synthesis": submit_call("submit_synthesis", synthesis_payload),
            },
            expect={"llm_calls_min": 3, "agents": [("PLANNER", "SUCCEEDED"), ("SYNTHESIZER", "SUCCEEDED")]},
        ),
        Scenario(
            "agentic_sections_subset",
            mode=PipelineMode.AGENTIC,
            sections=["FLIGHTS", "BUDGET"],
            script={"submit_trip_brief": submit_call("submit_trip_brief", planner_payload)},
            expect={},
        ),
        Scenario(
            "agentic_timeout_in_planner",
            mode=PipelineMode.AGENTIC,
            hang_on="submit_trip_brief",
            job_timeout_s=3,
            expect={"status": "FAILED"},
        ),
        Scenario(
            "agentic_timeout_in_specialists",
            mode=PipelineMode.AGENTIC,
            script={"submit_trip_brief": submit_call("submit_trip_brief", planner_payload)},
            hang_on="submit_visa",
            job_timeout_s=3,
            expect={"status": "PARTIAL", "codes": {"JOB_TIMEOUT"}},
        ),
        Scenario("agentic_cancelled", mode=PipelineMode.AGENTIC, cancel_on="submit_trip_brief", expect={"status": "CANCELLED"}),
        Scenario("deterministic_ok", mode=PipelineMode.DETERMINISTIC, expect={"status": "SUCCEEDED", "llm_calls": 0}),
        Scenario(
            "deterministic_flights_only",
            mode=PipelineMode.DETERMINISTIC,
            sections=flights_only,
            expect={"llm_calls": 0},
        ),
        Scenario("deterministic_builder_failure", mode=PipelineMode.DETERMINISTIC, builder_failure=True, expect={"llm_calls": 0}),
    ]


def _check_expectations(sc: Scenario, t: Trace) -> None:
    """Sanity: the scenario really exercised what its name says (guards against comparing two empty runs)."""
    e = sc.expect
    if "status" in e:
        assert t.status == e["status"], (sc.id, t.status)
    if "llm_calls" in e:
        assert len(t.llm_calls) == e["llm_calls"], (sc.id, len(t.llm_calls))
    if "llm_calls_min" in e:
        assert len(t.llm_calls) >= e["llm_calls_min"], (sc.id, len(t.llm_calls))
    if "published" in e:
        assert len(t.published) == e["published"], (sc.id, t.published)
    for agent, status in e.get("agents", []):
        assert any(a == agent and st == status for a, st, _m, _c in t.agent_log), (sc.id, agent, status)
    if "models" in e:
        assert e["models"] <= {c[0] for c in t.llm_calls}, (sc.id, {c[0] for c in t.llm_calls})
    if "models_absent" in e:
        assert not (e["models_absent"] & {c[0] for c in t.llm_calls}), sc.id
    if "codes_absent" in e:
        got = {c for c, _ in t.job_warnings} | {c for c, _ in t.result_warnings}
        assert not (e["codes_absent"] & got), (sc.id, e["codes_absent"] & got)
    if "codes" in e:
        got = {c for c, _ in t.job_warnings} | {c for c, _ in t.result_warnings}
        assert e["codes"] <= got, (sc.id, e["codes"] - got)


@pytest.mark.parametrize("sc", scenarios(), ids=lambda s: s.id)
async def test_graph_matches_classic_on_the_scenario_matrix(sc, settings, monkeypatch):
    classic, _, _ = await run_scenario("classic", sc, settings, monkeypatch)
    graph, _, _ = await run_scenario("graph", sc, settings, monkeypatch)
    _check_expectations(sc, classic)
    # the 8 comparison points, each its own assertion so a failure names the point
    assert graph.result == classic.result, "1. normalized PlanResult"
    assert graph.status == classic.status, "2. job.status"
    assert graph.result_warnings == classic.result_warnings, "3a. ordered result warnings"
    assert graph.job_warnings == classic.job_warnings, "3b. ordered job warnings"
    assert graph.section_status == classic.section_status, "4. section_status"
    assert graph.agent_log == classic.agent_log, "5. (agent, status, message, error_code) sequence"
    assert graph.provenance == classic.provenance, "6. provenance set"
    assert graph.llm_calls == classic.llm_calls, "7. LLM call sequence"
    assert graph.published == classic.published, "8. _publish_tab order and sections"
    assert graph.error == classic.error, "job.error"
