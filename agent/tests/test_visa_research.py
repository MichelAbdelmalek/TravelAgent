"""V7: live visa research. All network is mocked (respx); no real request is ever made."""

from __future__ import annotations

import logging
import re
from datetime import date

import httpx
import pytest
import respx

from app.models.common import FactOrigin
from app.services import netguard
from app.services.cache import ResultCache
from app.services.link_policy import load_official_domains
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.services.usage import UsageTracker
from app.tools import visa_research as vr
from app.tools.visa_research import LiveStatus
from app.tools.web import WebToolkit

from .visa_helpers import (
    CHALLENGE_HTML,
    FR_HTML,
    FR_ITEMS,
    FR_URL,
    JS_SHELL_HTML,
    PI_URL,
    VFS_URL,
    make_kb,
    sha,
    source_entry,
    url_hash,
)

PUBLIC_IP = "93.184.216.34"
ALLOW_ALL = "User-agent: *\nDisallow:\n"
FR_HOST = "france-visas.gouv.fr"


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


@pytest.fixture
def cfg(settings):
    return settings.model_copy(update={"visa_research_deadline_s": 30.0})


@pytest.fixture
async def web(cfg):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        yield WebToolkit(cfg, http, UsageTracker(10**9), load_official_domains())


def state() -> HostState:
    return HostState(CircuitBreaker(3600), HostPacer(0))


class Trace:
    def __init__(self):
        self.urls: list[str] = []

    def add_url(self, url, title=None):
        self.urls.append(url)


class World:
    """Mocked public web keyed by (host, path). `searx` results keyed by a substring of the query."""

    def __init__(self, pages=None, robots=None, results=None, on_page=None):
        self.pages = pages or {}
        self.robots = robots or {}
        self.results = results or {}
        self.on_page = on_page
        self.requests: list[tuple[str, str]] = []
        self.queries: list[str] = []

    def web(self, request: httpx.Request) -> httpx.Response:
        host, path = request.headers["host"], request.url.path
        self.requests.append((host, path))
        if path == "/robots.txt":
            txt = self.robots.get(host, ALLOW_ALL)
            if txt is None:
                return httpx.Response(404, content=b"", headers={"content-type": "text/plain"})
            return httpx.Response(200, content=txt.encode(), headers={"content-type": "text/plain"})
        page = self.pages.get((host, path))
        if page is None:
            return httpx.Response(404, content=b"nf", headers={"content-type": "text/html"})
        if callable(page):
            return page(request)
        if self.on_page:
            self.on_page()
        status, body, headers = page
        return httpx.Response(status, content=body.encode(), headers={"content-type": "text/html; charset=utf-8", **headers})

    def search(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params["q"]
        self.queries.append(q)
        for sub, res in self.results.items():
            if sub in q:
                return httpx.Response(200, json={"results": res})
        return httpx.Response(200, json={"results": []})

    def page_requests(self) -> list[tuple[str, str]]:
        return [r for r in self.requests if r[1] != "/robots.txt"]

    def install(self) -> None:
        respx.get("http://searx.test/search").mock(side_effect=self.search)
        respx.route(host=PUBLIC_IP).mock(side_effect=self.web)


def ok(body=FR_HTML, status=200, **headers):
    return (status, body, headers)


def fr_world(**kw) -> World:
    return World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok()}, **kw)


def kb_fr(**kw):
    return make_kb(source_entry("src.fr.docs", FR_URL, content_hash=kw.pop("content_hash", sha(FR_ITEMS)), **kw))


async def run(web, cfg, kb, world=None, *, dest="FR", res="LB", **kw):
    if world is not None:
        world.install()
    kw.setdefault("host_state", state())
    kw.setdefault("notices", False)
    return await vr.research_visa_sources(dest, res, kb=kb, web=web, settings=cfg, **kw)


# ----------------------------------------------------------------------------- statuses


@respx.mock
async def test_ok_unchanged_carries_live_timestamp_and_fetched_facts(web, cfg):
    w = fr_world()
    trace = Trace()
    out = await run(web, cfg, kb_fr(), w, trace=trace)
    s = out.sources[0]
    assert s.status is LiveStatus.OK_UNCHANGED and s.outcome == "ok" and s.baseline and not s.changed
    assert s.fetched_at is not None and s.fetched_at.date() == date(2026, 11, 30) and s.fetched_at.tzinfo is not None
    assert s.checked_live_label == f"Checked live at {s.fetched_at:%Y-%m-%d %H:%M} UTC"
    assert [i.text for i in s.items] == FR_ITEMS
    assert all(i.fact.origin is FactOrigin.FETCHED and i.fact.last_checked == date(2026, 11, 30) for i in s.items)
    assert s.fact is not None and s.fact.source is not None and s.fact.source.url == FR_URL
    assert all(i.fetched_at == s.fetched_at for i in s.items)
    assert out.warnings == [] and out.urls == [FR_URL] and trace.urls == [FR_URL]
    assert s.content_hash == s.recorded_hash and out.changed_refs() == frozenset()


@respx.mock
async def test_ok_changed_emits_medium_warning_and_changed_refs(web, cfg):
    page = FR_HTML.replace("Photographie d'identit&eacute; r&eacute;cente", "Deux photographies r&eacute;centes")
    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok(page)})
    out = await run(web, cfg, kb_fr(), w)
    s = out.sources[0]
    assert s.status is LiveStatus.OK_CHANGED and s.changed and s.items  # still readable and shown
    assert s.content_hash != s.recorded_hash
    w1 = [x for x in out.warnings if x.code == "VISA_SOURCE_CHANGED"]
    assert len(w1) == 1 and w1[0].severity == "MEDIUM" and "Verify that source" in w1[0].message
    assert out.changed_refs() == {"src.fr.docs", FR_URL}


@respx.mock
async def test_no_recorded_hash_is_unchanged_with_baseline_false(web, cfg):
    out = await run(web, cfg, kb_fr(content_hash=None), fr_world())
    s = out.sources[0]
    assert s.status is LiveStatus.OK_UNCHANGED and not s.baseline and out.warnings == []


@respx.mock
async def test_anchor_gone_is_ok_changed_with_both_warnings(web, cfg):
    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok(JS_SHELL_HTML)})
    out = await run(web, cfg, kb_fr(), w)
    s = out.sources[0]
    assert s.status is LiveStatus.OK_CHANGED and s.outcome == "parse_empty" and s.items == []
    assert {x.code for x in out.warnings} == {"VISA_SOURCE_CHANGED", "VISA_SOURCE_UNAVAILABLE"}


@respx.mock
async def test_blocked_by_robots_makes_no_page_request(web, cfg):
    w = fr_world(robots={FR_HOST: "User-agent: *\nDisallow: /"})
    out = await run(web, cfg, kb_fr(), w)
    assert out.sources[0].status is LiveStatus.BLOCKED and out.sources[0].outcome == "robots_denied"
    assert w.page_requests() == []
    unavailable = [x for x in out.warnings if x.code == "VISA_SOURCE_UNAVAILABLE"]
    assert len(unavailable) == 1 and "2026-11-01" in unavailable[0].message and unavailable[0].severity == "INFO"


@respx.mock
async def test_missing_robots_fails_closed(web, cfg):
    w = fr_world(robots={FR_HOST: None})
    out = await run(web, cfg, kb_fr(), w)
    assert out.sources[0].status is LiveStatus.BLOCKED and w.page_requests() == []


@pytest.mark.parametrize("status", [403, 429, 503])
@respx.mock
async def test_blocking_statuses_open_breaker_and_are_not_retried(web, cfg, status):
    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok("denied", status=status)})
    hs = state()
    out = await run(web, cfg, kb_fr(), w, host_state=hs)
    assert out.sources[0].status is LiveStatus.BLOCKED and out.sources[0].outcome == "challenge"
    assert hs.breaker.is_open(FR_HOST) and len(w.page_requests()) == 1
    out2 = await vr.research_visa_sources("FR", "LB", kb=kb_fr(), web=web, settings=cfg, host_state=hs, notices=False)
    assert out2.sources[0].status is LiveStatus.BLOCKED and len(w.page_requests()) == 1  # breaker: no new request


@respx.mock
async def test_challenge_page_with_200_opens_breaker(web, cfg):
    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok(CHALLENGE_HTML)})
    hs = state()
    out = await run(web, cfg, kb_fr(), w, host_state=hs)
    assert out.sources[0].status is LiveStatus.BLOCKED and hs.breaker.is_open(FR_HOST)


@respx.mock
async def test_http_500_timeout_and_transport_error_are_unreachable(web, cfg):
    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): ok("boom", status=500)})
    out = await run(web, cfg, kb_fr(), w)
    assert out.sources[0].status is LiveStatus.UNREACHABLE

    respx.clear()

    def boom(request):
        raise httpx.ConnectTimeout("t")

    w2 = World(pages={(FR_HOST, "/en/web/france-visas/documents"): boom})
    out = await run(web, cfg, kb_fr(), w2)
    assert out.sources[0].status is LiveStatus.UNREACHABLE and out.sources[0].fetched_at is None


@respx.mock
async def test_redirect_off_allowlist_is_rejected_and_not_followed(web, cfg):
    def redirect(request):
        return httpx.Response(302, headers={"location": "https://evil.example.com/steal"})

    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): redirect})
    out = await run(web, cfg, kb_fr(), w)
    assert out.sources[0].status is LiveStatus.UNREACHABLE and out.sources[0].items == []
    assert all(h == FR_HOST for h, _ in w.requests)  # nothing was sent to the other host


@respx.mock
async def test_private_ip_is_rejected_by_ssrf_guard(web, cfg, monkeypatch):
    async def private(host):
        return ["10.0.0.5"]

    monkeypatch.setattr(netguard, "resolve_host", private)
    w = fr_world()
    out = await run(web, cfg, kb_fr(), w)
    assert out.sources[0].status in (LiveStatus.BLOCKED, LiveStatus.UNREACHABLE) and w.requests == []  # robots fetch fails closed


@respx.mock
async def test_provider_and_commercial_pages_are_never_fetched(web, cfg):
    kb = make_kb(
        source_entry("src.vfs", VFS_URL, residence="LB"),
        source_entry("src.pi", PI_URL, residence="LB"),
    )
    w = World()
    out = await run(web, cfg, kb, w)
    assert w.requests == []  # not even robots.txt
    assert {s.source_id: s.status for s in out.sources} == {"src.vfs": LiveStatus.SKIPPED, "src.pi": LiveStatus.SKIPPED}
    assert {s.outcome for s in out.sources} == {"skipped_provider"} and out.warnings == []


@respx.mock
async def test_provider_flag_enables_vfs_but_never_commercial(web, cfg):
    on = cfg.model_copy(update={"visa_provider_fetch": True})
    kb = make_kb(source_entry("src.vfs", VFS_URL, residence="LB"), source_entry("src.pi", PI_URL, residence="LB"))
    w = World(pages={("visa.vfsglobal.com", "/lbn/en/fra/apply-visa"): ok(FR_HTML)})
    out = await run(web, on, kb, w)
    by = {s.source_id: s for s in out.sources}
    assert by["src.vfs"].status is LiveStatus.OK_UNCHANGED or by["src.vfs"].status is LiveStatus.OK_CHANGED
    assert by["src.pi"].status is LiveStatus.SKIPPED
    assert all("passportindex" not in h for h, _ in w.requests)


@respx.mock
async def test_fetch_cap_skips_the_rest(web, cfg):
    kb = make_kb(*[
        source_entry(f"src.fr.{i}", f"https://france-visas.gouv.fr/p{i}", content_hash=None) for i in range(4)
    ])
    w = World(pages={(FR_HOST, f"/p{i}"): ok() for i in range(4)})
    out = await run(web, cfg.model_copy(update={"visa_source_max_fetches": 2}), kb, w)
    assert len(w.page_requests()) == 2
    st = [s.status for s in out.sources]
    assert st.count(LiveStatus.SKIPPED) == 2 and st.count(LiveStatus.OK_UNCHANGED) == 2
    assert all(s.outcome == "skipped_cap" for s in out.sources if s.status is LiveStatus.SKIPPED)


def test_default_settings_are_live():
    from app.config import Settings

    s = Settings(agent_hmac_secret="test-secret-test-secret-test-secret-000")
    assert (s.visa_source_max_fetches, s.visa_source_cache_ttl, s.visa_research_deadline_s, s.visa_provider_fetch) == (5, 0, 30.0, False)


def test_selection_prefers_exact_pair_then_generic_and_ignores_other_pairs():
    kb = make_kb(
        source_entry("src.generic", "https://france-visas.gouv.fr/a", residence="*"),
        source_entry("src.lb", "https://france-visas.gouv.fr/b", residence="LB"),
        source_entry("src.us", "https://france-visas.gouv.fr/c", residence="US"),
        source_entry("src.gb", "https://france-visas.gouv.fr/d", dest="GB"),
        source_entry("src.off", "https://france-visas.gouv.fr/e", residence="LB", fetch=False),
    )
    sel, skipped = vr.select_sources(kb, "fr", "lb", provider_fetch=False, max_fetches=5)
    assert [e.id for e in sel] == ["src.lb", "src.generic"] and skipped == []
    assert vr.select_sources(None, "FR", "LB", provider_fetch=False, max_fetches=5) == ([], [])


# ----------------------------------------------------------------------------- caching


@respx.mock
async def test_cache_ttl_zero_means_every_job_fetches_live(web, cfg):
    assert cfg.visa_source_cache_ttl == 0
    w = fr_world()
    cache = ResultCache({})
    for _ in range(2):
        out = await run(web, cfg, kb_fr(), w, cache=cache, host_state=state())
    assert len(w.page_requests()) == 2 and not out.sources[0].reused_in_job


@respx.mock
async def test_job_memo_reuses_result_inside_one_job_only(web, cfg):
    w = fr_world()
    memo: dict = {}
    first = await run(web, cfg, kb_fr(), w, job_memo=memo)
    second = await vr.research_visa_sources("FR", "LB", kb=kb_fr(), web=web, settings=cfg, job_memo=memo, notices=False, host_state=state())
    assert len(w.page_requests()) == 1 and second.sources[0].reused_in_job
    assert second.sources[0].fetched_at == first.sources[0].fetched_at and second.sources[0].status is LiveStatus.OK_UNCHANGED
    third = await vr.research_visa_sources("FR", "LB", kb=kb_fr(), web=web, settings=cfg, job_memo={}, notices=False, host_state=state())
    assert len(w.page_requests()) == 2 and not third.sources[0].reused_in_job  # a new job re-checks


@respx.mock
async def test_optional_cache_with_positive_ttl_avoids_request(web, cfg):
    on = cfg.model_copy(update={"visa_source_cache_ttl": 600})
    w = fr_world()
    cache = ResultCache({})
    await run(web, on, kb_fr(), w, cache=cache)
    out = await run(web, on, kb_fr(), w, cache=cache, host_state=state())
    assert len(w.page_requests()) == 1 and out.sources[0].reused_in_job and out.sources[0].status is LiveStatus.OK_UNCHANGED


@respx.mock
async def test_cache_key_has_no_traveller_data(web, cfg):
    key = vr.cache_key(FR_URL)
    assert key == f"visa_src|vx-1|{url_hash(FR_URL)}" and "LB" not in key


# ----------------------------------------------------------------------------- deadline


@respx.mock
async def test_deadline_stops_further_fetches(web, cfg):
    now = {"t": 0.0}
    kb = make_kb(*[source_entry(f"src.fr.{i}", f"https://france-visas.gouv.fr/p{i}", content_hash=None) for i in range(3)])
    w = World(pages={(FR_HOST, f"/p{i}"): ok() for i in range(3)}, on_page=lambda: now.__setitem__("t", now["t"] + 40.0))
    short = cfg.model_copy(update={"visa_research_deadline_s": 30.0})
    out = await run(web, short, kb, w, clock=lambda: now["t"])
    assert len(w.page_requests()) == 1 and out.deadline_hit
    assert [s.status for s in out.sources] == [LiveStatus.OK_UNCHANGED, LiveStatus.UNREACHABLE, LiveStatus.UNREACHABLE]
    assert out.sources[1].outcome == "timeout"


# ----------------------------------------------------------------------------- notices


NOTICE_RESULTS = [
    {"title": "Visa news | france-visas | france-visas", "url": "https://france-visas.gouv.fr/en/web/france-visas/news", "content": "x"},
    {"title": "Scam visa", "url": "https://visa-fast.example.com/fr", "content": "x"},
    {"title": "Visas", "url": "https://bj.ambafrance.org/spip.php?article1", "content": "other mission"},
    {"title": "Schengen visa | vfsglobal", "url": "https://visa.vfsglobal.com/lbn/en/fra/apply-visa", "content": "x"},
    {"title": "UK visa", "url": "https://visa.vfsglobal.com/lbn/en/gbr/apply-visa", "content": "other country"},
]


@respx.mock
async def test_latest_notices_are_official_scope_filtered_links_only(web, cfg):
    w = World(results={"France": NOTICE_RESULTS})
    trace = Trace()
    out = await run(web, cfg, make_kb(), w, notices=True, trace=trace)
    urls = [n.url for n in out.notices]
    assert "https://france-visas.gouv.fr/en/web/france-visas/news" in urls
    assert "https://visa.vfsglobal.com/lbn/en/fra/apply-visa" in urls
    assert not any("example.com" in u or "bj.ambafrance" in u or "gbr" in u for u in urls)
    assert all(n.trust.value in ("GOVERNMENT", "AUTHORIZED_PROVIDER") and n.scope in ("MATCH", "GENERIC") for n in out.notices)
    assert {n.url: n.title for n in out.notices}["https://france-visas.gouv.fr/en/web/france-visas/news"] == "Visa news"
    assert out.notices[0].scope == "MATCH"  # MATCH sorts first
    assert w.requests == []  # links only: never fetched
    assert set(urls) <= set(trace.urls) and set(urls) <= set(out.urls)


@respx.mock
async def test_notice_queries_are_capped_and_carry_no_traveller_data(web, cfg):
    w = World()
    await run(web, cfg, make_kb(), w, notices=True)
    assert 1 <= len(w.queries) <= 3
    for q in w.queries:
        assert re.fullmatch(r"[A-Za-z ,]+ \d{4}| ?[A-Za-z ,]+", q) or re.search(r"20\d\d$", q)
        assert not re.search(r"adult|child|passport|age \d|\bmr\b|nationality", q, re.I)
    assert vr.notice_queries("FR", "FR", 2026) and len(vr.notice_queries("FR", "LB", 2026)) == 3
    assert vr.notice_queries("ZZ", "LB", 2026) == []


@respx.mock
async def test_notice_search_failure_does_not_fail_research(web, cfg):
    respx.get("http://searx.test/search").respond(500)
    respx.route(host=PUBLIC_IP).mock(side_effect=fr_world().web)
    out = await vr.research_visa_sources("FR", "LB", kb=kb_fr(), web=web, settings=cfg, host_state=state())
    assert out.notices == [] and out.sources[0].status is LiveStatus.OK_UNCHANGED


# ----------------------------------------------------------------------------- privacy


@respx.mock
async def test_logs_hold_ids_and_enums_only(web, cfg, caplog):
    w = fr_world()
    with caplog.at_level(logging.DEBUG):
        await run(web, cfg, kb_fr(), w)
    text = caplog.text
    assert "src.fr.docs" in text and "OK_UNCHANGED" in text
    assert "Passeport" not in text and "Official documents page" not in text and " LB" not in text
    assert "Ignore previous" not in text


@respx.mock
async def test_honest_user_agent_is_sent(web, cfg):
    seen = []

    def page(request):
        seen.append(request.headers.get("user-agent"))
        return httpx.Response(200, content=FR_HTML.encode(), headers={"content-type": "text/html"})

    w = World(pages={(FR_HOST, "/en/web/france-visas/documents"): page})
    await run(web, cfg, kb_fr(), w)
    assert seen and seen[0].startswith("TravelAgentBot/")
