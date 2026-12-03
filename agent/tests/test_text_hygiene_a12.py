"""A12.4a: foreign-script (CJK) characters in model text; kept only when the plan language is zh, ja or ko."""

from __future__ import annotations

import json
import urllib.parse

from app.config import Settings
from app.orchestration import synthesizer, tabs
from app.services.link_policy import load_official_domains

from .tabs_fixtures import make_brief, make_req

OFF = load_official_domains()


def test_clean_strips_cjk_unless_kept():
    assert synthesizer.clean_llm_text("Mun或 museum", 80) == "Mun museum"
    assert synthesizer.clean_llm_text("Mun或 museum", 80, keep_cjk=True) == "Mun或 museum"


def test_other_scripts_untouched():
    for t in ("مرحبا بكم في برلين اليوم", "Добро пожаловать в Берлин сегодня"):
        assert synthesizer.clean_llm_text(t, 80) == t


def test_cjk_output_languages():
    assert synthesizer.cjk_output("zh") and synthesizer.cjk_output("ja-JP") and synthesizer.cjk_output("KO")
    assert not synthesizer.cjk_output("en") and not synthesizer.cjk_output("ar")
    assert synthesizer.has_foreign_script("Mun或", False) and not synthesizer.has_foreign_script("Mun或", True)


def test_overview_text_strips_cjk():
    reply = json.dumps({"title": "Berlin或 trip", "summary": "A trip to Berlin或 with museums and long walks.",
                        "highlights": ["Museums in Berlin或 and parks"]})
    ov, why = synthesizer.overview_check(reply, "{}")
    assert ov is not None and why == "OK"
    blob = ov.title + ov.summary + " ".join(ov.highlights)
    assert "或" not in blob and "Berlin" in blob


# ------------------------------------------------------------------ tabs wiring


def _plan(lang):
    req = make_req(cities=("Berlin", "Munich"), nights=8)
    req.preferences.output_language = lang
    brief = make_brief(req)
    return req, brief, tabs.itinerary_plan(req, brief, Settings())


def _item_reply(place):
    return {"days": [{"day": 2, "theme": "Art", "items": [
        {"time": "AFTERNOON", "title": "Museum of Fine Arts", "place": place, "note": "A short visit."}]}],
        "transport_tips": []}


def test_itinerary_place_with_cjk_dropped():
    _req, _brief, plan = _plan("en")
    p = tabs.parse_itinerary_days(_item_reply("Mun或"), plan, OFF, allowed={2})
    (day,) = p.days.values()
    (item,) = day.items
    assert item.title == "Museum of Fine Arts" and item.place is None and not item.verify_links
    assert not any("%E6%88%96" in u for u in p.urls)


def test_itinerary_place_kept_for_zh():
    _req, _brief, plan = _plan("zh")
    p = tabs.parse_itinerary_days(_item_reply("Mun或"), plan, OFF, allowed={2})
    (day,) = p.days.values()
    assert day.items[0].place is not None and day.items[0].place.name == "Mun或"
    assert any("%E6%88%96" in urllib.parse.quote(u, safe="%/:?=&") or "%E6%88%96" in u for u in p.urls)


def test_dining_name_with_cjk_dropped(settings):
    from .tabs_fixtures import OFFICIAL, dining_json, idea
    from .test_tabs_dining import setup

    _, _, plan, base = setup(settings, named=True)
    res = tabs.validate_dining(
        dining_json([idea(title="Kaiser或 Kellner"), idea(title="Zum Goldenen Apfel", area="Mar或ais")]), plan, OFFICIAL, base
    )
    assert res.ok
    names = [r.name for r in res.section.restaurants if r.ai_generated]
    assert names == ["Zum Goldenen Apfel"]  # the CJK name is dropped; a CJK area becomes empty, the idea stays
    assert res.section.restaurants[0].neighborhood in (None, "")
    assert res.dropped == 1


def test_hotel_area_with_cjk_dropped(settings):
    from .tabs_fixtures import OFFICIAL, areas, hotels_json
    from .test_tabs_hotels import setup

    _, _, plan, base = setup(settings)
    res = tabs.validate_hotels(hotels_json([areas("Paris", "Le Marais", "Mitte或")]), plan, OFFICIAL, base)
    assert res.ok
    assert [r.name for r in res.section.city_stays[0].recommendations] == ["Stay around Le Marais"]


def test_hotel_named_area_with_cjk_blanked(settings):
    from .tabs_fixtures import OFFICIAL, hotels_json, named_hotels
    from .test_tabs_hotels import setup

    _, _, plan, base = setup(settings, named=True)
    city = named_hotels("Paris", "Hotel Fictif")
    city["hotels"][0]["area"] = "Mar或ais"
    res = tabs.validate_hotels(hotels_json([city]), plan, OFFICIAL, base)
    (rec,) = res.section.city_stays[0].recommendations
    assert rec.name == "Hotel Fictif" and not rec.neighborhood
