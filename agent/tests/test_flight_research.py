from __future__ import annotations

import dataclasses
import json
import logging
import re
from datetime import date
from decimal import Decimal

import httpx
import pytest
import respx

from app.agents.trace import RunTrace
from app.models.common import Confidence, Money, Source
from app.models.sections import PriceBasis, PriceObservation
from app.services import netguard
from app.services.cache import ResultCache
from app.services.link_policy import load_official_domains
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.services.usage import UsageTracker
from app.tools import flight_research as fr
from app.tools.web import WebToolkit

PUBLIC_IP = "93.184.216.34"
ORIG, DEST, MONTH = "BEY", "CDG", "2027-03"
ME_URL = "https://www.mea.com.lb/en/fares"
ALLOW_ALL_ROBOTS = "User-agent: *\nDisallow:\n"


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


@pytest.fixture
def cfg(settings):
    return settings.model_copy(update={"flight_research_host_spacing_s": 1.0})


@pytest.fixture
async def web(cfg):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as http:
        yield WebToolkit(cfg, http, UsageTracker(10**9), load_official_domains())


def host_state() -> HostState:
    return HostState(CircuitBreaker(3600), HostPacer(0))


def req(**kw) -> fr.ResearchRequest:
    kw.setdefault("month", MONTH)
    return fr.ResearchRequest(origin_iata=ORIG, dest_iata=DEST, **kw)


class World:
    """Mocked SearXNG + public web. Pages are keyed by (host header, path)."""

    def __init__(self, results_for=None, pages=None, robots=None, on_search=None):
        self.results_for = results_for or {}  # substring of q -> results
        self.pages = pages or {}  # (host, path) -> (status, body, ctype, headers)
        self.robots = robots or {}  # host -> text, default allow all; None value => 404
        self.queries: list[str] = []
        self.requests: list[tuple[str, str]] = []
        self.on_search = on_search

    def search(self, request: httpx.Request) -> httpx.Response:
        q = request.url.params["q"]
        self.queries.append(q)
        if self.on_search:
            self.on_search()
        for sub, res in self.results_for.items():
            if sub in q:
                return httpx.Response(200, json={"results": res})
        return httpx.Response(200, json={"results": []})

    def web(self, request: httpx.Request) -> httpx.Response:
        host, path = request.headers["host"], request.url.path
        self.requests.append((host, path))
        if path == "/robots.txt":
            txt = self.robots.get(host, ALLOW_ALL_ROBOTS)
            if txt is None:
                return httpx.Response(404, content=b"", headers={"content-type": "text/plain"})
            return httpx.Response(200, content=txt.encode(), headers={"content-type": "text/plain"})
        page = self.pages.get((host, path))
        if page is None:
            return httpx.Response(404, content=b"nf", headers={"content-type": "text/html"})
        status, body, ctype, headers = page
        return httpx.Response(status, content=body.encode(), headers={"content-type": ctype, **headers})

    def page_hosts(self) -> list[str]:
        return [h for h, p in self.requests if p != "/robots.txt"]

    def install(self) -> None:
        respx.get("http://searx.test/search").mock(side_effect=self.search)
        respx.route(host=PUBLIC_IP).mock(side_effect=self.web)


def page(body: str, status=200, ctype="text/html", **headers):
    return (status, body, ctype, headers)


def me_page(price: int = 450) -> str:
    ld = {"@type": "Offer", "price": price, "priceCurrency": "USD"}
    return (
        f"<html><body><p>Flights from Beirut (BEY) to Paris (CDG) in March 2027 from ${price}</p>"
        f'<script type="application/ld+json">{json.dumps(ld)}</script></body></html>'
    )


def result(url: str, title: str = "t", content: str = "") -> dict:
    return {"title": title, "url": url, "content": content}


ME_NONSTOP = result("https://blog.example.org/x", "Middle East Airlines nonstop Beirut to Paris", "Middle East Airlines operates nonstop flights from Beirut to Paris.")


# ----------------------------------------------------------------------------- queries


@respx.mock
async def test_query_sequence_and_cap(web, cfg):
    w = World()
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert w.queries[0] == "Beirut to Paris flights March 2027"
    assert w.queries[1] == "Beirut to Paris one way round trip flight stops duration"
    assert w.queries[2] == "nonstop flights BEY CDG airlines"
    # A16: no carrier named in snippets, so the home carrier of FR (Air France) is searched on its own domain
    assert len(w.queries) == out.research.searches_run == 4
    assert w.queries[3] == "Beirut Paris site:airfrance.com" or "airfrance" in w.queries[3]

    cap3 = cfg.model_copy(update={"flight_research_max_searches": 3})
    w2 = World()
    respx.clear()
    w2.install()
    out = await fr.research_flights(req(), web=web, settings=cap3, host_state=host_state())
    assert len(w2.queries) == out.research.searches_run == 3


@respx.mock
async def test_open_jaw_repeats_step_one_for_return_leg(web, cfg):
    w = World()
    w.install()
    await fr.research_flights(req(return_origin_iata="LYS"), web=web, settings=cfg, host_state=host_state())
    assert w.queries[0] == "Beirut to Paris flights March 2027"
    assert w.queries[1].endswith("to Beirut flights March 2027") and "Lyon" in w.queries[1]


@respx.mock
async def test_queries_contain_only_city_iata_month_no_pii(web, cfg, caplog):
    fields = {f.name for f in dataclasses.fields(fr.ResearchRequest)}
    assert not fields & {"adults", "children", "infants", "ages", "names", "nationality", "travelers", "pax"}
    w = World(results_for={"Beirut": [ME_NONSTOP]})
    w.install()
    with caplog.at_level(logging.DEBUG):
        await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    allowed = re.compile(r"^(site:[a-z0-9.-]+ )?[A-Za-z .,'()&/-]+( (20\d\d))?$")
    for q in w.queries:
        assert allowed.match(q), q
        assert not re.search(r"adult|child|infant|passenger|traveler|age \d|\bmr\b|\bmrs\b", q, re.I), q
    # logs: counts and domains only, never query text or snippets
    assert "Middle East Airlines operates" not in caplog.text and "Beirut to Paris" not in caplog.text


def test_clean_query_strips_odd_characters():
    assert fr.clean_query("Paris <script>alert(1)</script>; DROP") == "Paris script alert(1) /script DROP"


@respx.mock
async def test_early_stop_at_six_observations(web, cfg):
    items = [result(f"https://ota{i}.example.org/p", "Flights Beirut Paris", f"Beirut to Paris round trip in March 2027 from ${400 + 50 * i}") for i in range(6)]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert len(w.queries) == 1
    assert out.research.observations == 6


# ----------------------------------------------------------------------------- what is fetched


@respx.mock
async def test_ota_urls_never_fetched_only_snippets_used(web, cfg):
    items = [
        result("https://www.kayak.com/flights/BEY-CDG", "Kayak BEY to CDG", "Round trip from $520"),
        result("https://www.skyscanner.com/x", "Skyscanner", "Cheap flights Beirut Paris from $480"),
        result("https://www.google.com/travel/flights", "Google Flights", "from $510 round trip"),
        result("https://www.booking.com/flights", "b", "from $500"),
    ]
    w = World(results_for={"flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert w.page_hosts() == [] and w.requests == []  # not even robots.txt
    assert out.research.pages_checked == 0
    assert out.research.observations >= 3  # snippet prices are still used
    assert all(o.source.trust.value == "COMMERCIAL" for o in out.observations)


@respx.mock
async def test_airline_page_fetched_json_ld_medium_confidence(web, cfg):
    w = World(
        results_for={"Beirut to Paris flights": [ME_NONSTOP, result(ME_URL, "MEA fares")]},
        pages={("www.mea.com.lb", "/en/fares"): page(me_page(450))},
    )
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert ("www.mea.com.lb", "/robots.txt") in w.requests and ("www.mea.com.lb", "/en/fares") in w.requests
    assert out.research.pages_checked == 1
    me = next(o for o in out.options if o.carriers == ["ME"])
    assert me.stops is None and me.stops_basis.value == "UNKNOWN" and me.price is not None and me.price.amount == Decimal("450")
    assert me.price_basis == PriceBasis.OBSERVED_UNVERIFIED and me.price_scope.value == "PER_PERSON"
    assert out.option_confidence[me.id] == Confidence.MEDIUM
    assert any(o.extraction.value == "JSON_LD" for o in me.price_observations)


@respx.mock
async def test_page_not_about_the_route_is_discarded(web, cfg):
    off = '<html><body>Flights Tokyo Osaka</body><script type="application/ld+json">{"@type":"Offer","price":99,"priceCurrency":"USD"}</script></html>'
    w = World(results_for={"Beirut to Paris flights": [result(ME_URL, "MEA")]}, pages={("www.mea.com.lb", "/en/fares"): page(off)})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert out.research.pages_checked == 1 and out.observations == [] and out.stats["page_off_route"] == 1


@respx.mock
async def test_robots_disallow_is_honoured(web, cfg):
    w = World(
        results_for={"Beirut to Paris flights": [result(ME_URL, "MEA")]},
        pages={("www.mea.com.lb", "/en/fares"): page(me_page())},
        robots={"www.mea.com.lb": "User-agent: *\nDisallow: /\n"},
    )
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert w.requests == [("www.mea.com.lb", "/robots.txt")]
    assert out.research.pages_checked == 0 and out.stats["robots_blocked"] == 1
    assert "robots.txt does not allow" in out.research.note


@respx.mock
async def test_missing_robots_fails_closed(web, cfg):
    w = World(
        results_for={"Beirut to Paris flights": [result(ME_URL, "MEA")]},
        pages={("www.mea.com.lb", "/en/fares"): page(me_page())},
        robots={"www.mea.com.lb": None},
    )
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert out.research.pages_checked == 0 and ("www.mea.com.lb", "/en/fares") not in w.requests


@pytest.mark.parametrize(
    "bad",
    [
        page("denied", status=403),
        page("slow down", status=429),
        page("busy", status=503),
        page("ok", status=200, **{"retry-after": "120"}),
        page("<html>Checking your browser cf-chl-bypass</html>"),
        page("<html><div class='px-captcha'></div></html>"),
        page("<html>datadome</html>"),
    ],
)
@respx.mock
async def test_breaker_opens_on_block_or_challenge_and_stops_host(web, cfg, bad):
    results = [result(ME_URL, "a"), result("https://www.mea.com.lb/en/other", "b")]
    w = World(
        results_for={"Beirut to Paris flights": [results[0]], "cheap flights": [results[1]]},
        pages={("www.mea.com.lb", "/en/fares"): bad, ("www.mea.com.lb", "/en/other"): page(me_page())},
    )
    w.install()
    state = host_state()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=state)
    assert state.breaker.is_open("www.mea.com.lb")
    assert out.stats["challenges"] == 1 and out.research.pages_checked == 0
    assert w.requests.count(("www.mea.com.lb", "/en/fares")) == 1  # never retried
    assert ("www.mea.com.lb", "/en/other") not in w.requests
    assert out.observations == []  # blocked page content is not parsed


@respx.mock
async def test_breaker_persists_across_jobs(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result(ME_URL, "a")]}, pages={("www.mea.com.lb", "/en/fares"): page("x", status=429)})
    w.install()
    state = host_state()
    await fr.research_flights(req(), web=web, settings=cfg, host_state=state)
    before = len(w.requests)
    await fr.research_flights(req(cabin="BUSINESS"), web=web, settings=cfg, host_state=state)
    assert len(w.requests) == before  # second job made no request to the blocked host


@respx.mock
async def test_fetch_cap_enforced(web, cfg):
    cap1 = cfg.model_copy(update={"flight_research_max_fetches": 1})
    w = World(
        results_for={
            "Beirut to Paris flights": [result("https://www.mea.com.lb/a", "a")],
            "cheap flights": [result("https://www.emirates.com/b", "b")],
            "nonstop flights": [result("https://www.qatarairways.com/c", "c")],
        },
        pages={("www.mea.com.lb", "/a"): page(me_page()), ("www.emirates.com", "/b"): page(me_page()), ("www.qatarairways.com", "/c"): page(me_page())},
    )
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cap1, host_state=host_state())
    assert len(w.page_hosts()) == 1 and out.research.pages_checked == 1


@respx.mock
async def test_redirect_off_allowlist_is_blocked_and_nothing_parsed(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result(ME_URL, "a")]}, pages={("www.mea.com.lb", "/en/fares"): page("", status=302, location="https://www.kayak.com/x")})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert "www.kayak.com" not in w.page_hosts() and out.research.pages_checked == 0


@respx.mock
async def test_private_ip_search_result_is_never_requested(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result("http://169.254.169.254/latest", "x", "from $100"), result("http://10.0.0.5/a", "y")]})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert w.requests == [] and out.observations == []


# ----------------------------------------------------------------------------- no Wikipedia


@respx.mock
async def test_no_flight_research_path_targets_wikipedia(web, cfg):
    """No search query, fetch or robots request ever touches wikipedia.org, even if search returns wiki URLs."""
    wiki = result("https://en.wikipedia.org/wiki/Charles_de_Gaulle_Airport", "CDG airport", "Airlines and destinations")
    w = World(results_for={"flights": [wiki, ME_NONSTOP]})
    w.install()
    await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert not any("wikipedia" in q.lower() for q in w.queries)
    assert not any("wikipedia" in host for host, _ in w.requests)
    assert not any("airlines and destinations" in q for q in w.queries)
    assert not any("wikipedia" in h or "wikivoyage" in h for h in fr.build_flight_allowlist())
    assert not hasattr(fr, "WIKIPEDIA_HOST") and not hasattr(fr, "wiki_candidate_urls")


# ----------------------------------------------------------------------------- options and prices


@respx.mock
async def test_range_from_several_sources_and_caps(web, cfg):
    items = [
        result(f"https://ota{i}.example.org/p", "Middle East Airlines nonstop Beirut Paris", f"Middle East Airlines nonstop Beirut to Paris round trip in March 2027 from ${p}")
        for i, p in enumerate((400, 500, 900))
    ]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    me = next(o for o in out.options if o.carriers == ["ME"])
    assert me.price_basis == PriceBasis.ESTIMATED_RANGE
    assert (me.price_low.amount, me.price.amount, me.price_high.amount) == (Decimal("400"), Decimal("500"), Decimal("700"))
    assert out.option_confidence[me.id] == Confidence.LOW  # snippets are never MEDIUM
    assert len(out.options) <= 8
    assert all(c != Confidence.HIGH for c in out.option_confidence.values())
    assert "Unverified" in (me.notes or "")


@respx.mock
async def test_outlier_kept_but_not_priced(web, cfg):
    items = [result("https://ota.example.org/a", "Middle East Airlines nonstop Beirut Paris", "Middle East Airlines nonstop Beirut to Paris in March 2027 from $450"),
             result("https://ota.example.org/b", "Middle East Airlines nonstop Beirut Paris", "Middle East Airlines nonstop Beirut to Paris in March 2027 from $3")]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    me = next(o for o in out.options if o.carriers == ["ME"])
    assert me.price.amount == Decimal("450") and me.price_basis == PriceBasis.OBSERVED_UNVERIFIED
    assert [o.outlier for o in me.price_observations].count(True) == 1


@respx.mock
async def test_one_stop_hub_strategy_and_never_over_eight(web, cfg):
    sn = "Emirates, Qatar Airways, Turkish Airlines, Lufthansa, Air France, KLM, British Airways, Swiss, Austrian Airlines, Iberia"
    items = [result(f"https://ota{i}.example.org/p", f"{n} Beirut Paris", f"{n} Beirut to Paris from ${400 + i * 10}") for i, n in enumerate(sn.split(", "))]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    stops1 = [o for o in out.options if o.stops == 1]
    assert stops1 and all(o.via_iata and o.via_iata[0] not in (ORIG, DEST) for o in stops1)
    assert all("layover_unknown" in o.missing for o in stops1)
    assert len(out.options) <= 8
    emirates = next(o for o in out.options if o.carriers == ["EK"])
    assert emirates.via_iata == ["DXB"] and emirates.total_duration_minutes and emirates.total_duration_minutes > 120


@respx.mock
async def test_unattributed_prices_go_to_any_airline_option(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result("https://ota.example.org/a", "Cheap flights", "Beirut to Paris in March 2027 from $450")]})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert len(out.options) == 1 and out.options[0].carriers == [] and out.options[0].price.amount == Decimal("450")
    assert out.options[0].price_basis != PriceBasis.QUOTED


# ----------------------------------------------------------------------------- provenance, cache, deadline


@respx.mock
async def test_provenance_covers_sources_and_links(web, cfg):
    w = World(
        results_for={"Beirut to Paris flights": [ME_NONSTOP, result(ME_URL, "MEA fares")], "cheap flights": [result("https://www.kayak.com/x", "k", "from $500 round trip")]},
        pages={("www.mea.com.lb", "/en/fares"): page(me_page())},
    )
    w.install()
    trace = RunTrace()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), trace=trace)
    assert out.observations
    for o in out.observations:
        assert o.source.url in trace.seen_urls and o.source.url in out.urls
    for opt in out.options:
        for ln in opt.booking_links:
            assert ln.url in trace.seen_urls
    assert ME_URL in trace.seen_urls


@respx.mock
async def test_cache_hit_skips_network_and_replays_provenance(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [ME_NONSTOP, result(ME_URL, "MEA fares")]}, pages={("www.mea.com.lb", "/en/fares"): page(me_page())})
    w.install()
    cache = ResultCache({})
    first = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache)
    assert not first.cached
    n_q, n_r = len(w.queries), len(w.requests)
    trace = RunTrace()
    second = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache, trace=trace)
    assert second.cached and (len(w.queries), len(w.requests)) == (n_q, n_r)
    assert [o.id for o in second.options] == [o.id for o in first.options]
    assert all(o.source.url in trace.seen_urls for o in second.observations)
    # a different month is a different key
    await fr.research_flights(fr.ResearchRequest(ORIG, DEST, "2027-04"), web=web, settings=cfg, host_state=host_state(), cache=cache)
    assert len(w.queries) > n_q


def test_cache_key_has_no_traveler_data():
    from app.services.cache import flight_research_key

    assert flight_research_key("bey", "cdg", None, "2027-03", "economy") == "flight_research|fs-1|BEY|CDG|-|2027-03|ECONOMY"


@respx.mock
async def test_deadline_respected_with_fake_clock_and_not_cached(web, cfg):
    t = [0.0]
    w = World(results_for={"nonstop flights": [ME_NONSTOP]}, on_search=lambda: t.__setitem__(0, t[0] + 20.0))
    w.install()
    cache = ResultCache({})
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache, clock=lambda: t[0])
    assert w.queries and len(w.queries) == 3  # 45 s budget, 20 s per search
    assert out.stats["deadline_hit"] == 1 and "deadline" in out.research.note.lower()
    again = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache, clock=lambda: t[0] + 1000)
    assert not again.cached


@respx.mock
async def test_search_unavailable_is_graceful_and_not_cached(web, cfg):
    respx.get("http://searx.test/search").respond(500)
    cache = ResultCache({})
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache)
    assert out.options == [] and out.research.observations == 0
    assert not (await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), cache=cache)).cached


async def test_unknown_airport_and_disabled(web, cfg):
    out = await fr.research_flights(fr.ResearchRequest("ZZZ", "CDG", MONTH), web=web, settings=cfg)
    assert out.missing == ["airport_unknown"] and out.options == []
    off = cfg.model_copy(update={"flight_research_enabled": False})
    assert (await fr.research_flights(req(), web=web, settings=off)).missing == ["research_disabled"]


def test_settings_defaults_and_spacing_floor(settings):
    s = settings
    assert (s.flight_research_max_searches, s.flight_research_max_fetches, s.flight_research_deadline_s, s.flight_research_cache_ttl) == (8, 4, 45.0, 21600)
    with pytest.raises(ValueError):
        s.__class__(agent_hmac_secret="x" * 40, flight_research_host_spacing_s=0.1)


# ----------------------------------------------------------------------------- A7.3 price evidence (cycle 1)

import random  # noqa: E402

from app.models.sections import DateEvidence, ObservedTripKind  # noqa: E402


def eg_req(**kw) -> fr.ResearchRequest:
    return fr.ResearchRequest(origin_iata="CAI", dest_iata="AMS", month="2027-04", **kw)


async def _run_eg(web, cfg, results):
    w = World(results_for={"Cairo to Amsterdam flights": results})
    w.install()
    return await fr.research_flights(eg_req(), web=web, settings=cfg, host_state=host_state())


@respx.mock
async def test_reverse_direction_teaser_is_rejected(web, cfg):
    out = await _run_eg(web, cfg, [result("https://ota.example.org/a", "Cheap flights", "$138 Flights from Amsterdam (AMS) to Cairo (CAI)")])
    assert out.observations == [] and out.stats.get("reverse_direction_skipped") == 1
    assert all(o.price is None and o.price_figure is None for o in out.options)


@respx.mock
async def test_forward_direction_is_kept_and_round_trip_with_both_directions_too(web, cfg):
    out = await _run_eg(web, cfg, [
        result("https://ota.example.org/a", "Cheap flights", "Flights from Cairo (CAI) to Amsterdam (AMS) in April 2027 from $300"),
        result("https://ota.example.org/b", "Cheap flights", "Cairo to Amsterdam and Amsterdam to Cairo round trip in April 2027 from $320"),
    ])
    assert sorted(o.amount.amount for o in out.observations) == [Decimal("300"), Decimal("320")]


@respx.mock
async def test_next_month_phrase_is_rejected_when_the_trip_is_far_away(web, cfg):
    out = await _run_eg(web, cfg, [result("https://ota.example.org/a", "Cairo Amsterdam", "Cairo to Amsterdam: return fares start from \u00a3210 next month")])
    assert out.observations == [] and out.stats.get("stale_phrase_skipped") == 1


@respx.mock
async def test_undated_teaser_becomes_route_minimum_and_never_the_sole_budget_figure(web, cfg):
    out = await _run_eg(web, cfg, [result("https://www.skyscanner.net/x", "Cairo to Amsterdam", "Cairo to Amsterdam flights from $140 | Skyscanner")])
    (ob,) = out.observations
    assert ob.date_evidence == DateEvidence.ROUTE_MINIMUM
    (opt,) = out.options
    assert opt.price is None and opt.price_high is None and opt.price_max_seen is None
    assert opt.price_basis == PriceBasis.ESTIMATED_RANGE and opt.price_low.amount == Decimal("140")
    from app.services.flight_figure import distance_floor_usd

    floor = distance_floor_usd(out.route_facts.distance_km)
    assert opt.price_figure.amount >= floor and "dated_price" in opt.missing  # at least the distance floor


@respx.mock
async def test_dated_month_and_year_or_iso_date_is_dated(web, cfg):
    out = await _run_eg(web, cfg, [
        result("https://ota.example.org/a", "Cairo to Amsterdam", "Cairo to Amsterdam 12 April 2027 from $350"),
        result("https://ota.example.org/b", "Cairo to Amsterdam", "Cairo to Amsterdam 2027-04-12 from $360"),
        result("https://ota.example.org/c", "Cairo to Amsterdam", "Cairo to Amsterdam in April from $370"),
    ])
    ev = {o.amount.amount: o.date_evidence for o in out.observations}
    assert ev == {Decimal("350"): DateEvidence.DATED, Decimal("360"): DateEvidence.DATED, Decimal("370"): DateEvidence.ROUTE_MINIMUM}


@respx.mock
async def test_dated_observations_win_over_teasers_for_prices(web, cfg):
    out = await _run_eg(web, cfg, [
        result("https://ota.example.org/a", "Cairo to Amsterdam", "Cairo to Amsterdam April 2027 round trip from $330"),
        result("https://ota.example.org/b", "Cairo to Amsterdam", "Cairo to Amsterdam April 2027 round trip from $500"),
        result("https://ota.example.org/c", "Cairo to Amsterdam", "Cairo to Amsterdam from $90"),
    ])
    (opt,) = out.options
    assert opt.price_low.amount == Decimal("330") and opt.price_max_seen.amount == Decimal("500")
    assert opt.price_figure == opt.price_high  # the p75 of DATED observations only


@respx.mock
async def test_page_without_month_and_year_is_route_minimum_but_the_word_from_is_not_evidence(web, cfg):
    html = ("<html><body><p>Flights from Cairo (CAI) to Amsterdam (AMS) from $410</p>"
            '<script type="application/ld+json">{"@type":"Offer","price":410,"priceCurrency":"USD"}</script></body></html>')
    w = World(results_for={"Cairo to Amsterdam flights": [result("https://www.klm.com/fares/cai-ams", "KLM Cairo Amsterdam")]},
              pages={("www.klm.com", "/fares/cai-ams"): page(html)})
    w.install()
    out = await fr.research_flights(eg_req(), web=web, settings=cfg, host_state=host_state())
    assert out.observations and all(o.date_evidence == DateEvidence.ROUTE_MINIMUM for o in out.observations)


def test_price_max_seen_is_at_least_every_dated_amount():
    rng = random.Random(7)  # noqa: S311  (deterministic test data)
    r = eg_req()
    for _ in range(200):
        vals = [Decimal(rng.randint(60, 2000)) for _ in range(rng.randint(1, 9))]
        items = [
            fr._Seen(
                PriceObservation(
                    amount=Money(amount=v, currency="USD"), trip_kind=ObservedTripKind.ROUND_TRIP,
                    source=Source(url=f"https://ota{i}.example.org/"), outlier=rng.random() < 0.2,
                    date_evidence=DateEvidence.DATED if rng.random() < 0.8 else DateEvidence.ROUTE_MINIMUM,
                ),
                None,
            )
            for i, v in enumerate(vals)
        ]
        st = fr._price_stats(items, r)
        good = [s.obs.amount.amount for s in items if not s.obs.outlier and s.obs.date_evidence == DateEvidence.DATED]
        if good:
            assert st.max_seen is not None and st.max_seen.amount >= max(good) and not st.route_min_only
        else:
            assert st.max_seen is None


def test_carriers_named_maps_transavia_to_hv_and_keeps_transavia_france_apart():
    assert fr.carriers_named("Transavia flies Cairo to Amsterdam nonstop") == ["HV"]
    assert fr.carriers_named("Transavia France operates Paris to Cairo") == ["TO"]
    assert fr._carrier_for_host("www.transavia.com") in {"HV", "TO"}


# ---- Task 1 (flexible dates scan): dated research seam ---------------------------------------------
@respx.mock
async def test_dated_request_puts_date_in_first_query(web, cfg):
    w = World()
    w.install()
    await fr.research_flights(req(depart_date=date(2027, 3, 14), return_date=date(2027, 3, 21)), web=web, settings=cfg, host_state=host_state())
    assert "14 March 2027" in w.queries[0]


@respx.mock
async def test_dated_request_has_own_cache_key(web, cfg):
    w = World()
    w.install()
    cache = ResultCache({})

    async def run(**kw):
        out = await fr.research_flights(req(**kw), web=web, settings=cfg, host_state=host_state(), cache=cache)
        return out.cached

    assert await run() is False
    assert await run(depart_date=date(2027, 3, 14)) is False  # not served from the undated entry
    assert await run(depart_date=date(2027, 3, 15)) is False  # nor from another date
    assert await run(depart_date=date(2027, 3, 14)) is True  # same dated request hits
    assert await run() is True  # undated entry is intact


@respx.mock
async def test_undated_request_queries_unchanged(web, cfg):
    w = World()
    w.install()
    await fr.research_flights(req(month="2027-03"), web=web, settings=cfg, host_state=host_state())
    assert "March 2027" in w.queries[0] and "14 March" not in w.queries[0]


def test_date_label():
    assert fr.date_label(date(2027, 3, 14)) == "14 March 2027"
