"""List rows (`nationalities: [...]`), the conflict rule and the not-verified fallback (entry requirement for any citizenship)."""

from __future__ import annotations

import dataclasses
from datetime import date
from typing import Any

from app.services.passport_index import EntryType
from app.services.visa_kb import KbEntry, kb_rule_problems
from app.services.visa_requirements import classify_traveller

from .visa_helpers import entry, make_kb

TODAY = date(2026, 12, 7)


def list_row(eid: str, nats: list[str], requirement: str, *, dest: str = "SCHENGEN", by: str | None = "person",
             last_checked: date | None = date(2026, 12, 6), conf: str = "HIGH") -> KbEntry:
    data: dict[str, Any] = {"id": eid, "nationalities": nats, "purpose": "SHORT_STAY", "requirement": requirement}
    data["destination_group" if dest == "SCHENGEN" else "destination"] = dest
    e = entry(eid, "requirements", "visa_requirements.yaml", data, last_checked=last_checked, conf=conf)
    return dataclasses.replace(e, checked_by=by)


def classify(nats: list[str], dest: str, *entries: KbEntry):  # type: ignore[no-untyped-def]
    return classify_traveller(nats, dest, kb=make_kb(*entries), index=None, today=TODAY, stale_days=180)


def test_person_confirmed_list_row_answers_every_listed_nationality() -> None:
    kb_rows = (list_row("req.list.schengen.visa_required", ["EG", "LB", "JO"], "VISA_REQUIRED"),
               list_row("req.list.schengen.visa_free", ["US", "JP"], "VISA_FREE"))
    for nat, want in (("EG", EntryType.VISA_REQUIRED), ("JO", EntryType.VISA_REQUIRED), ("JP", EntryType.VISA_FREE)):
        c = classify([nat], "FR", *kb_rows)
        assert c.entry_type is want and c.fact is not None and not c.fact.draft, nat


def test_a_nationality_on_no_list_is_unknown_not_guessed() -> None:
    c = classify(["BR"], "FR", list_row("req.list.schengen.visa_required", ["EG"], "VISA_REQUIRED"))
    assert c.entry_type is EntryType.UNKNOWN and c.fact is None


def test_agent_role_list_row_is_a_draft_with_low_confidence() -> None:
    row = list_row("req.list.schengen.visa_required", ["EG"], "VISA_REQUIRED", by="agent_curation", conf="LOW")
    c = classify(["EG"], "FR", row)
    assert c.fact is not None and c.fact.draft and c.confidence.value == "LOW"


def test_own_country_rule_wins_over_a_list() -> None:
    row = list_row("req.list.schengen.visa_required", ["FR"], "VISA_REQUIRED")
    assert classify(["FR"], "FR", row).entry_type is EntryType.NOT_REQUIRED_RESIDENT


def test_conflicting_lists_fail_the_kb_rule() -> None:
    a = list_row("req.list.schengen.visa_required", ["EG", "LB"], "VISA_REQUIRED")
    b = list_row("req.list.schengen.visa_free", ["LB", "US"], "VISA_FREE")
    fails, _ = kb_rule_problems([a, b])
    assert len(fails) == 1 and "nationality LB is also in" in fails[0]


def test_list_row_against_a_single_row_with_a_different_answer_fails_and_the_same_answer_passes() -> None:
    lst = list_row("req.list.schengen.visa_required", ["EG", "LB"], "VISA_REQUIRED")
    single = list_row("req.lb.schengen", ["LB"], "VISA_FREE")
    assert any("also in" in f for f in kb_rule_problems([lst, single])[0])
    same = list_row("req.lb.schengen", ["LB"], "VISA_REQUIRED")
    assert kb_rule_problems([lst, same])[0] == []


def test_rows_for_different_destinations_do_not_conflict() -> None:
    a = list_row("req.list.schengen.visa_required", ["EG"], "VISA_REQUIRED")
    b = list_row("req.list.gb.visa_free", ["EG"], "VISA_FREE", dest="GB")
    assert kb_rule_problems([a, b])[0] == []
    c = list_row("req.eg.fr", ["EG"], "VISA_FREE", dest="FR")  # a Schengen member row still conflicts with the group row
    assert kb_rule_problems([a, c])[0] != []
