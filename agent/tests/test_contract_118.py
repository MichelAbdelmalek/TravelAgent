"""Contract 1.18: the fare book-link route (additive)."""

from __future__ import annotations

import json
from pathlib import Path

from app.models.fares import FareBookLink

ROOT = Path(__file__).resolve().parents[2]
SPEC = (ROOT / "contracts" / "openapi.yaml").read_text()


def test_openapi_version_118_route_and_codes() -> None:
    assert 'version: "1.19"' in SPEC
    for needle in ("/v1/plans/{job_id}/fares/{pick_id}/book-link:", "operationId: createFareBookLink",
                   "FareBookLinkRequest:", "FareBookLink:", 'pattern: "^fp_[1-9][0-9]?$"'):
        assert needle in SPEC, needle
    for code in ("OFFER_EXPIRED", "FARE_LINK_RATE_LIMITED", "FARE_LINK_UNAVAILABLE", "NOT_FOUND"):
        assert code in SPEC, code


def test_example_book_link_parses() -> None:
    raw = json.loads((ROOT / "contracts" / "examples" / "fare-book-link.json").read_text())
    link = FareBookLink.model_validate(raw)
    assert link.url.startswith("https://links.duffel.com/")
    assert link.expires_at is not None


def test_book_route_lists_422_and_skip_reason_enum_matches() -> None:
    import yaml

    from app.models.sections import FareSkipReason

    doc = yaml.safe_load(SPEC)
    post = doc["paths"]["/v1/plans/{job_id}/fares/{pick_id}/book-link"]["post"]
    assert "422" in post["responses"]  # the route answers VALIDATION_ERROR with 422 (final review M5)
    assert set(doc["components"]["schemas"]["FareSkipReason"]["enum"]) == {r.value for r in FareSkipReason}
