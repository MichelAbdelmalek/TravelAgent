"""Record real model outputs once, replay them offline. A replay that drifts from the recording fails loudly.

A recording is `fixtures/llm/<brief_id>.json`: `{"model", "recorded_on", "calls": [{task, request_hash, content,
seconds}]}`. The prompt itself is never stored, only its sha256 (canonical JSON of messages and call parameters); the
stored `content` is the model's raw output (place names only, no traveller data). `task` is `task_of(messages)`, the
first 60 characters of the system prompt.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from app.llm.client import ChatResult

LLM_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "llm"


class ReplayMismatch(Exception):
    def __init__(self, brief_id: str, call_index: int, expected_task: str | None, got_task: str | None, detail: str = "") -> None:
        self.brief_id, self.call_index = brief_id, call_index
        self.expected_task, self.got_task = expected_task, got_task
        super().__init__(f"replay mismatch brief={brief_id} call={call_index} expected_task={expected_task} got_task={got_task} {detail}".strip())


def task_of(messages: list[dict[str, Any]]) -> str:
    """A short label for a call: the first 60 characters of the first system message (a prompt prefix, no user data)."""
    for m in messages:
        if m.get("role") == "system":
            return str(m.get("content", ""))[:60]
    return ""


def request_hash(messages: list[dict[str, Any]], params: dict[str, Any]) -> str:
    blob = json.dumps({"messages": messages, "params": params}, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _params(tools: Any, response_format: Any, temperature: Any, max_tokens: Any, tool_choice: Any) -> dict[str, Any]:
    return {k: v for k, v in {"tools": tools, "response_format": response_format, "temperature": temperature,
                              "max_tokens": max_tokens, "tool_choice": tool_choice}.items() if v is not None}


def load_recording(brief_id: str, root: Path = LLM_FIXTURES) -> list[dict] | None:
    path = root / f"{brief_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))["calls"]


class ReplayLLM:
    def __init__(self, brief_id: str, recording: list[dict], timeout_beyond: bool = False) -> None:
        self.brief_id, self.recording, self.index = brief_id, recording, 0
        self.timeout_beyond = timeout_beyond  # the recorded run had a step cut by its time budget: a call beyond the recording times out
        self.mismatches: list[ReplayMismatch] = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):  # noqa: ARG002
        i = self.index
        self.index += 1
        got = task_of(messages)
        if i >= len(self.recording):
            if self.timeout_beyond:
                raise TimeoutError  # the recorded run never made this call (its time budget ran out); the outcome is checked in run_replayed
            self._fail(ReplayMismatch(self.brief_id, i, None, got, "call beyond the recording"))
        rec = self.recording[i]
        h = request_hash(messages, _params(tools, response_format, temperature, max_tokens, tool_choice))
        if rec["task"] != got or rec["request_hash"] != h:
            self._fail(ReplayMismatch(self.brief_id, i, rec["task"], got, "request differs from the recording"))
        return ChatResult(content=rec["content"])

    def _fail(self, err: ReplayMismatch) -> None:
        self.mismatches.append(err)  # the app swallows exceptions from chat (logged as an outage), so run_replayed re-raises
        raise err

    def unconsumed(self) -> int:
        return max(0, len(self.recording) - self.index)

    async def aclose(self) -> None:
        return None


def load_fallbacks(brief_id: str, root: Path = LLM_FIXTURES) -> list[dict] | None:
    """The fallbacks the recorded run had, or None for an older recording that did not store them (strict replay)."""
    path = root / f"{brief_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get("fallbacks")


async def run_replayed(brief: Any, recording: list[dict], recorded_fallbacks: list[dict] | None = None) -> Any:
    """Run a brief against a recording; fail loudly on any drift, unrecorded call or unused recorded call."""
    from eval.harness import run_brief

    timeout_beyond = any(f.get("code") == "TIMEOUT" for f in (recorded_fallbacks or []))
    llm = ReplayLLM(brief.id, recording, timeout_beyond=timeout_beyond)
    rec = await run_brief(brief, llm=llm)
    if llm.mismatches:
        raise llm.mismatches[0]
    if recorded_fallbacks is not None:
        got = sorted((c["task"], str(c["fallback_code"])) for c in rec.llm_calls if not c["ok"])
        want = sorted((f["step"], str(f["code"])) for f in recorded_fallbacks)
        if got != want:
            raise ReplayMismatch(brief.id, llm.index, None, None, f"fallbacks differ from the recording: replay {got}, recorded {want}")
    if llm.unconsumed():
        raise ReplayMismatch(brief.id, llm.index, None, None, f"{llm.unconsumed()} of {len(recording)} recorded calls were never made")
    return rec


class RecordingLLM:
    def __init__(self, client: Any, model: str) -> None:
        self.client, self.model = client, model
        self.calls: list[dict[str, Any]] = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        t0 = time.perf_counter()
        res = await self.client.chat(model, messages, tools=tools, response_format=response_format,
                                     temperature=temperature, max_tokens=max_tokens, tool_choice=tool_choice)
        self.calls.append({"task": task_of(messages), "seconds": round(time.perf_counter() - t0, 2), "content": res.content,
                           "request_hash": request_hash(messages, _params(tools, response_format, temperature, max_tokens, tool_choice))})
        return res

    async def aclose(self) -> None:
        await self.client.aclose()

    def save(self, brief_id: str, root: Path = LLM_FIXTURES, fallbacks: list[dict] | None = None) -> Path:
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{brief_id}.json"
        calls = [{k: c[k] for k in ("task", "request_hash", "content", "seconds")} for c in self.calls]
        doc: dict[str, Any] = {"model": self.model, "recorded_on": dt.date.today().isoformat(), "calls": calls}
        if fallbacks is not None:
            doc["fallbacks"] = fallbacks  # [{"step", "code"}] the recorded run fell back on; replay must reproduce exactly these
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path
