"""A10.5 (R4): vegetarian-friendly restaurants from web search, each confirmed by one named map lookup."""

from __future__ import annotations

import asyncio
import logging
from datetime import date

from app.models.sections import PlaceSource, VerifyStatus
from app.services.link_policy import load_official_domains
from app.tools import veg_candidates as vc

from .test_place_verify import BERLIN, mk
from .test_place_verify import FakeWeb as OsmWeb

OFF = load_official_domains()
TODAY = date(2026, 12, 2)
KOPPS = {"title": "Kopps | Vegan Restaurant Berlin", "url": "https://kopps-berlin.de/", "snippet": "vegan fine dining"}
LISTICLE = {"title": "THE 10 BEST Vegetarian Restaurants in Berlin - Tripadvisor", "url": "https://www.tripadvisor.com/Restaurants-g187323"}


def osm_hit(name, lat=52.5300, lon=13.4000, **extra):
    d = {"lat": str(lat), "lon": str(lon), "name": name, "category": "amenity", "type": "restaurant", "osm_type": "node",
         "osm_id": 77, "extratags": {"diet:vegan": "only", **extra}}
    return d


class SearchOsmWeb(OsmWeb):
    def __init__(self, results_by_query, **kw):
        super().__init__(**kw)
        self.by_query = results_by_query

    async def search_results(self, query, *, site=None, max_results=8):
        self.queries.append(query)
        return list(self.by_query.get(query, []))


def run_find(settings, web, diets=("VEGETARIAN",), stays=(("Berlin", "DE"),), **over):
    v, _ = mk(settings, web, **over)
    s = settings.model_copy(update=over)
    res = asyncio.run(vc.find_web_veg(v, web, list(stays), list(diets), s, OFF, 30.0))
    return res, v


def web_for(results, nominatim=None):
    return SearchOsmWeb(
        {"vegetarian restaurant Berlin": results, "vegan restaurant Berlin": []},
        nominatim={"Berlin": BERLIN, **(nominatim or {})},
    )


def test_kopps_verified_row(settings):
    web = web_for([KOPPS, LISTICLE], {"Kopps": [osm_hit("Kopps")]})
    res, _ = run_find(settings, web)
    ((cand, got),) = res.by_city["berlin"]
    urls: list[str] = []
    (row,) = vc.to_web_restaurants("Berlin", [(cand, got)], ["VEGETARIAN"], OFF, urls, TODAY)
    assert row.name == "Kopps" and row.id == "web_r1" and row.ai_generated is False and row.source is PlaceSource.WEB_SEARCH
    assert row.verification.status is VerifyStatus.VERIFIED
    ev = row.verification.diet_evidence
    assert any("diet:vegan=only" in e for e in ev) and any("Own website mentions 'vegan'" in e for e in ev)
    assert row.website is not None and row.website.url == "https://kopps-berlin.de/"
    assert row.diet_confidence.value == "MEDIUM" and "Not necessarily fully vegetarian" in row.notes


def test_low_confidence_without_osm_diet_tag(settings):
    plain = {"lat": "52.53", "lon": "13.40", "name": "Kopps", "category": "amenity", "type": "restaurant", "osm_type": "node", "osm_id": 5}
    res, _ = run_find(settings, web_for([KOPPS], {"Kopps": [plain]}))
    ((c, g),) = res.by_city["berlin"]
    (row,) = vc.to_web_restaurants("Berlin", [(c, g)], ["VEGETARIAN"], OFF, [], TODAY)
    assert row.diet_confidence.value == "LOW"


def test_aggregator_and_listicle_skipped():
    items = [
        LISTICLE,
        {"title": "Top 10 Vegan Restaurants in Berlin", "url": "https://greenplace.example/", "snippet": "vegan"},
        {"title": "Cafe Gruen | vegan", "url": "https://www.timeout.com/berlin/cafe-gruen", "snippet": "vegan"},
        {"title": "Best vegetarian restaurants near me", "url": "https://blog.example/", "snippet": "vegetarian"},
    ]
    assert vc.candidates_from_results(items, "Berlin", OFF) == []


def test_no_nominatim_hit_not_shown(settings):
    res, _ = run_find(settings, web_for([KOPPS]))
    assert res.by_city["berlin"] == [] and res.lookups == 1 and res.verified == 0


def test_outside_city_bbox_not_shown(settings):
    hamburg = osm_hit("Kopps", lat=53.55, lon=9.99)
    res, _ = run_find(settings, web_for([KOPPS], {"Kopps": [hamburg]}))
    assert res.by_city["berlin"] == []


def test_generic_name_skipped():
    generic = {"title": "Vegan Restaurant Berlin | Home", "url": "https://veganberlin.example/", "snippet": "vegan"}
    assert vc.candidates_from_results([generic], "Berlin", OFF) == []


def test_no_diet_word_skipped():
    plain = {"title": "Kopps | Fine dining", "url": "https://kopps-berlin.de/", "snippet": "seasonal menu"}
    assert vc.candidates_from_results([plain], "Berlin", OFF) == []


def test_http_and_never_fetch_hosts_skipped():
    items = [{"title": "Kopps | Vegan", "url": "http://kopps-berlin.de/", "snippet": "vegan"},
             {"title": "Kopps | Vegan", "url": "https://www.yelp.com/biz/kopps", "snippet": "vegan"},
             {"title": "Kopps | Vegan", "url": "https://www.auswaertiges-amt.de/x", "snippet": "vegan"}]
    assert vc.candidates_from_results(items, "Berlin", OFF) == []


def test_queries_city_and_diet_only():
    assert vc.queries_for("Berlin", ["VEGETARIAN"]) == ["vegetarian restaurant Berlin", "vegan restaurant Berlin"]
    assert vc.queries_for("Berlin", ["VEGAN"]) == ["vegan restaurant Berlin"]
    assert vc.queries_for("Berlin", ["VEGETARIAN"], 1) == ["vegetarian restaurant Berlin"]


def test_search_queries_sent_contain_no_other_text(settings):
    web = web_for([KOPPS])
    run_find(settings, web)
    # A12.3a: in DE the second query is the local-language one (still two queries, city and diet words only)
    assert web.queries == ["vegetarian restaurant Berlin", "vegetarisches Restaurant Berlin"]


def test_nominatim_cap_respected(settings):
    many = [{"title": f"Gruen{n} Haus | vegan", "url": f"https://gruen{n}.example/", "snippet": "vegan"} for n in ("Eins", "Zwei", "Drei", "Vier")]
    web = web_for(many)
    res, v = run_find(settings, web, place_verify_max_nominatim=2)
    assert v.nominatim_calls == 2 and res.lookups >= 2 and res.verified == 0


def test_per_city_cap(settings):
    many = [{"title": f"Gruen{n} Haus | vegan", "url": f"https://gruen{n}.example/", "snippet": "vegan"} for n in ("Eins", "Zwei", "Drei", "Vier")]
    res, _ = run_find(settings, web_for(many), veg_web_max_per_city=2)
    assert res.candidates == 2


def test_skip_callback_drops_known_names(settings):
    web = web_for([KOPPS], {"Kopps": [osm_hit("Kopps")]})
    v, _ = mk(settings, web)
    res = asyncio.run(vc.find_web_veg(v, web, [("Berlin", "DE")], ["VEGETARIAN"], settings, OFF, 30.0, skip=lambda c, n: n == "kopps"))
    assert res.candidates == 0 and res.by_city["berlin"] == []


def test_veg_web_logs_counts_only(settings, caplog):
    caplog.set_level(logging.INFO)
    web = web_for([KOPPS], {"Kopps": [osm_hit("Kopps")]})
    run_find(settings, web)
    assert "veg_web cities=1 searches=2 candidates=1 lookups=1 verified=1" in caplog.text
    assert "Kopps" not in caplog.text and "Berlin" not in caplog.text


# ---- A11.8: the reason for zero web rows
def test_reason_no_own_site_results(settings):
    res, _ = run_find(settings, web_for([LISTICLE]))
    assert vc.web_veg_reason(res) is vc.VegWebReason.NO_OWN_SITE_RESULTS


def test_reason_no_map_match(settings):
    res, _ = run_find(settings, web_for([KOPPS]))
    assert vc.web_veg_reason(res) is vc.VegWebReason.NO_MAP_MATCH


def test_reason_search_unavailable(settings):
    class Down(SearchOsmWeb):
        async def search_results(self, query, *, site=None, max_results=8):
            return None

    res, _ = run_find(settings, Down({}, nominatim={"Berlin": BERLIN}))
    assert res.search_failed == res.searches == 2
    assert vc.web_veg_reason(res) is vc.VegWebReason.SEARCH_UNAVAILABLE


def test_reason_none_when_verified(settings):
    res, _ = run_find(settings, web_for([KOPPS], {"Kopps": [osm_hit("Kopps")]}))
    assert vc.web_veg_reason(res) is None


def test_reason_already_shown(settings):
    web = web_for([KOPPS], {"Kopps": [osm_hit("Kopps")]})
    v, _ = mk(settings, web)
    res = asyncio.run(vc.find_web_veg(v, web, [("Berlin", "DE")], ["VEGETARIAN"], settings, OFF, 30.0, skip=lambda c, n: True))
    assert vc.web_veg_reason(res) is vc.VegWebReason.ALREADY_SHOWN


def test_reason_no_time_and_failed():
    assert vc.web_veg_reason(vc.WebVegResult()) is vc.VegWebReason.NO_TIME
    assert vc.web_veg_reason(vc.WebVegResult(searches=1, failed=True)) is vc.VegWebReason.FAILED


# ------------------------------------------------------------------ A12.3


def test_queries_local_second_for_de_at_nl():
    assert vc.queries_for("Berlin", ["VEGETARIAN"], 2, "DE") == ["vegetarian restaurant Berlin", "vegetarisches Restaurant Berlin"]
    assert vc.queries_for("Wien", ["VEGETARIAN"], 2, "AT")[1] == "vegetarisches Restaurant Wien"
    assert vc.queries_for("Amsterdam", ["VEGETARIAN"], 2, "NL")[1] == "vegetarisch restaurant Amsterdam"
    assert vc.queries_for("Paris", ["VEGETARIAN"], 2, "FR") == ["vegetarian restaurant Paris", "vegan restaurant Paris"]
    assert vc.queries_for("Berlin", ["VEGAN"], 2, "DE") == ["vegan restaurant Berlin"]
    assert vc.queries_for("Berlin", ["VEGETARIAN"], 1, "DE") == ["vegetarian restaurant Berlin"]


def _cands(title, url, snippet="vegan", city="Berlin"):
    return vc.candidates_from_results([{"title": title, "url": url, "snippet": snippet}], city, OFF)


def test_brand_on_right_segment():
    (c,) = _cands("Veganes Restaurant Berlin | Kopps", "https://kopps-berlin.de/")
    assert c.name == "Kopps"


def test_diet_description_on_the_left_gives_way_to_the_host_brand():
    (c,) = _cands("Vegetarisches Restaurant München | Max Pett", "https://max-pett.example/", "vegetarisch", city="Munich")
    assert c.name == "Max Pett"
    assert _cands("Vegetarisches Restaurant München | Max Pett", "https://some-site.de/x", "vegetarisch", city="Munich")[0].name != "Max Pett"


def test_own_site_whose_host_label_is_the_brand():
    # the site is the brand on the right and the left segment is only a description: an own site, not a third party
    (c,) = _cands("Veganes Restaurant Berlin | Max Pett", "https://max-pett.de/")
    assert c.name == "Max Pett"


def test_right_segment_needs_own_host():
    assert _cands("Veganes Restaurant Berlin | Kopps", "https://www.some-blog.de/x") == []


def test_guide_hosts_blocked():
    for title, url in [
        ("Kopps - Berlin Restaurant - HappyCow", "https://www.happycow.net/reviews/kopps-123"),
        ("Kopps, Berlin - Restaurant Bewertungen", "https://www.tripadvisor.de/x"),
        ("Kopps - Berlin", "https://www.yelp.de/biz/kopps"),
        ("Kopps - Berlin", "https://www.thefork.de/restaurant/kopps"),
        ("Kopps - Berlin", "https://guide.michelin.com/de/kopps"),
        ("Kopps - Berlin", "https://www.reddit.com/r/berlin/kopps"),
    ]:
        assert _cands(title, url) == [], url
    assert vc.is_guide_host("www.tripadvisor.co.uk") and not vc.is_guide_host("kopps-berlin.de")


def test_third_party_brand_on_right():
    assert _cands("Kopps | visitBerlin", "https://www.visitberlin.de/de/kopps") == []


def test_german_listicle_rejected():
    assert _cands("Die 10 besten vegetarischen Restaurants in Berlin", "https://some-site.de/x", "vegetarisch") == []


def test_generic_left_without_brand():
    assert _cands("Vegetarisches Restaurant Berlin", "https://some-site.de/x", "vegetarisch") == []


def test_host_label():
    assert vc.host_label("www.kopps-berlin.de") == "kopps-berlin" and vc.host_label("x.co.uk") == "x"
    assert vc.host_label("localhost") == "localhost"


def test_reads_twenty_results_same_query_count(settings):
    seen = []

    class W(SearchOsmWeb):
        async def search_results(self, query, *, site=None, max_results=8):
            seen.append(max_results)
            return await super().search_results(query, site=site, max_results=max_results)

    web = W({"vegetarian restaurant Berlin": [KOPPS]}, nominatim={"Berlin": BERLIN, "Kopps": [osm_hit("Kopps")]})
    res, _ = run_find(settings, web)
    assert seen == [20, 20] and res.searches == 2
