"""T26: HOTELS validation and mapping (A2.11.2: areas by default setting off, named hotels by user decision)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest

from app.models.common import ContentOrigin
from app.models.sections import HotelRecommendation
from app.orchestration import fallbacks, tabs
from app.services.budget import BudgetCalculator
from app.services.link_policy import iter_links

from .tabs_fixtures import OFFICIAL, areas, hotels_json, make_brief, make_req, named_hotels
from .test_budget import FakeFx


def setup(settings, *, named=False, cities=("Paris",), nights=7, **kw):
    s = settings.model_copy(update={"llm_allow_named_places": named, "hotels_named": named})  # A9.5: both flags
    req = make_req(cities=cities, nights=nights, **kw)
    brief = make_brief(req)
    return req, brief, tabs.hotels_plan(req, brief, s), fallbacks.hotels_fallback(req, brief, OFFICIAL)


def run(raw, plan, base):
    return tabs.validate_hotels(raw, plan, OFFICIAL, base)


def test_areas_map_to_recommendations_without_prices(settings):
    req, brief, plan, base = setup(settings)
    res = run(hotels_json([areas("Paris", "Le Marais", "Latin Quarter")]), plan, base)
    assert res.ok
    sec = res.section
    assert sec.content_origin == ContentOrigin.AI_DRAFT
    stay = sec.city_stays[0]
    ai = stay.recommendations
    assert [r.name for r in ai] == ["Stay around Le Marais", "Stay around Latin Quarter"]
    r = ai[0]
    assert r.id == "ai_h1" and ai[1].id == "ai_h2" and r.ai_generated is True
    assert r.neighborhood == "Le Marais" and r.why == "Quiet and central around Le Marais. Good for: families."
    assert r.price_per_night is None and r.total_price is None and r.rating is None and r.stars is None
    assert r.type is None and r.within_budget is None and r.amenities == []
    assert stay.search_links == base.city_stays[0].search_links  # unchanged


def test_links_are_server_built_with_the_stay_dates_party_and_stars(settings):
    req, brief, plan, base = setup(settings)
    res = run(hotels_json([areas("Paris", "Le Marais")]), plan, base)
    r = res.section.city_stays[0].recommendations[0]
    assert len(r.links) == 1
    b = r.links[0]
    q = parse_qs(urlsplit(b.url).query)
    assert urlsplit(b.url).hostname.endswith("booking.com")
    assert q["ss"] == ["Le Marais, Paris, France"]
    assert q["checkin"] == ["2027-05-01"] and q["checkout"] == ["2027-05-08"]
    assert q["group_adults"] == ["1"] or q["group_adults"] == ["2"]
    assert q["no_rooms"] == ["1"] and "selected_currency" in q
    assert r.map_link is not None and "google.com/maps/search" in r.map_link.url and "Le%20Marais%20Paris" in r.map_link.url
    assert b.url in res.urls and r.map_link.url in res.urls and b.from_tool
    assert r.verify_links == []  # areas are not named businesses


def test_at_most_three_areas_per_city_and_cap_of_four_stays(settings):
    req, brief, plan, base = setup(settings)
    base.city_stays[0].recommendations = [HotelRecommendation(name=f"old{i}") for i in range(3)]
    res = run(hotels_json([areas("Paris", "A one", "B two", "C three", "D four", "E five")]), plan, base)
    recs = res.section.city_stays[0].recommendations
    assert [r.name for r in recs[:3]] == ["Stay around A one", "Stay around B two", "Stay around C three"]
    assert len(recs) == 4  # cap 4: AI first, then the existing ones


def test_names_must_be_unique_not_the_city_and_cities_must_match(settings):
    _, _, plan, base = setup(settings)
    res = run(hotels_json([areas("Paris", "Paris", "le marais", "Le Marais", "Montmartre")]), plan, base)
    assert [r.name for r in res.section.city_stays[0].recommendations] == ["Stay around le marais", "Stay around Montmartre"]
    assert run(hotels_json([areas("Atlantis", "Somewhere")]), plan, base).reason == "NO_ITEMS"
    res2 = run(hotels_json([areas("PARIS", "Bastille")]), plan, base)  # case-insensitive city match
    assert res2.ok


@pytest.mark.parametrize(
    "bad",
    [
        {"why": "Rooms from 90 EUR a night"},
        {"why": "See https://evil.example.com"},
        {"why": "Rated 90% by guests"},
        {"name": "evil.example.com"},
        {"good_for": "call 0140205050"},
    ],
)
def test_entries_with_urls_prices_or_percentages_are_dropped(settings, bad):
    _, _, plan, base = setup(settings)
    entry = areas("Paris", "Bastille", "Montmartre")
    entry["areas"][0].update(bad)
    res = run(hotels_json([entry]), plan, base)
    assert res.ok and [r.name for r in res.section.city_stays[0].recommendations] == ["Stay around Montmartre"]
    assert "evil.example.com" not in res.section.model_dump_json()


def test_second_city_untouched_when_the_model_skips_it(settings):
    _, _, plan, base = setup(settings, cities=("Paris", "Nice"))
    res = run(hotels_json([areas("Nice", "Old Town")]), plan, base)
    paris, nice = res.section.city_stays
    assert paris.city == "Paris" and paris.recommendations == []
    assert nice.recommendations[0].name == "Stay around Old Town"
    assert len(res.section.city_stays) == 2


@pytest.mark.parametrize("raw", ["", "nope", "[]", '{"cities": "x"}', '{"x": 1}'])
def test_invalid_json_or_shape_is_rejected(settings, raw):
    _, _, plan, base = setup(settings)
    res = run(raw, plan, base)
    assert not res.ok and res.reason in ("INVALID_JSON", "BAD_SHAPE")


def test_named_hotels_are_labelled_with_server_verify_links(settings):
    _, _, plan, base = setup(settings, named=True)
    res = run(hotels_json([named_hotels("Paris", "Hotel Fictif", "Paris")]), plan, base)  # "Paris" alone is dropped
    recs = res.section.city_stays[0].recommendations
    assert [r.name for r in recs] == ["Hotel Fictif"]
    r = recs[0]
    assert r.ai_generated and r.neighborhood == "Marais" and r.price_per_night is None and r.total_price is None
    assert len(r.verify_links) == 2
    maps, web = r.verify_links
    assert "google.com/maps/search" in maps.url and "Hotel%20Fictif%20Paris" in maps.url
    assert web.url.startswith("https://www.google.com/search?q=") and "Hotel%20Fictif%20Paris" in web.url
    q = parse_qs(urlsplit(r.links[0].url).query)
    assert q["ss"] == ["Hotel Fictif, Paris, France"] and q["checkin"] == ["2027-05-01"]
    assert all(v.url in res.urls for v in r.verify_links)
    assert {ln.url for ln in iter_links(res.section) if ln.from_tool} >= set(res.urls)


async def test_budget_still_uses_the_cost_table_for_ai_stays(settings):
    req, brief, plan, base = setup(settings, named=True)
    res = run(hotels_json([named_hotels("Paris", "Hotel Fictif")]), plan, base)
    budget = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, hotels=res.section)
    acc = [ln for ln in budget.lines if ln.category.value == "ACCOMMODATION"]
    assert acc and all(ln.estimate_kind.value == "COST_TABLE" for ln in acc)  # AI entries never carry a price
    assert "Hotel Fictif" not in " ".join(ln.description for ln in acc)


# ----------------------------------------------------------------------------- A8.5


def _two_city(settings):
    from .tabs_fixtures import make_brief, make_req

    req = make_req(cities=("Berlin", "Munich"), nights=8)
    brief = make_brief(req)
    s = settings.model_copy(update={"llm_allow_named_places": True})
    return req, brief, tabs.hotels_plan(req, brief, s), fallbacks.hotels_fallback(req, brief, OFFICIAL)


def test_munchen_maps_to_munich(settings):
    from .tabs_fixtures import hotels_json, named_hotels

    _, brief, plan, base = _two_city(settings)
    munich = next(s.city for s in plan.stays if s.city == "Munich")
    raw = hotels_json([named_hotels("München", "Hotel Beispiel Eins")])
    res = tabs.validate_hotels(raw, plan, OFFICIAL, base)
    assert res.ok
    stay = next(s for s in res.section.city_stays if s.city == munich)
    assert [r.name for r in stay.recommendations] == ["Hotel Beispiel Eins"]  # the DE alias table maps it


def test_stay_index_wins(settings):
    from .tabs_fixtures import hotels_json, named_hotels

    _, _, plan, base = _two_city(settings)
    entry = named_hotels("Totally Wrong Spelling", "Hotel Beispiel Zwei")
    entry["stay"] = 2
    res = tabs.validate_hotels(hotels_json([entry]), plan, OFFICIAL, base)
    assert res.ok and [r.name for r in next(s for s in res.section.city_stays if s.city == plan.stays[1].city).recommendations] == ["Hotel Beispiel Zwei"]


def test_prefix_match(settings):
    from .tabs_fixtures import hotels_json, named_hotels

    _, _, plan, base = _two_city(settings)
    res = tabs.validate_hotels(hotels_json([named_hotels("Munich, Germany", "Hotel Beispiel Drei")]), plan, OFFICIAL, base)
    assert res.ok and res.kept == 1


def test_uncovered_stay_gets_areas_and_note(settings):
    from .tabs_fixtures import hotels_json, named_hotels

    _, _, plan, base = _two_city(settings)
    res = tabs.validate_hotels(hotels_json([named_hotels("Berlin", "Hotel Beispiel Vier")]), plan, OFFICIAL, base)
    sec = res.section
    urls, warns = tabs.ensure_hotel_coverage(sec, OFFICIAL)
    munich = next(s for s in sec.city_stays if s.city == "Munich")
    assert [r.name for r in munich.recommendations] == ["City centre", "Near the main railway station"]
    assert all(not r.ai_generated and r.map_link is not None for r in munich.recommendations) and munich.coverage_note
    assert [w.code for w in warns] == [tabs.CODE_HOTELS_UNCOVERED] and len(urls) == 2
    berlin = next(s for s in sec.city_stays if s.city == "Berlin")
    assert berlin.coverage_note is None
    assert tabs.ensure_hotel_coverage(sec, OFFICIAL) == ([], [])  # idempotent


def test_rejected_tab_still_covers_every_stay(settings):
    _, _, plan, base = _two_city(settings)
    urls, warns = tabs.ensure_hotel_coverage(base, OFFICIAL)
    assert len(warns) == 2 and all(s.recommendations and s.coverage_note for s in base.city_stays)


def test_prompt_lists_stay_numbers_and_schema_requires_them(settings):
    _, _, plan, _ = _two_city(settings)
    assert [s["stay"] for s in plan.payload()["stays"]] == [1, 2]
    assert "stay" in tabs.hotels_schema(True)["properties"]["cities"]["items"]["required"]


def test_unmatched_cities_logged_as_a_count_only(settings, caplog):
    import logging

    from .tabs_fixtures import hotels_json, named_hotels

    _, _, plan, base = _two_city(settings)
    with caplog.at_level(logging.INFO, logger="app.orchestration.tabs"):
        tabs.validate_hotels(hotels_json([named_hotels("Berlin", "Hotel Beispiel Fuenf"), named_hotels("Atlantis", "Hotel Nirgendwo")]), plan, OFFICIAL, base)
    msgs = [r.getMessage() for r in caplog.records if "hotels_city_unmatched" in r.getMessage()]
    assert msgs == ["hotels_city_unmatched n=1"] and "Atlantis" not in caplog.text and "Nirgendwo" not in caplog.text
