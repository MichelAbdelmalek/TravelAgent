"""POST /v1/paste/visa: stateless, HMAC-signed, nothing stored, cached or logged (contract 1.13)."""

from __future__ import annotations

import json
import logging

from app.services.visa_kb import get_kb

URL = "https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt"
TEXT = "To apply for a Schengen visa in Egypt go to the VFS Global application centre in Cairo."
BODY = {"residence": "EG", "destination": "NL", "source_url": URL, "text": TEXT}


def test_valid_signed_request_returns_ok_with_vfs(api) -> None:  # type: ignore[no-untyped-def]
    r = api.request("POST", "/v1/paste/visa", BODY)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["status"] == "OK" and j["channel"] == "VFS_GLOBAL" and j["residence_matched"] is True
    assert j["source_host"] == "www.netherlandsworldwide.nl" and j["comparison"] == "MATCHES"
    assert j["quote"] and j["quote"] in TEXT
    assert not any("url" in k or "link" in k for k in j)


def test_unsigned_request_is_401(api) -> None:  # type: ignore[no-untyped-def]
    r = api.c.post("/v1/paste/visa", content=json.dumps(BODY), headers={"content-type": "application/json"})
    assert r.status_code == 401


def test_text_over_cap_is_rejected_by_validation(api) -> None:  # type: ignore[no-untyped-def]
    r = api.request("POST", "/v1/paste/visa", {**BODY, "text": "x" * 20_001})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"


def test_non_official_host_is_rejected_result(api) -> None:  # type: ignore[no-untyped-def]
    r = api.request("POST", "/v1/paste/visa", {**BODY, "source_url": "https://example.com/x"})
    assert r.status_code == 200
    j = r.json()
    assert j["status"] == "REJECTED" and j["reason"] and j["channel"] is None and j["quote"] is None


def test_unknown_field_is_a_validation_error(api) -> None:  # type: ignore[no-untyped-def]
    r = api.request("POST", "/v1/paste/visa", {**BODY, "mode": "save"})
    assert r.status_code == 400


def test_paste_changes_no_shared_state_and_logs_no_text(api, caplog) -> None:  # type: ignore[no-untyped-def]
    marker = "ZQXMARKER7731"
    kb_before, version = get_kb(), get_kb().version  # type: ignore[union-attr]
    svc = getattr(api.app.state, "services", None)
    cache_before = repr(getattr(getattr(svc, "cache", None), "_caches", None))
    caplog.set_level(logging.DEBUG)
    r = api.request("POST", "/v1/paste/visa", {**BODY, "text": f"{TEXT} {marker}"})
    assert r.status_code == 200
    assert get_kb() is kb_before and get_kb().version == version  # type: ignore[union-attr]
    assert repr(getattr(getattr(svc, "cache", None), "_caches", None)) == cache_before
    assert marker not in caplog.text
    assert marker not in repr(api.app.state.__dict__)
