"""A8.3: a known channel wins everywhere (families dropped, steps from the centre) and the visa note."""

from __future__ import annotations

import json

import pytest

from app.services import visa_centres as vcen
from app.services.visa_kb import KbEntry, get_kb

from .test_visa_checklist import build
from .visa_v8_helpers import make_req, unknown_lb_fr_kb

TLS = ("https://visas-de.tlscontact.com/en-us/country/lb/vac/lbBEY2de", "TLScontact Germany Beirut")
BLS = ("https://blsinternational.com/germany/lebanon/", "BLS Germany Lebanon")
VFS = ("https://visa.vfsglobal.com/lbn/en/deu", "VFS Global Germany Lebanon")


def test_curated_vfs_drops_tls_bls():
    s, _ = build(make_req(dest="DE"), found=[TLS, BLS, VFS])
    blob = json.dumps(s.model_dump(mode="json"))
    assert "tlscontact" not in blob.lower() and "blsinternational" not in blob.lower()
    assert s.application.channel.value == "VFS_GLOBAL"


def test_curated_steps_name_vfs_and_videx():
    s, _ = build(make_req(dest="DE"), found=[TLS])
    if not any("videx" in json.dumps(st.model_dump(mode="json")) for st in s.steps):
        pytest.fail("steps must reach the form")
    blob = json.dumps([st.model_dump(mode="json") for st in s.steps])
    assert "VFS Global" in blob and "videx.diplo.de" in blob and "site:tlscontact" not in blob
    assert "walk in" not in blob.lower()  # H14: the embassy page says walk-in is not available


def test_unknown_channel_keeps_all_families():
    # H16 (2026-12-07): the shipped LB to FR row now names TLScontact, so use the old UNKNOWN shape as the stand-in
    s, _ = build(make_req(dest="FR"), kb=unknown_lb_fr_kb(), found=[
        ("https://visas-fr.tlscontact.com/en-us/country/lb/vac/lbBEY2fr", "TLScontact France Beirut"),
        ("https://visa.vfsglobal.com/lbn/en/fra", "VFS Global France Lebanon"),
    ])
    blob = json.dumps(s.model_dump(mode="json")).lower()
    assert "tlscontact" in blob and "vfsglobal" in blob


def test_filter_family_helper():
    urls = ["https://visa.vfsglobal.com/x", "https://visas-de.tlscontact.com/y", "https://videx.diplo.de/"]
    assert vcen.filter_family(urls, "VFS_GLOBAL") == [urls[0], urls[2]]
    assert vcen.filter_family(urls, None) == urls and vcen.filter_family(urls, "UNKNOWN") == urls


def test_fallback_queries_follow_the_channel():
    from app.orchestration import fallbacks

    qs = fallbacks._queries_for_channel(
        ["a site:vfsglobal.com", "a site:tlscontact.com", "a site:blsinternational.com", "embassy"], "VFS_GLOBAL"
    )
    assert qs == ["a site:vfsglobal.com", "embassy"]


def test_walk_in_optional_and_validated():
    kb = get_kb()
    # H14 (2026-12-06): the embassy page says walk-in is not available, so no shipped centre carries a walk_in text
    assert "walk_in" not in kb.centre("LB", "DE").data and "walk_in" not in kb.centre("LB", "NL").data  # optional


def test_walk_in_loader_rejects_non_official_source():
    from app.services import visa_kb as vk

    raw = {"id": "centre.lb.de", "residence": "LB", "destination": "DE", "channel": "VFS_GLOBAL",
           "walk_in": {"text": "x", "source": "https://example.org/a"}, "sources": [{"url": "https://beirut.diplo.de/x"}]}
    with pytest.raises(vk.VisaKbError):
        vk._entry("visa_centres.yaml", "centres", raw, set())
    raw["walk_in"] = {"text": "y" * 121, "source": "https://beirut.diplo.de/x"}
    with pytest.raises(vk.VisaKbError):
        vk._entry("visa_centres.yaml", "centres", raw, set())


def test_kb_entry_type():
    assert isinstance(get_kb().centre("LB", "DE"), KbEntry)
