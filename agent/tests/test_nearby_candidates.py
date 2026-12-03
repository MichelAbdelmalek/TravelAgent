"""A7.5: nearby day-trip candidates (fake Overpass), itinerary grounding, deterministic mode, no PII."""

from __future__ import annotations

import json
import logging

from app.models.sections import ItinerarySection, VerifyStatus
from app.orchestration import enrich, tabs
from app.services.cache import ResultCache
from app.tools import nearby_candidates as nc
from app.tools.place_verify import CityGeo, _Down

from .tabs_fixtures import OFFICIAL, SENTINELS, itin_day, make_brief, make_req
from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich

CITY = (52.37, 4.90)  # Amsterdam-ish


def el(i, name, lat, lon, **tags):
    return {"type": "way", "id": i, "center": {"lat": lat, "lon": lon}, "tags": {"name": name, "leisure": "garden", **tags}}


OVERPASS = {"elements": [
    el(1, "Tulip Park Lisse", 52.27, 4.55, website="https://park.example/", opening_hours="Mo-Su 08:00-19:30"),  # ~26 km
    el(2, "Centre Garden", 52.371, 4.901),  # inside the city: not a day trip
    el(3, "Dune Garden Zandvoort", 52.37, 4.53, website="https://dune.example/"),  # ~25 km
    el(4, "Visit http://evil.example/pay", 52.2, 4.6),  # hostile name
    {"type": "node", "id": 5, "lat": 52.3, "lon": 4.6, "tags": {"leisure": "garden"}},  # no name
    el(6, "Tulip Park Lisse", 52.27, 4.55),  # duplicate name
]}


class FakeVerifier:
    def __init__(self, data=OVERPASS, down=False, geo=True):
        self.data, self.down, self.geo = data, down, geo
        self.queries: list[str] = []

    async def city_geo(self, city, country, time_left):
        return CityGeo(south=52.3, west=4.8, north=52.4, east=5.0, lat=CITY[0], lon=CITY[1]) if self.geo else None

    async def overpass_query(self, query, time_left):
        self.queries.append(query)
        if self.down:
            raise _Down("throttled")
        return self.data


async def find(settings, tags=("flowers_gardens",), **kw):
    v = kw.pop("verifier", FakeVerifier())
    s = settings.model_copy(update={"nearby_candidates_enabled": True, **kw})
    return v, await nc.find_nearby(v, [("Amsterdam", "NL")], list(tags), s, cache=ResultCache({}))


async def test_candidates_ranked_sanitised_and_outside_the_city(settings):
    v, res = await find(settings)
    cands = res.by_city["amsterdam"]
    assert res.outcome is nc.NearbyOutcome.OK and [c.name for c in cands] == ["Tulip Park Lisse", "Dune Garden Zandvoort"]
    assert cands[0].distance_km >= 5 and cands[0].completeness == 2 and cands[0].kind == "garden" and cands[0].n == 1
    assert len(v.queries) == 1 and v.queries[0].startswith("[out:json]") and "around:40000" in v.queries[0] and 'out tags center 80' in v.queries[0]  # A9.7: ring query, limit 80
    assert "evil" not in json.dumps([c.model_dump() for c in cands])
    assert "tulip" not in v.queries[0].lower().replace("tulip park", "")  # tags only, never the raw interest text


async def test_one_query_per_city_and_cached(settings):
    v = FakeVerifier()
    s = settings.model_copy(update={"nearby_candidates_enabled": True})
    cache = ResultCache({})
    for _ in range(2):
        await nc.find_nearby(v, [("Amsterdam", "NL"), ("amsterdam", "NL")], ["flowers_gardens"], s, cache=cache)
    assert len(v.queries) == 1


async def test_breaker_open_or_429_means_no_candidates(settings):
    _, res = await find(settings, verifier=FakeVerifier(down=True))
    assert res.outcome is nc.NearbyOutcome.DOWN and res.by_city == {}


async def test_disabled_without_tags_or_without_place_verify(settings):
    assert (await find(settings, tags=()))[1].outcome is nc.NearbyOutcome.NO_TAGS
    assert (await find(settings, place_verify_enabled=False))[1].outcome is nc.NearbyOutcome.DISABLED
    assert (await find(settings, nearby_candidates_enabled=False))[1].outcome is nc.NearbyOutcome.DISABLED


async def test_log_line_has_outcome_count_and_ms_only(settings, caplog):
    with caplog.at_level(logging.INFO):
        await find(settings)
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("nearby outcome="))
    assert line.startswith("nearby outcome=OK n=2 ms=") and "Tulip" not in line and "Amsterdam" not in line


# ------------------------------------------------------------------ itinerary grounding


def plan_with_candidates(settings):
    req = make_req(nights=7)
    brief = make_brief(req)
    cands = [nc.NearbyCandidate(n=1, name="Tulip Park Lisse", kind="garden", distance_km=26, lat=52.27, lon=4.55,
                                osm_url="https://www.openstreetmap.org/way/1", completeness=2)]
    plan = tabs.itinerary_plan(req, brief, settings, nearby={"paris": cands})
    return req, brief, plan


def raw(days):
    return json.dumps({"days": days, "transport_tips": []})


def test_candidate_place_becomes_a_verified_day_trip(settings):
    _, _, plan = plan_with_candidates(settings)
    d3 = itin_day(3, 3)
    d3["items"][0]["place"] = "tulip park lisse"  # normalised match
    res = tabs.validate_itinerary(raw([itin_day(d, 3) if d != 3 else d3 for d in range(1, 9)]), plan, OFFICIAL)
    item = res.section.days[2].items[0]
    assert item.day_trip is True and item.distance_km == 26
    assert item.verification.status is VerifyStatus.VERIFIED and item.verification.sources[0].url.endswith("/way/1")
    assert "https://www.openstreetmap.org/way/1" in res.urls  # provenance
    assert sum(1 for d in res.section.days for i in d.items if i.day_trip) == 1


def test_no_place_repeats_on_full_days_but_an_edge_place_may_be_reused_once(settings):
    _, _, plan = plan_with_candidates(settings)
    days = [itin_day(d, 2) for d in range(1, 9)]
    days[0]["items"][0]["place"] = "Vondelpark"  # ARRIVAL day
    for d in (2, 3, 4):  # three FULL days name Vondelpark
        days[d - 1]["items"][0]["place"] = "Vondelpark"
    res = tabs.validate_itinerary(raw(days), plan, OFFICIAL)
    full_places = [i.place.name for d in res.section.days[1:7] for i in d.items if i.place and not i.id.startswith("fb")]
    assert full_places.count("Vondelpark") == 1  # the second and third FULL repeats are dropped
    assert any(i.place and i.place.name == "Vondelpark" for i in res.section.days[0].items)  # the arrival day keeps its own


def test_every_full_day_has_at_least_two_items_at_balanced_pace(settings):
    _, _, plan = plan_with_candidates(settings)
    res = tabs.validate_itinerary(raw([itin_day(d, 1) for d in range(1, 9)]), plan, OFFICIAL)
    infos = {i.day: i.kind for i in plan.days}
    assert all(len(d.items) >= 2 for d in res.section.days if infos[d.day_number] == "FULL")
    rule_only = [tabs.rule_day(i, OFFICIAL, []) for i in plan.days if i.kind == "FULL"]
    assert all(len(d.items) >= 2 for d in rule_only)


def test_payload_sends_tags_and_candidates_never_the_raw_interest(settings):
    req = make_req(nights=7)
    req.preferences.interests[:] = ["tulips", SENTINELS["interest"]]
    brief = make_brief(req)
    plan = tabs.itinerary_plan(req, brief, settings, nearby={"paris": plan_with_candidates(settings)[2].nearby["paris"]})
    blob = json.dumps(plan.payload()) + json.dumps(tabs.itinerary_chunk_payload(plan, [2, 3], "", ["Vondelpark"]))
    assert "flowers_gardens" in blob and "Tulip Park Lisse" in blob and "earlier_places" in blob
    assert "tulips" not in blob and SENTINELS["interest"] not in blob and '"interests"' not in blob


def test_rule_based_itinerary_gets_the_top_candidate_on_the_first_full_day(settings):
    from app.orchestration.fallbacks import itinerary_fallback

    req, brief, plan = plan_with_candidates(settings)
    sec = itinerary_fallback(req, brief, OFFICIAL)
    urls: list[str] = []
    assert tabs.add_nearby_to_rule_itinerary(sec, tabs.day_infos(brief), plan.nearby, plan.interest_tags, OFFICIAL, urls)
    first_full = next(d for d in sec.days if d.day_number == 2)
    assert first_full.items[0].day_trip and first_full.items[0].title == "Day trip: Tulip Park Lisse" and sec.interest_tags == plan.interest_tags
    assert all(not tabs._is_filler(x, "Paris") for x in first_full.items)  # A11.3b: no search lines beside the day trip
    assert not tabs.add_nearby_to_rule_itinerary(sec, tabs.day_infos(brief), plan.nearby, [], OFFICIAL, urls)  # only once


async def test_enricher_deterministic_mode_uses_nearby_without_the_model(settings, monkeypatch):
    async def fake_find(verifier, cities, tags, s, **kw):
        return nc.NearbyResult(by_city={"paris": plan_with_candidates(settings)[2].nearby["paris"]}, outcome=nc.NearbyOutcome.OK)

    monkeypatch.setattr(enrich, "find_nearby", fake_find)
    s = settings.model_copy(update={"nearby_candidates_enabled": True})
    rt = FakeRuntime(good_scripts())
    res, sections, *_ = await run_enrich(s, rt, mode=False)
    assert rt.calls == []
    itin = sections[enrich.Section.ITINERARY]
    assert isinstance(itin, ItinerarySection) and any(i.day_trip for d in itin.days for i in d.items)


async def test_overpass_failure_leaves_the_job_as_before(settings, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(enrich, "find_nearby", boom)
    s = settings.model_copy(update={"nearby_candidates_enabled": True})
    res, sections, *_ = await run_enrich(s, FakeRuntime(good_scripts()))
    assert enrich.STEP_ITINERARY in res.ai_tabs and not any(i.day_trip for d in sections[enrich.Section.ITINERARY].days for i in d.items)


async def test_min_km_config(settings):
    # A8.7b: an 8 km candidate is excluded at the default 12 km and kept when NEARBY_MIN_KM is lowered
    from app.services import place_match as pm

    cand = pm.OsmCandidate(name="Near Garden", lat=52.37 + 0.072, lon=4.90, tags={"leisure": "garden"}, osm_type="way", osm_id=9)
    sel = [(("leisure", "garden"),)]
    assert nc.rank_candidates([cand], CITY, sel, "Amsterdam", 5, 12.0) == []
    assert [c.name for c in nc.rank_candidates([cand], CITY, sel, "Amsterdam", 5, 5.0)] == ["Near Garden"]
    assert settings.nearby_min_km == 12


# ---- A9.7: ring query, distance before truncation
SEL = [(("leisure", "garden"),)]


def test_query_ring_difference():
    q = nc.build_query(SEL, 52.37, 4.9, 40, 12, True)
    for part in ("->.all", "->.near", "(.all; - .near;)", "around:40000", "around:12000", '["wikidata"]', "out tags center 80"):
        assert part in q, part


def test_query_without_wikidata_flag():
    q = nc.build_query(SEL, 52.37, 4.9, 40, 12, False)
    assert "wikidata" not in q and "->.near" in q


def test_query_without_min_km_is_plain():
    q = nc.build_query(SEL, 52.37, 4.9, 40)
    assert "->.near" not in q and '["wikidata"]' in q


def test_sanssouci_survives_60_city_museums():
    museums = [el(100 + i, f"City Museum {i}", 52.372 + i * 1e-4, 4.902) for i in range(60)]
    park = el(1, "Park Sanssouci", 52.37, 4.53)  # about 25 km away
    cands = nc.rank_candidates(
        nc.pm.candidates_from_overpass({"elements": museums + [park]}), CITY, [(("leisure", "garden"),)], "Amsterdam", 8, 12.0
    )
    assert cands and cands[0].name == "Park Sanssouci"


def test_min_km_still_filtered_client_side():
    near = el(2, "Centre Garden", 52.371, 4.901)
    assert nc.rank_candidates(nc.pm.candidates_from_overpass({"elements": [near]}), CITY, [(("leisure", "garden"),)], "Amsterdam", 8, 12.0) == []


async def test_wikidata_flag_comes_from_settings(settings):
    v, _ = await find(settings, nearby_require_wikidata=False)
    assert "wikidata" not in v.queries[0]
