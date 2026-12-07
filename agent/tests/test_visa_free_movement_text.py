"""Wording for EU/EEA/Swiss citizens inside Schengen, and the data guard against list rows that contradict the rule."""

from __future__ import annotations

from app.models.common import ChecklistKind
from app.services.visa_kb import kb_rule_problems

from .test_visa_checklist import build
from .test_visa_list_rows import list_row
from .visa_v8_helpers import make_req


def test_french_citizen_to_germany_reads_as_free_movement() -> None:
    s, _ = build(make_req(nats=("FR",), dest="DE"))
    assert s.per_traveler[0].checklist_kind is ChecklistKind.CITIZEN
    assert "free movement" in s.summary and "passport or national ID" in s.summary
    assert "own country" not in s.summary and "need a" not in s.summary
    assert [d.name for d in s.documents] == ["Carry your passport or national ID"]
    assert s.steps == []  # no application form, appointment or fee steps for a citizen


def test_own_country_wording_is_kept() -> None:
    s, _ = build(make_req(nats=("DE",), dest="DE"))
    assert "own country" in s.summary and "free movement" not in s.summary


def test_a_list_row_may_not_contain_a_free_movement_national() -> None:
    fails, _ = kb_rule_problems([list_row("req.x", ["FR", "EG"], "VISA_REQUIRED")])
    assert any("free movement" in f and "FR" in f for f in fails)
    fails, _ = kb_rule_problems([list_row("req.x", ["FR"], "VISA_REQUIRED", dest="DE")])
    assert any("free movement" in f for f in fails)


def test_rows_outside_the_rule_pass() -> None:
    assert not kb_rule_problems([list_row("req.x", ["FR"], "VISA_REQUIRED", dest="GB")])[0]
    assert not kb_rule_problems([list_row("req.x", ["FR"], "VISA_REQUIRED", dest="IE")])[0]
    assert not kb_rule_problems([list_row("req.x", ["EG", "LB"], "VISA_REQUIRED")])[0]
