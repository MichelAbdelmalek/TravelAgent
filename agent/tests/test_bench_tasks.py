"""T40: scripts/bench_tasks.py with a fake client: it refuses to pull, reports through the production step, and prints
no model text unless asked. (The live benchmark against Ollama was NOT run: it needs the stack's Ollama.)"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

from app.llm.client import ChatResult, TokenUsage
from app.orchestration import fallbacks

from .conftest import SECRET
from .tabs_fixtures import OFFICIAL, dining_json, idea

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "bench_tasks.py"
DEFAULT = "qwen3:4b-instruct-2507-q4_K_M"
MARK = "LE POTAGER ZZBENCHMARKXQ"


def load_bench():
    spec = importlib.util.spec_from_file_location("bench_tasks", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_tasks"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def bench():
    return load_bench()


class FakeBenchClient:
    def __init__(self, present: set[str], text: str) -> None:
        self.present, self.text = present, text
        self.calls: list[str] = []
        self.closed = 0

    async def list_models(self) -> set[str]:
        return set(self.present)

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        self.calls.append(model)
        return ChatResult(content=self.text, usage=TokenUsage(input_tokens=500, output_tokens=60), finish_reason="stop")

    async def aclose(self) -> None:
        self.closed += 1


def settings_factory(model, task, temperature):
    from app.config import Settings

    return Settings(
        agent_hmac_secret=SECRET,
        llm_task_models=json.dumps({task: [model]}),
        llm_approved_models=model,
        llm_model_planner=model,
        llm_model_specialist=model,
        llm_model_synth=model,
        llm_enrich_steps=task,
        llm_temperature=temperature,
        link_check_enabled=False,
    )


def valid_paris_dining() -> str:
    return dining_json([idea(title=MARK), idea(title=MARK + " B")])


async def run_main(bench, argv, client: FakeBenchClient) -> tuple[int, str]:
    out = io.StringIO()
    code = await bench.main(argv, settings_factory=settings_factory, client_factory=lambda s: client, out=out)
    return code, out.getvalue()


async def test_refuses_to_pull_and_names_the_missing_tag(bench, capsys):
    client = FakeBenchClient({DEFAULT}, "{}")
    code, out = await run_main(bench, ["--models", DEFAULT, "other:7b", "--tasks", "DINING"], client)
    err = capsys.readouterr().err
    assert code == 2 and out == ""
    assert "'other:7b'" in err and "Nothing was downloaded" in err and "LLM_APPROVED_MODELS" in err
    assert client.calls == []  # not a single request was made, let alone a pull


async def test_reports_validity_through_the_production_step_without_printing_model_text(bench):
    client = FakeBenchClient({DEFAULT}, valid_paris_dining())
    code, out = await run_main(
        bench, ["--models", DEFAULT, "--tasks", "DINING", "--repeats", "2", "--temps", "0", "0.2", "--shapes", "1"], client
    )
    assert code == 0
    row = next(line for line in out.splitlines() if line.startswith(f"| {DEFAULT} | DINING |"))
    assert "| 4 | 100% |" in row  # 1 shape x 2 temperatures x 2 repeats, all valid under validate_dining
    assert "stop:4" in row and "not measured" in out
    assert MARK not in out and "ratatouille" not in out  # no model text by default
    assert client.calls and set(client.calls) == {DEFAULT}


async def test_invalid_output_is_counted_with_its_reject_reason(bench):
    client = FakeBenchClient({DEFAULT}, "this is not json")
    code, out = await run_main(bench, ["--models", DEFAULT, "--tasks", "DINING", "--repeats", "1", "--temps", "0", "--shapes", "1"], client)
    row = next(line for line in out.splitlines() if line.startswith(f"| {DEFAULT} | DINING |"))
    assert code == 0 and "| 0% |" in row and "| 100% |" not in row
    assert "INVALID_JSON:1" in row  # the production validator's reject reason, an enum string (never the model text)


async def test_samples_are_printed_only_on_request(bench):
    client = FakeBenchClient({DEFAULT}, valid_paris_dining())
    _, out = await run_main(
        bench, ["--models", DEFAULT, "--tasks", "DINING", "--repeats", "1", "--temps", "0", "--shapes", "1", "--show-samples", "1"], client
    )
    assert "Samples (local use only" in out and MARK in out


async def test_swap_time_is_measured_with_two_installed_models(bench):
    client = FakeBenchClient({DEFAULT, "second:1b"}, valid_paris_dining())
    code, out = await run_main(
        bench,
        ["--models", DEFAULT, "second:1b", "--tasks", "DINING", "--repeats", "1", "--temps", "0", "--shapes", "1", "--swap-trials", "1"],
        client,
    )
    assert code == 0 and "Measured model swap time" in out and "LLM_MODEL_SWAP_S=" in out
    assert "Validity delta against" in out and "second:1b" in out


def test_trip_shapes_are_valid_requests_for_the_production_planners(bench):
    assert len(bench.SHAPES) == 5
    for shape in bench.SHAPES:
        req = bench.build_request(shape)
        brief = fallbacks.deterministic_brief(req, OFFICIAL)
        assert brief.city_plan and sum(c.nights for c in brief.city_plan) == shape[3]


def test_the_script_has_no_way_to_download_a_model():
    text = SCRIPT.read_text(encoding="utf-8")
    for needle in ("/api/pull", ".pull(", "subprocess", "os.system", "ollama pull"):
        assert needle not in text, needle


def test_makefile_target_exists_and_uses_the_one_off_container():
    mk = (SCRIPT.parents[1] / "Makefile").read_text(encoding="utf-8")
    assert "bench-tasks:" in mk and "bench_tasks.py" in mk and "--no-deps" in mk


# ------------------------------------------------------------------ A13.P1.6: the steps main added (offline inputs only)


def test_new_tasks_are_choices_and_page_text_tasks_are_not(bench):
    assert {"VISA_EXPLAIN", "LEAN_TEXT"} <= set(bench.TASKS_ALL)
    assert not {"MENU_READ", "REVIEW_SUMMARY", "ENTRY_EXTRACT"} & set(bench.TASKS_ALL)
    from app.llm.routing import TASKS

    assert set(bench.TASKS_ALL) <= set(TASKS)  # every benchmarked task can be routed


async def test_visa_explain_runs_through_the_production_step_on_the_bundled_checklist(bench):
    text = json.dumps({"summary": "Prepare your passport and the other documents before you book the appointment.", "priority_ids": []})
    client = FakeBenchClient({DEFAULT}, text)
    code, out = await run_main(bench, ["--models", DEFAULT, "--tasks", "VISA_EXPLAIN", "--repeats", "1", "--temps", "0", "--shapes", "1"], client)
    row = next(line for line in out.splitlines() if line.startswith(f"| {DEFAULT} | VISA_EXPLAIN |"))
    assert code == 0 and "| 100% |" in row and client.calls and set(client.calls) == {DEFAULT}


async def test_lean_text_runs_through_the_production_step_on_a_lean_plan(bench):
    client = FakeBenchClient({DEFAULT}, json.dumps({"paragraph": "The lean plan keeps the main sights and trims paid extras and costly meals."}))
    code, out = await run_main(bench, ["--models", DEFAULT, "--tasks", "LEAN_TEXT", "--repeats", "1", "--temps", "0", "--shapes", "1"], client)
    row = next(line for line in out.splitlines() if line.startswith(f"| {DEFAULT} | LEAN_TEXT |"))
    assert code == 0 and "| 100% |" in row and client.calls
