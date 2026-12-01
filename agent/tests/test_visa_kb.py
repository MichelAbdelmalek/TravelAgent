"""Curated visa KB loader (V1): fail-closed checksums, schema rules, drafts and staleness."""

from __future__ import annotations

import hashlib
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

from app.services import visa_kb
from app.services.visa_kb import DocStatus, VisaKbError, effective_state, get_kb, load_kb

HEADER = "# Curated. Every fact needs an official source URL and a last_checked date.\n"
EUR = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02009R0810-20200202"


def _write(base: Path, files: dict[str, object]) -> None:
    sums = []
    full = {
        "visa_kb.yaml": {"schema": 1, "documents": [], "rule_sets": [], "steps": [], "facts": []},
        "visa_requirements.yaml": {"schema": 1, "requirements": []},
        "visa_centres.yaml": {"schema": 1, "centres": []},
        "visa_sources.yaml": {"schema": 1, "sources": []},
        "visa_guidance.yaml": {"schema": 1, "tips": []},
    }
    full.update(files)
    for name, doc in full.items():
        raw = (HEADER + yaml.safe_dump(doc)).encode()
        (base / name).write_bytes(raw)
        sums.append(f"{hashlib.sha256(raw).hexdigest()}  {name}")
    (base / "CHECKSUMS").write_text("\n".join(sums) + "\n")


def doc(**kw):
    d = {"id": "schengen.insurance", "name": "Travel medical insurance", "sources": [{"url": EUR, "ref": "Art. 15"}],
         "last_checked": date(2026, 11, 1), "checked_by": "maintainer", "confidence": "HIGH", "status_default": "REQUIRED"}
    d.update(kw)
    return d


def kb_with(tmp_path: Path, **colls):
    _write(tmp_path, {"visa_kb.yaml": {"schema": 1, "documents": colls.get("documents", []), "rule_sets": [], "steps": [], "facts": colls.get("facts", [])}})
    return load_kb(tmp_path)


def test_shipped_kb_loads_and_is_pinned():
    kb = load_kb()
    assert kb.entries and len(kb.version) == 12
    assert get_kb() is not None


def test_valid_entry_loads(tmp_path):
    kb = kb_with(tmp_path, documents=[doc()])
    assert kb.get("schengen.insurance").confidence.value == "HIGH"


def test_checksum_mismatch_disables_kb(tmp_path):
    kb_with(tmp_path)
    (tmp_path / "visa_guidance.yaml").write_text("schema: 1\ntips: []\n# tampered\n")
    with pytest.raises(VisaKbError, match="checksum mismatch"):
        load_kb(tmp_path)
    assert get_kb(tmp_path) is None  # fail closed


def test_missing_file_or_pin_disables_kb(tmp_path):
    kb_with(tmp_path)
    (tmp_path / "visa_sources.yaml").unlink()
    with pytest.raises(VisaKbError):
        load_kb(tmp_path)
    kb_with(tmp_path)
    lines = [ln for ln in (tmp_path / "CHECKSUMS").read_text().splitlines() if "visa_centres" not in ln]
    (tmp_path / "CHECKSUMS").write_text("\n".join(lines))
    with pytest.raises(VisaKbError, match="no pinned"):
        load_kb(tmp_path)


def test_unavailable_warning_code():
    code, sev, _ = visa_kb.kb_unavailable_warning()
    assert (code, sev) == ("VISA_KB_UNAVAILABLE", "MEDIUM")


def test_numeric_field_without_source_rejected(tmp_path):
    bad = doc(sources=[], fee={"amount": 90})
    with pytest.raises(VisaKbError):
        kb_with(tmp_path, documents=[bad])
    # numbers are fine when the entry has a source
    kb_with(tmp_path, facts=[doc(id="schengen.fee", fee={"amount": 90, "currency": "EUR"})])


def test_entry_without_source_rejected(tmp_path):
    with pytest.raises(VisaKbError, match="source"):
        kb_with(tmp_path, documents=[doc(sources=[])])


@pytest.mark.parametrize("url", ["https://www.example.com/visa", "https://visa-helper.io/x", "http://eur-lex.europa.eu/a"])
def test_non_official_or_insecure_source_rejected(tmp_path, url):
    with pytest.raises(VisaKbError):
        kb_with(tmp_path, documents=[doc(sources=[{"url": url}])])


def test_passportindex_is_not_an_acceptable_source(tmp_path):
    with pytest.raises(VisaKbError):
        kb_with(tmp_path, documents=[doc(sources=[{"url": "https://www.passportindex.org/travel-visa-checker/"}])])


@pytest.mark.parametrize("text", ["see https://x.org", "visit www.example.com", "go to example.com now", "x" * 301])
def test_text_with_url_or_too_long_rejected(tmp_path, text):
    with pytest.raises(VisaKbError):
        kb_with(tmp_path, documents=[doc(detail=text)])


def test_bad_id_and_duplicate_ids_across_files(tmp_path):
    with pytest.raises(VisaKbError, match="bad id"):
        kb_with(tmp_path, documents=[doc(id="Bad Id")])
    _write(tmp_path, {
        "visa_kb.yaml": {"schema": 1, "documents": [doc()], "rule_sets": [], "steps": [], "facts": []},
        "visa_guidance.yaml": {"schema": 1, "tips": [doc()]},
    })
    with pytest.raises(VisaKbError, match="duplicate"):
        load_kb(tmp_path)


def test_unknown_schema_or_keys_rejected(tmp_path):
    _write(tmp_path, {"visa_requirements.yaml": {"schema": 2, "requirements": []}})
    with pytest.raises(VisaKbError, match="schema"):
        load_kb(tmp_path)
    _write(tmp_path, {"visa_requirements.yaml": {"schema": 1, "requirements": [], "extra": 1}})
    with pytest.raises(VisaKbError, match="unknown"):
        load_kb(tmp_path)


def test_centre_provider_url_must_match_pair(tmp_path):
    ok = {"id": "centre.lb.fr", "residence": "LB", "destination": "FR", "channel": "TLSCONTACT",
          "provider_urls": ["https://visas-fr.tlscontact.com/visa/lb/lbBEY2fr"], "sources": [{"url": EUR}], "last_checked": None}
    _write(tmp_path, {"visa_centres.yaml": {"schema": 1, "centres": [ok]}})
    assert load_kb(tmp_path).centre("lb", "fr") is not None
    bad = dict(ok, provider_urls=["https://visa.vfsglobal.com/lbn/en/gbr/apply-visa"])
    _write(tmp_path, {"visa_centres.yaml": {"schema": 1, "centres": [bad]}})
    with pytest.raises(VisaKbError, match="another country"):
        load_kb(tmp_path)


def test_draft_is_verify_and_low(tmp_path):
    kb = kb_with(tmp_path, documents=[doc(last_checked=None)])
    eff = kb.effective(kb.get("schengen.insurance"), today=date(2026, 12, 1))
    assert (eff.status, eff.confidence.value, eff.draft) == (DocStatus.VERIFY, "LOW", True)


def test_staleness_at_threshold(tmp_path):
    kb = kb_with(tmp_path, documents=[doc(last_checked=date(2026, 6, 1))])
    e = kb.get("schengen.insurance")
    fresh = effective_state(e, today=date(2026, 6, 1) + timedelta(days=180), stale_days=180)
    assert fresh.status is DocStatus.REQUIRED and not fresh.stale
    old = effective_state(e, today=date(2026, 6, 1) + timedelta(days=181), stale_days=180)
    assert old.status is DocStatus.VERIFY and old.stale
    assert kb.stale_counts(today=date(2027, 6, 1), stale_days=180) == {"draft": 0, "stale": 1}


def test_default_stale_days_comes_from_config(monkeypatch):
    monkeypatch.setenv("VISA_KB_STALE_DAYS", "30")
    from app.config import get_settings

    get_settings.cache_clear()
    try:
        assert visa_kb.default_stale_days() == 30
    finally:
        get_settings.cache_clear()
