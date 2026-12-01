import pytest

from app.models.common import Link, LinkKind, Severity, Trust
from app.models.sections import VisaApplication, VisaSection, VisaStep
from app.services.link_policy import (
    Provenance,
    classify,
    load_official_domains,
    make_link,
    normalize_url,
    process_links,
)

OFFICIAL = load_official_domains()


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://france-visas.gouv.fr/", Trust.GOVERNMENT),
        ("https://www.gov.uk/check-uk-visa", Trust.GOVERNMENT),
        ("https://travel.state.gov/x", Trust.GOVERNMENT),
        ("https://www.mofa.go.jp/", Trust.GOVERNMENT),
        ("https://www.canada.ca/en.html", Trust.GOVERNMENT),
        ("https://home-affairs.ec.europa.eu/", Trust.GOVERNMENT),
        ("https://visa.vfsglobal.com/are/en/fra/", Trust.AUTHORIZED_PROVIDER),
        ("https://ae-fr.tlscontact.com/", Trust.AUTHORIZED_PROVIDER),
        ("https://www.booking.com/", Trust.COMMERCIAL),
        ("https://vfsglobal.com.evil.io/apply", Trust.UNKNOWN),
        ("https://gov-uk.com/", Trust.UNKNOWN),
        ("https://mygov.com/", Trust.UNKNOWN),
        ("https://gov.uk.evil.io/", Trust.UNKNOWN),
        ("https://xn--gov-8ra.uk/", Trust.UNKNOWN),
        ("https://evil.example/gov.uk", Trust.UNKNOWN),
    ],
)
def test_classify(url, expected):
    assert classify(url, OFFICIAL) == expected


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "ftp://example.com/",
        "https://user:pw@example.com/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://2130706433/",
        "",
        None,
        "https://example.com/" + "a" * 2100,
    ],
)
def test_normalize_rejects(url):
    assert normalize_url(url) is None


def test_normalize_canonical_form():
    assert normalize_url("HTTPS://Example.COM:443/Path?q=1#frag") == "https://example.com/Path?q=1"
    assert normalize_url("http://example.com:80") == "http://example.com/"
    assert normalize_url("https://example.com:8443/x") == "https://example.com:8443/x"


def test_provenance_matches_with_and_without_query():
    prov = Provenance({"https://a.example.com/page?x=1"})
    assert "https://a.example.com/page?x=1" in prov
    assert "https://a.example.com/page?y=2" in prov  # same path, different query
    assert "https://a.example.com/other" not in prov


def _visa(**app_links) -> VisaSection:
    return VisaSection(
        destination_country="FR", residence_country="AE", summary="s",
        application=VisaApplication(**app_links),
        steps=[VisaStep(order=1, title="t", link=Link(url="https://hallucinated.example.com/x", label="x"))],
    )


def test_hallucinated_urls_are_dropped():
    visa = _visa(
        official_info_link=Link(url="https://france-visas.gouv.fr/", label="info", kind=LinkKind.OFFICIAL),
        appointment_link=Link(url="https://made-up.example.com/book", label="book", kind=LinkKind.APPOINTMENT),
    )
    prov = Provenance({"https://france-visas.gouv.fr/"})
    warnings = process_links(visa, prov, OFFICIAL, visa_context=True)
    assert visa.application.official_info_link.from_tool is True
    assert visa.application.official_info_link.trust == Trust.GOVERNMENT
    assert visa.application.appointment_link is None
    assert visa.steps[0].link is None
    assert warnings == []


def test_llm_cannot_claim_trust():
    link = Link(url="https://evil.example/", label="x", kind=LinkKind.INFO, trust=Trust.GOVERNMENT, from_tool=True, verified=True)
    visa = _visa(official_info_link=link)
    process_links(visa, Provenance({"https://evil.example/"}), OFFICIAL, visa_context=True)
    out = visa.application.official_info_link
    assert out.trust == Trust.UNKNOWN and out.verified is False


def test_unofficial_application_link_is_kept_but_warned():
    url = "https://fast-visa.example.com/book"
    visa = _visa(appointment_link=Link(url=url, label="book", kind=LinkKind.APPOINTMENT))
    warnings = process_links(visa, Provenance({url}), OFFICIAL, visa_context=True)
    assert visa.application.appointment_link is not None
    assert visa.application.appointment_link.trust == Trust.UNKNOWN
    assert [w.code for w in warnings] == ["UNOFFICIAL_VISA_LINK"]
    assert warnings[0].severity == Severity.HIGH


def test_make_link_marks_builder_links_trusted():
    link = make_link("https://www.google.com/maps/search/?api=1&query=x", "Map", LinkKind.MAP, OFFICIAL)
    assert link is not None and link.from_tool and link.trust == Trust.COMMERCIAL and link.domain == "www.google.com"
    assert make_link("javascript:alert(1)", "x", LinkKind.INFO, OFFICIAL) is None
