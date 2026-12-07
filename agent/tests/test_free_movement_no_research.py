"""A rule is never researched or verified on the web."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.orchestration.hybrid import pairs_to_check
from app.tools.entry_research import pairs_needing_research
from tests.visa_v8_helpers import draft_real_kb, make_req

TODAY = date(2026, 12, 7)


def test_pairs_needing_research_skips_free_movement() -> None:
    assert pairs_needing_research([("FR", "DE"), ("EG", "DE")], lambda n, d: True, 5) == [("EG", "DE")]


def test_pairs_to_check_skips_free_movement() -> None:
    settings = SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)
    req = make_req(residence="EG", nats=("FR", "EG"), dest="DE")
    pairs, confirmed = pairs_to_check(req, draft_real_kb("req.eg.schengen"), None, settings, TODAY)  # type: ignore[arg-type]
    assert ("FR", "DE") not in pairs and ("FR", "DE") not in confirmed
