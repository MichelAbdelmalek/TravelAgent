"""The shipped curated KB data (V2/V3): it validates, is pinned, and does not claim checks that were not made."""

from __future__ import annotations

import importlib.util
import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from app.services.link_policy import Trust, classify, load_official_domains
from app.services.visa_kb import KB_FILES, effective_state, get_kb, load_kb, pinned_checksums, verified_bytes

DATA = Path(__file__).resolve().parent.parent / "app" / "data"
CURATION_DAY = date(2026, 12, 7)  # H1 and H14 confirmations up to this day
PROVIDER_HOSTS = ("vfsglobal.com", "tlscontact.com", "blsinternational.com")


@pytest.fixture(scope="module")
def kb():
    return load_kb()


def _urls(node, key=None):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _urls(v, str(k))
    elif isinstance(node, list):
        for v in node:
            yield from _urls(v, key)
    elif isinstance(node, str) and key in {"url", "form_url", "official_portal", "provider_urls"}:
        yield node


def test_real_kb_validates_and_is_not_empty(kb):
    assert get_kb() is not None
    assert len(kb.entries) > 40
    for coll in ("documents", "rule_sets", "steps", "facts", "requirements", "centres", "sources", "tips"):
        assert kb.collection(coll), coll


def test_every_pinned_file_checksum_matches():
    pinned = pinned_checksums(DATA)
    for name in KB_FILES:
        assert verified_bytes(DATA, name, pinned)  # raises on mismatch


def test_no_draft_claims_a_date_and_dated_entries_are_attributed(kb):
    for e in kb.entries:
        eff = effective_state(e, today=CURATION_DAY, stale_days=180)
        if e.last_checked is None:
            assert eff.draft and eff.confidence.value == "LOW" and eff.status.value == "VERIFY", e.id
            assert e.checked_by is None, e.id  # nobody checked it
            assert e.confidence.value == "LOW", e.id
        else:
            assert e.last_checked <= CURATION_DAY, e.id
            assert e.checked_by and e.confidence.value in {"HIGH", "MEDIUM"}, e.id
            assert not eff.stale, e.id


def test_seed_numbers_not_confirmed_stay_draft(kb):
    # EUR-Lex was not readable when curating: these seeds must remain flagged for human confirmation.
    for eid in ("schengen.insurance_min", "schengen.fingerprint_exempt", "schengen.fingerprint_reuse", "schengen.fee_under6",
                "schengen.passport_age_pages", "schengen.insurance"):
        assert kb.get(eid).last_checked is None, eid
    assert kb.get("schengen.insurance_min").data["min_cover"] == 30000
    assert kb.get("schengen.fingerprint_reuse").data["months"] == 59
    for e in kb.collection("requirements"):
        if e.id in ("req.lb.schengen", "req.eg.schengen", "req.us.schengen"):  # confirmed by a person on 2026-12-06 (H1, H13)
            assert e.checked_by == "person", e.id
            continue
        assert e.last_checked is None, e.id


def test_confirmed_seed_numbers_match_the_plan(kb):
    assert kb.get("schengen.fee_adult").data["amount"] == 90
    assert kb.get("schengen.fee_child").data["amount"] == 45
    assert kb.get("schengen.passport_validity").data["months"] == 3
    dt = kb.get("schengen.decision_time").data
    assert (dt["days"], dt["days_extended"]) == (15, 45)
    win = kb.get("schengen.apply_window").data
    assert win["earliest"]["months"] == 6 and win["latest"]["days"] == 15


def test_provider_service_fee_is_never_a_number(kb):
    note = kb.get("schengen.fee_service_note").data
    assert "amount" not in note and not re.search(r"\d", note["text"])


def test_every_url_is_on_an_official_domain():
    for name in KB_FILES:
        doc = yaml.safe_load((DATA / name).read_text(encoding="utf-8"))
        for url in _urls(doc):
            assert url.startswith("https://"), url
            assert classify(url) in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER), url
            assert "passportindex" not in url


def test_lb_fr_centre_names_tlscontact_from_the_consulate_page(kb):
    c = kb.centre("LB", "FR")  # H16, 2026-12-07: the French consulate page names TLScontact Beirut; the VFS candidate was dropped
    assert c is not None and c.data["channel"] == "TLSCONTACT"
    urls = c.data["provider_urls"]
    assert any("tlscontact.com" in u for u in urls) and not any("vfsglobal.com" in u for u in urls)
    assert c.data["form_url"].startswith("https://france-visas.gouv.fr")
    assert c.checked_by == "person" and c.last_checked is not None


def test_sources_fetch_policy(kb):
    fetchable = [e for e in kb.collection("sources") if e.data.get("fetch") is True]
    assert fetchable
    for e in fetchable:
        url = e.data["url"]
        assert classify(url) is Trust.GOVERNMENT and not any(h in url for h in PROVIDER_HOSTS), e.id
        assert re.fullmatch(r"[0-9a-f]{64}", str(e.data["content_hash"])), e.id
        assert e.data["hash_checked"] and e.last_checked is not None, e.id
    for e in kb.collection("sources"):
        if any(h in e.data["url"] for h in PROVIDER_HOSTS):
            assert e.data["fetch"] is False, e.id
        if e.data.get("kind") == "notices":
            assert e.data["fetch"] is False, e.id
        if e.data.get("fetch") is not True:
            assert e.data.get("content_hash") is None, e.id


def test_thai_evisa_domain_listed():
    od = load_official_domains()
    assert "thaievisa.go.th" in od.by_country["TH"]
    assert classify("https://www.thaievisa.go.th/") is Trust.GOVERNMENT


def test_passport_index_is_commercial_and_absent_from_kb():
    assert classify("https://www.passportindex.org/travel-visa-checker/") is Trust.COMMERCIAL


def test_check_visa_kb_script_passes():
    script = Path(__file__).resolve().parents[2] / "scripts" / "probe_visa_sources.py"
    if not script.exists():
        pytest.skip("scripts/ not mounted")
    spec = importlib.util.spec_from_file_location("probe_visa_sources", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.check_kb() == 0
