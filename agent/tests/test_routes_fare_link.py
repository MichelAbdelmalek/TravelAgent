"""POST /v1/plans/{job_id}/fares/{pick_id}/book-link: signed, empty body, code mapping (contract 1.18)."""

import json

import pytest

from app.models.fares import FareBookLink
from app.services.fare_links import FareLinkError

from .test_fare_links import _job


def _put(api, job):
    st = api.app.state.store
    with st._lock:  # noqa: SLF001
        st._jobs[job.job_id] = job


def _patch(monkeypatch, result):
    async def fake(job, pick_id, **kw):
        if isinstance(result, FareLinkError):
            raise result
        return result

    monkeypatch.setattr("app.api.routes.create_book_link", fake)


def test_route_requires_hmac(api):
    job = _job()
    _put(api, job)
    r = api.c.post(f"/v1/plans/{job.job_id}/fares/fp_1/book-link", content=b"{}", headers={"content-type": "application/json"})
    assert r.status_code == 401


def test_route_ok(api, monkeypatch):
    job = _job()
    _put(api, job)
    _patch(monkeypatch, FareBookLink(url="https://links.duffel.com/s/abc"))
    r = api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_1/book-link", {})
    assert r.status_code == 200 and r.json()["url"] == "https://links.duffel.com/s/abc"


@pytest.mark.parametrize(
    ("code", "status"),
    [("OFFER_EXPIRED", 409), ("FARE_LINK_RATE_LIMITED", 429), ("FARE_LINK_UNAVAILABLE", 503), ("NOT_FOUND", 404)],
)
def test_route_maps_codes(api, monkeypatch, code, status):
    job = _job()
    _put(api, job)
    _patch(monkeypatch, FareLinkError(code))
    r = api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_1/book-link", {})
    assert r.status_code == status and r.json()["error"]["code"] == code


def test_route_rejects_body_pick_id_and_job(api, monkeypatch):
    job = _job()
    _put(api, job)
    _patch(monkeypatch, FareBookLink(url="https://links.duffel.com/s/abc"))
    p = f"/v1/plans/{job.job_id}/fares/fp_1/book-link"
    assert api.request("POST", p, {"offer_id": "off_1"}).status_code == 422
    assert api.request("POST", p, raw=b"[]").status_code == 422
    assert api.request("POST", p, raw=b"not json").status_code == 422
    for bad in ("fp_0", "fp_00", "fp_05", "fp_100", "fp_1x", "../x", "FP_1"):  # fp_4..fp_99 match the pattern; the plan lookup rejects unknown ids
        r = api.request("POST", f"/v1/plans/{job.job_id}/fares/{bad}/book-link", {})
        assert r.status_code == 404, bad
    r = api.request("POST", "/v1/plans/00000000-0000-4000-8000-000000000000/fares/fp_1/book-link", {})
    assert r.status_code == 404


def test_unconfigured_real_path_is_503(api):
    job = _job()
    _put(api, job)
    r = api.request("POST", f"/v1/plans/{job.job_id}/fares/fp_1/book-link", {})
    assert r.status_code == 503 and r.json()["error"]["code"] == "FARE_LINK_UNAVAILABLE"
    assert json.dumps(r.json()).count("duffel") == 0


def test_route_wrong_signature_is_401(api):
    from .conftest import SECRET, signed_headers

    job = _job()
    _put(api, job)
    path = f"/v1/plans/{job.job_id}/fares/fp_1/book-link"
    h = signed_headers("POST", path, b"{}", secret=SECRET + "x")
    h["Content-Type"] = "application/json"
    assert api.c.post(path, content=b"{}", headers=h).status_code == 401
