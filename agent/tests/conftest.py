from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import time
import uuid
from pathlib import Path

os.environ.setdefault("AGENT_HMAC_SECRET", "test-secret-test-secret-test-secret-000")

import pytest  # noqa: E402
import time_machine  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.jobs.store import Job  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.common import JobStatus  # noqa: E402
from app.models.result import PlanResult  # noqa: E402
from app.security import canonical_string, sign  # noqa: E402

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "examples"
SECRET = "test-secret-test-secret-test-secret-000"
FROZEN_TODAY = dt.date(2026, 11, 30)


def load_example(name: str) -> dict:
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def frozen_time():
    """Example payloads use 2027 dates; freeze 'today' so validators are stable."""
    with time_machine.travel(dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC), tick=True):
        yield


@pytest.fixture(autouse=True)
def no_live_channel_fetch(monkeypatch):
    """A10.2: the one-page visa channel fetch is off in tests by default (it would pace real seconds per host). Tests of
    the lookup switch it on with `settings.model_copy(update={"visa_channel_fetch_enabled": True})`."""
    monkeypatch.setenv("VISA_CHANNEL_FETCH_ENABLED", "false")
    # A10.5 / A10.7: the web vegetarian rows and the curated seasonal rows are opt-in per test for the same reason
    monkeypatch.setenv("VEG_WEB_ENABLED", "false")
    monkeypatch.setenv("SEASONAL_HIGHLIGHTS_ENABLED", "false")


@pytest.fixture(autouse=True)
def no_live_visa_research(monkeypatch):
    """The visa builder checks official pages live on every request; tests never touch the network, so the live
    research is replaced by an empty result unless a test patches `hybrid.research_visa_sources` itself."""
    from app.orchestration import hybrid
    from app.tools.visa_research import VisaResearchResult

    async def _stub(*args, **kwargs):
        return VisaResearchResult()

    monkeypatch.setattr(hybrid, "research_visa_sources", _stub)


@pytest.fixture(autouse=True)
def no_live_research(monkeypatch, request):
    """Tests never touch the network: place verification, entry research and the dining research are replaced by empty
    results unless a test patches them itself (they live in app.tools.* and are imported by name)."""
    from app.orchestration import enrich, hybrid
    from app.tools import entry_research as er

    if request.module.__name__.rsplit(".", 1)[-1] in {"test_place_verify", "test_restaurant_research", "test_entry_research", "test_visa_draft_confirm",
                                                              "test_place_verify_a10", "test_veg_candidates", "test_visa_c9_snapshots", "test_entry_research_c9"}:
        return  # these modules test the real implementations with fake web objects

    async def _no_places(self, queries, other_cities=None):  # noqa: ARG001
        return {}

    async def _no_entries(pairs, **kwargs):  # noqa: ARG001
        return er.EntryResearchResult()

    async def _no_gather(targets, **kwargs):  # noqa: ARG001
        return {}

    async def _no_confirm(*args, **kwargs):  # noqa: ARG001
        return {}, []

    if not request.module.__name__.rsplit(".", 1)[-1].startswith(("test_plan_snapshot_cycle3", "test_plan_snapshot_cycle4", "test_plan_snapshot_cycle6")):  # A9/A10: these snapshots run the real place check
        monkeypatch.setattr(enrich.PlaceVerifier, "verify", _no_places)
    monkeypatch.setattr(hybrid, "research_entries", _no_entries, raising=False)
    monkeypatch.setattr(hybrid, "confirm_drafts", _no_confirm, raising=False)
    monkeypatch.setattr(enrich.rr, "gather", _no_gather)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        agent_hmac_secret=SECRET,
        llm_base_url="http://llm.test/v1",
        llm_api_key="ollama",
        searxng_url="http://searx.test",
        llm_timeout_s=5,
        link_check_enabled=False,
        max_tool_iterations=4,
        nearby_candidates_enabled=False,  # tests that need the OSM nearby lookup switch it on themselves (no real pacing)
        veg_osm_enabled=False,  # same for the map-based vegetarian list (A8)
        hotels_named=True,  # A9.5 made area mode the default; the named-hotel tests opt in here, the default has its own tests
    )


@pytest.fixture
def plan_request_json() -> dict:
    return load_example("plan-request.json")


class ImmediateOrchestrator:
    """Completes a job instantly with the contract fixture (no LLM)."""

    def __init__(self, svc) -> None:
        self.svc = svc
        self.gate: asyncio.Event | None = None

    async def run(self, job: Job) -> None:
        if self.gate is not None:
            await self.gate.wait()
        data = load_example("plan-result.json")
        data["job_id"] = str(job.job_id)
        self.svc.store.set_result(job, PlanResult.model_validate(data), JobStatus.SUCCEEDED)

    async def finalize_after_timeout(self, job: Job) -> None:
        self.svc.store.set_failed(job, "TIMEOUT", "Job timed out")


def signed_headers(method: str, path_qs: str, body: bytes = b"", secret: str = SECRET, ts: int | None = None, nonce: str | None = None) -> dict:
    ts_s = str(int(time.time()) if ts is None else ts)
    nonce = nonce or str(uuid.uuid4())
    sig = sign(secret, canonical_string(method, path_qs, ts_s, nonce, body))
    return {"X-TA-Key-Id": "k1", "X-TA-Timestamp": ts_s, "X-TA-Nonce": nonce, "X-TA-Signature": sig}


class SignedClient:
    def __init__(self, client: TestClient, app) -> None:
        self.c = client
        self.app = app

    def request(self, method: str, path: str, json_body=None, raw: bytes | None = None, **kw):
        body = raw if raw is not None else (json.dumps(json_body).encode() if json_body is not None else b"")
        headers = signed_headers(method, path, body, **kw)
        headers["Content-Type"] = "application/json"
        return self.c.request(method, path, content=body, headers=headers)


@pytest.fixture
def api(settings):
    app = create_app(settings, orchestrator_factory=lambda svc: ImmediateOrchestrator(svc))
    with TestClient(app) as client:
        yield SignedClient(client, app)


# ---------------------------------------------------------------- orchestrator under test (classic | graph)
ORCHESTRATOR_UNDER_TEST: dict[str, str] = {"name": "classic"}


def orchestrator_class(name: str | None = None):
    """The orchestrator class for `classic` or `graph` (the graph package is imported lazily, like in main.py)."""
    name = name or ORCHESTRATOR_UNDER_TEST["name"]
    if name == "graph":
        from app.orchestration.graph import GraphOrchestrator

        return GraphOrchestrator
    from app.orchestration.orchestrator import Orchestrator

    return Orchestrator


@pytest.fixture(params=["classic", "graph"])
def orchestrator_cls(request, monkeypatch):
    """Runs a test once per orchestrator. make_env()/run_job() in test_orchestrator_hybrid read it."""
    monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", request.param)
    return orchestrator_class(request.param)
