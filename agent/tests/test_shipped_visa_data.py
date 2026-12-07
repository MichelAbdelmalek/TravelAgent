"""Pins the SHIPPED visa data (never a fixture): a row a person confirmed must stay confirmed and must classify as expected."""

from __future__ import annotations

from datetime import date

import pytest

from app.services.visa_kb import get_kb, person_confirmed
from app.services.visa_requirements import EntryType, classify_traveller


@pytest.mark.parametrize(("entry_id", "nat"), [("req.lb.schengen", "LB"), ("req.eg.schengen", "EG")])
def test_lb_and_eg_schengen_rows_confirmed(entry_id: str, nat: str) -> None:
    kb = get_kb()
    assert kb is not None
    entry = kb.get(entry_id)
    assert entry is not None
    assert person_confirmed(entry)
    assert entry.checked_by == "person"
    assert entry.last_checked is not None
    got = classify_traveller([nat], "FR", kb=kb, today=date.today(), stale_days=180)
    assert got.entry_type is EntryType.VISA_REQUIRED
    assert got.entry_id == entry_id


def test_us_schengen_visa_free_90_180() -> None:
    kb = get_kb()
    assert kb is not None
    entry = kb.get("req.us.schengen")
    assert entry is not None
    assert person_confirmed(entry) and entry.checked_by == "person" and entry.last_checked is not None
    got = classify_traveller(["US"], "GR", kb=kb, today=date.today(), stale_days=180)
    assert got.entry_type is EntryType.VISA_FREE
    assert got.max_stay_days == 90
    assert got.entry_id == "req.us.schengen"


@pytest.mark.parametrize("centre_id", ["centre.eg.nl", "centre.lb.de", "centre.lb.nl"])  # H14
def test_centres_confirmed_by_person(centre_id: str) -> None:
    kb = get_kb()
    assert kb is not None
    entry = kb.get(centre_id)
    assert entry is not None
    assert person_confirmed(entry) and entry.confidence.value != "LOW" and entry.last_checked is not None


def test_lb_de_centre_names_vfs_and_no_walk_in() -> None:
    kb = get_kb()
    assert kb is not None
    entry = kb.centre("LB", "DE")
    assert entry is not None and str(entry.data["channel"]) == "VFS_GLOBAL"
    assert "walk_in" not in entry.data  # the embassy page says walk-in is not available


def test_lb_fr_channel_named() -> None:
    kb = get_kb()
    assert kb is not None
    entry = kb.centre("LB", "FR")
    assert entry is not None
    assert str(entry.data["channel"]) == "TLSCONTACT"  # the French consulate page names TLScontact Beirut
    assert person_confirmed(entry) and entry.checked_by == "person" and entry.last_checked is not None
    assert not any("vfsglobal" in u for u in entry.data["provider_urls"])  # the VFS candidate was never confirmed
