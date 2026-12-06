"""Centre resolver (V6): curated first, discovery from the real-run results, no TLS/BLS URL ever constructed."""

from __future__ import annotations

from datetime import date

import pytest

from app.services.link_policy import load_official_domains
from app.services.visa_centres import resolve_centre
from app.services.visa_kb import Confidence, DocStatus, KbEntry, KbSource

OFFICIAL = load_official_domains()
TODAY = date(2026, 12, 1)
VFS = "https://visa.vfsglobal.com/lbn/en/fra/apply-visa"
TLS = "https://visas-fr.tlscontact.com/visa/lb/lbBEY2fr/home"
FR_PORTAL = "https://france-visas.gouv.fr/"
RESULTS = [
    (VFS, "Schengen visa | vfsglobal | vfsglobal"),
    (TLS, "France visa | TLScontact"),
    ("https://visa.vfsglobal.com/lbn/en/gbr/apply-visa", "UK visa"),  # other country
    ("https://bj.ambafrance.org/spip.php?article1234", "Visas"),  # other mission
    ("https://example.com/visa", "scam"),  # not official
    ("https://france-visas.gouv.fr/en/web/france-visas/", "France-Visas"),
]


def entry(channel="UNKNOWN", last_checked=None, provider_urls=(), conf="HIGH"):
    return KbEntry(
        id="centre.lb.fr", file="visa_centres.yaml", collection="centres",
        sources=(KbSource("https://france-visas.gouv.fr/"),), last_checked=last_checked, checked_by="maintainer",
        confidence=Confidence(conf), status_default=DocStatus.VERIFY,
        data={"residence": "LB", "destination": "FR", "channel": channel, "provider_urls": list(provider_urls),
              "form_url": FR_PORTAL, "note": "France-Visas names the centre at the end of the form."},
    )


def res(entry=None, results=RESULTS, dest="FR", residence="LB"):
    return resolve_centre(residence, dest, entry=entry, results=results, official=OFFICIAL, today=TODAY, stale_days=180)


def test_curated_fresh_entry_wins():
    r = res(entry("TLSCONTACT", date(2026, 11, 1), [TLS]))
    assert (r.channel, r.origin, r.confidence, r.channel_confirmed) == ("TLSCONTACT", "CURATED", "HIGH", True)
    assert r.provider_urls == (TLS,) and r.candidates == ()


@pytest.mark.parametrize("last_checked", [None, date(2025, 1, 1)])
def test_curated_stale_or_draft_keeps_channel_but_low_and_verify(last_checked):
    r = res(entry("VFS_GLOBAL", last_checked, [VFS]))
    assert r.channel == "VFS_GLOBAL" and r.confidence == "LOW" and r.verify and not r.channel_confirmed
    assert "Verify" in (r.note or "")


def test_real_run_without_curated_entry_gives_unknown_and_two_candidates():
    r = res()
    assert r.channel == "UNKNOWN" and r.origin == "SEARCH" and r.confidence == "LOW"
    assert {c.url for c in r.candidates} == {VFS, TLS}
    assert {c.channel for c in r.candidates} == {"VFS_GLOBAL", "TLSCONTACT"}
    urls = [u for u, _ in r.official_pages]
    assert "https://france-visas.gouv.fr/en/web/france-visas/" in urls  # government page: sources only
    # wrong-country and non-official pages never appear anywhere
    everything = {c.url for c in r.candidates} | set(urls) | set(r.provider_urls)
    assert not any("gbr" in u or "ambafrance" in u or "example.com" in u for u in everything)


def test_unknown_curated_entry_keeps_form_url_and_still_lists_candidates():
    r = res(entry("UNKNOWN"))
    assert r.channel == "UNKNOWN" and len(r.candidates) == 2
    assert r.form_url == FR_PORTAL and "France-Visas" in r.note and r.entry_id == "centre.lb.fr"


def test_single_family_gives_that_provider_at_low():
    r = res(results=[(VFS, "Schengen visa | vfsglobal")])
    assert (r.channel, r.confidence, r.origin, r.channel_confirmed) == ("VFS_GLOBAL", "LOW", "SEARCH", False)
    assert r.provider_urls == (VFS,) and r.candidates == ()


def test_nothing_found_gives_portal_and_vfs_pattern_candidate_only():
    r = res(results=[("https://example.com/x", "x")])
    assert r.channel == "UNKNOWN" and r.origin == "NONE"
    assert r.official_portal == "https://france-visas.gouv.fr/"
    assert r.pattern_candidate_url == "https://visa.vfsglobal.com/lbn/en/fra/"
    assert r.candidates == () and r.provider_urls == ()


@pytest.mark.parametrize(("residence", "dest"), [("LB", "FR"), ("EG", "DE"), ("IN", "IT"), ("LB", "ES")])
def test_never_constructs_tls_or_bls_urls(residence, dest):
    r = res(results=[], residence=residence, dest=dest)
    blob = " ".join([r.pattern_candidate_url or "", *r.provider_urls, *(c.url for c in r.candidates)]).lower()
    assert "tlscontact" not in blob and "bls" not in blob


def test_generic_provider_page_goes_to_sources_not_candidates():
    r = res(results=[("https://www.vfsglobal.com/", "VFS Global")])
    assert r.candidates == () and r.channel == "UNKNOWN"
    assert r.official_pages and r.official_pages[0][0].startswith("https://www.vfsglobal.com")


def test_candidates_capped_at_four():
    many = [(f"https://visa.vfsglobal.com/lbn/en/fra/page{i}", "t") for i in range(6)] + [(TLS, "t"), ("https://visas-fr.tlscontact.com/visa/lb/lbBEY2fr/x", "t")]
    assert len(res(results=many).candidates) <= 4


def test_centre_eg_nl_row_loads():
    from app.services.visa_kb import get_kb

    kb = get_kb()
    assert kb is not None
    e = kb.centre("EG", "NL")
    assert e is not None and e.id == "centre.eg.nl" and str(e.data["channel"]) == "VFS_GLOBAL"
    assert "mfaservices.nl" in str(e.data["form_url"]) and e.last_checked == date(2026, 12, 6)
    assert e.checked_by == "person" and e.confidence is Confidence.HIGH  # H14: a person read the Dutch government page
    assert [s.url for s in e.sources] == ["https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt"]


def test_lb_de_shows_likely_channel():
    """H14 (2026-12-06): the shipped LB->DE row is person-confirmed from the German embassy page; walk-in is not available."""
    from app.services.visa_kb import get_kb

    r = resolve_centre("LB", "DE", entry=get_kb().centre("LB", "DE"), official=OFFICIAL, today=date(2026, 12, 5), stale_days=180)
    assert r.channel == "VFS_GLOBAL" and r.channel_confirmed and r.walk_in is None
