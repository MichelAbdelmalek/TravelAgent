"""AgentRuntime: OpenAI-style tool loop with a `submit_<section>` tool and a JSON-schema fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from typing import Any

import openai
from pydantic import BaseModel, ValidationError

from app.agents.trace import RunTrace
from app.config import Settings
from app.llm.client import LLMClient, ToolCall
from app.llm.schema import tool_schema
from app.models.common import AgentErrorCode, AgentName
from app.services.usage import UsageTracker
from app.tools.registry import ToolSpec

logger = logging.getLogger(__name__)

MAX_TOOL_OUTPUT_CHARS = 20000
MAX_REPAIRS = 2
URL_KEYS = frozenset({"url", "uri", "link", "google_maps_uri", "website_uri", "map_url", "booking_url"})
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class AgentError(Exception):
    code: AgentErrorCode = AgentErrorCode.INTERNAL


class AgentValidationFailed(AgentError):
    code = AgentErrorCode.VALIDATION_FAILED


class AgentIterationLimit(AgentError):
    code = AgentErrorCode.ITERATION_LIMIT


class AgentUpstreamError(AgentError):
    code = AgentErrorCode.UPSTREAM_ERROR
    status_code: int | None = None  # HTTP status of the upstream error, when there was one


class ModelNotFound(AgentUpstreamError):
    """The server does not have this model (HTTP 404, or 400 with a model error). The router may try the next rung."""


class ModelUnavailable(AgentUpstreamError):
    """No rung of a task's model ladder is available. Affects that task only (never the whole LLM phase): the step
    keeps its deterministic content. Deliberately NOT an LLMUnreachable."""


class LLMUnreachable(AgentUpstreamError):
    """Connection-level failure (not a timeout): the orchestrator skips all remaining LLM steps."""


_MODEL_ERROR_WORDS = ("not found", "does not exist", "not loaded", "unknown model", "try pulling")


def is_model_error(exc: BaseException) -> bool:
    """HTTP 404, or 400 whose message is about the model not existing / not being loaded."""
    if not isinstance(exc, openai.APIStatusError):
        return False
    if exc.status_code == 404:
        return True
    if exc.status_code == 400:
        msg = str(getattr(exc, "message", "") or exc).lower()
        return "model" in msg and any(w in msg for w in _MODEL_ERROR_WORDS)
    return False


def _response_format(mode: str, name: str, schema: dict[str, Any]) -> dict[str, Any] | None:
    if mode == "schema":
        return {"type": "json_schema", "json_schema": {"name": name, "schema": schema, "strict": True}}
    if mode == "object":
        return {"type": "json_object"}
    return None


def strip_think(text: str | None) -> str:
    """Remove Qwen3-style <think>...</think> blocks (also a dangling closing tag or unterminated opener)."""
    if not text:
        return ""
    text = _THINK_RE.sub("", text)
    if "</think>" in text.lower():  # opening tag was dropped by the server
        text = re.split(r"</think>", text, maxsplit=1, flags=re.IGNORECASE)[1]
    elif "<think>" in text.lower():  # unterminated: everything after the opener is reasoning
        text = re.split(r"<think>", text, maxsplit=1, flags=re.IGNORECASE)[0]
    return text.strip()


def extract_json(text: str) -> Any | None:
    """Parse a JSON object from model text (tolerates code fences and surrounding prose)."""
    text = text.strip()
    if not text:
        return None
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


def extract_urls(obj: Any, out: list[tuple[str, str | None]] | None = None) -> list[tuple[str, str | None]]:
    """Collect (url, title) pairs from structured tool output. Free-text values are NOT scanned."""
    out = [] if out is None else out
    if isinstance(obj, dict):
        title = obj.get("title") if isinstance(obj.get("title"), str) else None
        for key, value in obj.items():
            if key in URL_KEYS and isinstance(value, str) and value.startswith(("http://", "https://")):
                out.append((value, title if key == "url" else None))
            else:
                extract_urls(value, out)
    elif isinstance(obj, list):
        for item in obj:
            extract_urls(item, out)
    return out


def summarize_errors(exc: ValidationError) -> str:
    parts = []
    for e in exc.errors(include_input=False, include_url=False)[:20]:
        loc = ".".join(str(p) for p in e["loc"])
        parts.append(f"{loc}: {e['msg']}"[:200])
    return "; ".join(parts)


def _unwrap_candidates(data: Any) -> list[Any]:
    cands = [data]
    if isinstance(data, dict) and len(data) == 1:
        only = next(iter(data.values()))
        if isinstance(only, dict):
            cands.append(only)
    return cands


def validate_output(model: type[BaseModel], data: Any) -> tuple[BaseModel | None, str]:
    last = "output is not a JSON object"
    for cand in _unwrap_candidates(data):
        if not isinstance(cand, dict):
            continue
        try:
            return model.model_validate(cand), ""
        except ValidationError as exc:
            last = summarize_errors(exc)
    return None, last


class AgentRuntime:
    def __init__(self, llm: LLMClient, settings: Settings, usage: UsageTracker) -> None:
        self.llm = llm
        self.settings = settings
        self.usage = usage
        self._json_mode_unsupported: dict[str, set[str]] = {}

    # ------------------------------------------------------------------ public API
    async def run(
        self,
        *,
        agent: AgentName,
        model: str,
        system: str,
        user_content: str,
        tools: list[ToolSpec],
        output_model: type[BaseModel],
        submit_tool_name: str,
        max_iterations: int,
        max_tokens: int,
        progress: Callable[[str], None] | None = None,
        trace: RunTrace | None = None,
    ) -> tuple[BaseModel, RunTrace]:
        trace = trace or RunTrace()
        progress = progress or (lambda _m: None)
        registry = {t.name: t for t in tools}
        schema = tool_schema(output_model)
        submit_def = {
            "type": "function",
            "function": {
                "name": submit_tool_name,
                "description": "Submit the final structured result. Call exactly once when done.",
                "parameters": schema,
            },
        }
        tool_defs = [t.to_openai() for t in tools] + [submit_def]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        repairs = 0

        for i in range(max_iterations):
            trace.iterations = i + 1
            res = await self._call(model, messages, tool_defs, max_tokens, trace)
            content = strip_think(res.content)

            if not res.tool_calls:
                parsed, _err = validate_output(output_model, extract_json(content))
                if parsed is not None:
                    return parsed, trace
                messages.append({"role": "assistant", "content": content})
                progress("Finalizing")
                return await self._structured_fallback(
                    agent, model, messages, output_model, submit_tool_name, schema, max_tokens, trace,
                    AgentValidationFailed,
                )

            messages.append(res.assistant_message(content=content))
            results: dict[str, str] = {}

            # 1) the submit tool (if present) is handled first
            for call in (c for c in res.tool_calls if c.name == submit_tool_name):
                parsed, err = (
                    validate_output(output_model, call.arguments)
                    if call.arguments is not None
                    else (None, "arguments were not valid JSON")
                )
                if parsed is not None:
                    progress("Finalizing")
                    return parsed, trace
                repairs += 1
                if repairs > MAX_REPAIRS:
                    raise AgentValidationFailed("submit validation failed after repairs")
                results[call.id] = json.dumps(
                    {"error": "validation failed, call the tool again with a corrected object", "problems": err}
                )

            # 2) all other tools run concurrently
            others = [c for c in res.tool_calls if c.name != submit_tool_name]
            for call_id, text in await asyncio.gather(*[self._exec(c, registry, trace, progress) for c in others]):
                results[call_id] = text

            for call in res.tool_calls:
                messages.append({"role": "tool", "tool_call_id": call.id, "content": results.get(call.id, "{}")})

        progress("Finalizing")
        return await self._structured_fallback(
            agent, model, messages, output_model, submit_tool_name, schema, max_tokens, trace, AgentIterationLimit
        )

    async def run_json(
        self,
        *,
        model: str,
        system: str,
        user_content: str,
        output_model: type[BaseModel],
        name: str,
        max_tokens: int,
        trace: RunTrace | None = None,
    ) -> BaseModel:
        """No-tools variant (synthesizer): submit tool first, JSON-schema fallback second."""
        parsed, _ = await self.run(
            agent=AgentName.SYNTHESIZER,
            model=model,
            system=system,
            user_content=user_content,
            tools=[],
            output_model=output_model,
            submit_tool_name=name,
            max_iterations=3,
            max_tokens=max_tokens,
            trace=trace,
        )
        return parsed

    async def complete_text(
        self,
        *,
        model: str,
        system: str,
        user_content: str,
        max_tokens: int,
        trace: RunTrace | None = None,
        json_schema: dict[str, Any] | None = None,
        schema_name: str = "output",
    ) -> str:
        """One single-shot, tool-less completion (hybrid enrichment steps). No retries beyond the client's.

        With `json_schema`, structured output is requested according to `LLM_JSON_MODE`
        (schema -> object -> off). When the server rejects a mode (HTTP 400/422), the next weaker mode is
        tried and remembered per model for the life of this runtime. Output is NOT validated here.

        Raises LLMUnreachable on connection errors, AgentUpstreamError on other upstream errors.
        """
        trace = trace or RunTrace()
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user_content}]
        if json_schema is None:
            res = await self._call(model, messages, None, max_tokens, trace)
            return strip_think(res.content)
        modes = self._json_modes(model)
        for i, mode in enumerate(modes):
            try:
                res = await self._call(
                    model, messages, None, max_tokens, trace, response_format=_response_format(mode, schema_name, json_schema)
                )
            except AgentUpstreamError as exc:
                if isinstance(exc, LLMUnreachable | ModelNotFound) or exc.status_code not in (400, 422) or i == len(modes) - 1:
                    raise
                self._json_mode_unsupported.setdefault(model, set()).add(mode)
                logger.info("llm_json_mode_fallback", extra={"event": "llm_json_mode_fallback", "mode": mode})
                continue
            return strip_think(res.content)
        raise AgentUpstreamError("no_json_mode")  # unreachable: the last mode always returns or raises

    def _json_modes(self, model: str) -> list[str]:
        order = ["schema", "object", "off"]
        start = order.index(self.settings.llm_json_mode) if self.settings.llm_json_mode in order else 0
        bad = self._json_mode_unsupported.get(model, set())
        modes = [m for m in order[start:] if m not in bad or m == "off"]
        return modes or ["off"]

    # ------------------------------------------------------------------ internals
    async def _call(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        trace: RunTrace,
        response_format: dict[str, Any] | None = None,
    ):
        self.usage.check()
        try:
            res = await self.llm.chat(
                model, messages, tools=tools, response_format=response_format, max_tokens=max_tokens
            )
        except openai.OpenAIError as exc:
            logger.warning("llm_error", extra={"event": "llm_error", "reason": type(exc).__name__})
            if isinstance(exc, openai.APIConnectionError) and not isinstance(exc, openai.APITimeoutError):
                raise LLMUnreachable(type(exc).__name__) from exc
            err: AgentUpstreamError = (ModelNotFound if is_model_error(exc) else AgentUpstreamError)(type(exc).__name__)
            err.status_code = getattr(exc, "status_code", None)
            raise err from exc
        self.usage.add_tokens(res.usage.input_tokens, res.usage.output_tokens)
        trace.input_tokens += res.usage.input_tokens
        trace.output_tokens += res.usage.output_tokens
        if self.settings.log_llm_content:  # dev only
            logger.debug("llm_content: %s", res.content[:2000])
        return res

    async def _exec(
        self,
        call: ToolCall,
        registry: dict[str, ToolSpec],
        trace: RunTrace,
        progress: Callable[[str], None],
    ) -> tuple[str, str]:
        spec = registry.get(call.name)
        if spec is None:
            return call.id, json.dumps({"error": f"unknown tool {call.name[:40]}"})
        if call.arguments is None:
            return call.id, json.dumps({"error": "arguments were not valid JSON"})
        progress(spec.progress)
        try:
            out = await asyncio.wait_for(spec.execute(call.arguments), self.settings.tool_timeout_s)
        except TimeoutError:
            out = {"error": "tool timed out"}
        except Exception as exc:  # noqa: BLE001 - tool failures must not kill the agent
            logger.warning("tool_error", extra={"event": "tool_error", "reason": type(exc).__name__})
            out = {"error": "tool failed"}
        if "error" not in out:
            trace.tool_counts[call.name] = trace.tool_counts.get(call.name, 0) + 1
            if call.name == "web_search":
                trace.web_searches += 1
            elif call.name == "web_fetch":
                trace.web_fetches += 1
            for url, title in extract_urls(out):
                trace.add_url(url, title)
        text = json.dumps(out, ensure_ascii=False, default=str)
        if len(text) > MAX_TOOL_OUTPUT_CHARS:
            text = text[:MAX_TOOL_OUTPUT_CHARS] + '..."}'
        return call.id, text

    async def _structured_fallback(
        self,
        agent: AgentName,
        model: str,
        messages: list[dict[str, Any]],
        output_model: type[BaseModel],
        name: str,
        schema: dict[str, Any],
        max_tokens: int,
        trace: RunTrace,
        failure: type[AgentError],
    ) -> tuple[BaseModel, RunTrace]:
        """One extra call with response_format=json_schema, then up to 2 repair rounds."""
        response_format = {"type": "json_schema", "json_schema": {"name": name, "schema": schema}}
        msgs = list(messages) + [
            {
                "role": "user",
                "content": "Return the final result now as ONE JSON object matching the provided JSON schema. "
                "No prose, no markdown.",
            }
        ]
        for attempt in range(1 + MAX_REPAIRS):
            res = await self._call(model, msgs, None, max_tokens, trace, response_format=response_format)
            content = strip_think(res.content)
            parsed, err = validate_output(output_model, extract_json(content))
            if parsed is not None:
                return parsed, trace
            logger.info(
                "fallback_validation_failed", extra={"event": "fallback_validation_failed", "agent": agent.value, "iteration": attempt}
            )
            msgs.append({"role": "assistant", "content": content[:4000]})
            msgs.append(
                {
                    "role": "user",
                    "content": f"The JSON was invalid: {err}. Return a corrected JSON object only.",
                }
            )
        raise failure(f"{agent.value}: structured output failed")
