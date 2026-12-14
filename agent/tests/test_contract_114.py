"""Contract 1.14: the entry-rule paste route (additive)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.models.common import FactOrigin, FactRef
from app.models.paste import MAX_PASTE_CHARS, PasteEntryRequest, PasteEntryResult
from app.services.paste_entry import PasteMissing

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "contracts" / "openapi.yaml").read_text()


def test_openapi_has_the_route_and_schemas() -> None:
    assert 'version: "1.17"' in SPEC
    for needle in ("/v1/plans/{job_id}/visa/paste:", "operationId: pasteVisaEntry", "PasteEntryRequest:",
                   "PasteEntryResult:", "via_paste:"):
        assert needle in SPEC, needle
    for m in PasteMissing:
        assert m.value in SPEC, m


def test_example_validates() -> None:
    r = PasteEntryResult.model_validate(json.loads((ROOT / "contracts" / "examples" / "paste-entry-result.json").read_text()))
    assert r.status == "APPLIED" and r.entry == "VISA_REQUIRED" and r.max_stay_days == 90


def test_request_is_strict() -> None:
    ok = {"nationality": "lb", "source_url": "https://www.auswaertiges-amt.de/en", "text": "x"}
    assert PasteEntryRequest.model_validate(ok).nationality == "lb"
    for bad in ({**ok, "extra": 1}, {**ok, "nationality": "LBN"}, {**ok, "text": "x" * (MAX_PASTE_CHARS + 1)},
                {**ok, "source_url": ""}):
        with pytest.raises(ValidationError):
            PasteEntryRequest.model_validate(bad)


def test_fact_ref_via_paste_defaults_false() -> None:
    assert FactRef(origin=FactOrigin.RESEARCHED).via_paste is False
    assert FactRef.model_validate({"origin": "RESEARCHED"}).via_paste is False
