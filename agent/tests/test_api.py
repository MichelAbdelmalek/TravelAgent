import asyncio
import copy
import time
import uuid

from fastapi.testclient import TestClient

from app.main import create_app

from .conftest import ImmediateOrchestrator, SignedClient


def _wait_done(api, job_id, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        st = api.request("GET", f"/v1/plans/{job_id}").json()
        if st["status"] in ("SUCCEEDED", "PARTIAL", "FAILED"):
            return st
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_healthz_needs_no_auth(api):
    r = api.c.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok" and r.json()["entry_table"] in {"ok", "missing"}


def test_submit_status_result_delete(api, plan_request_json):
    r = api.request("POST", "/v1/plans", plan_request_json)
    assert r.status_code == 202, r.text
    accepted = r.json()
    assert accepted["status"] == "QUEUED"
    job_id = accepted["job_id"]

    st = _wait_done(api, job_id)
    assert st["status"] == "SUCCEEDED" and st["result_available"] is True

    res = api.request("GET", f"/v1/plans/{job_id}/result")
    assert res.status_code == 200
    body = res.json()
    assert body["job_id"] == job_id and body["contract_version"] == "1.3"

    assert api.request("DELETE", f"/v1/plans/{job_id}").status_code == 204
    assert api.request("GET", f"/v1/plans/{job_id}").status_code == 404


def test_unknown_and_non_uuid_ids_are_404(api):
    assert api.request("GET", f"/v1/plans/{uuid.uuid4()}").status_code == 404
    assert api.request("GET", "/v1/plans/not-a-uuid").status_code == 404
    assert api.request("GET", "/v1/plans/not-a-uuid/result").status_code == 404
    assert api.request("DELETE", f"/v1/plans/{uuid.uuid4()}").status_code == 404


def test_result_not_ready_returns_409(settings, plan_request_json):
    holder = {}

    def factory(svc):
        orch = ImmediateOrchestrator(svc)
        orch.gate = asyncio.Event()  # never set: the job stays RUNNING/QUEUED
        holder["o"] = orch
        return orch

    app = create_app(settings, orchestrator_factory=factory)
    with TestClient(app) as c:
        api = SignedClient(c, app)
        job_id = api.request("POST", "/v1/plans", plan_request_json).json()["job_id"]
        r = api.request("GET", f"/v1/plans/{job_id}/result")
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "NOT_READY"


def test_validation_error_does_not_echo_values(api, plan_request_json):
    bad = copy.deepcopy(plan_request_json)
    bad["travelers"][0]["surprise_field"] = "SECRET_VALUE_XYZ"
    bad["residence"]["country"] = "SECRET_COUNTRY"
    r = api.request("POST", "/v1/plans", bad)
    assert r.status_code == 400
    assert "SECRET_VALUE_XYZ" not in r.text and "SECRET_COUNTRY" not in r.text
    body = r.json()["error"]
    assert body["code"] == "VALIDATION_ERROR"
    assert any(d["field"].startswith("travelers[0]") for d in body["details"])


def test_invalid_json_is_400(api):
    r = api.request("POST", "/v1/plans", raw=b"{not json")
    assert r.status_code == 400


def test_body_too_large_is_413(api):
    r = api.request("POST", "/v1/plans", raw=b" " * 70_000)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_capabilities(api):
    body = api.request("GET", "/v1/capabilities").json()
    assert body["amadeus_enabled"] is False and body["places_enabled"] is False
    assert set(body["models"]) == {"orchestrator", "specialist", "synthesizer"}


def test_queue_full_is_503(settings, plan_request_json):
    s = settings.model_copy(update={"max_queued_jobs": 1})

    def factory(svc):
        o = ImmediateOrchestrator(svc)
        o.gate = asyncio.Event()
        return o

    app = create_app(s, orchestrator_factory=factory)
    with TestClient(app) as c:
        api = SignedClient(c, app)
        assert api.request("POST", "/v1/plans", plan_request_json).status_code == 202
        r = api.request("POST", "/v1/plans", plan_request_json)
        assert r.status_code == 503 and r.json()["error"]["code"] == "QUEUE_FULL"


def test_healthz_reports_the_entry_table_in_both_states(api, monkeypatch):
    client = api.c
    from app.api import routes

    monkeypatch.setattr(routes, "entry_table_status", lambda: "missing")
    assert client.get("/healthz").json() == {"status": "ok", "entry_table": "missing"}
    monkeypatch.setattr(routes, "entry_table_status", lambda: "ok")
    assert client.get("/healthz").json() == {"status": "ok", "entry_table": "ok"}


def test_entry_table_status_is_missing_while_the_dataset_is_not_shipped():
    from app.services.passport_index import entry_table_status

    assert entry_table_status() == "missing"  # dataset licence not approved (A7.D-1)
