import asyncio
import json
from datetime import date
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from app.models.sections import VerifyStatus as V
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer
from app.tools import place_verify as pv

OFF = load_official_domains()
CITY = [{"lat": "52.37", "lon": "4.89", "boundingbox": ["52.28", "52.43", "4.73", "5.07"]}]


class Clock:
    def __init__(self):
        self.t = 100.0
        self.sleeps: list[float] = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class FakeWeb:
    def __init__(self, overpass=None, nominatim=None, status=200, search=None, pages=None, statuses=None):
        # statuses: per-host queue of int or (int, headers); consumed one per request, then the normal answer
        self.statuses = {h: list(v) for h, v in (statuses or {}).items()}
        self.overpass = overpass if overpass is not None else {"elements": []}
        self.nominatim = nominatim or {}
        self.status = status
        self.search = search or []
        self.pages = pages or {}
        self.calls: list[dict] = []
        self.queries: list[str] = []

    async def search_results(self, query, *, site=None, max_results=8):
        self.queries.append(query)
        return self.search

    async def fetch_raw(self, url, policy, *, headers=None, max_bytes=0, timeout=0, allowed_content_types=None):
        self.calls.append({"url": url, "headers": headers or {}, "types": allowed_content_types, "max": max_bytes, "policy": policy})
        u = urlsplit(url)
        if u.path.endswith("robots.txt"):
            return SafeResponse(200, url, "text/plain", b"User-agent: *\nAllow: /\n", {})
        queue = self.statuses.get(u.hostname or "")
        if queue:
            nxt = queue.pop(0)
            code, hdrs = (nxt, {}) if isinstance(nxt, int) else nxt
            if code != 200:
                return SafeResponse(code, url, "application/json", b"{}", {k.lower(): v for k, v in hdrs.items()})
        if u.hostname == "overpass-api.de":
            if self.status != 200:
                return SafeResponse(self.status, url, "application/json", b"{}", {})
            return SafeResponse(200, url, "application/json", json.dumps(self.overpass).encode(), {})
        if u.hostname == "nominatim.openstreetmap.org":
            q = parse_qs(u.query)["q"][0]
            if self.status == 429 and "," in q and q.split(",")[0] != "Amsterdam":
                return SafeResponse(429, url, "application/json", b"[]", {})
            data = CITY if q.startswith("Amsterdam,") and q.count(",") == 1 else self.nominatim.get(q.split(",")[0], [])
            return SafeResponse(200, url, "application/json", json.dumps(data).encode(), {})
        if url in self.pages:
            return SafeResponse(200, url, "text/html", self.pages[url].encode(), {})
        raise AssertionError(f"unexpected {url}")


def node(name, tag, **tags):
    return {"type": "node", "id": 11, "lat": 52.372, "lon": 4.893, "tags": {"name": name, **tag, **tags}}


def mk(settings, web, clock=None, state=None, **over):
    clock = clock or Clock()
    over.setdefault("place_verify_elsewhere_check", False)  # A8.5 extra lookup has its own tests below
    s = settings.model_copy(update=over)
    st = state or pv.OsmState(CircuitBreaker(), HostPacer(1.0), HostPacer(2.0))
    return pv.PlaceVerifier(web, s, OFF, state=st, clock=clock.now, sleep=clock.sleep, today=date(2026, 12, 2)), clock


def q(key, name, kind="restaurant", city="Amsterdam"):
    return pv.PlaceQuery(key, name, city, "NL", kind)


def run(v, queries):
    return asyncio.run(v.verify(queries))


def test_overpass_match_verified_with_osm_data(settings):
    web = FakeWeb(overpass={"elements": [node("Cafe de Jaren", {"amenity": "cafe"}, **{"diet:vegan": "yes", "opening_hours": "Mo-Su 09:00-18:00", "website": "https://cafe.example/"})]})
    v, _ = mk(settings, web)
    r = run(v, [q("r1", "Café de Jaren")])["r1"]
    p = r.verification
    assert p.status is V.VERIFIED and p.checked_on == date(2026, 12, 2) and p.lat == pytest.approx(52.372)
    assert p.osm_link.url == "https://www.openstreetmap.org/node/11" and p.sources[0].trust.value == "UNKNOWN"
    assert p.diet_evidence == ["OSM: diet:vegan=yes"] and r.website == "https://cafe.example/"
    assert r.opening_hours_hint == "Mo-Su 09:00-18:00 (per OpenStreetMap, 2026-12-02)"
    assert [c["url"].split("/")[2] for c in web.calls] == ["nominatim.openstreetmap.org", "overpass-api.de"]


def test_requests_are_generic_json_only_and_pii_free(settings):
    web = FakeWeb()
    v, _ = mk(settings, web)
    run(v, [q("r1", "Hawelka")])
    for c in web.calls:
        assert c["types"] == frozenset({"application/json"}) and c["max"] == 512_000
        assert c["headers"]["User-Agent"] == "TravelAgentBot/1.0 (+self-hosted trip planner)"
        assert c["policy"].mode == "allowlist" and c["policy"].extra_domains == {"nominatim.openstreetmap.org", "overpass-api.de"}
        assert unquote(c["url"]).count("Hawelka") <= 2
    assert not any(x in unquote(c["url"]) for c in web.calls for x in ("diet", "halal", "2027", "passport"))


def test_nominatim_single_lookup_for_misses(settings):
    web = FakeWeb(nominatim={"Hotel Pulitzer": [{"lat": "52.37", "lon": "4.88", "name": "Hotel Pulitzer", "category": "tourism", "type": "hotel", "osm_type": "node", "osm_id": 9}]})
    v, _ = mk(settings, web)
    r = run(v, [q("h1", "Hotel Pulitzer", "hotel")])["h1"]
    assert r.verification.status is V.VERIFIED and r.verification.osm_link.url.endswith("/node/9")


def test_not_found_when_every_lookup_ran(settings):
    web = FakeWeb(search=[{"url": "https://www.tripadvisor.com/x", "title": "Blue Ghost Diner"}])
    v, _ = mk(settings, web)
    r = run(v, [q("x", "Blue Ghost Diner")])["x"]
    assert r.verification.status is V.NOT_FOUND and r.verification.checked_on == date(2026, 12, 2)
    assert len(web.pages) == 0


def test_wrong_type_or_far_away_is_not_a_match(settings):
    far = node("Blue Ghost Diner", {"amenity": "restaurant"})
    far["lat"], far["lon"] = 48.85, 2.35
    web = FakeWeb(overpass={"elements": [node("Blue Ghost Diner", {"tourism": "hotel"}), far]})
    v, _ = mk(settings, web)
    assert run(v, [q("x", "Blue Ghost Diner")])["x"].verification.status is V.NOT_FOUND


def test_429_gives_unchecked_and_opens_breaker(settings):
    web = FakeWeb(status=429)
    st = pv.OsmState(CircuitBreaker(), HostPacer(1.0), HostPacer(2.0))
    v, _ = mk(settings, web, state=st)
    res = run(v, [q("a", "A Place"), q("b", "B Place")])
    assert {r.verification.status for r in res.values()} == {V.UNCHECKED}
    assert st.breaker.is_open("overpass-api.de")
    n = len([c for c in web.calls if "overpass" in c["url"]])
    v2, _ = mk(settings, web, state=st)
    assert run(v2, [q("c", "C Place")])["c"].verification.status is V.UNCHECKED
    assert len([c for c in web.calls if "overpass" in c["url"]]) == n  # the open breaker blocks new Overpass requests


def test_nominatim_spacing_at_least_one_second(settings):
    web = FakeWeb()
    clock = Clock()
    v, _ = mk(settings, web, clock)
    run(v, [q("a", "Alpha Place"), q("b", "Beta Place"), q("c", "Gamma Place")])
    # city + 3 single lookups on Nominatim: the pacer sleeps so they are >= 1 s apart on the fake clock
    assert len([c for c in web.calls if "nominatim" in c["url"]]) == 4
    assert sum(clock.sleeps) >= 3.0


def test_caps_on_places_and_single_lookups(settings):
    web = FakeWeb()
    v, _ = mk(settings, web, place_verify_max_places=3, place_verify_max_nominatim=1)
    res = run(v, [q(f"k{i}", f"Place Number {i}") for i in range(6)])
    assert len(res) == 3
    assert sum(1 for c in web.calls if "nominatim" in c["url"]) == 2  # city + one single lookup
    assert sorted(r.verification.status.value for r in res.values()) == ["NOT_FOUND", "UNCHECKED", "UNCHECKED"]


def test_official_site_is_a_second_source(settings):
    site = "https://blueghost.example/"
    web = FakeWeb(
        search=[{"url": "https://www.yelp.com/biz/blue-ghost", "title": "Blue Ghost Diner"}, {"url": site, "title": "Blue Ghost Diner Amsterdam"}],
        pages={site: "<html><head><title>Blue Ghost Diner - Amsterdam</title></head><body>Our menu has vegan and halal dishes</body></html>"},
    )
    v, _ = mk(settings, web)
    r = run(v, [q("x", "Blue Ghost Diner")])["x"]
    assert r.verification.status is V.VERIFIED and r.verification.sources[0].url == site and r.verification.osm_link is None
    assert any("halal" in e for e in r.verification.diet_evidence) and r.diet_hits == {"vegan": "site", "halal": "site"}
    assert web.queries == ['"Blue Ghost Diner" Amsterdam']


def test_site_page_without_name_is_not_confirmation(settings):
    site = "https://other.example/"
    web = FakeWeb(search=[{"url": site, "title": "Blue Ghost Diner"}], pages={site: "<html><head><title>Buy shoes</title></head></html>"})
    v, _ = mk(settings, web)
    assert run(v, [q("x", "Blue Ghost Diner")])["x"].verification.status is V.NOT_FOUND


def test_site_fetch_cap(settings):
    web = FakeWeb(search=[{"url": "https://s.example/", "title": "Place Number 0"}], pages={"https://s.example/": "<title>x</title>"})
    v, _ = mk(settings, web, place_verify_max_site_fetches=0)
    run(v, [q("a", "Place Number 0")])
    assert not any("s.example" in c["url"] for c in web.calls)


def test_disabled_or_hostile_names(settings):
    web = FakeWeb()
    v, _ = mk(settings, web, place_verify_enabled=False)
    assert run(v, [q("a", "X Place")]) == {} and web.calls == []
    v, _ = mk(settings, FakeWeb())
    assert run(v, [pv.PlaceQuery("b", "!!", "Amsterdam", "NL", "restaurant"), pv.PlaceQuery("c", "Okay Place", "Amsterdam", "NL", "bogus")]) == {}


def test_deadline_gives_unchecked(settings):
    class Slow(FakeWeb):
        async def fetch_raw(self, *a, **k):
            await asyncio.sleep(6.0)
            return await super().fetch_raw(*a, **k)

    v, _ = mk(settings, Slow(), place_verify_deadline_s=5.0)
    res = run(v, [q("a", "Slow Place")])
    assert res["a"].verification.status is V.UNCHECKED


def test_logs_carry_no_place_or_city_names(settings, caplog):
    import logging

    web = FakeWeb(overpass={"elements": [node("Hidden Gem Bistro", {"amenity": "restaurant"})]})
    v, _ = mk(settings, web)
    with caplog.at_level(logging.DEBUG):
        run(v, [q("r1", "Hidden Gem Bistro")])
    logs = " ".join(r.getMessage() for r in caplog.records)
    assert "Hidden Gem" not in logs and "Amsterdam" not in logs and "place_verify places=1 verified=1" in logs


def test_busy_overpass_falls_back_to_nominatim_and_missed_name_is_not_found(settings):
    hit = [{"lat": "52.37", "lon": "4.88", "name": "Hotel Pulitzer", "category": "tourism", "type": "hotel", "osm_type": "node", "osm_id": 9}]
    web = FakeWeb(status=502, nominatim={"Hotel Pulitzer": hit})
    v, _ = mk(settings, web)
    res = run(v, [q("h1", "Hotel Pulitzer", "hotel"), q("x", "Blue Ghost Diner")])
    assert res["h1"].verification.status is V.VERIFIED
    # A9.1 (changed from UNCHECKED): Overpass is a bulk shortcut only; the Nominatim lookup ran, so the miss is NOT_FOUND
    assert res["x"].verification.status is V.NOT_FOUND


# ----------------------------------------------------------------------------- A8.5

VIENNA = [{"lat": "48.2", "lon": "16.37", "display_name": "Hotel Sacher, Vienna", "osm_type": "node", "osm_id": 5,
           "category": "tourism", "type": "hotel", "name": "Hotel Sacher", "extratags": {}}]


def test_site_without_city_not_verified(settings):
    site = "https://sacher.example/"
    web = FakeWeb(
        search=[{"url": site, "title": "Hotel Sacher Wien"}],
        pages={site: "<html><head><title>Hotel Sacher</title></head><body>Welcome to our hotel in Vienna</body></html>"},
    )
    v, _ = mk(settings, web)
    r = run(v, [q("h1", "Hotel Sacher", kind="hotel")])["h1"]
    assert r.verification.status is V.NOT_FOUND  # the page never names Amsterdam
    ok = FakeWeb(
        search=[{"url": site, "title": "Hotel Sacher Amsterdam"}],
        pages={site: "<html><head><title>Hotel Sacher</title></head><body>Welcome to our hotel in Amsterdam</body></html>"},
    )
    v2, _ = mk(settings, ok)
    assert run(v2, [q("h1", "Hotel Sacher", kind="hotel")])["h1"].verification.status is V.VERIFIED


def test_elsewhere_hotel_flagged_and_respects_cap(settings):
    web = FakeWeb(nominatim={"Hotel Sacher": VIENNA})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = run(v, [q("h1", "Hotel Sacher", kind="hotel")])["h1"]
    assert r.elsewhere is True and r.verification.status is V.NOT_FOUND
    nom = [c for c in web.calls if "nominatim" in c["url"]]
    assert any(parse_qs(urlsplit(c["url"]).query)["q"][0] == "Hotel Sacher" for c in nom)  # name only: no city in the query
    # the cap counts the extra lookup: with max 1 the single place lookup uses it up and nothing is flagged
    web2 = FakeWeb(nominatim={"Hotel Sacher": VIENNA})
    v2, _ = mk(settings, web2, place_verify_elsewhere_check=True, place_verify_max_nominatim=1)
    assert run(v2, [q("h1", "Hotel Sacher", kind="hotel")])["h1"].elsewhere is False
    # a name that does not exist anywhere is NOT elsewhere (kept and flagged by the A6 rule)
    v3, _ = mk(settings, FakeWeb(), place_verify_elsewhere_check=True)
    assert run(v3, [q("h1", "Nowhere Inn", kind="hotel")])["h1"].elsewhere is False


def test_attraction_kind_skips_the_elsewhere_check(settings):
    web = FakeWeb(nominatim={"Hotel Sacher": VIENNA})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    assert run(v, [q("a1", "Hotel Sacher", kind="attraction")])["a1"].elsewhere is False


def test_osm_class_recorded(settings):
    web = FakeWeb(overpass={"elements": [node("Tiergarten", {"leisure": "park"})]})
    v, _ = mk(settings, web)
    r = run(v, [q("p", "Tiergarten", kind="any")])["p"]
    assert r.verification.osm_class == "leisure=park"
    assert pv.osm_class_of({"amenity": "cafe", "tourism": "x"}) == "tourism=x" and pv.osm_class_of({}) is None


# ---- A9.1: Overpass retry once on 502/504, short breaker, elsewhere check independent of Overpass
def _mk3(settings, web, **over):
    clock = Clock()
    st = pv.OsmState(CircuitBreaker(pv.BREAKER_TTL_S, clock=clock.now), HostPacer(1.0, clock.now, clock.sleep), HostPacer(2.0, clock.now, clock.sleep))
    v, _ = mk(settings, web, clock, state=st, **over)
    return v, clock, st


def _ovp_calls(web):
    return [c for c in web.calls if "overpass" in c["url"]]


def test_overpass_502_retried_once_then_ok(settings):
    web = FakeWeb(overpass={"elements": [node("Cafe de Jaren", {"amenity": "cafe"})]}, statuses={"overpass-api.de": [502, 200]})
    v, clock, st = _mk3(settings, web)
    r = run(v, [q("r1", "Café de Jaren")])["r1"]
    assert r.verification.status is V.VERIFIED and v.retries == 1
    assert st.breaker.is_open("overpass-api.de") is False
    assert len(_ovp_calls(web)) == 2 and sum(clock.sleeps) >= 8


def test_overpass_502_twice_short_breaker(settings):
    web = FakeWeb(statuses={"overpass-api.de": [502, 502]})
    v, clock, st = _mk3(settings, web)
    run(v, [q("r1", "Café de Jaren")])
    assert len(_ovp_calls(web)) == 2 and st.breaker.is_open("overpass-api.de")
    t0 = clock.t
    clock.t = t0 + 100
    assert st.breaker.is_open("overpass-api.de")  # still inside the 120 s window (trip happened at about t0)
    clock.t = t0 + 121
    assert not st.breaker.is_open("overpass-api.de")


def test_overpass_429_not_retried_long_breaker(settings):
    web = FakeWeb(statuses={"overpass-api.de": [429, 200]})
    v, clock, st = _mk3(settings, web)
    run(v, [q("r1", "Café de Jaren")])
    assert len(_ovp_calls(web)) == 1 and v.retries == 0
    clock.t += 890
    assert st.breaker.is_open("overpass-api.de")  # long breaker
    clock.t += 20
    assert not st.breaker.is_open("overpass-api.de")


def test_overpass_503_not_retried(settings):
    web = FakeWeb(statuses={"overpass-api.de": [503, 200]})
    v, clock, st = _mk3(settings, web)
    run(v, [q("r1", "Café de Jaren")])
    assert len(_ovp_calls(web)) == 1 and st.breaker.is_open("overpass-api.de")
    clock.t += 800
    assert st.breaker.is_open("overpass-api.de")


def test_retry_after_too_long_no_retry(settings):
    web = FakeWeb(statuses={"overpass-api.de": [(504, {"Retry-After": "120"}), 200]})
    v, clock, st = _mk3(settings, web)
    run(v, [q("r1", "Café de Jaren")])
    assert len(_ovp_calls(web)) == 1 and st.breaker.is_open("overpass-api.de")
    clock.t += 121
    assert not st.breaker.is_open("overpass-api.de")  # short breaker


def test_retry_after_within_limit_waits_that_long(settings):
    web = FakeWeb(overpass={"elements": []}, statuses={"overpass-api.de": [(502, {"Retry-After": "20"}), 200]})
    v, clock, _ = _mk3(settings, web)
    run(v, [q("r1", "Café de Jaren")])
    assert v.retries == 1 and max(clock.sleeps) >= 20


def test_retry_respects_deadline(settings):
    web = FakeWeb(statuses={"overpass-api.de": [502, 200]})
    v, _, st = _mk3(settings, web)

    async def go():
        with pytest.raises(pv._Down):
            await v._get_json("https://overpass-api.de/api/interpreter?data=x", "overpass-api.de", st.overpass, 5.0, time_left=5.0)

    asyncio.run(go())
    assert len(_ovp_calls(web)) == 1 and v.retries == 0


def test_nominatim_502_not_retried(settings):
    web = FakeWeb(statuses={"nominatim.openstreetmap.org": [502, 200]})
    v, clock, st = _mk3(settings, web)
    res = run(v, [q("r1", "Café de Jaren")])
    assert res["r1"].verification.status is V.UNCHECKED and v.retries == 0
    assert len([c for c in web.calls if "nominatim" in c["url"]]) == 1 and st.breaker.is_open("nominatim.openstreetmap.org")


def test_missed_names_not_found_not_unchecked_when_overpass_down(settings):
    web = FakeWeb(statuses={"overpass-api.de": [502, 502]})
    v, _, _ = _mk3(settings, web)
    res = run(v, [q("a", "Blue Ghost Diner"), q("b", "Green Fox Bistro")])
    assert {r.verification.status for r in res.values()} == {V.NOT_FOUND} and v.overpass_down


def test_elsewhere_runs_when_overpass_down(settings):
    vienna = [{"lat": "48.21", "lon": "16.37", "name": "Hotel Sacher", "category": "tourism", "type": "hotel", "osm_type": "node", "osm_id": 7}]
    web = FakeWeb(nominatim={"Hotel Sacher": vienna}, statuses={"overpass-api.de": [502, 502]})
    v, _, _ = _mk3(settings, web, place_verify_elsewhere_check=True)
    r = run(v, [q("h", "Hotel Sacher", "hotel")])["h"]
    assert r.verification.status is V.NOT_FOUND and r.elsewhere is True


# ---- A9.2
def test_nominatim_params_static(settings):
    web = FakeWeb()
    v, _ = mk(settings, web)
    run(v, [q("a", "Hawelka")])
    for c in web.calls:
        if "nominatim" in c["url"]:
            qs = parse_qs(urlsplit(c["url"]).query)
            assert qs["namedetails"] == ["1"] and qs["accept-language"] == ["en"]
            assert set(qs) <= {"q", "format", "limit", "namedetails", "accept-language", "extratags"}


def test_namedetails_english_name_verifies_a_landmark(settings):
    gate = [{"lat": "52.372", "lon": "4.893", "name": "Brandenburger Tor", "category": "tourism", "type": "attraction",
             "osm_type": "node", "osm_id": 21, "namedetails": {"name": "Brandenburger Tor", "name:en": "Brandenburg Gate"}}]
    web = FakeWeb(nominatim={"Brandenburg Gate": gate})
    v, _ = mk(settings, web)
    r = run(v, [pv.PlaceQuery("a", "Brandenburg Gate", "Amsterdam", "NL", "any")])["a"]
    assert r.verification.status is V.VERIFIED and r.verification.osm_link.url.endswith("/node/21")


# ---- A9.3: wrong-city guard
def _city_row(lat, lon, s, n, w, e):
    return [{"lat": str(lat), "lon": str(lon), "boundingbox": [str(s), str(n), str(w), str(e)]}]


BERLIN = _city_row(52.52, 13.405, 52.33, 52.68, 13.08, 13.76)
MUNICH = _city_row(48.137, 11.575, 48.06, 48.25, 11.36, 11.72)


def _hit(name, lat, lon, cat="tourism", typ="museum", oid=1):
    return {"lat": str(lat), "lon": str(lon), "name": name, "category": cat, "type": typ, "osm_type": "node", "osm_id": oid}


def _de(key, name, kind, city="Munich"):
    return pv.PlaceQuery(key, name, city, "DE", kind)


TRIP = [("Berlin", "DE"), ("Munich", "DE")]


def test_neues_museum_other_city_is_berlin(settings):
    hits = [_hit("Neues Museum", 52.5208, 13.3980, oid=5), _hit("Neues Museum", 49.4478, 11.0768, oid=6)]
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Neues Museum": hits})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = asyncio.run(v.verify([_de("i:7:1", "Neues Museum", "any")], TRIP))["i:7:1"]
    assert r.elsewhere is True and r.other_city == "Berlin"
    assert r.verification.status is V.VERIFIED and r.verification.osm_link.url.endswith("/node/5")  # VERIFIED for its new city


def test_same_name_both_cities_not_moved(settings):
    hits = [_hit("Deutsches Museum", 48.1299, 11.5834, oid=7), _hit("Deutsches Museum", 52.52, 13.40, oid=8)]
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Deutsches Museum": hits})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = asyncio.run(v.verify([_de("i:7:1", "Deutsches Museum", "any")], TRIP))["i:7:1"]
    assert r.verification.status is V.VERIFIED and r.elsewhere is False and r.other_city is None  # found at home


def test_found_only_outside_the_trip_is_elsewhere_without_other_city(settings):
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Albertina": [_hit("Albertina", 48.2046, 16.3687, oid=9)]})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = asyncio.run(v.verify([_de("i:7:1", "Albertina", "any")], TRIP))["i:7:1"]
    assert r.verification.status is V.NOT_FOUND and r.elsewhere is True and r.other_city is None


@pytest.mark.parametrize("overpass_status", [200, 502])
def test_hotel_sacher_dropped_overpass_up_and_down(settings, overpass_status):
    vienna = [_hit("Hotel Sacher", 48.2036, 16.3699, typ="hotel", oid=11)]
    statuses = {"overpass-api.de": [502, 502]} if overpass_status == 502 else None
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Hotel Sacher": vienna}, statuses=statuses)
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = asyncio.run(v.verify([_de("h:1", "Hotel Sacher", "hotel", "Berlin")], [("Berlin", "DE")]))["h:1"]
    assert r.elsewhere is True and r.other_city is None


def test_area_wrong_city_marked_with_other_city(settings):
    sch = [_hit("Schwabing", 48.1600, 11.5800, cat="place", typ="suburb", oid=12)]
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Schwabing": sch})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = asyncio.run(v.verify([_de("h:2", "Schwabing", "area", "Berlin")], TRIP))["h:2"]
    assert r.elsewhere is True and r.other_city == "Munich"


def test_elsewhere_cap_shared(settings):
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True, place_verify_max_nominatim=3)
    qs = [_de(f"i:1:{i}", f"Nowhere Place {i}", "any") for i in range(6)]
    res = asyncio.run(v.verify(qs, TRIP))
    assert v.nominatim_calls <= 3
    assert sum(1 for r in res.values() if r.verification.status is V.NOT_FOUND) <= 3


def test_no_names_in_logs(settings, caplog):
    import logging

    hits = [_hit("Neues Museum", 52.5208, 13.3980, oid=5)]
    sacher = [_hit("Hotel Sacher", 48.2036, 16.3699, typ="hotel", oid=11)]
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Neues Museum": hits, "Hotel Sacher": sacher}, statuses={"overpass-api.de": [502]})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    with caplog.at_level(logging.DEBUG):
        asyncio.run(v.verify([_de("i:7:1", "Neues Museum", "any"), _de("h:1", "Hotel Sacher", "hotel")], TRIP))
    for secret in ("Neues Museum", "Hotel Sacher", "Berlin", "Munich", "Vienna"):
        assert secret not in caplog.text, secret
    assert "other_city_hits=" in caplog.text and "retries=" in caplog.text
