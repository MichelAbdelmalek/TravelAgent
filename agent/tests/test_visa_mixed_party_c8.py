"""A14.1: a mixed-nationality party (EG and US to Greece), the ETIAS tip trigger and the permissive-draft label.

The `_us_row()` below is a DRAFT FIXTURE. Since H13 (2026-12-06) a person-confirmed `req.us.schengen` ships; `_kb()` drops it so the
fixture can stand in for a draft permissive row."""

from __future__ import annotations

import re
from pathlib import Path

from app.models.common import ChecklistKind, TimelineKind
from app.models.sections import Requirement
from app.services.visa_kb import VisaKb

from .test_visa_checklist import build
from .visa_helpers import entry, req_entry
from .visa_v8_helpers import make_req, real_kb

FIXTURE_TIP_TEXT = "Fixture text: check before travel."


def _us_row():
    return req_entry("req.us.schengen", "US", "SCHENGEN", "VISA_FREE", last_checked=None, stay=90,
                     extra={"destination": None, "destination_group": "SCHENGEN", "visa_type": None})


def _tip():
    return entry("g.fixture_visa_free", "tips", "visa_guidance.yaml",
                 {"id": "g.fixture_visa_free", "trigger": "schengen_visa_free", "text": FIXTURE_TIP_TEXT})


def _kb(*extra) -> VisaKb:
    base = real_kb()
    entries = (*(e for e in base.entries if e.id != "req.us.schengen"), *extra)
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def _req(nats=(("EG",), ("US",))):
    req = make_req(residence="EG", nats=("EG",), ages=(35, 33), dest="GR")
    travellers = [t.model_copy(update={"nationalities": list(n)}) for t, n in zip(req.travelers, nats, strict=True)]
    return req.model_copy(update={"travelers": travellers})


def test_shipped_kb_has_the_eg_and_us_rows_confirmed():
    ids = {e.id for e in real_kb().entries}
    assert "req.eg.schengen" in ids and "req.us.schengen" in ids
    row = next(e for e in real_kb().entries if e.id == "req.eg.schengen")
    assert row.last_checked is not None and row.checked_by == "person" and row.confidence.value == "HIGH"  # H1, 2026-12-06


def test_eg_us_party_to_gr():
    s, _ = build(_req(), kb=_kb(_us_row()))
    a, b = s.per_traveler
    assert a.requirement is Requirement.VISA_REQUIRED and a.checklist_kind is ChecklistKind.CONSULAR_VISA
    assert b.requirement is Requirement.VISA_FREE and b.checklist_kind is ChecklistKind.VISA_FREE_ENTRY
    assert "draft" in (b.notes or "").lower()  # A14.1.3: a permissive draft is labelled
    assert not any(b.traveler_ref in d.applies_to for d in s.documents)
    assert s.timeline and {i.kind for i in s.timeline} >= {TimelineKind.TRAVEL}
    assert not any(b.traveler_ref in i.label for i in s.timeline)


def test_without_the_us_row_traveller_b_stays_unknown():
    s, _ = build(_req(), kb=_kb())
    assert s.per_traveler[1].requirement is Requirement.UNKNOWN


def test_schengen_visa_free_tip_trigger():
    s, _ = build(_req(), kb=_kb(_us_row(), _tip()))
    tip = next(t for t in s.tips if t.id == "g.fixture_visa_free")
    assert tip.text == FIXTURE_TIP_TEXT and tip.traveler_refs == ["t2"]
    # also when nobody needs a visa: two US travellers
    only_us = _req(nats=(("US",), ("US",)))
    s2, _ = build(only_us, kb=_kb(_us_row(), _tip()))
    assert [t.id for t in s2.tips] == ["g.fixture_visa_free"] and s2.tips[0].traveler_refs == ["t1", "t2"]
    # not for a non-Schengen destination
    s3, _ = build(make_req(residence="EG", nats=("US",), ages=(35,), dest="GB"), kb=_kb(_us_row(), _tip()))
    assert not any(t.id == "g.fixture_visa_free" for t in s3.tips)
    # without the tip row nothing is shown (H9b is pending)
    s4, _ = build(only_us, kb=_kb(_us_row()))
    assert s4.tips == []


def test_permissive_draft_is_labelled_verify():
    s, _ = build(_req(), kb=_kb(_us_row()))
    b = s.per_traveler[1]
    assert b.fact is not None and b.fact.confidence.value == "LOW"
    assert b.notes and "verify" in b.notes.lower()


def test_no_etias_text_says_not_needed():
    data = Path(__file__).resolve().parent.parent / "app" / "data"
    for f in data.glob("*.yaml"):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"(?i)etias", text):
            window = text[max(0, m.start() - 200): m.end() + 200].lower()
            assert "not needed" not in window and "no need" not in window, f.name


def test_gr_domain_is_a_government_host():
    from app.models.common import Trust
    from app.services.link_policy import classify, load_official_domains

    assert load_official_domains().by_country["GR"] == {"mfa.gr"}
    assert classify("https://www.mfa.gr/en/") is Trust.GOVERNMENT
