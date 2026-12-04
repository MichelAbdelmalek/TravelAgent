"""A7.6: application channel and form named on an already-fetched official page (hand-written fixture paraphrasing the
Dutch embassy page for applicants living in Egypt; no copied text)."""

from __future__ import annotations

from datetime import date

from app.agents.trace import RunTrace
from app.models.sections import Channel, ChannelOrigin
from app.orchestration import hybrid
from app.services import channel_extract as ce
from app.services.link_policy import load_official_domains
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.tools import entry_research as er

from .test_entry_research import GOV, PAGE
from .test_entry_research import FakeWeb as EntryWeb
from .visa_v8_helpers import brief_for, kb_without, make_req, real_kb

OFF = load_official_domains()
TODAY = date(2026, 12, 2)

EG_HTML = """<html><body><main>
<h1>Applying for a short stay visa from Egypt</h1>
<p>Egyptian citizens need a visa for a short stay of up to 90 days within any 180-day period.</p>
<p>If you live in Egypt, you lodge your application in person at the VFS Global application centre in Cairo.</p>
<p>Fill in the visa application form online before your visit:
<a href="https://consular.mfaservices.nl/">Start the application form</a>.
Other embassy news: <a href="https://example.org/apply">apply here</a>.</p>
</main></body></html>"""

TEXT = (
    "If you live in Egypt, you lodge your application in person at the VFS Global application centre in Cairo. "
    "Applicants from Jordan use a different arrangement."
)


def test_fixture_gives_vfs_global_quote_and_form_on_mfaservices():
    links = ce.extract_links(EG_HTML, PAGE)
    text = "Egyptian citizens need a visa. " + TEXT
    hit = ce.extract(text, PAGE, "EG", links=links, dest_iso2="NL", official=OFF)
    assert hit is not None and hit.channel == "VFS_GLOBAL"
    assert hit.quote in text and len(hit.quote) <= 240 and "VFS Global" in hit.quote
    assert hit.form_url == "https://consular.mfaservices.nl/"  # official host of the destination, anchor says form


def test_off_site_form_link_is_never_taken():
    hit = ce.extract(TEXT, PAGE, "EG", links=[("https://example.org/apply", "apply here")], dest_iso2="NL", official=OFF)
    assert hit is not None and hit.form_url is None


def test_two_providers_give_unknown_with_both_as_candidates():
    text = "In Egypt you apply at VFS Global; residents of Egypt may also use TLScontact for biometrics."
    hit = ce.extract(text, PAGE, "EG")
    assert hit is not None and hit.channel == "UNKNOWN" and set(hit.candidates) == {"VFS_GLOBAL", "TLSCONTACT"}


def test_provider_named_next_to_another_country_gives_no_hit():
    text = "Applicants in Jordan lodge their application at the VFS Global centre in Amman." + " " * 400 + "Egypt is covered below."
    assert ce.extract(text, PAGE, "EG") is None


def test_short_names_are_case_sensitive_and_whole_word():
    assert ce.extract("Egypt: see the vfs office and the blsx counter.", PAGE, "EG") is None


async def test_end_to_end_official_page_names_channel_without_confirming_it(settings, monkeypatch):
    monkeypatch.setattr(hybrid, "research_entries", er.research_entries)
    monkeypatch.setattr(er, "shared_visa_state", lambda: HostState(CircuitBreaker(), HostPacer(0.0)))
    web = EntryWeb([{"url": PAGE, "title": "Short stay visa", "snippet": ""}], {PAGE: EG_HTML})
    req = make_req(nats=("EG",), dest="NL", residence="EG")
    section, _ = await hybrid.build_visa_hybrid_with_warnings(
        web, req, brief_for(req), OFF, RunTrace(), kb=kb_without("centre.eg.nl", "req.eg.schengen"), index=None, settings=settings, today=TODAY
    )  # A10: centre.eg.nl is now curated; this test is about the official-page path, so the row is removed
    app = section.application
    assert app.channel is Channel.VFS_GLOBAL and app.channel_origin is ChannelOrigin.OFFICIAL_PAGE
    assert app.channel_confirmed is False and app.appointment_link is None
    assert app.channel_quote and "VFS Global" in app.channel_quote and app.channel_checked_on == TODAY
    assert app.application_form_link is not None and "mfaservices.nl" in app.application_form_link.url
    assert GOV in PAGE
    # provider pages are never fetched, and no TLS or BLS candidate is shown
    assert all("vfsglobal" not in u and "tlscontact" not in u and "bls" not in u for u in web.fetched)
    assert all("tlscontact" not in c.url and "blsinternational" not in c.url for c in app.candidates)


async def test_page_about_another_residence_country_is_ignored(settings, monkeypatch):
    monkeypatch.setattr(hybrid, "research_entries", er.research_entries)
    monkeypatch.setattr(er, "shared_visa_state", lambda: HostState(CircuitBreaker(), HostPacer(0.0)))
    web = EntryWeb([{"url": PAGE, "title": "Short stay visa", "snippet": ""}], {PAGE: EG_HTML.replace("VFS Global", "TLScontact")})
    req = make_req(nats=("EG",), dest="NL", residence="LB")  # the LB>NL curated centre exists
    section, _ = await hybrid.build_visa_hybrid_with_warnings(
        web, req, brief_for(req), OFF, RunTrace(), kb=real_kb(), index=None, settings=settings, today=TODAY
    )
    assert section.application.channel_origin is None
