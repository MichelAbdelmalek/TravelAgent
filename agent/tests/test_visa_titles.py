"""clean_source_title (V6): brand segments and duplicates removed, capped, provider fallback."""

from __future__ import annotations

import pytest

from app.services.visa_titles import clean_source_title


@pytest.mark.parametrize(
    ("title", "host", "want"),
    [
        ("Schengen visa | vfsglobal | vfsglobal", "visa.vfsglobal.com", "Schengen visa"),
        ("Visa FR - TLScontact", "visas-fr.tlscontact.com", "Visa FR"),
        ("Apply for a visa | France-Visas", "france-visas.gouv.fr", "Apply for a visa"),
        ("Home | Visa info | BLS International", "www.blsinternational.com", "Home - Visa info"),
        ("A | B | C", "example.gov", "A - B"),
        ("Visa - Visa", "x.gov.uk", "Visa"),
    ],
)
def test_cleaning(title, host, want):
    assert clean_source_title(title, host) == want


def test_empty_gives_provider_fallback():
    assert clean_source_title("", "visa.vfsglobal.com", "France") == "VFS Global: France visa information"
    assert clean_source_title("vfsglobal | vfsglobal", "visa.vfsglobal.com", "France") == "VFS Global: France visa information"
    assert clean_source_title(None, "visas-fr.tlscontact.com", "France") == "TLScontact: France visa information"
    assert clean_source_title("", "visa.vfsglobal.com") == "VFS Global: visa information"


def test_cap_90_at_word_boundary():
    out = clean_source_title("word " * 40 + "| vfsglobal", "visa.vfsglobal.com")
    assert len(out) <= 90 and not out.endswith(" ") and out.endswith("word")
    assert len(clean_source_title("x" * 200, "a.gov")) <= 90
