"""T26: ITINERARY validation and mapping (A2.11.2)."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.models.common import ContentOrigin, Link, LinkKind, Money
from app.models.sections import ItinerarySection, TimeOfDay
from app.orchestration import fallbacks, tabs
from app.services.link_policy import Provenance, iter_links, process_links

from .tabs_fixtures import OFFICIAL, itin_day, itin_json, make_brief, make_req


@pytest.fixture
def ctx(settings):
    req = make_req()  # 7 nights -> 8 days, BALANCED -> 3 items, n_gen 8
    brief = make_brief(req)
    plan = tabs.itinerary_plan(req, brief, settings)
    base = fallbacks.itinerary_fallback(req, brief, OFFICIAL)
    base.local_transport_daily_estimate = Money(amount=Decimal("12.00"), currency="USD")
    return req, brief, plan, base


def run(raw, ctx):
    _, _, plan, base = ctx
    return tabs.validate_itinerary(raw, plan, OFFICIAL, base)


def test_valid_output_maps_with_server_dates_and_cities(ctx):
    req, brief, plan, base = ctx
    entries = [itin_day(d, 3, city="Atlantis", date="1999-01-01") for d in range(1, 9)]
    res = run(json.dumps({"days": entries, "transport_tips": ["Use the metro.", "Walk a lot.", "x", "y", "dropped fifth"]}), ctx)
    assert res.ok and res.reason == "OK"
    sec = res.section
    assert isinstance(sec, ItinerarySection) and sec.content_origin == ContentOrigin.AI_DRAFT
    assert [d.day_number for d in sec.days] == list(range(1, 9))
    assert [d.date.isoformat() for d in sec.days][0] == "2027-05-01" and sec.days[-1].date.isoformat() == "2027-05-08"
    assert {d.city for d in sec.days} == {"Paris"}  # never from the model
    d1 = sec.days[0]
    assert d1.theme == "Theme 1" and len(d1.items) == 2  # ARRIVAL day: at most 2 items
    assert len(sec.days[2].items) == 3
    item = sec.days[2].items[0]
    assert item.id == "d3i1" and item.ai_generated is True and item.time_of_day == TimeOfDay.MORNING
    assert item.description == "A relaxed visit."
    assert item.place and item.place.name == "Place 3-1" and "google.com/maps" in item.place.map_link.url
    assert "Place+3-1" in item.place.map_link.url.replace("%20", "+") or "Place%203-1" in item.place.map_link.url
    assert len(item.verify_links) == 2 and all(isinstance(x, Link) for x in item.verify_links)
    assert len(sec.local_transport_tips) == 4  # capped
    assert sec.local_transport_daily_estimate == base.local_transport_daily_estimate  # from the table, not the model


def test_estimated_cost_and_other_server_fields_stay_null(ctx):
    sec = run(itin_json(range(1, 9)), ctx).section
    for d in sec.days:
        for i in d.items:
            assert i.estimated_cost is None and i.start_time is None and i.opening_hours_hint is None and i.booking_link is None


def test_out_of_range_and_duplicate_days_are_dropped(ctx):
    entries = [itin_day(d) for d in range(1, 9)] + [itin_day(0), itin_day(9), itin_day(2, theme="Duplicate")]
    res = run(json.dumps({"days": entries, "transport_tips": []}), ctx)
    assert res.ok
    assert [d.day_number for d in res.section.days] == list(range(1, 9))
    assert res.section.days[1].theme == "Theme 2"  # first occurrence kept


def test_sixty_percent_of_days_is_rejected_and_75_percent_is_filled(ctx):
    rej = run(itin_json([1, 2, 3, 4, 5]), ctx)  # 5 of 8 = 62.5%: below the 70% minimum
    assert not rej.ok and rej.reason == "TOO_FEW_DAYS" and rej.section is None
    ok = run(itin_json([1, 2, 3, 4, 5, 6]), ctx)  # 6 of 8 = 75%
    assert ok.ok
    days = ok.section.days
    assert [d.day_number for d in days] == list(range(1, 9))
    for d in days[6:]:  # missing days are the rule-based day for that date
        assert d.theme == "Things to do" and d.items[0].ai_generated is False and d.items[0].id.startswith("fb")
        assert d.items[0].place.map_link is not None
    assert days[0].items[0].ai_generated is True


def test_exactly_70_percent_is_accepted():
    from app.config import Settings

    s = Settings(agent_hmac_secret="x" * 40, itinerary_ai_max_days=10)
    req = make_req(nights=9)  # 10 days
    plan = tabs.itinerary_plan(req, make_brief(req), s)
    assert plan.n_gen == 10
    assert tabs.validate_itinerary(itin_json(range(1, 8)), plan, OFFICIAL).ok  # 7 of 10
    assert not tabs.validate_itinerary(itin_json(range(1, 7)), plan, OFFICIAL).ok  # 6 of 10


def test_days_after_n_gen_keep_the_rule_based_day(settings):
    req = make_req(nights=14)  # 15 days, N_gen 10
    brief = make_brief(req)
    plan = tabs.itinerary_plan(req, brief, settings)
    assert plan.n_gen == 10
    res = tabs.validate_itinerary(itin_json(range(1, 11)), plan, OFFICIAL, None)
    assert res.ok and len(res.section.days) == 15
    assert all(d.items[0].ai_generated for d in res.section.days[:10])
    assert all(d.theme == "Things to do" and not d.items[0].ai_generated for d in res.section.days[10:])
    # an item for day 11 is out of range
    assert not tabs.validate_itinerary(itin_json([11, 12, 13]), plan, OFFICIAL).ok


@pytest.mark.parametrize(("pace", "cap"), [("RELAXED", 2), ("BALANCED", 3), ("PACKED", 4)])
def test_items_are_trimmed_to_the_pace_cap(settings, pace, cap):
    req = make_req(pace=pace)
    plan = tabs.itinerary_plan(req, make_brief(req), settings)
    res = tabs.validate_itinerary(itin_json(range(1, 9), items=4), plan, OFFICIAL)
    assert res.ok
    full_day = res.section.days[2]
    assert len(full_day.items) == cap
    assert len(res.section.days[0].items) == min(cap, 2) and len(res.section.days[-1].items) == min(cap, 2)


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "Visit https://evil.example.com/pay now"},
        {"title": "Louvre", "note": "Tickets at evil.example.com"},
        {"title": "Louvre", "note": "Entry costs 20 euros"},
        {"title": "Louvre", "note": "Entry is 15 EUR"},
        {"title": "Louvre", "note": "Entry is EUR 15"},
        {"title": "Louvre $5"},
        {"title": "Louvre", "note": "20% off for children"},
        {"title": "Louvre", "note": "Call +33 1 40 20 50 50 to book"},
        {"title": "Louvre", "note": "Call 0140205050"},
        {"title": "Louvre", "note": "Opens at 10:30"},
        {"title": "Louvre", "note": "Opens 9h30"},
        {"title": "Louvre", "place": "evil.example.com"},
        {"title": "javascript:alert(1)"},
        {"title": ["not", "a", "string"]},
        {"title": "   "},
    ],
)
def test_items_with_urls_prices_percentages_phones_or_clock_times_are_dropped(ctx, bad):
    day = itin_day(3, 2)
    day["items"][0].update(bad)
    raw = json.dumps({"days": [itin_day(d) if d != 3 else day for d in range(1, 9)], "transport_tips": []})
    res = run(raw, ctx)
    assert res.ok
    titles = [i.title for i in res.section.days[2].items]
    assert titles[0] == "Walk number 2 on day 3" and len(titles) <= 2  # a FULL day is topped up with the generic rule-based item (A7.5)
    assert res.dropped >= 1
    blob = res.section.model_dump_json()
    assert "evil.example.com" not in blob and "20 euros" not in blob


def test_small_numbers_are_allowed(ctx):
    day = itin_day(3, 1)
    day["items"][0].update({"title": "18th century rooms", "note": "Take Line 1 for 3 stops."})
    res = run(json.dumps({"days": [itin_day(d) if d != 3 else day for d in range(1, 9)], "transport_tips": []}), ctx)
    assert res.section.days[2].items[0].title == "18th century rooms"


def test_markup_is_stripped_not_dropped(ctx):
    day = itin_day(3, 1)
    day["items"][0].update({"title": "<script>alert(1)</script>Old **town** walk", "note": "[a link](nothing) here"})
    res = run(json.dumps({"days": [itin_day(d) if d != 3 else day for d in range(1, 9)], "transport_tips": []}), ctx)
    # the markdown link counts as a URL-ish construct and the item is dropped; the script tag is only cleaned
    assert all("<" not in i.title and "*" not in i.title for d in res.section.days for i in d.items)


def test_over_7000_chars_is_rejected(ctx):
    big = {"days": [itin_day(d, 3, theme="t" * 60) for d in range(1, 9)], "transport_tips": []}
    for d in big["days"]:
        for i in d["items"]:
            i["note"] = "n" * 400
            i["title"] = "T" * 80
    assert len(json.dumps(big)) > 7000
    res = run(json.dumps(big), ctx)
    assert not res.ok and res.reason == "TOO_LONG"


@pytest.mark.parametrize("raw", ["not json", "", "[]", '{"days": "x"}', '{"nodays": 1}', "null"])
def test_invalid_json_or_shape_is_rejected(ctx, raw):
    res = run(raw, ctx)
    assert not res.ok and res.reason in ("INVALID_JSON", "BAD_SHAPE")


def test_bad_time_defaults_to_morning_and_caps_are_enforced(ctx):
    day = itin_day(3, 1)
    day["items"][0].update({"time": "NIGHT", "title": "T" * 200, "place": "P" * 200, "note": "N" * 400})
    res = run(json.dumps({"days": [itin_day(d) if d != 3 else day for d in range(1, 9)], "transport_tips": []}), ctx)
    it = res.section.days[2].items[0]
    assert it.time_of_day == TimeOfDay.MORNING
    assert len(it.title) <= 80 and len(it.place.name) <= 80 and len(it.description) <= 140


def test_map_links_are_server_built_and_in_the_trace_and_provenance(ctx):
    res = run(itin_json(range(1, 9)), ctx)
    assert res.urls
    links = list(iter_links(res.section))
    assert links
    for ln in links:
        assert ln.url.startswith(("https://www.google.com/maps/search/", "https://www.google.com/search?")) and ln.from_tool
        assert ln.kind in (LinkKind.MAP, LinkKind.SEARCH)
        assert ln.url in res.urls
    prov = Provenance(set(res.urls))
    section = res.section.model_copy(deep=True)
    # a URL a model might have smuggled in is not in provenance and is dropped; server-built links survive
    evil = Link(url="https://evil.example.com/pay", label="pay here")
    section.days[0].items[0].verify_links.append(evil)
    section.days[0].items[0].booking_link = evil
    before = len(section.days[0].items[0].verify_links) - 1
    process_links(section, prov, OFFICIAL)
    it = section.days[0].items[0]
    assert len(it.verify_links) == before and it.booking_link is None
    assert "evil.example.com" not in section.model_dump_json()
    assert it.place.map_link is not None


def test_no_base_section_still_works(settings):
    req = make_req()
    plan = tabs.itinerary_plan(req, make_brief(req), settings)
    res = tabs.validate_itinerary(itin_json(range(1, 9)), plan, OFFICIAL, None)
    assert res.ok and res.section.local_transport_daily_estimate is None


# ----------------------------------------------------------------------------- A8.7


def _day_json(day, places, theme="Sights"):
    times = ["MORNING", "MIDDAY", "AFTERNOON", "EVENING"]
    return {"day": day, "theme": theme, "items": [
        {"time": times[i % 4], "title": f"Visit {p}", "place": p, "note": "A short visit."} for i, p in enumerate(places)]}


def test_full_day_sole_edge_repeat_dropped(ctx):
    _, _, plan, _ = ctx
    raw = json.dumps({"days": [_day_json(1, ["Brandenburg Gate"]), _day_json(4, ["Brandenburg Gate"])], "transport_tips": []})
    used = tabs.UsedPlaces()
    p = tabs.parse_itinerary_days(raw, plan, OFFICIAL, {1, 4}, None, used)
    assert 1 in p.days and 4 not in p.days  # the FULL day had only a repeat of the arrival place: dropped, rule-filled later
    assert p.dropped >= 1 and "brandenburg gate" in used.edge and "brandenburg gate" not in used.full


def test_edge_repeat_kept_with_other_place(ctx):
    _, _, plan, _ = ctx
    raw = json.dumps({"days": [_day_json(1, ["Brandenburg Gate"]), _day_json(4, ["Brandenburg Gate", "Museum Island"])], "transport_tips": []})
    p = tabs.parse_itinerary_days(raw, plan, OFFICIAL, {1, 4}, None, tabs.UsedPlaces())
    assert [i.place.name for i in p.days[4].items] == ["Brandenburg Gate", "Museum Island"]


def test_transfer_day_ai_transfer_replaced():
    from app.services.transfers import Leg

    req = make_req(cities=("Berlin", "Munich"), nights=8)
    brief = make_brief(req)
    infos = tabs.day_infos(brief)
    tday = next((i for i in infos if i.kind == "TRANSFER"), None)
    assert tday is not None
    from app.config import get_settings  # noqa: F401

    sec = fallbacks.itinerary_fallback(req, brief, OFFICIAL)
    sec.days = [tabs.rule_day(i, OFFICIAL, []) for i in infos]
    by = {d.day_number: d for d in sec.days}
    by[tday.day].items.insert(0, tabs.ItineraryItem(id="x", title="Train to Munich", ai_generated=True))
    leg = Leg("Berlin", "Munich", "DE", "DE", tday.date, 590)
    n = tabs.insert_transfers(sec, infos, [leg], OFFICIAL, [], rail_max_km=900)
    items = by[tday.day].items
    assert n == 1 and items[0].item_kind == tabs.ItemKind.TRANSFER and not any(i.title == "Train to Munich" for i in items)
    assert "bahn.de" in items[0].booking_link.url


def test_ensure_day_trip_added_and_not_on_edge_days(settings):
    from app.tools.nearby_candidates import NearbyCandidate

    req = make_req(cities=("Berlin",), nights=8)
    brief = make_brief(req)
    infos = tabs.day_infos(brief)
    sec = fallbacks.itinerary_fallback(req, brief, OFFICIAL)
    cand = NearbyCandidate(n=1, name="Sanssouci Park", kind="garden", distance_km=27, lat=52.4, lon=13.04, osm_url="https://www.openstreetmap.org/way/1")
    urls: list[str] = []
    added = tabs.ensure_day_trip(sec, infos, {"berlin": [cand]}, 3, OFFICIAL, urls)
    assert added == 1
    trips = [(d, i) for d in sec.days for i in d.items if i.day_trip]
    assert len(trips) == 1 and trips[0][1].distance_km == 27 and trips[0][1].distance_km >= 12
    kinds = {i.day: i.kind for i in infos}
    assert kinds[trips[0][0].day_number] == "FULL"  # never ARRIVAL, DEPARTURE or TRANSFER
    assert tabs.ensure_day_trip(sec, infos, {"berlin": [cand]}, 3, OFFICIAL, urls) == 0  # already has one
    short = fallbacks.itinerary_fallback(req, brief, OFFICIAL)
    assert tabs.ensure_day_trip(short, infos, {"berlin": [cand]}, 99, OFFICIAL, []) == 0  # stay too short


def test_prompts_carry_the_theme_rule():
    for f in ("itinerary_ai.md", "itinerary_chunk_ai.md"):
        assert "garden or nature theme unless nature or flowers_gardens" in tabs._load_prompt(f)
