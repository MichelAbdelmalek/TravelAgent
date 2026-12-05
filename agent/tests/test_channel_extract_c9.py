"""A15 T5: embassy-direct and portal channels (deterministic, residence named within 300 characters)."""

from __future__ import annotations

from datetime import date

from app.services import channel_extract as ce
from app.services.link_policy import load_official_domains

OFF = load_official_domains()
URL = "https://beirut.diplo.de/lb-de/service/visa"
FILLER = " Opening hours are listed below. " * 12


def test_embassy_direct_phrase_near_residence():
    text = "Residents of Lebanon must submit the application in person at the Consular Section of the Embassy in Beirut."
    hit = ce.extract(text, URL, "LB", dest_iso2="DE", official=OFF)
    assert hit is not None and hit.channel == "EMBASSY" and hit.quote in text and len(hit.quote) <= 240


def test_embassy_phrase_without_residence_ignored():
    text = "Applicants must submit the application in person at the Consular Section of the Embassy." + FILLER
    assert ce.extract(text, URL, "LB", dest_iso2="DE", official=OFF) is None


def test_provider_and_embassy_gives_unknown():
    text = ("In Lebanon the application is lodged at VFS Global in Hamra." + FILLER * 3
            + "Lebanon residents may also apply by appointment at the Embassy.")
    hit = ce.extract(text, URL, "LB", dest_iso2="DE", official=OFF)
    assert hit is not None and hit.channel == "UNKNOWN" and set(hit.providers) == {"VFS_GLOBAL", "EMBASSY"}


def test_provider_next_to_embassy_phrase_stays_provider():
    text = "In Lebanon, submit the application at the Embassy visa section run by VFS Global in Hamra."
    hit = ce.extract(text, URL, "LB", dest_iso2="DE", official=OFF)
    assert hit is not None and hit.channel == "VFS_GLOBAL"


def test_evisa_portal_from_official_domains_role():
    nl = ce.portal_hit("EVISA", "FR", OFF, date(2026, 12, 5))
    assert OFF.portals.get("FR") and nl is not None and nl.channel == "EVISA_PORTAL" and nl.form_url == OFF.portals["FR"]
    assert ce.portal_hit("ETA_REQUIRED", "FR", OFF).channel == "ETA_PORTAL"
    assert ce.portal_hit("VISA_REQUIRED", "FR", OFF) is None
    assert ce.portal_hit("EVISA", "ZZ", OFF) is None


def test_never_names_provider_from_search_only():
    from app.services.visa_centres import resolve_centre

    r = resolve_centre("LB", "XX", entry=None, results=[("https://visa.vfsglobal.com/lbn/en/xxx", "VFS")], official=OFF,
                       official_page_channel="EMBASSY")
    assert r.channel == "EMBASSY" and r.provider_urls == () and r.candidates == () and not r.channel_confirmed
