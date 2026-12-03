import json

import httpx
import pytest
import respx

from app.agents.runtime import AgentRuntime, AgentUpstreamError, LLMUnreachable
from app.agents.trace import RunTrace
from app.config import PipelineMode, Settings
from app.llm.client import LLMClient, with_no_think
from app.services.usage import UsageTracker

URL = "http://llm.test/v1/chat/completions"
OK = {
    "id": "x", "object": "chat.completion", "created": 0, "model": "m",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


def test_with_no_think_appends_once_and_does_not_mutate():
    msgs = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "x"}]
    out = with_no_think(msgs)
    assert out[0]["content"].endswith("/no_think") and msgs[0]["content"] == "Be brief."
    assert with_no_think(out)[0]["content"].count("/no_think") == 1
    assert with_no_think([{"role": "user", "content": "x"}])[0] == {"role": "system", "content": "/no_think"}


def test_cpu_defaults(settings):
    assert settings.pipeline_mode is PipelineMode.HYBRID
    assert settings.llm_model_synth == "qwen3:4b-instruct-2507-q4_K_M"
    assert (settings.llm_timeout_s, settings.max_concurrent_jobs, settings.job_timeout_seconds) == (5, 1, 900)
    assert settings.synth_max_tokens == 450 and settings.flights_summary_max_tokens == 160
    assert settings.enrich_steps == ["ITINERARY", "VISA_EXPLAIN", "DINING", "FLIGHTS_SUMMARY", "HOTELS", "SYNTH", "MENU_READ", "REVIEW_SUMMARY"]  # A2.11 order + V12 + A6; A7: SYNTH after HOTELS; A8: LEAN_TEXT removed from the default
    assert settings.synth_max_prompt_tokens == 1200
    assert (settings.itinerary_ai_max_days, settings.llm_phase_cutoff_s) == (10, 720)
    assert settings.llm_allow_named_places is True  # user decision: named places, labelled AI-suggested


@respx.mock
async def test_sends_no_think_extra_body_and_max_tokens(settings):
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    llm = LLMClient(settings)
    await llm.chat("qwen3:4b", [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], max_tokens=160)
    body = json.loads(route.calls[0].request.content)
    assert body["think"] is False
    assert body["max_tokens"] == 160
    assert body["messages"][0]["content"].endswith("/no_think")


@respx.mock
async def test_no_think_can_be_disabled(settings):
    s = Settings(**{**settings.model_dump(), "agent_hmac_secret": settings.agent_hmac_secret, "llm_api_key": "ollama", "llm_no_think": False})
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await LLMClient(s).chat("m", [{"role": "system", "content": "S"}])
    body = json.loads(route.calls[0].request.content)
    assert "think" not in body and body["messages"][0]["content"] == "S"


@respx.mock
async def test_reasoning_effort_sent_top_level_with_think_false(settings):
    s = Settings(**{**settings.model_dump(), "agent_hmac_secret": settings.agent_hmac_secret, "llm_api_key": "ollama", "llm_reasoning_effort": "none"})
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await LLMClient(s).chat("m", [{"role": "system", "content": "S"}])
    body = json.loads(route.calls[0].request.content)
    assert body["reasoning_effort"] == "none" and body["think"] is False and body["messages"][0]["content"].endswith("/no_think")


@respx.mock
async def test_reasoning_effort_alone_when_no_think_is_off(settings):
    s = Settings(**{**settings.model_dump(), "agent_hmac_secret": settings.agent_hmac_secret, "llm_api_key": "ollama", "llm_no_think": False, "llm_reasoning_effort": "low"})
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await LLMClient(s).chat("m", [{"role": "system", "content": "S"}])
    body = json.loads(route.calls[0].request.content)
    assert body["reasoning_effort"] == "low" and "think" not in body


@respx.mock
async def test_reasoning_effort_absent_by_default(settings):
    assert settings.llm_reasoning_effort == ""
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=OK))
    await LLMClient(settings).chat("m", [{"role": "system", "content": "S"}])
    body = json.loads(route.calls[0].request.content)
    assert "reasoning_effort" not in body and body["think"] is False


@respx.mock
async def test_connection_error_is_retried_then_unreachable(settings, monkeypatch):
    monkeypatch.setattr("app.llm.client.wait_random_exponential", lambda **k: __import__("tenacity").wait_none())
    route = respx.post(URL).mock(side_effect=httpx.ConnectError("down"))
    rt = AgentRuntime(LLMClient(settings), settings, UsageTracker(10_000))
    with pytest.raises(LLMUnreachable):
        await rt._call("m", [{"role": "user", "content": "x"}], None, 100, RunTrace())
    assert route.call_count == settings.llm_max_attempts


@respx.mock
async def test_timeout_is_not_retried(settings):
    route = respx.post(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    rt = AgentRuntime(LLMClient(settings), settings, UsageTracker(10_000))
    with pytest.raises(AgentUpstreamError) as ei:
        await rt._call("m", [{"role": "user", "content": "x"}], None, 100, RunTrace())
    assert not isinstance(ei.value, LLMUnreachable)
    assert route.call_count == 1
