"""Thin wrapper over the OpenAI-compatible chat API (Ollama by default)."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import openai
from openai import AsyncOpenAI
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_random_exponential

from app.config import Settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None when the model produced invalid JSON
    raw_arguments: str = ""


@dataclass
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    finish_reason: str | None = None

    def assistant_message(self, content: str | None = None) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content if content is None else content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": tc.raw_arguments or json.dumps(tc.arguments or {}),
                    },
                }
                for tc in self.tool_calls
            ]
        return msg


NO_THINK_SUFFIX = "/no_think"


def with_no_think(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a copy with the Qwen3 `/no_think` soft switch at the end of the system prompt (idempotent)."""
    out = [dict(m) for m in messages]
    for m in out:
        if m.get("role") == "system":
            content = m.get("content")
            text = content if isinstance(content, str) else ""
            if not text.rstrip().endswith(NO_THINK_SUFFIX):
                m["content"] = f"{text.rstrip()}\n{NO_THINK_SUFFIX}"
            return out
    return [{"role": "system", "content": NO_THINK_SUFFIX}, *out]


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, openai.APITimeoutError):
        return False  # a timed-out call already used its whole budget; never retry it
    if isinstance(exc, openai.APIConnectionError | openai.RateLimitError):
        return True
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code >= 500 or exc.status_code == 429
    return False


class LLMClient:
    def __init__(self, settings: Settings, client: AsyncOpenAI | None = None) -> None:
        self.settings = settings
        self._client = client or AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value(),
            timeout=settings.llm_timeout_s,
            max_retries=0,  # retries are handled by tenacity below
        )
        # A local GPU serves few concurrent requests: bound in-flight chat calls process-wide.
        self._sem = asyncio.Semaphore(max(1, settings.agent_concurrency))

    async def aclose(self) -> None:
        await self._client.close()

    async def list_models(self) -> set[str]:
        """Model ids the server has locally (GET {LLM_BASE_URL}/models). Never pulls anything."""
        page = await self._client.models.list()
        return {m.id for m in page.data}

    async def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tool_choice: Any = None,
    ) -> ChatResult:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": with_no_think(messages) if self.settings.llm_no_think else messages,
            "temperature": self.settings.llm_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.settings.llm_max_output_tokens,
        }
        extra_body: dict[str, Any] = {}
        if self.settings.llm_no_think:
            extra_body["think"] = False
        if self.settings.llm_reasoning_effort:
            # extra_body is merged into the JSON body by the SDK, so this is a top-level field
            extra_body["reasoning_effort"] = self.settings.llm_reasoning_effort
        if extra_body:
            kwargs["extra_body"] = extra_body
        if tools:
            kwargs["tools"] = tools
            if tool_choice is not None:
                kwargs["tool_choice"] = tool_choice
        if response_format:
            kwargs["response_format"] = response_format

        async with self._sem:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(max(1, self.settings.llm_max_attempts)),
                wait=wait_random_exponential(multiplier=1, max=20),
                retry=retry_if_exception(_is_retryable),
                reraise=True,
            ):
                with attempt:
                    resp = await self._client.chat.completions.create(**kwargs)
        return self._parse(resp)

    @staticmethod
    def _parse(resp: Any) -> ChatResult:
        choice = resp.choices[0]
        msg = choice.message
        calls: list[ToolCall] = []
        for tc in getattr(msg, "tool_calls", None) or []:
            raw = tc.function.arguments or ""
            try:
                parsed = json.loads(raw) if raw else {}
                args = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                args = None
            calls.append(ToolCall(id=tc.id or f"call_{uuid.uuid4().hex[:12]}", name=tc.function.name, arguments=args, raw_arguments=raw))
        usage = getattr(resp, "usage", None)
        return ChatResult(
            content=msg.content or "",
            tool_calls=calls,
            usage=TokenUsage(
                input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            ),
            finish_reason=choice.finish_reason,
        )
