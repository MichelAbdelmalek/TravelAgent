import json

import httpx
import pytest
import respx
from pydantic import BaseModel

from app.agents.runtime import (
    AgentIterationLimit,
    AgentRuntime,
    AgentValidationFailed,
    extract_json,
    strip_think,
)
from app.llm.client import LLMClient
from app.models.common import AgentName
from app.services.usage import TokenBudgetExceeded, UsageTracker
from app.tools.registry import ToolSpec, wrap_data

URL = "http://llm.test/v1/chat/completions"


class Out(BaseModel):
    answer: str


class EchoIn(BaseModel):
    text: str


async def _echo(args: EchoIn) -> dict:
    return wrap_data([{"title": "T", "url": "https://example.gov/page", "snippet": args.text}])


ECHO = ToolSpec("echo", "echo", EchoIn, _echo, "Echoing")


def completion(content=None, tool_calls=None, usage=(10, 5)):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a) if not isinstance(a, str) else a}}
            for i, (n, a) in enumerate(tool_calls)
        ]
    return httpx.Response(
        200,
        json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)},
        },
    )


def make_runtime(settings, limit=10_000):
    usage = UsageTracker(limit)
    return AgentRuntime(LLMClient(settings), settings, usage), usage


async def _run(rt, tools=(ECHO,), max_iterations=4):
    return await rt.run(
        agent=AgentName.ESSENTIALS, model="m", system="sys", user_content="user", tools=list(tools),
        output_model=Out, submit_tool_name="submit_out", max_iterations=max_iterations, max_tokens=500,
    )


def test_strip_think_variants():
    assert strip_think("<think>a\nb</think>{\"x\":1}") == '{"x":1}'
    assert strip_think("reasoning only</think>{\"x\":1}") == '{"x":1}'
    assert strip_think("{\"x\":1}<think>unterminated") == '{"x":1}'


def test_extract_json_fenced_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": 2} thanks') == {"a": 2}
    assert extract_json("no json") is None


@respx.mock
async def test_tool_then_submit_flow_collects_urls(settings):
    route = respx.post(URL).mock(
        side_effect=[
            completion(tool_calls=[("echo", {"text": "hi"})]),
            completion(tool_calls=[("submit_out", {"answer": "done"})]),
        ]
    )
    rt, usage = make_runtime(settings)
    out, trace = await _run(rt)
    assert out.answer == "done"
    assert trace.tool_counts == {"echo": 1}
    assert "https://example.gov/page" in trace.seen_urls
    assert trace.sources["https://example.gov/page"] == "T"
    assert usage.total_tokens == 30
    # second request carries the tool result message with the matching tool_call_id
    second = json.loads(route.calls[1].request.content)
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert tool_msgs and tool_msgs[0]["tool_call_id"] == "call_0"
    # the submit tool schema was sent
    names = [t["function"]["name"] for t in second["tools"]]
    assert names == ["echo", "submit_out"]


@respx.mock
async def test_think_blocks_are_stripped_from_plain_json(settings):
    respx.post(URL).mock(side_effect=[completion(content='<think>hmm</think>{"answer": "ok"}')])
    rt, _ = make_runtime(settings)
    out, _ = await _run(rt)
    assert out.answer == "ok"


@respx.mock
async def test_plain_text_triggers_json_schema_fallback(settings):
    route = respx.post(URL).mock(
        side_effect=[completion(content="I think the answer is 42"), completion(content='{"answer": "42"}')]
    )
    rt, _ = make_runtime(settings)
    out, _ = await _run(rt)
    assert out.answer == "42"
    second = json.loads(route.calls[1].request.content)
    assert second["response_format"]["type"] == "json_schema"
    assert second["response_format"]["json_schema"]["name"] == "submit_out"
    assert "tools" not in second


@respx.mock
async def test_submit_validation_error_then_repair(settings):
    route = respx.post(URL).mock(
        side_effect=[
            completion(tool_calls=[("submit_out", {"wrong": 1})]),
            completion(tool_calls=[("submit_out", {"answer": "fixed"})]),
        ]
    )
    rt, _ = make_runtime(settings)
    out, _ = await _run(rt)
    assert out.answer == "fixed"
    second = json.loads(route.calls[1].request.content)
    tool_msg = next(m for m in second["messages"] if m["role"] == "tool")
    assert "validation failed" in tool_msg["content"]


@respx.mock
async def test_three_invalid_submits_raise(settings):
    respx.post(URL).mock(side_effect=[completion(tool_calls=[("submit_out", {"wrong": i})]) for i in range(4)])
    rt, _ = make_runtime(settings)
    with pytest.raises(AgentValidationFailed):
        await _run(rt, max_iterations=6)


@respx.mock
async def test_iteration_cap_then_failed_fallback_raises(settings):
    calls = [completion(tool_calls=[("echo", {"text": str(i)})]) for i in range(2)]
    calls += [completion(content="garbage")] * 3  # fallback attempt + 2 repairs
    respx.post(URL).mock(side_effect=calls)
    rt, _ = make_runtime(settings)
    with pytest.raises(AgentIterationLimit):
        await _run(rt, max_iterations=2)


@respx.mock
async def test_iteration_cap_fallback_can_still_succeed(settings):
    calls = [completion(tool_calls=[("echo", {"text": "a"})]), completion(content='{"answer": "late"}')]
    respx.post(URL).mock(side_effect=calls)
    rt, _ = make_runtime(settings)
    out, _ = await _run(rt, max_iterations=1)
    assert out.answer == "late"


@respx.mock
async def test_unknown_tool_and_bad_json_arguments_return_errors(settings):
    route = respx.post(URL).mock(
        side_effect=[
            completion(tool_calls=[("nope", {"a": 1}), ("echo", "{not json")]),
            completion(tool_calls=[("submit_out", {"answer": "x"})]),
        ]
    )
    rt, _ = make_runtime(settings)
    out, trace = await _run(rt)
    assert out.answer == "x" and trace.tool_counts == {}
    msgs = [m for m in json.loads(route.calls[1].request.content)["messages"] if m["role"] == "tool"]
    assert len(msgs) == 2 and all("error" in m["content"] for m in msgs)


@respx.mock
async def test_token_budget_enforced(settings):
    respx.post(URL).mock(side_effect=[completion(tool_calls=[("echo", {"text": "a"})], usage=(600, 600))])
    rt, _ = make_runtime(settings, limit=1000)
    with pytest.raises(TokenBudgetExceeded):
        await _run(rt)
