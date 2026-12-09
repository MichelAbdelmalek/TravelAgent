"""POST /v1/plans/{job_id}/visa/paste: signed, bounded, nothing from the body logged (contract 1.14)."""

from __future__ import annotations

import json
import logging
from uuid import uuid4

from app.models.common import JobStatus

from .test_visa_paste_apply import make_job
from .visa_v8_helpers import make_req, real_kb

URL = "https://www.diplomatie.gouv.fr/en/entering-france"
TEXT = "Brazilian citizens need a visa to enter France."
BODY = {"nationality": "BR", "source_url": URL, "text": TEXT}


def finished_job(api, status=JobStatus.SUCCEEDED):
    job = make_job(make_req(residence="BR", nats=("BR",), dest="FR"), real_kb(), api.app.state.store)
    job.status = status
    return job


def test_good_paste_is_applied_and_the_result_shows_it(api) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api)
    r = api.request("POST", f"/v1/plans/{job.job_id}/visa/paste", BODY)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "APPLIED" and r.json()["entry"] == "VISA_REQUIRED"
    res = api.request("GET", f"/v1/plans/{job.job_id}/result").json()
    t = res["visa"]["per_traveler"][0]
    assert t["requirement"] == "VISA_REQUIRED" and t["fact"]["via_paste"] is True
    assert any(w["code"] == "VISA_PASTE_APPLIED" for w in res["overview"]["warnings"])


def test_needs_more_and_rejected_bodies(api) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api)
    r = api.request("POST", f"/v1/plans/{job.job_id}/visa/paste", {**BODY, "text": "Opening hours are 9 to 5."})
    assert r.status_code == 200 and r.json()["status"] == "NEEDS_MORE" and r.json()["missing"]
    r = api.request("POST", f"/v1/plans/{job.job_id}/visa/paste", {**BODY, "source_url": "https://example.com/x"})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"


def test_bad_and_oversized_bodies_are_400(api) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api)
    p = f"/v1/plans/{job.job_id}/visa/paste"
    assert api.request("POST", p, {**BODY, "mode": "save"}).status_code == 400
    r = api.request("POST", p, {**BODY, "text": "x" * 20_001})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert api.request("POST", p, {**BODY, "text": "x" * 250_000}).status_code in (400, 413)  # the app-wide body cap may answer first


def test_unsigned_request_is_401(api) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api)
    r = api.c.post(f"/v1/plans/{job.job_id}/visa/paste", content=json.dumps(BODY), headers={"content-type": "application/json"})
    assert r.status_code == 401


def test_unknown_job_is_404(api) -> None:  # type: ignore[no-untyped-def]
    assert api.request("POST", f"/v1/plans/{uuid4()}/visa/paste", BODY).status_code == 404


def test_running_job_is_409(api) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api, JobStatus.RUNNING)
    r = api.request("POST", f"/v1/plans/{job.job_id}/visa/paste", BODY)
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_READY"


def test_route_logs_no_text(api, caplog) -> None:  # type: ignore[no-untyped-def]
    job = finished_job(api)
    caplog.set_level(logging.DEBUG)
    marker = "ZQXMARKER7731"
    r = api.request("POST", f"/v1/plans/{job.job_id}/visa/paste", {**BODY, "text": f"{TEXT} {marker}"})
    assert r.status_code == 200
    assert marker not in caplog.text and "entering-france" not in caplog.text and "Brazilian citizens" not in caplog.text
