"""A9.3 / A9.5 / A9.6: wrong-city relocation, hotel price level, vegetarian dining order, chunk payload, theme check."""

from __future__ import annotations

import datetime as dt
import json

from app.config import Settings
from app.models.sections import (
    CityStay,
    DiningSection,
    HotelRecommendation,
    HotelSection,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    MenuDish,
    PlaceRef,
    PlaceVerification,
    Restaurant,
    RestaurantMenu,
    VerifyStatus,
)
from app.orchestration import places, tabs
from app.services.day_plan import DayInfo
from app.tools.place_verify import PlaceResult

from .conftest import SECRET
from .tabs_fixtures import OFFICIAL, make_brief, make_req

D0 = dt.date(2027, 6, 14)


def _res(key, status=VerifyStatus.VERIFIED, *, elsewhere=False, other=None, tags=None):
    return PlaceResult(key, PlaceVerification(status=status), elsewhere=elsewhere, other_city=other, tags=tags or {})


def _item(i, name, ai=True):
    return ItineraryItem(id=i, title=f"Visit {name}", place=PlaceRef(name=name), ai_generated=ai)


def _filler(day, city):
    return ItineraryItem(id=f"fb{day}", title=f"Things to do in {city}", place=PlaceRef(name=city))


def _days():
    cities = ["Berlin", "Berlin", "Berlin", "Munich", "Munich"]
    kinds = ["ARRIVAL", "FULL", "FULL", "TRANSFER", "FULL"]
    infos = [DayInfo(n, D0 + dt.timedelta(days=n - 1), c, k) for n, (c, k) in enumerate(zip(cities, kinds, strict=True), start=1)]
    days = [
        ItineraryDay(day_number=1, date=infos[0].date, city="Berlin", items=[_item("d1i1", "Tiergarten")]),
        ItineraryDay(day_number=2, date=infos[1].date, city="Berlin", items=[_item("d2i1", "Reichstag"), _filler(2, "Berlin")]),
        ItineraryDay(day_number=3, date=infos[2].date, city="Berlin", items=[_item("d3i1", "Pergamon"), _item("d3i2", "Spree"), _item("d3i3", "Gendarmenmarkt")]),
        ItineraryDay(day_number=4, date=infos[3].date, city="Munich", items=[_item("d4i1", "Viktualienmarkt")]),
        ItineraryDay(day_number=5, date=infos[4].date, city="Munich", items=[_item("d5i1", "Neues Museum")]),
    ]
    return ItinerarySection(days=days), infos


def test_neues_museum_munich_day_moved_to_berlin():
    sec, infos = _days()
    results = {"i:5:0": _res("i:5:0", elsewhere=True, other="Berlin")}
    urls: list[str] = []
    moved, dropped = tabs.relocate_wrong_city(sec, infos, results, OFFICIAL, urls)
    assert (moved, dropped) == (1, 0)
    berlin = {d.day_number: d for d in sec.days if d.city == "Berlin"}
    on_berlin = [d for d in berlin.values() if any(x.place and x.place.name == "Neues Museum" for x in d.items)]
    assert len(on_berlin) == 1 and on_berlin[0].day_number == 2  # fewest real places among FULL days with room
    items = on_berlin[0].items
    assert items.index(next(x for x in items if x.place.name == "Neues Museum")) < items.index(next(x for x in items if x.id == "fb2"))
    assert "Berlin" in next(x for x in items if x.place.name == "Neues Museum").place.map_link.url
    assert not any(x.place and x.place.name == "Neues Museum" for d in sec.days if d.city == "Munich" for x in d.items)
    munich_full = next(d for d in sec.days if d.day_number == 5)
    assert munich_full.items and all(x.id.startswith("fb") for x in munich_full.items)  # rule-filled


def test_wrong_city_dropped_when_no_room():
    sec, infos = _days()
    for d in sec.days:  # fill every Berlin FULL day
        if d.city == "Berlin" and d.day_number in (2, 3):
            while len(d.items) < tabs.MAX_DAY_ITEMS:
                d.items.append(_item(f"x{d.day_number}{len(d.items)}", f"Filler place {d.day_number}{len(d.items)}"))
    moved, dropped = tabs.relocate_wrong_city(sec, infos, {"i:5:0": _res("i:5:0", elsewhere=True, other="Berlin")}, OFFICIAL, [])
    assert (moved, dropped) == (0, 1)
    assert all(x.id.startswith("fb") for x in next(d for d in sec.days if d.day_number == 5).items)


def test_arrival_and_transfer_days_never_targets():
    sec, infos = _days()
    sec.days[1].items = [_item(f"y{i}", f"P{i}") for i in range(4)]
    sec.days[2].items = [_item(f"z{i}", f"Q{i}") for i in range(4)]
    moved, dropped = tabs.relocate_wrong_city(sec, infos, {"i:5:0": _res("i:5:0", elsewhere=True, other="Berlin")}, OFFICIAL, [])
    assert (moved, dropped) == (0, 1)  # the ARRIVAL day has room but is not a FULL day


def _hotels(*recs_per_stay):
    stays = []
    for city, recs in recs_per_stay:
        stays.append(CityStay(city=city, check_in=D0, check_out=D0 + dt.timedelta(days=3), nights=3, recommendations=list(recs)))
    return HotelSection(city_stays=stays)


def _rec(i, name, **kw):
    return HotelRecommendation(id=i, name=name, ai_generated=True, **kw)


def test_hotel_moved_to_other_stay_and_sacher_dropped():
    sec = _hotels(("Berlin", [_rec("a", "Hotel Aurora"), _rec("b", "Hotel Sacher")]), ("Munich", [_rec("c", "Hotel Isar")]))
    results = {"h:a": _res("h:a", elsewhere=True, other="Munich"), "h:b": _res("h:b", elsewhere=True)}
    moved, dropped = places.relocate_hotels(sec, results)
    assert (moved, dropped) == (1, 1)
    assert [r.name for r in sec.city_stays[0].recommendations] == []
    assert [r.name for r in sec.city_stays[1].recommendations] == ["Hotel Isar", "Hotel Aurora"]
    assert places.drop_elsewhere_hotels(_hotels(("Berlin", [_rec("b", "Hotel Sacher")])), {"h:b": _res("h:b", elsewhere=True)}) == 1


def test_area_wrong_city_dropped():
    sec = _hotels(("Berlin", [_rec("a", "Stay around Schwabing", neighborhood="Schwabing")]), ("Munich", []))
    moved, dropped = places.relocate_hotels(sec, {"h:a": _res("h:a", elsewhere=True, other="Munich")})
    assert (moved, dropped) == (0, 1) and not sec.city_stays[1].recommendations


def test_restaurant_moved_to_other_stay():
    r = Restaurant(id="ai_r1", name="Zur Letzten Instanz", city="Munich", ai_generated=True)
    gone = Restaurant(id="ai_r2", name="Cafe Nowhere", city="Munich", ai_generated=True)
    sec = DiningSection(restaurants=[r, gone])
    moved, dropped = places.relocate_restaurants(sec, {"r:ai_r1": _res("r:ai_r1", elsewhere=True, other="Berlin"), "r:ai_r2": _res("r:ai_r2", elsewhere=True)})
    assert (moved, dropped) == (1, 1) and [x.city for x in sec.restaurants] == ["Berlin"]
    assert "Berlin" in sec.restaurants[0].map_link.url


# ---- A9.5 price level
def _star_case(level, stars, **kw):
    sec = _hotels(("Berlin", [_rec("a", "Hotel Adlon Kempinski Berlin")]))
    res = {"h:a": _res("h:a", tags={"stars": stars})}
    n = places.drop_overtier_hotels(sec, res, level, kw.get("min_stars"), kw.get("max_stars"))
    return n, sec


def test_stars_5_dropped_at_mid():
    assert _star_case("MID", "5")[0] == 1


def test_stars_4_dropped_at_low():
    assert _star_case("LOW", "4S")[0] == 1 and _star_case("LOW", "3")[0] == 0


def test_stars_kept_at_high_and_mid_four():
    assert _star_case("HIGH", "5")[0] == 0 and _star_case("MID", "4")[0] == 0


def test_stars_kept_with_min_stars():
    assert _star_case("MID", "5", min_stars=4)[0] == 0


def test_max_stars_respected():
    assert _star_case("HIGH", "4", max_stars=3)[0] == 1 and _star_case("HIGH", "3", max_stars=3)[0] == 0


def test_stars_unparsable_kept():
    assert _star_case("MID", "luxury")[0] == 0 and _star_case("MID", "")[0] == 0


def test_stars_only_for_verified_hits():
    sec = _hotels(("Berlin", [_rec("a", "Hotel X")]))
    assert places.drop_overtier_hotels(sec, {"h:a": _res("h:a", VerifyStatus.NOT_FOUND, tags={"stars": "5"})}, "MID", None, None) == 0


def test_coverage_after_tier_drop():
    sec = _hotels(("Berlin", [_rec("a", "Hotel Adlon Kempinski Berlin")]))
    places.drop_overtier_hotels(sec, {"h:a": _res("h:a", tags={"stars": "5"})}, "MID", None, None)
    urls, warns = tabs.ensure_hotel_coverage(sec, OFFICIAL)
    assert len(sec.city_stays[0].recommendations) == 2 and warns and sec.city_stays[0].coverage_note


def test_hotels_area_mode_default():
    s = Settings(agent_hmac_secret=SECRET)
    req = make_req(cities=("Paris",))
    plan = tabs.hotels_plan(req, make_brief(req), s)
    assert plan.named is False and "areas" in json.dumps(tabs.schema_for(tabs.STEP_HOTELS, plan.named))
    raw = json.dumps({"cities": [{"stay": 1, "city": "Paris", "areas": [{"name": "Le Marais", "why": "central", "good_for": "walking"}]}]})
    res = tabs.validate_hotels(raw, plan, OFFICIAL)
    assert res.ok and all(r.name.startswith("Stay around") for st in res.section.city_stays for r in st.recommendations if r.ai_generated)


def test_hotels_named_needs_both_flags():
    req = make_req(cities=("Paris",))
    brief = make_brief(req)
    for named, flag, want in ((True, True, True), (True, False, False), (False, True, False)):
        s = Settings(agent_hmac_secret=SECRET, llm_allow_named_places=named, hotels_named=flag)
        assert tabs.hotels_plan(req, brief, s).named is want


def test_named_prompt_has_budget_level_rule():
    assert "mid-range hotels" in tabs._HOTELS_RULE_NAMED and "no luxury or 5-star" in tabs._HOTELS_RULE_NAMED


# ---- A9.6 restaurant order
def _vr(i, name, status=None, ev=None, osm=False, ai=True, menu=False, notes=None):
    v = PlaceVerification(status=status, diet_evidence=ev or []) if status else None
    m = RestaurantMenu(source={"url": "https://x.example/m"}, dishes=[MenuDish(name="Pasta", fits=["VEGETARIAN"], quote="Pasta")]) if menu else None
    return Restaurant(id=i, name=name, city="Berlin", ai_generated=ai and not osm, verification=v, menu=m, notes=notes)


def test_order_restaurants_verified_first():
    V = VerifyStatus
    rows = [
        _vr("search", "Find vegetarian restaurants in Berlin", ai=False, notes="Search link only: x"),
        _vr("ai_unv", "Kellerhof Vegetarian Restaurant", V.NOT_FOUND),
        _vr("ai_ver", "Cafe Verified", V.VERIFIED),
        _vr("ai_ev", "Cafe Evidence", V.VERIFIED, ev=["OSM: diet:vegetarian=yes"]),
        _vr("ai_menu", "Cafe Menu", V.VERIFIED, menu=True),
        _vr("osm_r2", "Yes Place", V.VERIFIED, ev=["OSM: diet:vegetarian=yes"], osm=True),
        _vr("osm_r1", "Only Place", V.VERIFIED, ev=["OSM: diet:vegetarian=only"], osm=True),
    ]
    sec = DiningSection(restaurants=rows)
    assert tabs.order_restaurants(sec, ["VEGETARIAN"]) is True
    assert [r.id for r in sec.restaurants] == ["osm_r1", "osm_r2", "ai_ev", "ai_menu", "ai_ver", "ai_unv", "search"]
    assert tabs.order_restaurants(sec, ["VEGETARIAN"]) is False  # idempotent


def test_unverified_ai_name_kept_flagged():
    sec = DiningSection(restaurants=[_vr("ai_unv", "Kellerhof Vegetarian Restaurant", VerifyStatus.NOT_FOUND), _vr("osm_r1", "Only", VerifyStatus.VERIFIED, ev=["OSM: diet:vegetarian=only"], osm=True)])
    tabs.order_restaurants(sec, [])
    assert [r.id for r in sec.restaurants] == ["osm_r1", "ai_unv"] and sec.restaurants[1].verification.status is VerifyStatus.NOT_FOUND


def test_dining_prompt_accepts_partly_vegetarian_places():
    assert "does not have to be fully vegetarian" in tabs._DINING_RULE_NAMED
    assert "does not have to be fully vegetarian" in tabs._load_prompt("dining_ai.md")


# ---- chunk payload and garden theme
def _plan(settings, tags=None, cities=("Berlin", "Munich")):
    req = make_req(cities=cities, nights=8)
    plan = tabs.itinerary_plan(req, make_brief(req), settings)
    if tags is not None:
        plan.interest_tags = list(tags)
    return plan


def test_chunk_payload_other_stays(settings):
    plan = _plan(settings)
    first_city = plan.days[0].city
    days = [d.day for d in plan.days if d.city == first_city][:2]
    p = tabs.itinerary_chunk_payload(plan, days)
    other = {d.city for d in plan.days} - {first_city}
    assert set(p["other_stays"]) == other
    solo = _plan(settings, cities=("Berlin",))
    assert "other_stays" not in tabs.itinerary_chunk_payload(solo, [1, 2])
    assert "other_stays" in tabs._load_prompt("itinerary_chunk_ai.md") or "other_stays" in tabs.build_itinerary_chunk_prompt(plan, days)[0]


def _themed(day, theme):
    e = {"day": day, "theme": theme, "items": [{"time": "MORNING", "title": "Walk", "place": f"Place {day}", "note": "x"}]}
    return json.dumps({"days": [e]})


def test_garden_theme_removed_without_tag(settings):
    plan = _plan(settings, tags=["museums"])
    out = tabs.parse_itinerary_days(_themed(2, "Food & Gardens"), plan, OFFICIAL)
    assert out.days[2].theme is None and out.dropped_themes == 1
    assert tabs.parse_itinerary_days(_themed(2, "Museums and food"), plan, OFFICIAL).days[2].theme == "Museums and food"


def test_garden_theme_kept_with_flowers_gardens(settings):
    plan = _plan(settings, tags=["flowers_gardens"])
    out = tabs.parse_itinerary_days(_themed(2, "Culture & Gardens"), plan, OFFICIAL)
    assert out.days[2].theme == "Culture & Gardens" and out.dropped_themes == 0
