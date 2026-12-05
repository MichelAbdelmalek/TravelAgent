"""A10.2: the visa channel from one official page (own fetch, own cache), the SEARCH-scoped channel, centre.eg.nl.
Hand-written fixtures only (paraphrased, never copied pages)."""

from __future__ import annotations

import logging
from datetime import date

from app.agents.trace import RunTrace
from app.models.sections import Channel, ChannelOrigin
from app.orchestration import hybrid
from app.services.cache import ResultCache
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.services.visa_centres import resolve_centre, scoped_to_pair
from app.services.visa_kb import VisaKb
from app.tools import entry_research as er

from .test_entry_research import FakeWeb, hit
from .visa_helpers import req_entry
from .visa_v8_helpers import brief_for, kb_without, make_req, real_kb

OFF = load_official_domains()
TODAY = date(2026, 12, 2)
HOST = "www.netherlandsworldwide.nl"
PAGE = f"https://{HOST}/visa-the-netherlands/schengen-visa/apply-egypt"
PORTAL_HTML = """<html><body><main>
<h1>Schengen visa application in Egypt</h1>
<p>Egyptian nationals need a visa for a short stay.</p>
<p>If you live in Egypt, you apply at the VFS Global application centre in Cairo.</p>
<p><a href="https://consular.mfaservices.nl/schengen-visa/short-stay">Fill out the Schengen visa application form online</a></p>
</main></body></html>"""
VFS_PAIR = "https://visa.vfsglobal.com/egy/en/nld"


class PortalWeb(FakeWeb):
    """Search answers only for the `site` given; fetch_raw serves pages, with optional per-URL status codes."""

    def __init__(self, by_site, pages=None, statuses=None, **kw):
        super().__init__([], pages, **kw)
        self.by_site, self.statuses = by_site, statuses or {}

    async def search_results(self, query, *, site=None, max_results=8):
        self.queries.append((query, site))
        return list(self.by_site.get(site, []))

    async def fetch_raw(self, url, policy, **kw):
        if url in self.statuses and not url.endswith("/robots.txt"):
            self.fetched.append(url)
            return SafeResponse(self.statuses[url], url, "text/html", b"blocked", {})
        return await super().fetch_raw(url, policy, **kw)

    def page_fetches(self, url=PAGE):
        return [u for u in self.fetched if u == url]


def state(monkeypatch):
    st = HostState(CircuitBreaker(), HostPacer(0.0))
    monkeypatch.setattr(er, "shared_visa_state", lambda: st)
    return st


def portal_web(**kw):
    return PortalWeb({"netherlandsworldwide.nl": [hit(PAGE, "Apply for a Schengen visa in Egypt")]}, {PAGE: PORTAL_HTML}, **kw)


def fetch_on(settings, **over):
    return settings.model_copy(update={"visa_channel_fetch_enabled": True, **over})


async def build(web, settings, *, kb, cache=None, req=None):
    req = req or make_req(nats=("EG",), dest="NL", residence="EG")
    return await hybrid.build_visa_hybrid_with_warnings(
        web, req, brief_for(req), OFF, RunTrace(), kb=kb, index=None, settings=settings, today=TODAY, cache=cache
    )


def kb_with_curated_req_no_centre() -> VisaKb:
    base = kb_without("centre.eg.nl")
    extra = req_entry("req.test.eg_nl", "EG", "NL", "VISA_REQUIRED", stay=90)
    entries = (*base.entries, extra)
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


async def test_channel_from_portal_page_end_to_end(settings, monkeypatch):
    state(monkeypatch)
    web = portal_web()
    section, _ = await build(web, fetch_on(settings), kb=kb_without("centre.eg.nl"))
    app = section.application
    assert app.channel_origin is ChannelOrigin.OFFICIAL_PAGE and app.channel is Channel.VFS_GLOBAL
    assert app.channel_confirmed is False and app.channel_quote and "VFS Global application centre" in app.channel_quote
    assert len(app.channel_quote) <= 240
    assert app.application_form_link is not None and app.application_form_link.domain == "consular.mfaservices.nl"
    assert app.channel_checked_on == TODAY
    assert web.page_fetches() == [PAGE]
    text = " ".join(f"{s.title} {s.detail or ''} {s.link.url if s.link else ''}" for s in section.steps).lower()
    assert "tlscontact" not in text and "blsinternational" not in text


async def test_channel_warm_cache_kept(settings, monkeypatch):
    state(monkeypatch)
    cache = ResultCache({})
    web1 = portal_web()
    first, _ = await build(web1, fetch_on(settings), kb=kb_without("centre.eg.nl"), cache=cache)
    web2 = portal_web()
    second, _ = await build(web2, fetch_on(settings), kb=kb_without("centre.eg.nl"), cache=cache)
    a1, a2 = first.application, second.application
    assert (a2.channel, a2.channel_quote, a2.channel_origin) == (a1.channel, a1.channel_quote, a1.channel_origin)
    assert a2.channel_checked_on == a1.channel_checked_on
    assert web1.page_fetches() == [PAGE] and web2.page_fetches() == []  # zero page fetches on the warm run


async def test_channel_single_fetch_when_requirement_curated(settings, monkeypatch):
    state(monkeypatch)
    web = portal_web()
    section, _ = await build(web, fetch_on(settings), kb=kb_with_curated_req_no_centre())
    assert web.page_fetches() == [PAGE] and section.application.channel_origin is ChannelOrigin.OFFICIAL_PAGE


async def test_channel_fetch_never_provider_or_foreign_host(settings, monkeypatch):
    state(monkeypatch)
    foreign = "https://www.auswaertiges-amt.de/en/visa-service"
    web = PortalWeb({"netherlandsworldwide.nl": [hit(VFS_PAIR, "VFS Global Egypt"), hit(foreign, "Visa service")]},
                    {VFS_PAIR: PORTAL_HTML, foreign: PORTAL_HTML})
    await build(web, fetch_on(settings), kb=kb_without("centre.eg.nl"))
    assert not any("vfsglobal" in u or "auswaertiges" in u for u in web.fetched)


async def test_channel_fetch_403_not_retried(settings, monkeypatch):
    st = state(monkeypatch)
    web = portal_web(statuses={PAGE: 403})
    section, _ = await build(web, fetch_on(settings), kb=kb_without("centre.eg.nl"))
    assert web.page_fetches() == [PAGE]  # one request, no retry with other headers
    assert section.application.channel_origin is None
    assert st.breaker.is_open(HOST)


async def test_channel_robots_disallow_no_fetch(settings, monkeypatch):
    state(monkeypatch)
    web = portal_web(robots="User-agent: *\nDisallow: /\n")
    section, _ = await build(web, fetch_on(settings), kb=kb_without("centre.eg.nl"))
    assert web.page_fetches() == [] and section.application.channel_origin is None


async def test_curated_centre_skips_lookup(settings, monkeypatch):
    state(monkeypatch)
    web = portal_web()
    section, _ = await build(web, fetch_on(settings), kb=real_kb())
    assert web.page_fetches() == [] and section.application.channel_confirmed is False  # A15.T1: agent-curated, not person-confirmed
    assert section.application.channel is Channel.VFS_GLOBAL


async def test_fetch_disabled_means_no_fetch(settings, monkeypatch):
    state(monkeypatch)
    web = portal_web()
    await build(web, settings.model_copy(update={"visa_channel_fetch_enabled": False}), kb=kb_without("centre.eg.nl"))
    assert web.page_fetches() == []


def test_search_only_vfs_scoped_drops_tls_bls():
    c = resolve_centre("EG", "NL", results=[(VFS_PAIR, "VFS Global")], official=OFF, today=TODAY)
    assert c.origin == "SEARCH" and c.channel == "VFS_GLOBAL" and not c.channel_confirmed
    assert hybrid.known_channel(c, None, "EG", "NL") == "VFS_GLOBAL"


async def test_search_only_vfs_scoped_filters_steps_and_stays_unconfirmed(settings):
    req = make_req(nats=("EG",), dest="NL", residence="EG")
    section, _ = hybrid.build_kb_section(
        req, brief_for(req), OFF, RunTrace(), found=[(VFS_PAIR, "VFS Global Egypt")], kb=kb_without("centre.eg.nl"),
        index=None, settings=settings, today=TODAY,
    )
    blob = " ".join(f"{s.title} {s.detail or ''} {s.link.url if s.link else ''}" for s in section.steps).lower()
    assert "tlscontact" not in blob and "blsinternational" not in blob
    assert section.application.channel_confirmed is False and section.application.channel_origin is None


def test_search_only_vfs_unscoped_keeps_families():
    c = resolve_centre("EG", "NL", results=[("https://visa.vfsglobal.com/egy/en/", "VFS Global Egypt")], official=OFF, today=TODAY)
    assert c.origin == "SEARCH" and hybrid.known_channel(c, None, "EG", "NL") is None


def test_scoped_to_pair_rules():
    assert scoped_to_pair(VFS_PAIR, "EG", "NL") and not scoped_to_pair(VFS_PAIR, "LB", "NL")
    assert not scoped_to_pair("https://visa.vfsglobal.com/egy/en/", "EG", "NL")
    assert not scoped_to_pair("https://visa.vfsglobal.com/egy/en/fra", "EG", "NL")
    assert scoped_to_pair("https://visas-nl.tlscontact.com/visa/eg/eg2nl/home", "EG", "NL")
    assert not scoped_to_pair("https://www.blsinternational.com/egy/nld/", "EG", "NL")


async def test_channel_log_lines_carry_no_country_names(settings, monkeypatch, caplog):
    state(monkeypatch)
    caplog.set_level(logging.INFO)
    await build(portal_web(), fetch_on(settings), kb=kb_without("centre.eg.nl"))
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("visa_channel")]
    assert lines and any("source=FETCH fetched=1 outcome=ok channel=VFS_GLOBAL" in x for x in lines)
    for x in lines:
        assert "Egypt" not in x and "Cairo" not in x and "Netherlands" not in x
