"""Classifier: EU/EEA/Swiss citizens inside Schengen need no visa (a rule, not a sourced row)."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.common import ChecklistKind
from app.services.passport_index import EntryType
from app.services.visa_requirements import classify_traveller

from .test_visa_list_rows import list_row
from .visa_helpers import make_kb

TODAY = date(2026, 12, 7)


def _c(nats: list[str], dest: str, *rows):  # type: ignore[no-untyped-def]
    return classify_traveller(nats, dest, kb=make_kb(*rows), index=None, today=TODAY, stale_days=180)


def test_french_citizen_to_germany_needs_no_visa() -> None:
    c = _c(["FR"], "DE")
    assert c.entry_type is EntryType.NOT_REQUIRED_RESIDENT
    assert c.checklist_kind is ChecklistKind.CITIZEN


@pytest.mark.parametrize("pair", [("CH", "IT"), ("IE", "ES"), ("NO", "DE")])
def test_swiss_irish_and_norwegian_citizens_likewise(pair: tuple[str, str]) -> None:
    assert _c([pair[0]], pair[1]).entry_type is EntryType.NOT_REQUIRED_RESIDENT


def test_rule_beats_a_wrong_kb_row() -> None:
    assert _c(["FR"], "DE", list_row("req.x", ["FR"], "VISA_REQUIRED")).entry_type is EntryType.NOT_REQUIRED_RESIDENT


def test_uk_citizen_to_germany_is_not_covered() -> None:
    assert _c(["GB"], "DE").entry_type is EntryType.UNKNOWN


@pytest.mark.parametrize("pair", [("FR", "IE"), ("DE", "CY")])
def test_eu_citizen_to_ireland_or_cyprus_is_covered(pair: tuple[str, str]) -> None:
    c = _c([pair[0]], pair[1])
    assert c.entry_type is EntryType.NOT_REQUIRED_RESIDENT and c.checklist_kind is ChecklistKind.CITIZEN


def test_uk_citizen_to_ireland_is_not_covered_by_this_rule() -> None:
    assert _c(["GB"], "IE").entry_type is EntryType.UNKNOWN


def test_dual_national_lebanese_and_french_to_germany() -> None:
    c = _c(["LB", "FR"], "DE")
    assert c.entry_type is EntryType.NOT_REQUIRED_RESIDENT and c.checklist_kind is ChecklistKind.CITIZEN


def test_lowercase_input_is_normalised() -> None:
    assert _c([" fr "], "de").entry_type is EntryType.NOT_REQUIRED_RESIDENT


def test_a_rule_answer_carries_no_missing_table_warning() -> None:
    for nats, dest in ((["FR"], "DE"), (["DE"], "DE"), (["LB", "FR"], "DE")):
        assert "ENTRY_DATA_UNAVAILABLE" not in {w.code for w in _c(nats, dest).warnings}, (nats, dest)
