"""A8 (user decision 2): the map-based vegetarian/vegan restaurant list (fake Overpass, no network)."""

from __future__ import annotations

import datetime as dt
import logging

from app.models.sections import PlaceSource, VerifyStatus
from app.services import place_match as pm
from app.services.cache import ResultCache
from app.services.link_policy import load_official_domains
from app.tools import veg_restaurants as vr
from app.tools.place_verify import CityGeo, _Down

OFF = load_official_domains()
CITY = (52.52, 13.40)


def el(i, name, lat, lon, **tags):
    return {"type": "node", "id": i, "lat": lat, "lon": lon, "tags": {"name": name, "amenity": "restaurant", **tags}}


DATA = {"elements": [
    el(1, "Kopps", 52.53, 13.41, **{"diet:vegetarian": "only", "website": "https://kopps.example/", "cuisine": "vegetarian;modern"}),
    el(2, "Mixed Kitchen", 52.521, 13.401, **{"diet:vegetarian": "yes"}),
    el(3, "Plain Grill", 52.52, 13.40),  # no diet tag: never listed
    el(4, "Visit http://evil.example/pay", 52.5, 13.4, **{"diet:vegetarian": "yes"}),  # hostile name
    el(5, "Mixed Kitchen", 52.6, 13.5, **{"diet:vegetarian": "yes"}),  # duplicate name
    el(6, "Vegan Corner", 52.55, 13.42, **{"diet:vegan": "only"}),
    el(7, "Far Cafe", 52.54, 13.39, **{"diet:vegetarian": "yes", "website": "https://far.example/"}),
]}


class FakeVerifier:
    def __init__(self, down=False, geo=True):
        self.down, self.geo, self.queries = down, geo, []

    async def city_geo(self, city, country, time_left):
        return CityGeo(south=52.4, west=13.2, north=52.6, east=13.6, lat=CITY[0], lon=CITY[1]) if self.geo else None

    async def overpass_query(self, query, time_left):
        self.queries.append(query)
        if self.down:
            raise _Down("throttled")
        return DATA


def cfg(settings, **kw):
    return settings.model_copy(update={"veg_osm_enabled": True, **kw})


async def test_query_has_fixed_filters_and_no_traveller_data(settings):
    v = FakeVerifier()
    await vr.find_veg_restaurants(v, [("Berlin", "DE")], ["VEGETARIAN", "HALAL"], cfg(settings))
    (q,) = v.queries
    assert '["diet:vegetarian"="only"]' in q and '["diet:vegetarian"="yes"]' in q and '["diet:vegan"' in q and "around:4000,52.52000,13.40000" in q
    assert "HALAL" not in q and "Berlin" not in q and q.startswith("[out:json]")
    v2 = FakeVerifier()
    await vr.find_veg_restaurants(v2, [("Berlin", "DE")], ["VEGAN"], cfg(settings))
    assert "diet:vegetarian" not in v2.queries[0] and "diet:vegan" in v2.queries[0]


async def test_ranking_only_before_yes_then_website_then_distance_and_filters(settings):
    res = await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings))
    names = [c.name for c in res.by_city["berlin"]]
    assert names[0] in ("Kopps", "Vegan Corner")  # `only` first
    assert names.index("Far Cafe") < names.index("Mixed Kitchen")  # then a website
    assert "Plain Grill" not in names and not any("evil" in n for n in names) and names.count("Mixed Kitchen") == 1
    assert res.outcome is vr.VegOutcome.OK


async def test_max_per_city_and_disabled_and_no_diet(settings):
    res = await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings, veg_osm_max_per_city=2))
    assert len(res.by_city["berlin"]) == 2
    assert (await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["VEGETARIAN"], settings)).outcome is vr.VegOutcome.DISABLED
    assert (await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["HALAL"], cfg(settings))).outcome is vr.VegOutcome.NO_DIET
    v = FakeVerifier()
    assert (await vr.find_veg_restaurants(v, [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings, place_verify_enabled=False))).outcome is vr.VegOutcome.DISABLED
    assert v.queries == []


async def test_down_and_no_city_never_raise(settings):
    assert (await vr.find_veg_restaurants(FakeVerifier(down=True), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings))).outcome is vr.VegOutcome.DOWN
    assert (await vr.find_veg_restaurants(FakeVerifier(geo=False), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings))).outcome is vr.VegOutcome.NO_CITY


async def test_cache_and_distinct_cities_one_query_each(settings):
    cache = ResultCache({})
    v = FakeVerifier()
    s = cfg(settings)
    await vr.find_veg_restaurants(v, [("Berlin", "DE"), ("Berlin", "DE"), ("Munich", "DE")], ["VEGETARIAN"], s, cache=cache)
    assert len(v.queries) == 2
    v2 = FakeVerifier()
    await vr.find_veg_restaurants(v2, [("Berlin", "DE")], ["VEGETARIAN"], s, cache=cache)
    assert v2.queries == []  # served from the cache


async def test_logs_carry_counts_only(settings, caplog):
    with caplog.at_level(logging.INFO):
        await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings))
    assert "veg_osm outcome=OK" in caplog.text
    for secret in ("Kopps", "Berlin", "kopps.example", "52.5"):
        assert secret not in caplog.text


async def test_rows_are_server_built_verified_and_labelled(settings):
    res = await vr.find_veg_restaurants(FakeVerifier(), [("Berlin", "DE")], ["VEGETARIAN"], cfg(settings))
    urls: list[str] = []
    rows = vr.to_restaurants("Berlin", res.by_city["berlin"], ["VEGETARIAN"], OFF, urls, dt.date(2026, 12, 2))
    kopps = next(r for r in rows if r.name == "Kopps")
    assert kopps.ai_generated is False and kopps.source is PlaceSource.WEB_SEARCH and kopps.verification.status is VerifyStatus.VERIFIED
    assert kopps.verification.lat and kopps.verification.diet_evidence == ["OSM: diet:vegetarian=only"] and kopps.website.url == "https://kopps.example/"
    assert "map tag, not a guarantee" in kopps.notes and "2026-12-02" in kopps.notes and kopps.diet_confidence.value == "MEDIUM"
    assert kopps.cuisine == "vegetarian, modern" and urls and kopps.id.startswith("osm_r")
    assert pm.fold(rows[0].name)


# ---- A9.6: `only` and `yes` sets ranked before truncation
def test_query_has_only_and_yes_sets():
    q = vr.build_query(["diet:vegetarian", "diet:vegan"], 52.5, 13.4, 4)
    for part in ("->.o", "->.y", "(.y; - .o;)", ".o out tags center 30", ".y out tags center 30", '"diet:vegan"="only"', '"diet:vegetarian"="yes"'):
        assert part in q, part


def test_vegan_diet_only_vegan_tag():
    q = vr.build_query(vr.wanted_tags(["VEGAN"]), 52.5, 13.4, 4)
    assert "diet:vegan" in q and "diet:vegetarian" not in q


def test_yes_included_only_first():
    def e(i, name, **tags):
        return pm.OsmCandidate(name, 52.51 + i * 1e-3, 13.4, {"amenity": "restaurant", **tags}, "node", i)

    cands = [e(1, "Yes One", **{"diet:vegetarian": "yes"}), e(2, "Yes Two", **{"diet:vegetarian": "yes"}),
             e(3, "Yes Three", **{"diet:vegetarian": "yes"}), e(4, "Only Place", **{"diet:vegetarian": "only"})]
    out = vr.rank_candidates(cands, (52.5, 13.4), ["diet:vegetarian"], "Berlin", 8)
    assert [c.name for c in out][0] == "Only Place" and {c.name for c in out} == {"Yes One", "Yes Two", "Yes Three", "Only Place"}
