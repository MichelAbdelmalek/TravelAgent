"""V5: requirement classifier. Source order, conflicts, checklist_kind, live-change downgrade. Fixture KBs only."""

from __future__ import annotations

from datetime import date

import pytest

from app.models.common import ChecklistKind, Confidence, FactOrigin, FactRef
from app.services.passport_index import EntryType, EntryValue, PassportIndex, PassportIndexMeta
from app.services.visa_requirements import (
    CHECKLIST_KIND,
    FetchedEntry,
    TravellerInput,
    classify_party,
    classify_traveller,
)

from .visa_helpers import EUR_URL, FR_URL, make_kb, req_entry

TODAY = date(2026, 12, 1)
META = PassportIndexMeta("r", "sha", "u", date(2026, 10, 1), date(2026, 10, 2), 0, "MIT", "passportindex.org", False)


def idx(**rows: str) -> PassportIndex:
    return PassportIndex(meta=META, _rows={(k[:2].upper(), k[3:].upper()): v for k, v in rows.items()})


def classify(nats, dest="FR", *, kb=None, index=None, **kw):
    return classify_traveller(nats, dest, kb=kb, index=index, today=TODAY, stale_days=180, **kw)


def fetched(nat: str, dest: str, et: EntryType) -> dict:
    fact = FactRef(origin=FactOrigin.FETCHED, source_id="src.fr.entry", last_checked=TODAY, confidence=Confidence.HIGH)
    return {(nat, dest): FetchedEntry(EntryValue(et), fact)}


KB_LB_SCHENGEN = make_kb(req_entry("req.lb.schengen", "LB", "SCHENGEN", "VISA_REQUIRED", stay=90))


def test_curated_schengen_entry_for_lb_to_fr():
    r = classify(["LB"], kb=KB_LB_SCHENGEN)
    assert (r.entry_type, r.origin, r.checklist_kind) == (EntryType.VISA_REQUIRED, FactOrigin.CURATED, ChecklistKind.CONSULAR_VISA)
    assert r.max_stay_days == 90 and r.visa_type == "Schengen C" and r.entry_id == "req.lb.schengen"
    assert r.fact is not None and r.fact.origin is FactOrigin.CURATED and r.fact.source is not None
    assert r.fact.source.url == EUR_URL and r.confidence is Confidence.HIGH
    assert not r.verify_cap and not r.indicative and r.header is None


def test_non_schengen_destination_not_covered_by_schengen_entry():
    assert classify(["LB"], "GB", kb=KB_LB_SCHENGEN).entry_type is EntryType.UNKNOWN


def test_unknown_pair_caps_checklist_at_verify():
    r = classify(["LB"], "JP", kb=KB_LB_SCHENGEN, index=idx(**{"LB>JP": "covid ban"}))
    assert r.entry_type is EntryType.UNKNOWN and r.checklist_kind is ChecklistKind.UNKNOWN
    assert r.verify_cap and r.origin is None and r.fact is None
    assert r.label == "Entry rule not confirmed, check the official source" and r.header == "If a visa is required, prepare the following"


def test_dataset_only_is_indicative_medium_never_high():
    r = classify(["LB"], "TR", index=idx(**{"LB>TR": "90"}))
    assert r.entry_type is EntryType.VISA_FREE and r.max_stay_days == 90
    assert r.indicative and r.origin is FactOrigin.DATASET and r.confidence is Confidence.MEDIUM
    assert r.fact is not None and r.fact.source is None and r.fact.last_checked == META.data_date
    assert r.header == "Based on indicative data: VISA_FREE. Confirm on the official source."
    assert not r.verify_cap  # a dataset never caps curated statuses; it also never raises one


def test_dataset_unavailable_warns_and_still_classifies_curated():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, index=None)
    assert r.entry_type is EntryType.VISA_REQUIRED
    assert "ENTRY_DATA_UNAVAILABLE" in {w.code for w in r.warnings}


def test_curated_beats_dataset_and_adds_conflict_warning():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, index=idx(**{"LB>FR": "visa free"}))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.CURATED
    conflicts = [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]
    assert len(conflicts) == 1 and "official source applies" in conflicts[0].message


def test_no_conflict_when_dataset_agrees():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, index=idx(**{"LB>FR": "visa required"}))
    assert not [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]


def test_draft_curated_beats_dataset_but_is_low_and_verify():
    kb = make_kb(req_entry("req.lb.fr", "LB", "FR", "VISA_REQUIRED", last_checked=None))
    r = classify(["LB"], kb=kb, index=idx(**{"LB>FR": "visa free"}))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.CURATED
    assert r.confidence is Confidence.LOW and r.verify_cap and r.header


def test_stale_curated_is_low_and_verify():
    kb = make_kb(req_entry("req.lb.fr", "LB", "FR", "VISA_REQUIRED", last_checked=date(2025, 1, 1)))
    r = classify(["LB"], kb=kb)
    assert r.confidence is Confidence.LOW and r.verify_cap and r.fact is not None and r.fact.stale


def test_live_fetched_wins_over_fresh_curated_with_conflict_warning():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, fetched=fetched("LB", "FR", EntryType.EVISA))
    assert r.entry_type is EntryType.EVISA and r.origin is FactOrigin.FETCHED
    assert r.checklist_kind is ChecklistKind.ETA_EVISA_PORTAL and r.confidence is Confidence.HIGH and not r.verify_cap
    c = [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]
    assert len(c) == 1 and "live" in c[0].message


def test_live_fetched_agreeing_with_curated_has_no_conflict():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, fetched=fetched("LB", "FR", EntryType.VISA_REQUIRED))
    assert r.origin is FactOrigin.FETCHED and not [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]


def test_fetched_beats_dataset():
    r = classify(["LB"], index=idx(**{"LB>FR": "visa free"}), fetched=fetched("LB", "FR", EntryType.VISA_REQUIRED))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.FETCHED and not r.indicative
    assert "VISA_DATA_CONFLICT" in {w.code for w in r.warnings}


@pytest.mark.parametrize("ref", ["src.fr.docs", EUR_URL])
def test_changed_source_downgrades_curated_to_verify(ref):
    kb = make_kb(req_entry("req.lb.schengen", "LB", "SCHENGEN", "VISA_REQUIRED", extra={"source_ids": ["src.fr.docs"]}))
    ok = classify(["LB"], kb=kb)
    assert not ok.verify_cap and ok.confidence is Confidence.HIGH
    r = classify(["LB"], kb=kb, changed={ref})
    assert r.entry_type is EntryType.VISA_REQUIRED and r.verify_cap and r.confidence is Confidence.LOW
    assert r.fact is not None and r.fact.stale and r.header


def test_unrelated_changed_source_does_not_downgrade():
    r = classify(["LB"], kb=KB_LB_SCHENGEN, changed={"src.other", FR_URL})
    assert not r.verify_cap


def test_multi_nationality_picks_most_favourable_known():
    r = classify(["LB", "FR"], "JP", index=idx(**{"LB>JP": "visa required", "FR>JP": "90"}))
    assert r.best_nationality == "FR" and r.entry_type is EntryType.VISA_FREE


def test_unknown_nationality_does_not_beat_known_and_marks_incomplete():
    r = classify(["LB", "XX"], kb=KB_LB_SCHENGEN)
    assert r.entry_type is EntryType.VISA_REQUIRED and r.incomplete


def test_own_country_is_a_rule_citizen():
    r = classify(["FR"], "FR")
    assert r.entry_type is EntryType.NOT_REQUIRED_RESIDENT and r.origin is FactOrigin.RULE
    assert r.checklist_kind is ChecklistKind.CITIZEN and not r.verify_cap


def test_no_admission_gives_high_warning_and_kind():
    r = classify(["XX"], "YY", index=idx(**{"XX>YY": "no admission"}))
    assert r.checklist_kind is ChecklistKind.NO_ADMISSION
    w = [x for x in r.warnings if x.code == "ENTRY_NOT_ADMITTED"]
    assert len(w) == 1 and w[0].severity == "HIGH" and "Passport Index" in w[0].message


def test_checklist_kind_mapping_complete():
    assert set(CHECKLIST_KIND) == set(EntryType)
    assert CHECKLIST_KIND[EntryType.ETA_REQUIRED] is ChecklistKind.ETA_EVISA_PORTAL
    assert CHECKLIST_KIND[EntryType.VISA_ON_ARRIVAL] is ChecklistKind.ARRIVAL_VISA
    assert CHECKLIST_KIND[EntryType.VISA_FREE] is ChecklistKind.VISA_FREE_ENTRY


def test_kb_unavailable_degrades_to_dataset():
    r = classify(["LB"], kb=None, index=idx(**{"LB>FR": "visa required"}))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.indicative


def test_non_short_stay_and_bad_requirement_entries_ignored():
    kb = make_kb(
        req_entry("a", "LB", "FR", "VISA_REQUIRED", extra={"purpose": "WORK"}),
        req_entry("b", "LB", "FR", "BANANA"),
    )
    assert classify(["LB"], kb=kb).entry_type is EntryType.UNKNOWN


def test_residence_deltas_are_notes_only():
    kb = make_kb(req_entry("a", "LB", "FR", "VISA_REQUIRED", extra={"residence_deltas": [{"text": "US visa holders may differ"}]}))
    r = classify(["LB"], kb=kb)
    assert r.notes == ("US visa holders may differ",) and r.entry_type is EntryType.VISA_REQUIRED


def test_classify_party_per_traveller_and_memo():
    party = [TravellerInput("t1", ("LB",)), TravellerInput("t2", ("LB",)), TravellerInput("t3", ("LB", "FR"))]
    out = classify_party(party, "FR", kb=KB_LB_SCHENGEN, index=None, today=TODAY)
    assert out["t1"] is out["t2"] and out["t3"].entry_type is EntryType.NOT_REQUIRED_RESIDENT
    assert out["t1"].entry_type is EntryType.VISA_REQUIRED
