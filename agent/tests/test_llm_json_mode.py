"""complete_text(json_schema=...): schema -> object -> off fallback chain."""
import json

import httpx
import pytest
import respx

from app.agents.runtime import AgentRuntime, AgentUpstreamError, LLMUnreachable
from app.config import Settings
from app.llm.client import LLMClient
from app.services.usage import UsageTracker

URL = "http://llm.test/v1/chat/completions"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
OK = {
    "id": "x", "object": "chat.completion", "created": 0, "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"ok": true}'}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 6, "total_tokens": 7},
}
BAD = httpx.Response(400, json={"error": {"message": "unsupported response_format"}})


def make(settings, mode="schema", **extra):
    s = Settings(**{**settings.model_dump(), "agent_hmac_secret": settings.agent_hmac_secret, "llm_api_key": "ollama", "llm_json_mode": mode, **extra})
    return AgentRuntime(LLMClient(s), s, UsageTracker(10_000))


def formats(route):
    return [json.loads(c.request.content).get("response_format") for c in route.calls]


async def run(rt, model="m"):
    return await rt.complete_text(model=model, system="S", user_content="U", max_tokens=16, json_schema=SCHEMA, schema_name="probe")


def test_default_json_mode(settings):
    assert settings.llm_json_mode == "schema"
    assert (settings.llm_expected_gen_tps, settings.llm_expected_prompt_tps) == (5, 25)


@respx.mock
async def test_schema_mode_sends_strict_json_schema(settings):
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    assert await run(make(settings)) == '{"ok": true}'
    assert formats(route) == [{"type": "json_schema", "json_schema": {"name": "probe", "schema": SCHEMA, "strict": True}}]


@respx.mock
async def test_falls_back_schema_object_off_and_remembers(settings):
    route = respx.post(URL).mock(side_effect=[BAD, BAD, httpx.Response(200, json=OK)])
    rt = make(settings)
    assert await run(rt) == '{"ok": true}'
    f = formats(route)
    assert [x and x["type"] for x in f] == ["json_schema", "json_object", None]
    route.side_effect = [httpx.Response(200, json=OK)]
    await run(rt)
    assert formats(route)[-1] is None  # remembered: no schema/object retry for this model
    route.side_effect = [httpx.Response(200, json=OK)]
    await run(rt, model="other")
    assert formats(route)[-1]["type"] == "json_schema"  # other models unaffected


@respx.mock
async def test_object_mode_start_and_off_mode(settings):
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await run(make(settings, "object"))
    await run(make(settings, "off"))
    assert formats(route) == [{"type": "json_object"}, None]


@respx.mock
async def test_non_format_errors_do_not_fall_back(settings):
    route = respx.post(URL).mock(return_value=httpx.Response(401, json={"error": {"message": "no"}}))
    with pytest.raises(AgentUpstreamError):
        await run(make(settings))
    assert route.call_count == 1


@respx.mock
async def test_error_in_last_mode_raises(settings):
    respx.post(URL).mock(return_value=BAD)
    with pytest.raises(AgentUpstreamError) as ei:
        await run(make(settings))
    assert ei.value.status_code == 400


@respx.mock
async def test_unreachable_does_not_fall_back(settings, monkeypatch):
    monkeypatch.setattr("app.llm.client.wait_random_exponential", lambda **k: __import__("tenacity").wait_none())
    route = respx.post(URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(LLMUnreachable):
        await run(make(settings, llm_max_attempts=1))
    assert route.call_count == 1


@respx.mock
async def test_without_schema_no_response_format(settings):
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await make(settings).complete_text(model="m", system="S", user_content="U", max_tokens=16)
    assert formats(route) == [None]
