"""A10.4 (R3): outage memo, retry gate, round-robin order, per-city time shares, single-city elsewhere skip, hit cache."""

import asyncio
from datetime import date

from app.models.sections import ItineraryDay, ItineraryItem, ItinerarySection, PlaceRef
from app.models.sections import VerifyStatus as V
from app.orchestration import places
from app.services.cache import ResultCache
from app.services.day_plan import day_infos
from app.services.politeness import CircuitBreaker, HostPacer
from app.tools import place_verify as pv

from .tabs_fixtures import make_brief, make_req
from .test_place_verify import (
    BERLIN,
    MUNICH,
    Clock,
    FakeWeb,
    _de,
    _hit,
    _mk3,
    _ovp_calls,
    mk,
    node,
    q,
    run,
)

OVP = "overpass-api.de"
URL = f"https://{OVP}/api/interpreter?data=x"


def _trip(v, st, time_left=5.0):
    async def go():
        try:
            await v._get_json(URL, OVP, st.overpass, 5.0, time_left=time_left)
        except pv._Down:
            return True
        return False

    return asyncio.run(go())


def test_outage_memo_after_two_transient_trips(settings):
    web = FakeWeb(statuses={OVP: [502] * 40})
    v, clock, st = _mk3(settings, web)
    assert _trip(v, st)
    clock.t += 300  # the short breaker (120 s) is over; the second trip within 30 minutes starts the memo
    assert not st.breaker.is_open(OVP)
    assert _trip(v, st)
    t0 = clock.t
    # while the memo is open the next section makes no Overpass request and never sleeps for a retry
    clock.t = t0 + 899
    assert st.breaker.is_open(OVP)
    n = len(_ovp_calls(web))
    before = list(clock.sleeps)
    res = run(v, [q("r1", "Cafe de Jaren")])
    assert len(_ovp_calls(web)) == n and v.retries == 0 and all(s_ in (1.0, 0.0) or s_ < 1.01 for s_ in clock.sleeps[len(before):])
    assert res["r1"].verification.status in (V.NOT_FOUND, V.UNCHECKED)
    clock.t = t0 + 901 + 60
    assert not st.breaker.is_open(OVP)


def test_outage_window_expires(settings):
    web = FakeWeb(statuses={OVP: [502] * 40})
    v, clock, st = _mk3(settings, web)
    _trip(v, st)
    clock.t += 31 * 60
    _trip(v, st)
    t0 = clock.t
    clock.t = t0 + 100
    assert st.breaker.is_open(OVP)
    clock.t = t0 + 121
    assert not st.breaker.is_open(OVP)  # short breaker again, not the 900 s memo


def test_retry_skipped_when_allowance_small(settings):
    web = FakeWeb(statuses={OVP: [502, 200]})
    v, clock, st = _mk3(settings, web)
    assert _trip(v, st, time_left=15.0)  # 2 x 8 s backoff does not fit into 15 s
    assert v.retries == 0 and clock.sleeps == [] and len(_ovp_calls(web)) == 1


def test_round_robin_queries():
    req = make_req(nights=2)
    brief = make_brief(req)
    days = [
        ItineraryDay(day_number=d, date=i.date, city=i.city, items=[
            ItineraryItem(id=f"x{k}", title=f"t{k}", place=PlaceRef(name=f"Place {d}-{k}"), ai_generated=True) for k in range(3)
        ]) for d, i in zip((1, 2, 3), day_infos(brief), strict=True)
    ]
    keys = [x.key for x in places.itinerary_queries(ItinerarySection(days=days), brief, "FR")]
    assert keys == ["i:1:0", "i:2:0", "i:3:0", "i:1:1", "i:2:1", "i:3:1", "i:1:2", "i:2:2", "i:3:2"]


def _b2_section(brief):
    days = []
    for info in day_infos(brief):
        days.append(ItineraryDay(day_number=info.day, date=info.date, city=info.city, items=[
            ItineraryItem(id=f"d{info.day}i{k}", title=f"t{k}", place=PlaceRef(name=f"Sight {info.day} {k}"), ai_generated=True)
            for k in range(3)
        ]))
    return ItinerarySection(days=days)


def test_b2_every_full_day_checked(settings):
    req = make_req(cities=("Berlin", "Munich"), nights=8)
    brief = make_brief(req)
    sec = _b2_section(brief)
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH}, statuses={OVP: [502] * 80})
    v, clock, st = _mk3(settings, web, place_verify_deadline_s=20.0, place_verify_max_nominatim=12, place_verify_max_places=18)  # 18 = the itinerary share (0.6 x 30)
    qs = places.itinerary_queries(sec, brief, "DE")
    results = asyncio.run(v.verify(qs, [("Berlin", "DE"), ("Munich", "DE")]))
    places.apply_itinerary(sec, results)
    infos = {i.day: i for i in day_infos(brief)}
    for d in sec.days:
        if infos[d.day_number].kind == "FULL":
            assert any(it.verification and it.verification.status is not V.UNCHECKED for it in d.items), d.day_number
    munich = [d for d in sec.days if d.city == "Munich" and infos[d.day_number].kind == "FULL"]
    assert any(it.verification.status is not V.UNCHECKED for d in munich for it in d.items if it.verification)


def test_single_city_no_elsewhere_for_itinerary(settings):
    web = FakeWeb(nominatim={})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    r = run(v, [q("i:1:0", "Nowhere Place", kind="any")])["i:1:0"]
    assert r.verification.status is V.NOT_FOUND and r.elsewhere is False
    noms = [c for c in web.calls if "nominatim" in c["url"] and "Nowhere" in c["url"]]
    assert len(noms) == 1 and "Amsterdam" in noms[0]["url"] and v.nominatim_calls == 1  # no name-only query


def test_verified_hit_cache_reused(settings):
    cache = ResultCache({})
    web = FakeWeb(overpass={"elements": [node("Cafe de Jaren", {"amenity": "cafe"})]})
    v1, _ = mk(settings, web)
    v1.cache = cache
    cache.register(pv.HIT_CACHE_NS, 3600)
    r1 = run(v1, [q("r1", "Café de Jaren")])["r1"]
    assert r1.verification.status is V.VERIFIED
    web2 = FakeWeb()
    clock = Clock()
    st = pv.OsmState(CircuitBreaker(), HostPacer(1.0, clock.now, clock.sleep), HostPacer(2.0, clock.now, clock.sleep))
    v2 = pv.PlaceVerifier(web2, settings.model_copy(update={"place_verify_elsewhere_check": False}), pv.OFF if hasattr(pv, "OFF") else __import__("app.services.link_policy", fromlist=["x"]).load_official_domains(),
                          state=st, cache=cache, clock=clock.now, sleep=clock.sleep, today=date(2026, 12, 9))
    asyncio.run(v2._city("Amsterdam", "NL", 10))  # the city box is cached separately (A9.1 namespace)
    r2 = asyncio.run(v2.verify([q("r1", "Café de Jaren")]))["r1"]
    assert r2.verification.status is V.VERIFIED and r2.verification.checked_on == date(2026, 12, 2)
    assert [c for c in web2.calls if "nominatim" in c["url"] and "Jaren" in c["url"]] == [] and _ovp_calls(web2) == []


def test_hit_cache_not_written_for_moved_result(settings):
    cache = ResultCache({})
    hits = [_hit("Neues Museum", 52.5208, 13.3980, oid=5)]
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH, "Neues Museum": hits})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True)
    v.cache = cache
    cache.register(pv.HIT_CACHE_NS, 3600)
    r = asyncio.run(v.verify([_de("i:7:1", "Neues Museum", "any")], [("Berlin", "DE"), ("Munich", "DE")]))["i:7:1"]
    assert r.other_city == "Berlin"
    for city in ("Munich", "Berlin"):
        key = pv.PlaceVerifier._hit_key(pv.PlaceQuery("k", "Neues Museum", city, "DE", "any"))
        assert cache.get(pv.HIT_CACHE_NS, key) is None


def test_outage_memo_exact_boundary(settings):
    web = FakeWeb(statuses={OVP: [502] * 40})
    v, clock, st = _mk3(settings, web)
    _trip(v, st)
    clock.t += 300
    _trip(v, st)
    t0 = clock.t
    clock.t = t0 + 899
    assert st.breaker.is_open(OVP)
    clock.t = t0 + 901
    assert not st.breaker.is_open(OVP)


def test_nominatim_cap_is_shared_between_city_groups(settings):
    web = FakeWeb(nominatim={"Berlin": BERLIN, "Munich": MUNICH})
    v, _ = mk(settings, web, place_verify_elsewhere_check=True, place_verify_max_nominatim=8)
    qs = [_de(f"b{i}", f"Nowhere Berlin {i}", "any", "Berlin") for i in range(6)] + [_de(f"m{i}", f"Nowhere Munich {i}", "any") for i in range(6)]
    res = asyncio.run(v.verify(qs, [("Berlin", "DE"), ("Munich", "DE")]))
    berlin = [res[f"b{i}"].verification.status for i in range(6)]
    munich = [res[f"m{i}"].verification.status for i in range(6)]
    assert v.nominatim_calls <= 8
    assert V.NOT_FOUND in berlin and V.NOT_FOUND in munich  # the second city is not starved by the first
