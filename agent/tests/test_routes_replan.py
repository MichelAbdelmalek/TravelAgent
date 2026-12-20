"""POST /v1/plans/{job_id}/picks/{pick_id}/replan: flag, ids, body, limits, outcomes (contract 1.21)."""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .conftest import ImmediateOrchestrator, SignedClient
from .test_flight_replan import _choice, _finished


@pytest.fixture
def rapi(settings):
    s = settings.model_copy(update={"flight_replan_enabled": True})
    app = create_app(s, orchestrator_factory=lambda svc: ImmediateOrchestrator(svc))
    with TestClient(app) as client:
        yield SignedClient(client, app)


def _mk(api, choices=None):
    return _finished(api.app.state.store, choices)


def _path(job, pick="fp_4"):
    return f"/v1/plans/{job.job_id}/picks/{pick}/replan"


def test_route_requires_hmac(rapi):
    job = _mk(rapi)
    r = rapi.c.post(_path(job), content=b"{}", headers={"content-type": "application/json"})
    assert r.status_code == 401


def test_flag_off_is_404(api):
    store = api.app.state.store
    job = _finished(store)
    before = (store.active_count(), len(store._jobs))  # noqa: SLF001
    r = api.request("POST", _path(job), {})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert (store.active_count(), len(store._jobs)) == before  # noqa: SLF001


def test_same_dates_202(rapi):
    job = _mk(rapi)
    r = rapi.request("POST", _path(job), {})
    assert r.status_code == 202
    new = r.json()["job_id"]
    assert new != str(job.job_id)
    res = rapi.request("GET", f"/v1/plans/{new}/result")
    assert res.status_code == 200
    body = res.json()
    assert body["flights"]["chosen_flight_id"] == "fp_4" and body["based_on_job_id"] == str(job.job_id)


def test_new_dates_202(rapi):
    job = _mk(rapi)
    r = rapi.request("POST", _path(job, "fp_5"), {})
    assert r.status_code == 202 and r.json()["job_id"] != str(job.job_id)
    assert r.json()["status"] in ("QUEUED", "RUNNING", "SUCCEEDED")


def test_body_and_ids(rapi):
    job = _mk(rapi)
    p = _path(job)
    assert rapi.request("POST", p, {"x": 1}).status_code == 422
    assert rapi.request("POST", p, raw=b"[]").status_code == 422
    assert rapi.request("POST", p, raw=b"not json").status_code == 422
    assert rapi.request("POST", p, raw=b" " * 1001 + b"{}").status_code == 422
    for bad in ("fp_0", "fp_100", "FP_4", "../x"):
        assert rapi.request("POST", _path(job, bad), {}).status_code == 404, bad
    assert rapi.request("POST", "/v1/plans/00000000-0000-4000-8000-000000000000/picks/fp_4/replan", {}).status_code == 404
    assert rapi.request("POST", "/v1/plans/not-a-uuid/picks/fp_4/replan", {}).status_code == 404


def test_not_finished_is_409(rapi):
    job = _mk(rapi)
    running = rapi.app.state.store.create(job.replan_context[0])
    r = rapi.request("POST", _path(running), {})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_READY"


def test_eleventh_is_429(rapi):
    a, b = _mk(rapi), _mk(rapi)
    for _ in range(10):
        assert rapi.request("POST", _path(a), {}).status_code == 202
    r = rapi.request("POST", _path(a), {})
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    assert rapi.request("POST", _path(b), {}).status_code == 202


def test_unusable_pick_does_not_consume_limit(rapi):
    t = date.today()
    job = _mk(rapi, [
        _choice(4, t + timedelta(days=60), t + timedelta(days=65), differ=False),
        _choice(5, t + timedelta(days=62), None, differ=True),  # nearby pick without return dates: unusable
    ])
    for _ in range(12):
        assert rapi.request("POST", _path(job, "fp_5"), {}).status_code == 404
    assert rapi.request("POST", _path(job), {}).status_code == 202


def test_route_logs_no_pii(rapi, caplog):
    job = _mk(rapi)
    with caplog.at_level(logging.INFO):
        assert rapi.request("POST", _path(job), {}).status_code == 202
        assert rapi.request("POST", _path(job, "fp_9"), {}).status_code == 404
    recs = [r for r in caplog.records if r.getMessage() == "flight_replan"]
    assert [r.status for r in recs] == ["SAME_DATES", "NOT_FOUND"]
    for r in recs:
        text = " ".join(str(v) for v in vars(r).values())
        assert not re.search(r"\d{4}-\d{2}-\d{2}", text)
        assert not re.search(r"\b[A-Z]{3}\b", r.getMessage() + str(r.status))
        assert "410" not in str(r.__dict__.get("price", "")) and "traveler" not in text.lower()
        assert str(r.job_id) == str(job.job_id)


def test_budget_failure_is_503_and_leaves_no_job(rapi, monkeypatch):
    from app.services import flight_replan as fr

    class Boom:
        def __init__(self, *a, **k) -> None:
            pass

        async def compute_with_warnings(self, *a, **k):
            raise RuntimeError("budget exploded")

    store = rapi.app.state.store
    job = _mk(rapi)
    monkeypatch.setattr(fr, "BudgetCalculator", Boom)
    before = set(store._jobs)  # noqa: SLF001
    r = rapi.request("POST", _path(job), {})
    assert r.status_code == 503 and r.json()["error"]["code"] == "REPLAN_UNAVAILABLE"
    assert set(store._jobs) == before  # noqa: SLF001
