"""A15 T8: end-to-end visa section scenarios on the classic orchestrator path, with mocked search and fetch.
Hand-written fixtures only."""

from __future__ import annotations

from datetime import date

from app.agents.trace import RunTrace
from app.models.sections import Channel, ChannelOrigin
from app.models.sections import EntryResearchReason as ER
from app.orchestration import hybrid
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.services.visa_kb import VisaKb
from app.tools import entry_research as er

from .test_entry_research import FakeWeb, hit
from .visa_helpers import req_entry
from .visa_v8_helpers import brief_for, draft_real_kb, kb_without, make_req

OFF = load_official_domains()
TODAY = date(2026, 12, 5)
EC = er.EC_HOST


class Web(FakeWeb):
    def __init__(self, by_site, pages=None, robots_deny=()):
        super().__init__([], pages)
        self.by_site, self.robots_deny = by_site, tuple(robots_deny)

    async def search_results(self, query, *, site=None, max_results=8):
        self.queries.append((query, site))
        return list(self.by_site.get(site, []))

    async def fetch_raw(self, url, policy, **kw):
        if url.endswith("/robots.txt") and any(h in url for h in self.robots_deny):
            self.fetched.append(url)
            return SafeResponse(200, url, "text/plain", b"User-agent: *\nDisallow: /\n", {})
        return await super().fetch_raw(url, policy, **kw)


def setup(monkeypatch):
    st = HostState(CircuitBreaker(), HostPacer(0.0))
    monkeypatch.setattr(er, "shared_visa_state", lambda: st)
    return st


async def build(web, settings, kb, req):
    s = settings.model_copy(update={"visa_channel_fetch_enabled": True})
    return await hybrid.build_visa_hybrid_with_warnings(
        web, req, brief_for(req), OFF, RunTrace(), kb=kb, index=None, settings=s, today=TODAY
    )


async def test_a_eg_and_us_to_gr_failures_are_per_traveller(settings, monkeypatch):
    st = setup(monkeypatch)
    st.breaker.trip(EC, "test")
    gr = sorted(OFF.by_country["GR"])[0]
    p_eg = f"https://{gr}/visas/egypt"
    p_us = f"https://{EC}/policies/schengen/visa-policy/us"
    web = Web({gr: [hit(p_eg, "Visas for Egyptian citizens")], EC: [hit(p_us, "Schengen visa list United States")]},
              {p_eg: "<html><body><main><p>Egyptian citizens need a visa.</p></main></body></html>"}, robots_deny=(gr,))
    req = make_req(residence="EG", nats=("EG",), dest="GR")
    d = req.model_dump(mode="json")
    d["travelers"].append({**d["travelers"][0], "ref": "t2", "nationalities": ["US"]})
    from app.models.request import PlanRequest

    req = PlanRequest.model_validate(d)
    base = draft_real_kb("req.eg.schengen")  # EG and US rows are person-confirmed now: keep EG as a draft, drop US (no curated row)
    kb = VisaKb(entries=tuple(e for e in base.entries if e.id != "req.us.schengen"), version=base.version,
                _by_id={k: v for k, v in base._by_id.items() if k != "req.us.schengen"})
    section, _ = await build(web, settings, kb, req)
    rows = {(r.nationality): r for r in section.entry_research}
    assert rows["EG"].reason is ER.ROBOTS_DISALLOWED and rows["US"].reason is ER.SOURCE_PAUSED
    for r in rows.values():
        assert r.start_link is not None and r.checked_on == TODAY
        assert "vfs" not in r.start_link.url.lower() and "tls" not in r.start_link.url.lower()
    assert section.per_traveler[0].requirement is not None


def _embassy_kb():
    return kb_without("centre.lb.de")


async def test_b_lb_de_official_page_gives_vfs_with_facts(settings, monkeypatch):
    setup(monkeypatch)
    de = sorted(OFF.by_country["DE"])[0]
    page = f"https://{de}/lb-de/service/visa"
    html = ("<html><body><main><p>In Lebanon the German Embassy takes visa applications at the VFS Global application "
            "centre in Hamra, Beirut.</p><p>Lebanon applicants can walk in without an appointment on weekdays.</p>"
            "<p>Lebanon: VFS Global charges a service fee on top of the visa fee.</p></main></body></html>")
    web = Web({de: [hit(page, "Visa for Lebanon")]}, {page: html})
    req = make_req(residence="LB", nats=("LB",), dest="DE")
    section, _ = await build(web, settings, _embassy_kb(), req)
    app = section.application
    assert app.channel is Channel.VFS_GLOBAL and app.channel_origin is ChannelOrigin.OFFICIAL_PAGE and not app.channel_confirmed
    kinds = {f.kind.value for f in app.facts}
    assert {"CENTRE", "WALK_IN", "SERVICE_FEE"} <= kinds
    assert all(f.checked_on and f.source.url == page for f in app.facts)
    assert "LEAD_TIME" in {k.value for k in app.unknown_facts}


async def test_c_embassy_direct_page_gives_embassy(settings, monkeypatch):
    setup(monkeypatch)
    de = sorted(OFF.by_country["DE"])[0]
    page = f"https://{de}/lb-de/service/visa"
    html = ("<html><body><main><p>Residents of Lebanon submit the visa application in person at the Consular Section "
            "of the Embassy in Beirut.</p></main></body></html>")
    web = Web({de: [hit(page, "Visa for Lebanon")]}, {page: html})
    req = make_req(residence="LB", nats=("LB",), dest="DE")
    section, _ = await build(web, settings, _embassy_kb(), req)
    app = section.application
    assert app.channel is Channel.EMBASSY and app.provider_name is None and not app.channel_confirmed
    assert app.channel_quote and "Consular Section" in app.channel_quote


async def test_d_evisa_pair_gives_portal_only(settings, monkeypatch):
    setup(monkeypatch)
    dest = next(d for d in ("FR", "NL", "DE") if OFF.portals.get(d))
    base = kb_without("centre.eg.nl", "req.eg.schengen")
    extra = req_entry("req.test.evisa", "EG", dest, "EVISA")
    kb = VisaKb(entries=(*base.entries, extra), version=base.version, _by_id={e.id: e for e in (*base.entries, extra)})
    req = make_req(residence="EG", nats=("EG",), dest=dest)
    section, _ = await build(Web({}), settings, kb, req)
    app = section.application
    assert app.channel is Channel.EVISA_PORTAL and app.provider_name is None
    assert app.official_info_link is not None and app.official_info_link.url.startswith(OFF.portals[dest].rstrip("/")[:20])
