import asyncio
from datetime import date

import pytest

from app.models.common import FactMethod, FactOrigin, FactSourceKind
from app.services.link_policy import load_official_domains
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.tools import visa_research as vr
from app.tools.visa_extract import DocAliases
from tests.test_entry_research import FakeWeb

OFF = load_official_domains()
GOV = sorted(OFF.by_country["FR"])[0]
PAGE = f"https://{GOV}/visas/documents"
HTML = """<html><body><main><h2>Documents required for your application</h2><ul>
<li>A valid passport with two blank pages</li><li>Travel insurance covering the Schengen area</li>
<li>Proof of accommodation for the whole stay</li><li>An unrelated stamp collection certificate</li></ul></main></body></html>"""
DRAFTS = [DocAliases("schengen.passport", ("valid passport", "passport")), DocAliases("schengen.insurance", ("travel insurance",)),
          DocAliases("schengen.itinerary", ("flight reservation",))]


@pytest.fixture
def state():
    return HostState(CircuitBreaker(), HostPacer(0.0))


def run(web, settings, state, drafts=DRAFTS, **over):
    s = settings.model_copy(update=over)
    return asyncio.run(vr.confirm_drafts("FR", "LB", drafts, web=web, settings=s, official=OFF, host_state=state, today=date(2026, 12, 2)))


def hit(url=PAGE, title="Visa documents"):
    return {"url": url, "title": title, "snippet": ""}


def test_matches_are_researched_official_but_stay_drafts(settings, state):
    web = FakeWeb([hit()], {PAGE: HTML})
    matched, extras = run(web, settings, state)
    assert set(matched) == {"schengen.passport", "schengen.insurance"}
    f = matched["schengen.passport"].fact
    assert (f.origin, f.source_kind, f.method, f.draft) == (FactOrigin.RESEARCHED, FactSourceKind.OFFICIAL, FactMethod.TEXT_RULE, True)
    assert f.last_checked == date(2026, 12, 2) and f.source.url == PAGE and "passport" in f.quote.lower()
    assert any("stamp collection" in e.text for e in extras)
    assert all(q == "France visa required documents Lebanon" for q, _ in web.queries) and len(web.queries) <= 2


def test_provider_commercial_and_http_pages_are_never_fetched(settings, state):
    web = FakeWeb([hit("https://visa.vfsglobal.com/lbn/en/fra"), hit("https://www.tripadvisor.com/x"), hit(f"http://{GOV}/d")], {})
    assert run(web, settings, state) == ({}, [])
    assert web.fetched == []


def test_caps_pages_and_disabled(settings, state):
    urls = [f"https://{GOV}/p{i}" for i in range(5)]
    web = FakeWeb([hit(u) for u in urls], {u: HTML for u in urls})
    run(web, settings, state)
    assert len([u for u in web.fetched if not u.endswith("robots.txt") and u in urls]) <= 2
    web2 = FakeWeb([hit()], {PAGE: HTML})
    assert run(web2, settings, state, visa_draft_confirm_enabled=False) == ({}, []) and web2.queries == []
    assert run(web2, settings, state, drafts=[]) == ({}, [])


def test_robots_deny_and_no_anchor(settings, state):
    assert run(FakeWeb([hit()], {PAGE: HTML}, robots="User-agent: *\nDisallow: /\n"), settings, state) == ({}, [])
    assert run(FakeWeb([hit()], {PAGE: "<html><body><p>nothing</p></body></html>"}), settings, state) == ({}, [])


def test_queries_use_residence_mission_domain_when_known():
    qs = vr.draft_queries("FR", "LB", OFF)
    assert qs and len(qs) <= 2 and all(q == "France visa required documents Lebanon" for q, _ in qs)
