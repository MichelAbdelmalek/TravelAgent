"""A15 T6: application facts are verbatim official text with a source; fees are never numbers."""

from __future__ import annotations

from datetime import date

from app.models.sections import ApplicationFactKind as K
from app.services import channel_extract as ce
from app.services.link_policy import load_official_domains

OFF = load_official_domains()
URL = "https://beirut.diplo.de/lb-de/service/visa"
TEXT = (
    "Applicants in Lebanon lodge the visa application at the VFS Global application centre in Hamra, Beirut. "
    "You can walk in without an appointment on weekdays. Fingerprints are taken at the centre. "
    "A service fee of USD 40 is charged by the centre on top of the visa fee."
)
TODAY = date(2026, 12, 5)


def facts(text=TEXT, links=()):
    return ce.extract_facts(text, URL, "LB", links=links, official=OFF, checked_on=TODAY)


def test_fee_text_never_money():
    got, _ = facts()
    fee = next(f for f in got if f.kind is K.SERVICE_FEE)
    assert isinstance(fee.text, str) and "service fee" in fee.text
    assert not any(hasattr(f, "amount") or hasattr(f, "money") for f in got)


def test_booking_link_must_be_allowlisted():
    ok = [("https://visa.vfsglobal.com/lbn/en/deu/book-an-appointment", "Book an appointment")]
    bad = [("https://www.cheap-visas.example/book-an-appointment", "Book an appointment")]
    assert any(f.kind is K.BOOKING and f.link is not None for f in facts(links=ok)[0])
    assert not any(f.kind is K.BOOKING for f in facts(links=bad)[0])


def test_unknown_kinds_listed():
    got, unknown = facts()
    have = {f.kind for f in got}
    assert K.LEAD_TIME in unknown and have.isdisjoint(unknown) and have | set(unknown) == set(K)


def test_quote_is_substring_of_page():
    got, _ = facts()
    assert got and all(f.text in TEXT and len(f.text) <= 240 for f in got)
    assert all(f.source.url == URL and f.checked_on == TODAY for f in got)


def test_no_residence_mention_means_no_facts():
    got, unknown = facts("The visa fee is 80 euros. Fingerprints are taken.")
    assert got == () and len(unknown) == 7


def test_curated_fact_needs_source():
    from app.services.visa_centres import resolve_centre
    from app.services.visa_kb import Confidence, DocStatus, KbEntry, KbSource

    data = {"residence": "LB", "destination": "DE", "channel": "VFS_GLOBAL", "provider_urls": ["https://visa.vfsglobal.com/lbn/en/deu"],
            "lead_time": {"text": "appointments are available within two weeks"},
            "service_fee": {"text": "a service fee applies", "source": "https://beirut.diplo.de/lb-de/service/visa"}}
    e = KbEntry(id="centre.lb.de", file="visa_centres.yaml", collection="centres", sources=(KbSource("https://beirut.diplo.de/x"),),
                last_checked=date(2026, 12, 2), checked_by="agent_curation", confidence=Confidence.MEDIUM,
                status_default=DocStatus.REQUIRED, data=data)
    r = resolve_centre("LB", "DE", entry=e, official=OFF, today=TODAY, stale_days=180)
    assert [k for k, _, _ in r.curated_facts] == ["SERVICE_FEE"]
