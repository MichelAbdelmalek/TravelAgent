"""Offline eval harness: one brief through the real hybrid pipeline, in process, with no network and a frozen clock.

Everything that would touch the internet is replaced inside `run_brief` (and put back afterwards): the SearXNG and FX
calls go to an `httpx.MockTransport` that answers from `eval/fixtures/net/`, page fetches answer 404, and the live
research layers (official visa pages, entry research, place checks, dining research) return empty results, exactly like
the autouse fixtures in `tests/conftest.py`. Google Places is never enabled and its counter file is never touched.
Nothing here imports from the `tests` package.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from unittest.mock import patch

import httpx
import openai
import time_machine
from pydantic import SecretStr

from app.config import PipelineMode, Settings
from app.jobs.store import JobStore
from app.llm.client import ChatResult
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.orchestration import enrich, hybrid
from app.orchestration.orchestrator import Orchestrator, Services
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.tools import entry_research as er
from app.tools.visa_research import VisaResearchResult
from app.tools.web import WebToolkit
from eval.schema import Brief

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "net"
FROZEN_NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)  # same "today" as tests/conftest.py
_SECRET = "eval-harness-secret-eval-harness-secret-000"  # noqa: S105 - dummy value for the in-process Settings


class LlmLike(Protocol):
    """What the orchestrator needs of its LLM client (a subset of `app.llm.client.LLMClient`)."""

    async def chat(
        self, model: str, messages: list[dict[str, Any]], tools: Any = None, response_format: Any = None,
        temperature: float | None = None, max_tokens: int | None = None, tool_choice: Any = None,
    ) -> ChatResult: ...

    async def aclose(self) -> None: ...


class RuleOnlyLLM:
    """A model that is always unreachable: every AI step falls back to its rule-based text (deterministic)."""

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):  # noqa: ARG002
        raise openai.APIConnectionError(request=httpx.Request("POST", "http://llm.invalid/v1/chat/completions"))

    async def aclose(self) -> None:
        return None


class NoNetwork:
    """Context manager: any socket connect or name lookup raises (and is recorded in `attempts`)."""

    def __init__(self) -> None:
        self.attempts: list[str] = []
        self._patches: list[Any] = []

    def _block(self, what: str):
        def blocked(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
            self.attempts.append(what)
            raise ConnectionRefusedError(f"eval harness: network access blocked ({what})")

        return blocked

    def __enter__(self) -> NoNetwork:
        for target, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "getaddrinfo"), (socket, "create_connection")):
            p = patch.object(target, name, self._block(name))
            p.start()
            self._patches.append(p)
        return self

    def __exit__(self, *exc: object) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._patches.clear()


@dataclass
class RunRecord:
    result: PlanResult
    provenance_urls: set[str]
    dropped_urls: int  # count of `link_dropped` log lines (app.services.link_policy) during the run
    seconds: float
    llm_calls: list[dict] = field(default_factory=list)
    """One entry per enrich step (not per raw chat call), keys `task` (str), `ok` (bool), `fallback_code` (str | None).

    `ok` is False only when an `ai_fallback` log line was logged for that step, so ok=True also covers steps that never
    ran. `fallback_code` is one of TIMEOUT, NO_TIME, UNREADABLE, FAILED_CHECKS, MODEL_UNRELIABLE, AI_UNAVAILABLE, ERROR,
    NOT_RUN. Validator rejections are FAILED_CHECKS and UNREADABLE; outages are AI_UNAVAILABLE, TIMEOUT and ERROR.
    Consumers computing AI-text rates must exclude NOT_RUN and NO_TIME steps: use `ai_steps(rec)`.
    """


NOT_ATTEMPTED_CODES = frozenset({"NOT_RUN", "NO_TIME"})


def ai_steps(rec: RunRecord) -> list[dict]:
    """The llm_calls entries of steps that actually ran (fallback_code NOT_RUN and NO_TIME are excluded)."""
    return [c for c in rec.llm_calls if c["fallback_code"] not in NOT_ATTEMPTED_CODES]


class _DropCounter(logging.Handler):
    """Counts the `link_dropped` INFO line of the URL provenance check and collects the `ai_fallback` steps."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.dropped = 0
        self.fallbacks: dict[str, str] = {}

    def emit(self, record: logging.LogRecord) -> None:
        event = getattr(record, "event", None)
        if event == "link_dropped":
            self.dropped += 1
        elif event == "ai_fallback":
            self.fallbacks[str(getattr(record, "step", ""))] = str(getattr(record, "reason", ""))


def build_settings() -> Settings:
    """The harness settings: hybrid pipeline, no link checks, Places off (flag false and no key, whatever the env says)."""
    drop = {"PLACES_ENABLED", "GOOGLE_PLACES_API_KEY", "TRAVELPAYOUTS_TOKEN", "DUFFEL_TOKEN"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update({"FARE_SOURCES_ENABLED": "false", "FLIGHT_HUBS_ENABLED": "false", "DUFFEL_LINKS_ENABLED": "false"})  # shell flags must not reach the eval
    with patch.dict(os.environ, env, clear=True):
        s = Settings(  # type: ignore[call-arg]  # the places_* fields are filled from the environment (and overridden below)
            agent_hmac_secret=SecretStr(_SECRET),
            llm_base_url="http://llm.invalid/v1",
            llm_api_key=SecretStr("ollama"),
            searxng_url="http://searx.invalid",
            llm_timeout_s=5,
            link_check_enabled=False,
            max_tool_iterations=4,
            nearby_candidates_enabled=False,
            veg_osm_enabled=False,
            hotels_named=True,
            veg_web_enabled=False,
            seasonal_highlights_enabled=False,
            visa_channel_fetch_enabled=False,
        )
    # model_copy skips validation, like the snapshot tests: 20 s is below the 'fare deadline + 20' consistency rule
    return s.model_copy(update={
        "places_flag": False, "google_places_api_key": None,
        "deterministic_stage_timeout_s": 20.0, "pipeline_mode": PipelineMode.HYBRID,
    })


def _net_handler(request: httpx.Request) -> httpx.Response:
    """Recorded answers: SearXNG finds nothing, the FX service answers a fixed table."""
    if request.url.path.endswith("/latest"):
        table = json.loads((FIXTURES / "fx_latest.json").read_text(encoding="utf-8"))
        to = request.url.params.get("to", "")
        return httpx.Response(200, json={"date": table["date"], "rates": {to: table["rates"].get(to, 1.0)}})
    if request.url.path == "/search":
        return httpx.Response(200, json=json.loads((FIXTURES / "searx_empty.json").read_text(encoding="utf-8")))
    return httpx.Response(404)


async def _no_visa_research(*args: Any, **kwargs: Any) -> VisaResearchResult:  # noqa: ARG001
    return VisaResearchResult()


async def _no_places(self: Any, queries: Any, other_cities: Any = None) -> dict:  # noqa: ARG001
    return {}


async def _no_entries(pairs: Any, **kwargs: Any) -> er.EntryResearchResult:  # noqa: ARG001
    return er.EntryResearchResult()


async def _no_confirm(*args: Any, **kwargs: Any) -> tuple[dict, list]:  # noqa: ARG001
    return {}, []


async def _no_gather(targets: Any, **kwargs: Any) -> dict:  # noqa: ARG001
    return {}


async def _fetch_404(self: Any, url: str, policy: Any, **kwargs: Any) -> SafeResponse:  # noqa: ARG001
    return SafeResponse(404, url, "text/plain", b"", {})


def _stubs() -> list[Any]:
    """The live layers that tests/conftest.py stubs with autouse fixtures, patched here for use outside pytest."""
    return [
        patch.object(hybrid, "research_visa_sources", _no_visa_research),
        patch.object(enrich.PlaceVerifier, "verify", _no_places),
        patch.object(hybrid, "research_entries", _no_entries, create=True),
        patch.object(hybrid, "confirm_drafts", _no_confirm, create=True),
        patch.object(enrich.rr, "gather", _no_gather),
        patch.object(WebToolkit, "fetch_raw", _fetch_404),
        patch.dict(os.environ, {"VISA_CHANNEL_FETCH_ENABLED": "false", "VEG_WEB_ENABLED": "false",
                                "SEASONAL_HIGHLIGHTS_ENABLED": "false", "PLACES_ENABLED": "false"}),
    ]


async def run_brief(brief: Brief, *, llm: LlmLike, settings_update: dict[str, Any] | None = None) -> RunRecord:
    """Run one brief through the classic hybrid orchestrator. No network, frozen clock, stubs removed afterwards."""
    settings = build_settings()
    if settings_update:  # recording only: real-model time limits instead of the offline 5 s ones
        settings = settings.model_copy(update=settings_update)
    req = PlanRequest.model_validate(brief.request)
    handler = _DropCounter()
    link_log = logging.getLogger("app.services.link_policy")
    enrich_log = logging.getLogger("app.orchestration.enrich")
    old_levels = (link_log.level, enrich_log.level)
    patches = _stubs()
    started_patches: list[Any] = []
    http = httpx.AsyncClient(transport=httpx.MockTransport(_net_handler))
    started = 0.0
    try:
        for p in patches:
            p.start()
            started_patches.append(p)
        link_log.addHandler(handler)
        enrich_log.addHandler(handler)
        link_log.setLevel(logging.INFO)
        enrich_log.setLevel(logging.INFO)
        with time_machine.travel(FROZEN_NOW, tick=True):
            started = time.perf_counter()
            store = JobStore(3600, 10_000)
            svc = Services(
                settings=settings, store=store, llm=llm, http=http,  # type: ignore[arg-type]
                official=load_official_domains(),
                cache=ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
                fx=FxService(http, "http://fx.invalid"), link_checker=LinkChecker(http, settings),
            )
            job = store.create(req)
            await Orchestrator(svc).run(job)
            seconds = time.perf_counter() - started
        if job.result is None:
            raise RuntimeError(f"brief {brief.id}: the pipeline produced no result")
        prov = set(job.provenance._full)  # noqa: SLF001 - the normalised allowed URLs; no public accessor exists
    finally:
        link_log.removeHandler(handler)
        enrich_log.removeHandler(handler)
        link_log.setLevel(old_levels[0])
        enrich_log.setLevel(old_levels[1])
        for p in reversed(started_patches):  # only patches that were started (stop on a never-started one raises)
            p.stop()
        await http.aclose()
    calls = [
        {"task": step, "ok": step not in handler.fallbacks, "fallback_code": handler.fallbacks.get(step)}
        for step in dict.fromkeys([*settings.enrich_steps, *handler.fallbacks])
    ]
    return RunRecord(result=job.result, provenance_urls=prov, dropped_urls=handler.dropped, seconds=seconds, llm_calls=calls)
