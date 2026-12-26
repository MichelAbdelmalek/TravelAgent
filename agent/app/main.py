"""FastAPI application factory. Run with: uvicorn app.main:create_app --factory"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from cachetools import TTLCache
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import health, v1
from app.config import Settings, get_settings
from app.errors import (
    ApiError,
    api_error_handler,
    error_body,
    http_exception_handler,
    request_validation_handler,
    unhandled_exception_handler,
)
from app.jobs.runner import JobRunner
from app.jobs.store import JobStore
from app.llm.client import LLMClient
from app.llm.routing import ModelRouter
from app.logging_setup import setup_logging
from app.orchestration.orchestrator import Orchestrator, Services, StubOrchestrator
from app.services.cache import ResultCache
from app.services.fare_service import build_fare_service
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains
from app.services.passport_index import entry_table_status
from app.services.places_budget import shared_places_budget
from app.services.politeness import CircuitBreaker
from app.telemetry_guard import assert_no_tracing
from app.tools.amadeus import AmadeusClient
from app.tools.places import PlacesClient

logger = logging.getLogger(__name__)


class PayloadTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Reject bodies over max_bytes (Content-Length and streamed bytes) with 413."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        cl = headers.get(b"content-length")
        if cl is not None and cl.isdigit() and int(cl) > self.max_bytes:
            await self._reject(send)
            return
        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > self.max_bytes:
                    raise PayloadTooLarge
            return msg

        async def tracking_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except PayloadTooLarge:
            if not started:
                await self._reject(send)

    @staticmethod
    async def _reject(send) -> None:
        import json

        body = json.dumps(error_body("PAYLOAD_TOO_LARGE", "Request body too large")).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def create_app(settings: Settings | None = None, *, orchestrator_factory=None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)
    assert_no_tracing(os.environ)  # LangSmith/LangChain tracing must stay off (fail closed; values never echoed)
    if settings.agent_stub_mode and not settings.debug:
        raise RuntimeError("AGENT_STUB_MODE is only allowed when LOG_LEVEL=DEBUG")
    if settings.log_llm_content:
        logger.warning("LOG_LLM_CONTENT is enabled: never use this in production")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        http = httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=10),
        )
        if entry_table_status() == "missing":
            logger.warning("entry_table_missing", extra={"event": "entry_table_missing"})
        llm = LLMClient(settings)
        router = ModelRouter(settings, lister=llm.list_models)
        await router.refresh_if_due()  # lists local models only when a task has a fallback ladder; never pulls
        store = JobStore(settings.job_ttl_seconds, settings.max_tokens_per_job, keep_request=settings.flight_replan_enabled)
        official = load_official_domains()
        fx = FxService(http, settings.fx_api_base_url)
        cache = ResultCache(
            {
                "VISA": settings.cache_ttl_visa_seconds,
                "ESSENTIALS": settings.cache_ttl_essentials_seconds,
                "FLIGHTS": settings.cache_ttl_flights_seconds,
                "HOTELS": settings.cache_ttl_hotels_seconds,
            }
        )
        svc = Services(
            settings=settings,
            store=store,
            llm=llm,
            http=http,
            official=official,
            cache=cache,
            fx=fx,
            link_checker=LinkChecker(http, settings),
            amadeus=AmadeusClient(http, settings) if settings.amadeus_enabled else None,
            places=(
                PlacesClient(
                    http, settings, shared_places_budget(settings), CircuitBreaker(ttl_s=settings.places_breaker_ttl_s)
                )
                if settings.places_enabled
                else None
            ),
            router=router,
            fares=build_fare_service(http, settings, fx, cache),
        )
        if orchestrator_factory is not None:
            orchestrator = orchestrator_factory(svc)
        elif settings.agent_stub_mode:
            orchestrator = StubOrchestrator(svc)
        elif settings.orchestrator == "graph":
            # Lazy: an import-time problem in LangGraph must never affect ORCHESTRATOR=classic.
            from app.orchestration.graph import GraphOrchestrator

            orchestrator = GraphOrchestrator(svc)
        else:
            orchestrator = Orchestrator(svc)
        app.state.services = svc
        app.state.store = store
        app.state.runner = JobRunner(settings, store, orchestrator)
        purge = asyncio.create_task(store.purge_loop())
        try:
            yield
        finally:
            purge.cancel()
            for job in list(store._jobs.values()):  # noqa: SLF001 - cancel in-flight work on shutdown
                if job.task and not job.task.done():
                    job.task.cancel()
            await llm.aclose()
            await http.aclose()

    debug = settings.debug
    app = FastAPI(
        title="TravelAgent agent service",
        lifespan=lifespan,
        docs_url="/docs" if debug else None,
        redoc_url=None,
        openapi_url="/openapi.json" if debug else None,
    )
    app.state.settings = settings
    app.state.nonce_cache = TTLCache(maxsize=100_000, ttl=2 * settings.hmac_max_skew_seconds)
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, request_validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
    app.include_router(health)
    app.include_router(v1)
    return app
