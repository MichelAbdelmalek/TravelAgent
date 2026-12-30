"""Task 9: record and replay of model outputs, and the AI-text metric (agent/eval/llm_replay.py, ai_metrics.py, record.py)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.llm.client import ChatResult
from eval.ai_metrics import score_ai_text
from eval.harness import RunRecord, run_brief
from eval.llm_replay import (
    RecordingLLM,
    ReplayLLM,
    ReplayMismatch,
    load_recording,
    request_hash,
    run_replayed,
)
from eval.metrics import Score

from .test_eval_harness import brief

AGENT_DIR = Path(__file__).resolve().parents[1]
MSGS = [{"role": "user", "content": "hello"}]


class FakeClient:
    def __init__(self, texts: list[str]) -> None:
        self.texts = list(texts)

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):  # noqa: ARG002
        return ChatResult(content=self.texts.pop(0))

    async def aclose(self) -> None:
        return None


def _rec(calls: list[dict]) -> RunRecord:
    return RunRecord(result=None, provenance_urls=set(), dropped_urls=0, seconds=0.0, llm_calls=calls)  # type: ignore[arg-type]


def _call(task: str, code: str | None) -> dict:
    return {"task": task, "ok": code is None, "fallback_code": code}


async def test_replay_mismatch_raises_loudly():
    rep = ReplayLLM("b1", [{"task": "ITINERARY", "request_hash": request_hash(MSGS, {}), "content": "x", "seconds": 0.1}])
    with pytest.raises(ReplayMismatch) as ei:
        await rep.chat("m", [{"role": "user", "content": "other"}])
    assert ei.value.brief_id == "b1" and ei.value.call_index == 0


async def test_replay_unrecorded_call_raises():
    rep = ReplayLLM("b1", [])
    with pytest.raises(ReplayMismatch):
        await rep.chat("m", MSGS)


async def test_recording_roundtrip(tmp_path):
    rec = RecordingLLM(FakeClient(["one", "two"]), model="m:tag")
    await rec.chat("m", MSGS, temperature=0.2)
    await rec.chat("m", MSGS, max_tokens=5)
    rec.save("bX", tmp_path)
    calls = load_recording("bX", tmp_path)
    assert calls is not None and [c["content"] for c in calls] == ["one", "two"]
    assert "hello" not in (tmp_path / "bX.json").read_text(encoding="utf-8")
    rep = ReplayLLM("bX", calls)
    assert (await rep.chat("m", MSGS, temperature=0.2)).content == "one"
    assert (await rep.chat("m", MSGS, max_tokens=5)).content == "two"
    with pytest.raises(ReplayMismatch):
        await rep.chat("m", MSGS)
    assert load_recording("nope", tmp_path) is None


def test_score_ai_text_counts_fallbacks():
    calls = [_call("ITINERARY", "FAILED_CHECKS"), _call("VISA_EXPLAIN", "UNREADABLE"), _call("DINING", None),
             _call("HOTELS", None), _call("SYNTH", "AI_UNAVAILABLE"), _call("MENU_READ", "NOT_RUN")]
    s = score_ai_text(_rec(calls))
    assert s["validator_pass"] == Score(2, 4)  # outage and NOT_RUN excluded
    assert s["correct_fallback"] == Score(0, 0)  # no result: nothing checkable, excluded (never counted correct)


def test_score_ai_text_empty_is_na():
    s = score_ai_text(_rec([]))
    assert s["validator_pass"] == Score(0, 0) and s["validator_pass"].pct is None
    assert s["correct_fallback"].pct is None


class GarbageLLM:
    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):  # noqa: ARG002
        return ChatResult(content="this is not json {{{")

    async def aclose(self) -> None:
        return None


async def test_scripted_bad_output_gives_failed_checks():
    rec = await run_brief(brief(), llm=GarbageLLM())
    assert rec.result.visa is not None
    codes = {c["fallback_code"] for c in rec.llm_calls}
    assert codes & {"FAILED_CHECKS", "UNREADABLE"}, codes
    r = rec.result
    assert r.itinerary and r.dining and r.hotels and r.overview
    assert not any(i.ai_generated for d in r.itinerary.days for i in d.items)
    assert not any(x.ai_generated for x in r.dining.restaurants)
    assert not any(h.ai_generated for c in r.hotels.city_stays for h in c.recommendations)
    assert r.itinerary.content_origin.value == "RULES"
    lean = getattr(r.budget, "lean_plan", None)
    assert not (lean and lean.intro_ai_generated)


def test_record_refuses_without_flag():
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
    argv = [sys.executable, "-m", "eval.record", "--briefs", "b01", "--model", "m", "--base-url", "http://127.0.0.1:9"]
    p = subprocess.run(argv,  # noqa: S603 - fixed argv, our own module
                       cwd=AGENT_DIR, env=env, capture_output=True, text=True, timeout=60, check=False)  # noqa: S603 - fixed argv, our own module
    assert p.returncode != 0 and "EVAL_RECORD" in p.stderr


async def test_run_replayed_mismatch_raises():
    bad = [{"task": "nope", "request_hash": "0" * 64, "content": "x", "seconds": 0.0}]
    with pytest.raises(ReplayMismatch):
        await run_replayed(brief(), bad)


async def test_run_replayed_unconsumed_raises():
    rec = RecordingLLM(GarbageLLM(), model="m")
    await run_brief(brief(), llm=rec)
    calls = [*rec.calls, {"task": "extra", "request_hash": "1" * 64, "content": "x", "seconds": 0.0}]
    with pytest.raises(ReplayMismatch, match="never made"):
        await run_replayed(brief(), calls)


async def test_run_replayed_faithful_roundtrip():
    rec = RecordingLLM(GarbageLLM(), model="m")
    first = await run_brief(brief(), llm=rec)
    assert rec.calls
    again = await run_replayed(brief(), rec.calls)
    assert again.llm_calls == first.llm_calls


def test_record_unknown_brief_exits_nonzero(monkeypatch):
    from eval import record

    monkeypatch.setenv("EVAL_RECORD", "1")
    assert record.main(["--briefs", "zzz", "--model", "m", "--base-url", "http://127.0.0.1:9"]) == 2


async def test_run_replayed_fallback_mismatch_raises():
    rec = RecordingLLM(GarbageLLM(), model="m")
    await run_brief(brief(), llm=rec)
    with pytest.raises(ReplayMismatch, match="fallbacks differ"):
        await run_replayed(brief(), rec.calls, [{"step": "ITINERARY", "code": "TIMEOUT"}])


async def test_run_replayed_with_matching_fallbacks_passes(tmp_path):
    rec = RecordingLLM(GarbageLLM(), model="m")
    first = await run_brief(brief(), llm=rec)
    fallbacks = [{"step": c["task"], "code": c["fallback_code"]} for c in first.llm_calls if not c["ok"]]
    rec.save("bY", tmp_path, fallbacks=fallbacks)
    from eval.llm_replay import load_fallbacks
    assert load_fallbacks("bY", tmp_path) == fallbacks
    assert load_fallbacks("nope", tmp_path) is None
    again = await run_replayed(brief(), rec.calls, load_fallbacks("bY", tmp_path))
    assert again.llm_calls == first.llm_calls


async def test_replay_beyond_recording_times_out_only_when_recorded_timeout():
    from eval.llm_replay import ReplayLLM
    strict = ReplayLLM("bZ", [])
    with pytest.raises(ReplayMismatch):
        await strict.chat("m", [{"role": "system", "content": "s"}])
    lenient = ReplayLLM("bZ", [], timeout_beyond=True)
    with pytest.raises(TimeoutError):
        await lenient.chat("m", [{"role": "system", "content": "s"}])
    assert not lenient.mismatches
