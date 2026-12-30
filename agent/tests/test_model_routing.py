"""T39: per-task model routing (docs/process/PLAN_AMENDMENT_LANGGRAPH.md A3.5): defaults, the map, validation, the ladder rule,
per-model EWMA, the swap penalty, the cache key and the model-pull list."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import openai
import pydantic
import pytest

from app.agents.runtime import (
    AgentRuntime,
    AgentUpstreamError,
    AgentValidationFailed,
    LLMUnreachable,
    ModelNotFound,
    ModelUnavailable,
    is_model_error,
)
from app.config import Settings
from app.llm.routing import TASKS, ModelRouter, approved_models, parse_task_models
from app.orchestration.deadline import DeadlineScheduler
from app.services.usage import UsageTracker

from .conftest import SECRET
from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich

DEFAULT = "qwen3:4b-instruct-2507-q4_K_M"
REPO = Path(__file__).resolve().parents[2]


def make(**kw) -> Settings:
    return Settings(agent_hmac_secret=SECRET, llm_base_url="http://llm.test/v1", searxng_url="http://searx.test", **kw)


def routed(**kw) -> Settings:
    return make(llm_approved_models=f"{DEFAULT},m2:1b,m3:3b", **kw)


# ------------------------------------------------------------------ defaults and the map


def test_default_resolves_every_task_to_the_single_tested_model():
    s = make()
    r = ModelRouter(s)
    assert set(TASKS) == {
        "PLANNER", "SPECIALIST_VISA", "SPECIALIST_FLIGHTS", "SPECIALIST_HOTELS", "SPECIALIST_ITINERARY",
        "SPECIALIST_DINING", "SPECIALIST_ESSENTIALS", "SYNTH_AGENTIC", "SYNTH", "FLIGHTS_SUMMARY", "ITINERARY",
        "DINING", "HOTELS", "VISA_EXPLAIN", "MENU_READ", "REVIEW_SUMMARY", "LEAN_TEXT", "ENTRY_EXTRACT",
    }  # fmt: skip
    for task in TASKS:
        assert r.ladder(task) == [DEFAULT] and r.resolve(task) == [DEFAULT] and r.primary(task) == DEFAULT
    assert s.task_models == {} and s.approved_models == [DEFAULT]
    assert not r.needs_listing


def test_role_variables_are_the_fallback_for_unmapped_tasks():
    s = make(llm_model_planner="p:1", llm_model_specialist="s:1", llm_model_synth="y:1", llm_approved_models="p:1,s:1,y:1")
    r = ModelRouter(s)
    assert r.primary("PLANNER") == "p:1"
    assert r.primary("SPECIALIST_DINING") == "s:1" and r.primary("SPECIALIST_VISA") == "s:1"
    for task in ("SYNTH_AGENTIC", "SYNTH", "FLIGHTS_SUMMARY", "ITINERARY", "DINING", "HOTELS"):
        assert r.primary(task) == "y:1"
    assert r.primary("ENTRY_EXTRACT") == "s:1"
    assert sorted(s.approved_models) == ["p:1", "s:1", "y:1"]


def test_the_map_overrides_and_accepts_a_string_or_a_list():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT], "HOTELS": "m3:3b"}))
    r = ModelRouter(s)
    assert r.ladder("DINING") == ["m2:1b", DEFAULT] and r.ladder("HOTELS") == ["m3:3b"]
    assert r.ladder("ITINERARY") == [DEFAULT]
    assert r.needs_listing


# ------------------------------------------------------------------ startup validation


@pytest.mark.parametrize(
    "kw",
    [
        {"llm_task_models": json.dumps({"DINING": ["not-approved:1"]})},  # not in LLM_APPROVED_MODELS
        {"llm_task_models": json.dumps({"DINING": ["bad tag!"]}), "llm_approved_models": "bad tag!"},  # invalid characters
        {"llm_task_models": json.dumps({"DINING": [";rm -rf /"]}), "llm_approved_models": ";rm -rf /"},
        {"llm_task_models": json.dumps({"NOPE": [DEFAULT]})},  # unknown task
        {"llm_task_models": "{not json"},
        {"llm_task_models": "[1, 2]"},
        {"llm_task_models": json.dumps({"DINING": []})},
        {"llm_task_models": json.dumps({"DINING": [5]})},
        {"llm_approved_models": "a:1", "llm_model_planner": "b:1"},
    ],
)
def test_invalid_or_unapproved_routing_is_rejected_at_startup(kw):
    with pytest.raises((pydantic.ValidationError, ValueError)):
        make(**kw)


def test_valid_routing_is_accepted():
    s = routed(llm_task_models=json.dumps({"ITINERARY": ["m3:3b", "m2:1b", DEFAULT]}))
    assert s.task_models == {"ITINERARY": ["m3:3b", "m2:1b", DEFAULT]}
    assert parse_task_models("") == {} and parse_task_models("  ") == {}
    assert approved_models(s) == [DEFAULT, "m2:1b", "m3:3b"]


# ------------------------------------------------------------------ the ladder rule


class Boom(Exception):
    pass


async def test_ladder_moves_only_on_model_not_found():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT]}))
    calls: list[str] = []

    async def not_found_first(model):
        calls.append(model)
        if model == "m2:1b":
            raise ModelNotFound("404")
        return "ok"

    r = ModelRouter(s)
    assert await r.call("DINING", not_found_first) == "ok"
    assert calls == ["m2:1b", DEFAULT]
    calls.clear()
    assert await r.call("DINING", not_found_first) == "ok"  # the missing rung is remembered
    assert calls == [DEFAULT]


@pytest.mark.parametrize("exc", [TimeoutError(), AgentValidationFailed("invalid output"), AgentUpstreamError("500"), LLMUnreachable("down"), Boom()])
async def test_ladder_does_not_move_on_timeout_invalid_output_or_other_errors(exc):
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT]}))
    calls: list[str] = []

    async def fn(model):
        calls.append(model)
        raise exc

    with pytest.raises(type(exc)):
        await ModelRouter(s).call("DINING", fn)
    assert calls == ["m2:1b"]  # exactly one attempt, no swap to the second rung


async def test_no_rung_left_raises_model_unavailable_for_that_task_only():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", "m3:3b"]}))
    r = ModelRouter(s)

    async def always_missing(model):
        raise ModelNotFound("404")

    with pytest.raises(ModelUnavailable):
        await r.call("DINING", always_missing)
    assert r.resolve("DINING") == []
    with pytest.raises(ModelUnavailable):
        await r.call("DINING", always_missing)  # no rung left, nothing is tried
    assert r.resolve("ITINERARY") == [DEFAULT]  # other tasks are unaffected
    assert issubclass(ModelUnavailable, AgentUpstreamError) and not issubclass(ModelUnavailable, LLMUnreachable)


async def test_single_model_default_is_retried_every_call_like_before_routing():
    r = ModelRouter(make())
    calls: list[str] = []

    async def fn(model):
        calls.append(model)
        raise ModelNotFound("404")

    for _ in range(2):
        with pytest.raises(ModelUnavailable):
            await r.call("DINING", fn)
    assert calls == [DEFAULT, DEFAULT]


# ------------------------------------------------------------------ model-not-found detection


def _status_error(status: int, message: str) -> openai.APIStatusError:
    req = httpx.Request("POST", "http://llm.test/v1/chat/completions")
    resp = httpx.Response(status, request=req, json={"error": {"message": message}})
    cls = {404: openai.NotFoundError, 400: openai.BadRequestError, 500: openai.InternalServerError}[status]
    return cls(message, response=resp, body={"error": {"message": message}})


@pytest.mark.parametrize(
    ("status", "message", "expected"),
    [
        (404, "model 'x' not found", True),
        (404, "anything", True),
        (400, "model 'x' not found, try pulling it first", True),
        (400, "The model `x` does not exist", True),
        (400, "response_format json_schema is not supported", False),
        (400, "invalid request", False),
        (500, "model not found", False),
    ],
)
def test_is_model_error(status, message, expected):
    assert is_model_error(_status_error(status, message)) is expected


class RaisingLLM:
    def __init__(self, exc: Exception) -> None:
        self.exc, self.calls = exc, 0

    async def chat(self, *a, **kw):
        self.calls += 1
        raise self.exc


async def test_runtime_maps_a_missing_model_and_does_not_fall_back_json_modes_for_it():
    llm = RaisingLLM(_status_error(400, "model 'x' not found, try pulling it first"))
    rt = AgentRuntime(llm, make(), UsageTracker(100_000))  # type: ignore[arg-type]
    with pytest.raises(ModelNotFound):
        await rt.complete_text(model="x", system="s", user_content="u", max_tokens=50, json_schema={"type": "object"}, schema_name="t")
    assert llm.calls == 1  # no schema -> object -> off retries for a model error
    llm2 = RaisingLLM(_status_error(404, "nope"))
    rt2 = AgentRuntime(llm2, make(), UsageTracker(100_000))  # type: ignore[arg-type]
    with pytest.raises(ModelNotFound):
        await rt2.complete_text(model="x", system="s", user_content="u", max_tokens=50)


# ------------------------------------------------------------------ listing (never pulls)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_listing_drops_missing_rungs_and_is_refreshed_at_most_every_ten_minutes():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT]}))
    clock = Clock()
    seen: list[set[str]] = [{DEFAULT}]
    n = {"calls": 0}

    async def lister():
        n["calls"] += 1
        return seen[-1]

    r = ModelRouter(s, lister=lister, clock=clock)
    await r.refresh_if_due()
    assert n["calls"] == 1 and r.resolve("DINING") == [DEFAULT]
    await r.refresh_if_due()
    clock.now = 599
    await r.refresh_if_due()
    assert n["calls"] == 1  # within 10 minutes: no new listing
    seen.append({DEFAULT, "m2:1b"})
    clock.now = 601
    await r.refresh_if_due()
    assert n["calls"] == 2 and r.resolve("DINING") == ["m2:1b", DEFAULT]


async def test_listing_failure_keeps_the_previous_view_and_does_not_hammer_the_server():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT]}))
    clock = Clock()
    n = {"calls": 0}

    async def lister():
        n["calls"] += 1
        raise OSError("down")

    r = ModelRouter(s, lister=lister, clock=clock)
    await r.refresh_if_due()
    await r.refresh_if_due()
    assert n["calls"] == 1
    assert r.resolve("DINING") == ["m2:1b", DEFAULT]  # unknown availability: the full ladder is kept


async def test_no_listing_at_all_with_the_default_single_model_config():
    n = {"calls": 0}

    async def lister():
        n["calls"] += 1
        return set()

    r = ModelRouter(make(), lister=lister)
    await r.refresh_if_due()
    assert n["calls"] == 0 and r.resolve("DINING") == [DEFAULT]


async def test_listing_matches_latest_tags():
    s = make(llm_approved_models=f"{DEFAULT},plain", llm_task_models=json.dumps({"DINING": ["plain", DEFAULT]}))

    async def lister():
        return {"plain:latest", DEFAULT}

    r = ModelRouter(s, lister=lister)
    await r.refresh_if_due()
    assert r.resolve("DINING") == ["plain", DEFAULT]


# ------------------------------------------------------------------ deadline scheduler


def test_gen_rate_is_kept_per_model_and_unknown_models_start_at_the_seed():
    sched = DeadlineScheduler(make(), deadline=10_000.0, clock=lambda: 0.0)
    seed = sched.gen_tps_for("a")
    assert seed == 5.0 and sched.gen_tps_for("b") == seed
    sched.observe(600, 100, 110, "a")  # slower than expected: 100 tokens in ~86 s
    assert sched.gen_tps_for("a") < seed
    assert sched.gen_tps_for("b") == seed and sched.gen_tps_for(None) == seed
    assert sched.last_model == "a"


def test_swap_penalty_applies_only_when_the_model_changes():
    s = make(llm_model_swap_s=15.0)
    sched = DeadlineScheduler(s, deadline=10_000.0, clock=lambda: 0.0)
    base = sched.estimate(1000, 100, "a")
    assert sched.estimate(1000, 100, "b") == base  # nothing ran yet: no swap
    sched.observe(1000, 100, 10.0, "a")
    same = sched.estimate(1000, 100, "a")
    other = sched.estimate(1000, 100, "b")
    # a different model pays the load plus the re-evaluation of the prompt (the cached prefix is lost)
    assert other == pytest.approx(1000 / sched.prompt_tps + 100 / sched.gen_tps_for("b") + 15.0 + 1000 / sched.prompt_tps)
    assert other > same
    assert sched.estimate(1000, 100, None) == pytest.approx(1000 / sched.prompt_tps + 100 / sched.gen_tps_for(None))  # no model: no swap


def test_swap_penalty_can_flip_the_decision():
    s = make(llm_model_swap_s=500.0)
    sched = DeadlineScheduler(s, deadline=700.0, clock=lambda: 0.0)
    sched.observe(100, 100, 5.0, "a")
    assert sched.decide(500, 100, "a").run
    assert not sched.decide(500, 100, "b").run  # 500 s swap + re-evaluation no longer fits


def test_no_model_given_behaves_exactly_as_before_routing():
    sched = DeadlineScheduler(make(), deadline=1000.0, clock=lambda: 0.0)
    before = sched.gen_tps
    sched.observe(600, 100, 110)
    assert sched.gen_tps < before and sched.last_model is None
    assert sched.estimate(2000, 450) == pytest.approx(2000 / 25 + 450 / sched.gen_tps)  # no swap term without a model


# ------------------------------------------------------------------ routing inside the enrichment steps


class RecordingRuntime(FakeRuntime):
    def rec(self) -> list[tuple[str, str]]:
        return self.__dict__.setdefault("models", [])

    async def complete_text(self, *, model, system, user_content, max_tokens, trace=None, json_schema=None, schema_name="output"):
        self.rec().append((schema_name.upper(), model))
        return await super().complete_text(
            model=model, system=system, user_content=user_content, max_tokens=max_tokens, trace=trace,
            json_schema=json_schema, schema_name=schema_name,
        )  # fmt: skip


def step_models(rt: RecordingRuntime) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for step, model in rt.rec():
        out.setdefault(step, set()).add(model)
    return out


async def test_enrichment_uses_the_single_model_by_default():
    rt = RecordingRuntime(good_scripts())
    await run_enrich(make(), rt)
    assert step_models(rt) and all(m == {DEFAULT} for m in step_models(rt).values())


async def test_enrichment_routes_each_step_to_its_ladder_and_falls_down_only_on_model_not_found():
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b", DEFAULT], "HOTELS": ["m3:3b"]}), llm_model_swap_s=1.0)
    rt = RecordingRuntime(good_scripts())
    await run_enrich(s, rt)
    got = step_models(rt)
    assert got["DINING"] == {"m2:1b"} and got["HOTELS"] == {"m3:3b"}
    assert got["ITINERARY"] == {DEFAULT} and got["SYNTH"] == {DEFAULT}

    class MissingM2(RecordingRuntime):
        async def complete_text(self, *, model, **kw):
            if model == "m2:1b":
                self.rec().append((kw["schema_name"].upper(), model))
                raise ModelNotFound("404")
            return await super().complete_text(model=model, **kw)

    rt2 = MissingM2(good_scripts())
    await run_enrich(s, rt2)
    assert [m for step, m in rt2.rec() if step == "DINING"] == ["m2:1b", DEFAULT]  # next rung, same step


async def test_a_task_without_any_available_rung_keeps_its_rule_based_tab_and_does_not_stop_the_others():
    # hotels_named=True: A9.5 made area mode the default on main, and this test needs the AI HOTELS tab to replace the links
    s = routed(llm_task_models=json.dumps({"DINING": ["m2:1b"]}), hotels_named=True)

    class MissingM2(RecordingRuntime):
        async def complete_text(self, *, model, **kw):
            if model == "m2:1b":
                raise ModelNotFound("404")
            return await super().complete_text(model=model, **kw)

    rt = MissingM2(good_scripts())
    res, sections, originals, req, brief = await run_enrich(s, rt)
    from app.models.common import Section

    assert sections[Section.DINING] is originals[Section.DINING]  # rule-based content kept
    assert "DINING_RULE_BASED" in {w.code for w in res.warnings}
    assert res.llm_unreachable is False  # NOT an LLMUnreachable: later steps still ran
    assert "ITINERARY" in {st for st, _m in rt.rec()} and "HOTELS" in {st for st, _m in rt.rec()}
    assert Section.HOTELS in sections and sections[Section.HOTELS] is not originals[Section.HOTELS]


# ------------------------------------------------------------------ cache key, capabilities, pull list


async def test_agentic_cache_key_uses_the_resolved_model(settings, monkeypatch):
    from app.jobs.store import JobStore
    from app.models.request import PlanRequest
    from app.orchestration import fallbacks
    from app.orchestration.orchestrator import Orchestrator, Services
    from app.services.cache import ResultCache
    from app.services.fx import FxService
    from app.services.link_checker import LinkChecker
    from app.services.link_policy import load_official_domains

    from .conftest import load_example

    keys: list[str] = []

    class SpyCache(ResultCache):
        def get(self, section, key):
            keys.append(key)
            return None

    async def run_with(task_models: str) -> str:
        s = settings.model_copy(update={"llm_task_models": task_models, "llm_approved_models": f"{DEFAULT},m2:1b"})
        http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
        svc = Services(
            settings=s, store=JobStore(3600, 10_000), llm=RaisingLLM(openai.APIConnectionError(request=httpx.Request("POST", "http://x"))),  # type: ignore[arg-type]
            http=http, official=load_official_domains(), cache=SpyCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
            fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, s),
        )  # fmt: skip
        orch = Orchestrator(svc)
        req = PlanRequest.model_validate(load_example("plan-request.json"))
        job = svc.store.create(req)
        job.brief = fallbacks.deterministic_brief(req, svc.official)
        from app.agents.visa import VisaAgent

        keys.clear()
        try:
            await orch._run_specialist(VisaAgent, orch._ctx(job), req, job)  # noqa: SLF001
        finally:
            await http.aclose()
        return keys[0]

    default_key = await run_with("")
    same_key = await run_with(json.dumps({"SPECIALIST_VISA": [DEFAULT]}))
    other_key = await run_with(json.dumps({"SPECIALIST_VISA": ["m2:1b", DEFAULT]}))
    assert default_key == same_key == await run_with(json.dumps({"DINING": ["m2:1b"]}))  # unrelated task: same key
    assert other_key != default_key  # the resolved model is part of the key


def test_capabilities_models_keep_their_three_keys(api):
    r = api.request("GET", "/v1/capabilities")
    assert r.status_code == 200
    assert set(r.json()["models"]) == {"orchestrator", "specialist", "synthesizer"}


def _script_text() -> str:
    return (REPO / "scripts" / "pull-models.sh").read_text(encoding="utf-8")


def test_pull_models_script_pulls_exactly_the_approved_list():
    """Shell-free parse: the only candidate sources are LLM_APPROVED_MODELS, or (when empty) the three role variables;
    LLM_TASK_MODELS never feeds the pull list."""
    text = _script_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert 'IFS=\',\' read -r -a candidates <<< "$LLM_APPROVED_MODELS"' in code
    assert 'candidates=("$LLM_MODEL_PLANNER" "$LLM_MODEL_SPECIALIST" "$LLM_MODEL_SYNTH")' in code
    assert "LLM_TASK_MODELS" not in code
    assert [x.rstrip(";") for x in re.findall(r"ollama pull (\S+)", code)] == ['"$m"']  # a single pull statement, fed by the validated list
    assert len(re.findall(r"^\s*validate ", code, flags=re.M)) == 1 and 'for m in "${candidates[@]}"' in code
    # compose hands the approved list (not the task map) to the init container
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    init = compose.split("\n  ollama-init:\n", 1)[1].split("restart:", 1)[0]
    assert "LLM_APPROVED_MODELS" in init and "LLM_TASK_MODELS" not in init


def test_python_approved_list_matches_what_the_script_would_pull():
    s = make(llm_model_planner="p:1", llm_model_specialist="p:1", llm_model_synth="y:1", llm_approved_models="")
    assert s.approved_models == ["p:1", "y:1"]  # the script's `candidates` default, de-duplicated in order
    assert make().approved_models == [DEFAULT]


def test_the_agent_code_never_pulls_a_model():
    for path in sorted((REPO / "agent" / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert "/api/pull" not in text and "ollama pull" not in text and "models.pull" not in text, path


def test_defaults_are_the_single_tested_model_in_compose_and_env_example():
    for name in ("docker-compose.yml", ".env.example"):
        text = (REPO / name).read_text(encoding="utf-8")
        assert DEFAULT in text
    env = (REPO / ".env.example").read_text(encoding="utf-8")
    assert re.search(r"^LLM_TASK_MODELS=$", env, flags=re.M) and re.search(r"^LLM_APPROVED_MODELS=$", env, flags=re.M)


# ------------------------------------------------------------------ A13.P1.6: main's steps and the entry-type fallback


def test_new_steps_resolve_to_synth_model_by_default():
    s = make(llm_model_planner="p:1", llm_model_specialist="s:1", llm_model_synth="y:1", llm_approved_models="p:1,s:1,y:1")
    r = ModelRouter(s)
    for task in ("VISA_EXPLAIN", "MENU_READ", "REVIEW_SUMMARY", "LEAN_TEXT"):
        assert r.primary(task) == "y:1", task


def test_entry_extract_resolves_to_specialist_model():
    s = make(llm_model_planner="p:1", llm_model_specialist="s:1", llm_model_synth="y:1", llm_approved_models="p:1,s:1,y:1")
    assert ModelRouter(s).primary("ENTRY_EXTRACT") == "s:1"
    mapped = routed(llm_task_models=json.dumps({"ENTRY_EXTRACT": ["m2:1b"], "VISA_EXPLAIN": "m3:3b"}))
    r = ModelRouter(mapped)
    assert r.primary("ENTRY_EXTRACT") == "m2:1b" and r.primary("VISA_EXPLAIN") == "m3:3b"


def test_unknown_task_in_map_rejected_still():
    with pytest.raises(pydantic.ValidationError):
        routed(llm_task_models=json.dumps({"NOT_A_TASK": ["m2:1b"]}))
    with pytest.raises(ValueError):
        parse_task_models(json.dumps({"entry_extract": "m2:1b"}))  # task names are case sensitive


async def test_entry_llm_fallback_goes_through_the_router_and_the_scheduler_gets_the_model():
    from types import SimpleNamespace

    from app.llm.routing import ModelRouter as Router
    from app.orchestration.orchestrator import Orchestrator

    s = routed(llm_task_models=json.dumps({"ENTRY_EXTRACT": ["m2:1b"]}))
    seen: list[str] = []

    class RT:
        async def complete_text(self, *, model, **kw):
            seen.append(model)
            return "{}"

    decided: list[object] = []
    sched = DeadlineScheduler(s, deadline=10_000.0, clock=lambda: 0.0)
    real_decide = sched.decide
    sched.decide = lambda *a, **k: (decided.append(a), real_decide(*a, **k))[1]  # type: ignore[method-assign]
    ctx = SimpleNamespace(runtime=RT(), router=Router(s))
    orch = Orchestrator(SimpleNamespace(settings=s, store=None))
    call = orch._entry_llm(ctx, sched)  # type: ignore[arg-type]
    assert await call("system", "user") == "{}"
    assert seen == ["m2:1b"] and decided[0][2] == "m2:1b"
