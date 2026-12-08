"""A rule is never researched or verified on the web."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from app.orchestration.hybrid import pairs_to_check
from app.tools.entry_research import pairs_needing_research
from tests.visa_v8_helpers import draft_real_kb, make_req, real_kb

TODAY = date(2026, 12, 7)


def test_pairs_needing_research_skips_free_movement() -> None:
    assert pairs_needing_research([("FR", "DE"), ("EG", "DE")], lambda n, d: True, 5) == [("EG", "DE")]


def test_pairs_to_check_skips_free_movement() -> None:
    settings = SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)
    req = make_req(residence="EG", nats=("FR", "EG"), dest="DE")
    pairs, confirmed = pairs_to_check(req, draft_real_kb("req.eg.schengen"), None, settings, TODAY)  # type: ignore[arg-type]
    assert ("FR", "DE") not in pairs and ("FR", "DE") not in confirmed


def test_own_country_and_free_movement_are_in_neither_list() -> None:
    settings = SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)
    req = make_req(residence="LB", nats=("DE", "FR"), dest="DE", ages=(35, 30))
    req.travelers[1].nationalities = ["LB"]  # a second traveller who does need the Lebanese pair checked
    pairs, confirmed = pairs_to_check(req, draft_real_kb("req.eg.schengen"), None, settings, TODAY)  # type: ignore[arg-type]
    for pair in (("DE", "DE"), ("FR", "DE")):
        assert pair not in pairs and pair not in confirmed
    assert ("LB", "DE") in pairs


def _dual_party():  # type: ignore[no-untyped-def]
    req = make_req(residence="LB", nats=("FR", "LB"), dest="DE")
    return req


def test_the_other_passport_of_a_free_movement_traveller_is_not_researched() -> None:
    settings = SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)
    pairs, confirmed = pairs_to_check(_dual_party(), real_kb(), None, settings, TODAY)  # type: ignore[arg-type]
    assert ("LB", "DE") not in pairs and ("LB", "DE") not in confirmed
    from app.orchestration.hybrid import unknown_pairs

    req = make_req(residence="LB", nats=("FR", "JP"), dest="DE")
    assert unknown_pairs(req, real_kb(), None, settings, TODAY) == []  # type: ignore[arg-type]


def test_another_traveller_with_that_passport_still_needs_it_checked() -> None:
    settings = SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)
    req = make_req(residence="LB", nats=("FR", "LB"), dest="DE", ages=(35, 30))
    req.travelers[1].nationalities = ["LB"]
    pairs, _ = pairs_to_check(req, real_kb(), None, settings, TODAY)  # type: ignore[arg-type]
    assert ("LB", "DE") in pairs


def test_no_research_conflict_warning_on_a_free_movement_traveller() -> None:
    from app.models.common import FactMethod, FactOrigin, FactRef, FactSourceKind
    from app.models.sections import Requirement
    from app.services.visa_requirements import classify_traveller
    from app.tools.entry_research import ResearchedEntry

    fact = FactRef(origin=FactOrigin.RESEARCHED, last_checked=TODAY, source_kind=FactSourceKind.OFFICIAL,
                   method=FactMethod.TEXT_RULE, quote="Lebanese citizens do not need a visa")
    rs = {("LB", "DE"): ResearchedEntry(nationality="LB", destination="DE", entry_type=Requirement.VISA_FREE, max_stay_days=90, fact=fact)}
    c = classify_traveller(["FR", "LB"], "DE", kb=real_kb(), index=None, researched=rs, today=TODAY, stale_days=180)
    assert not [w for w in c.warnings if w.code == "VISA_DATA_CONFLICT"]
