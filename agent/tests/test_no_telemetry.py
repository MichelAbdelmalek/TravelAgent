"""Telemetry is off, and that is proven (PLAN_AMENDMENT_LANGGRAPH A3.4 / T32).

`langchain-core` hard-depends on `langsmith`, so the tracing client is in the image. These tests prove it never runs:
the env guard refuses to start, the code never imports it, a full job opens no socket, no langsmith thread appears.
This is the ONLY place `langsmith` may be imported.
"""

from __future__ import annotations

import ast
import logging
import socket
import threading
from pathlib import Path

import pytest

from app.config import Settings
from app.main import create_app
from app.telemetry_guard import (
    FLAG_VARS,
    NON_EMPTY_VARS,
    TRACING_ERROR,
    assert_no_tracing,
    offending_variables,
)

from .conftest import ORCHESTRATOR_UNDER_TEST, SECRET, load_example
from .test_orchestrator_hybrid import OVERVIEW_JSON, FakeLLM, run_job

APP_DIR = Path(__file__).resolve().parents[1] / "app"
ALL_VARS = (*FLAG_VARS, *NON_EMPTY_VARS)
CLEAN_ENV = {
    "LANGSMITH_TRACING": "false",
    "LANGCHAIN_TRACING_V2": "false",
    "LANGCHAIN_TRACING": "false",
    "LANGSMITH_OTEL_ENABLED": "false",
}
SENTINEL_VALUE = "sentinel-secret-value-123"


@pytest.fixture(autouse=True)
def _scrub_tracing_env(monkeypatch):
    for name in (*ALL_VARS, "LANGSMITH_WORKSPACE_ID", "LANGSMITH_RUNS_ENDPOINTS", "LANGCHAIN_HUB_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def make_settings() -> Settings:
    return Settings(agent_hmac_secret=SECRET, llm_base_url="http://llm.test/v1", searxng_url="http://searx.test")


# ------------------------------------------------------------------ the fail-closed guard


def test_clean_environment_and_false_defaults_are_accepted():
    assert_no_tracing({})
    assert_no_tracing(CLEAN_ENV)
    assert_no_tracing({**CLEAN_ENV, "PATH": "/usr/bin", "LANGSMITH_TRACING": "0", "LANGCHAIN_TRACING_V2": ""})


@pytest.mark.parametrize("name", FLAG_VARS)
@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on", "anything"])
def test_flag_variable_set_truthy_refuses(name, value):
    with pytest.raises(RuntimeError, match="tracing must stay disabled"):
        assert_no_tracing({**CLEAN_ENV, name: value})


@pytest.mark.parametrize("name", NON_EMPTY_VARS)
@pytest.mark.parametrize("value", ["x", "false", "0", SENTINEL_VALUE])
def test_credential_endpoint_project_variable_non_empty_refuses(name, value):
    with pytest.raises(RuntimeError, match="tracing must stay disabled"):
        assert_no_tracing({**CLEAN_ENV, name: value})


@pytest.mark.parametrize("name", ["LANGSMITH_WORKSPACE_ID", "LANGSMITH_RUNS_ENDPOINTS", "LANGCHAIN_HUB_API_KEY"])
def test_other_langsmith_or_langchain_variables_refuse(name):
    with pytest.raises(RuntimeError):
        assert_no_tracing({**CLEAN_ENV, name: "abc"})
    assert_no_tracing({**CLEAN_ENV, name: "false"})


def test_values_are_never_echoed(caplog):
    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError) as exc:
        assert_no_tracing({**CLEAN_ENV, "LANGSMITH_API_KEY": SENTINEL_VALUE})
    assert str(exc.value) == TRACING_ERROR
    assert SENTINEL_VALUE not in str(exc.value)
    assert SENTINEL_VALUE not in caplog.text
    assert offending_variables({"LANGSMITH_API_KEY": SENTINEL_VALUE}) == ["LANGSMITH_API_KEY"]


@pytest.mark.parametrize("name", ALL_VARS)
def test_create_app_refuses_to_start_for_each_variable(monkeypatch, name):
    monkeypatch.setenv(name, "true" if name in FLAG_VARS else SENTINEL_VALUE)
    with pytest.raises(RuntimeError, match="tracing must stay disabled"):
        create_app(make_settings())


def test_create_app_starts_with_the_false_defaults(monkeypatch):
    for k, v in CLEAN_ENV.items():
        monkeypatch.setenv(k, v)
    assert create_app(make_settings()) is not None


# ------------------------------------------------------------------ nothing imports the tracing stack


BANNED_PREFIXES = (
    "langsmith",
    "langchain",
    "langchain_community",
    "langchain_openai",
    "langchain_ollama",
    "langgraph_sdk",
    "langgraph.checkpoint",
    "langgraph.prebuilt",
    "langchain_core.tracers",
)


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            out.append(node.module)
            out += [f"{node.module}.{a.name}" for a in node.names]
    return out


def test_app_code_never_imports_the_banned_modules():
    """Belt and braces next to ruff TID251: `langchain_core` itself is allowed (types/utilities), nothing else."""
    bad = []
    for path in sorted(APP_DIR.rglob("*.py")):
        for name in _imports(path):
            if name == "langchain_core":
                continue
            if any(name == p or name.startswith(p + ".") for p in BANNED_PREFIXES):
                bad.append(f"{path.relative_to(APP_DIR)}: {name}")
    assert not bad, bad


def test_no_remote_mermaid_rendering_in_the_code():
    for path in sorted(APP_DIR.rglob("*.py")):
        assert "draw_mermaid_png" not in path.read_text(encoding="utf-8"), path


def test_langsmith_tracing_is_disabled_in_this_process():
    from langsmith.utils import tracing_is_enabled  # the only allowed import of langsmith

    assert tracing_is_enabled() is False


# ------------------------------------------------------------------ a full job opens no connection


class SocketRecorder:
    def __init__(self) -> None:
        self.attempts: list[str] = []

    def refuse(self, kind: str):
        def _inner(*args, **kwargs):
            # destinations are recorded as the kind plus the host only (never request data)
            target = args[1] if kind == "connect" and len(args) > 1 else (args[0] if args else "?")
            self.attempts.append(f"{kind}:{target!r}"[:120])
            raise OSError(f"network access refused in tests ({kind})")

        return _inner


@pytest.fixture
def recorder(monkeypatch) -> SocketRecorder:
    rec = SocketRecorder()
    monkeypatch.setattr(socket.socket, "connect", rec.refuse("connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", rec.refuse("connect_ex"))
    monkeypatch.setattr(socket, "create_connection", rec.refuse("create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", rec.refuse("getaddrinfo"))
    return rec


def _langsmith_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if "langsmith" in t.name.lower() or "langchain" in t.name.lower()]


async def test_a_full_job_opens_no_socket_and_starts_no_langsmith_thread(orchestrator_cls, settings, monkeypatch, recorder):
    """Runs once per orchestrator (classic and graph): every destination other than the mock transports is refused
    and recorded, and the recorder must stay empty."""
    from app.models.request import PlanRequest

    req = PlanRequest.model_validate(load_example("plan-request.json"))
    llm = FakeLLM(overview=OVERVIEW_JSON)
    job, result = await run_job(settings, monkeypatch, req, llm)
    assert result is not None
    assert len(llm.calls) >= 1  # the LLM step really ran (through the fake client, not a socket)
    assert recorder.attempts == [], recorder.attempts
    assert _langsmith_threads() == []
    if orchestrator_cls.__name__ == "GraphOrchestrator":
        from langsmith.utils import tracing_is_enabled  # langchain-core imports langsmith; it is never *used*

        assert tracing_is_enabled() is False


async def test_a_full_graph_job_with_the_tracing_env_defaults_set(monkeypatch, settings, recorder):
    """The container defaults (all four flags false) change nothing: a graph job still opens no connection."""
    from app.models.request import PlanRequest

    for k, v in CLEAN_ENV.items():
        monkeypatch.setenv(k, v)
    assert_no_tracing(CLEAN_ENV)
    monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", "graph")
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    _job, result = await run_job(settings, monkeypatch, req, FakeLLM(overview=OVERVIEW_JSON))
    assert result is not None and recorder.attempts == [] and _langsmith_threads() == []
