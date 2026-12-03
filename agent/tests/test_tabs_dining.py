"""T26: DINING validation, diet check and mapping (A2.11.2, user decision: named places allowed and labelled)."""

from __future__ import annotations

import json

import pytest

from app.models.common import Confidence, ContentOrigin
from app.models.sections import PlaceSource, PriceLevel
from app.orchestration import fallbacks, tabs

from .tabs_fixtures import OFFICIAL, SENTINELS, dining_json, idea, make_brief, make_req


def setup(settings, *, tags=("VEGETARIAN",), named=False, cities=("Paris",), allergies=True, language="en", nights=7):
    s = settings.model_copy(update={"llm_allow_named_places": named})
    req = make_req(tags=tags, cities=cities, allergies=allergies, language=language, nights=nights)
    brief = make_brief(req)
    return req, brief, tabs.dining_plan(req, brief, s), fallbacks.dining_fallback(req, brief, OFFICIAL)


def run(raw, plan, base):
    return tabs.validate_dining(raw, plan, OFFICIAL, base)


def good(n=2):
    return [idea(title=f"Vegetarian bistros {i}") for i in range(n)]


# ------------------------------------------------------------------ diet check


def test_vegetarian_drops_meat_and_keeps_vegetarian_kebab(settings):
    _, _, plan, base = setup(settings)
    ideas = [
        idea(title="Duck confit restaurants"),
        idea(title="Poulet rotisserie spots"),
        idea(title="Vegetarian kebab spots"),
        idea(title="Falafel places", dishes=["falafel", "hummus"]),
    ]
    res = run(dining_json(ideas), plan, base)
    assert res.ok
    names = [r.name for r in res.section.restaurants if r.ai_generated]
    assert names == ["Vegetarian kebab spots", "Falafel places"]
    assert res.dropped == 2


@pytest.mark.parametrize(
    ("tags", "bad_title", "good_title"),
    [
        (("VEGAN",), "Cheese crepe spots", "Fruit crepe spots"),
        (("HALAL",), "Wine bar places", "Mezze restaurants"),
        (("VEGETARIAN",), "Fish and chips spots", "Bean stew places"),
        (("PESCATARIAN",), "Beef burger spots", "Grilled fish restaurants"),
        (("KOSHER",), "Pork ribs restaurants", "Falafel stalls"),
        (("GLUTEN_FREE",), "Pasta spots", "Rice bowl places"),
        (("NUT_FREE",), "Almond pastry spots", "Fruit stalls"),
        (("VEGETARIAN",), "Escargot places", "Salad bars places"),
        (("VEGAN",), "Honey cake bakeries", "Fruit bakeries"),
    ],
)
def test_other_diets_drop_their_violations(settings, tags, bad_title, good_title):
    _, _, plan, base = setup(settings, tags=tags)
    ideas = [idea(title=bad_title), idea(title=good_title), idea(title=good_title + " two"), idea(title=good_title + " three")]
    res = run(dining_json(ideas), plan, base)
    assert res.ok, res.reason
    names = [r.name for r in res.section.restaurants if r.ai_generated]
    assert bad_title not in names and good_title in names


def test_violation_in_dishes_or_note_or_cuisine_counts(settings):
    _, _, plan, base = setup(settings)
    ideas = [
        idea(title="Bistros one", dishes=["salad", "chicken"]),
        idea(title="Bistros two", note="Famous for its lamb"),
        idea(title="Bistros three", cuisine="Seafood"),
        idea(title="Bistros four"),
        idea(title="Bistros five"),
        idea(title="Bistros six"),
    ]
    res = run(dining_json(ideas), plan, base)
    # only 4 per city are considered (ideas_per_city): the first three violate -> 3 of 4 > 50% -> rejected
    assert not res.ok and res.reason == "DIET_VIOLATION"


def test_more_than_half_violations_rejects_the_tab(settings):
    _, _, plan, base = setup(settings)
    ideas = [idea(title="Duck restaurants"), idea(title="Beef places"), idea(title="Lamb spots"), idea(title="Vegetarian cafes")]
    res = run(dining_json(ideas), plan, base)
    assert not res.ok and res.reason == "DIET_VIOLATION" and res.section is None


def test_exactly_half_violations_is_accepted(settings):
    _, _, plan, base = setup(settings)
    ideas = [idea(title="Duck restaurants"), idea(title="Beef places"), idea(title="Vegetarian cafes"), idea(title="Salad bars places")]
    assert run(dining_json(ideas), plan, base).ok


def test_all_ideas_violating_or_none_left_is_rejected(settings):
    _, _, plan, base = setup(settings)
    assert run(dining_json([]), plan, base).reason == "NO_ITEMS"
    assert run(dining_json([idea(title="Unknown City spots", city="Atlantis")]), plan, base).reason == "NO_ITEMS"


@pytest.mark.parametrize(
    ("tags", "text", "violates"),
    [
        (["VEGETARIAN"], "vegetarian kebab", False),
        (["VEGETARIAN"], "Vegetarian Kebab Spot", False),
        (["VEGETARIAN"], "plant-based chicken nuggets", False),
        (["VEGETARIAN"], "no meat served here", False),
        (["VEGETARIAN"], "meat free sausage rolls", False),
        (["VEGETARIAN"], "sans viande, only vegetables", False),
        (["VEGETARIAN"], "a vegetarian place that also serves fish", True),
        (["VEGETARIAN"], "Foie gras and escargots", True),
        (["VEGETARIAN"], "boeuf bourguignon", True),
        (["VEGETARIAN"], "Hamburg style salads", False),  # whole-word matching: 'ham' is not 'hamburg'
        (["VEGETARIAN"], "Canard laque", True),
        (["VEGETARIAN"], "Tacos al pastor con cerdo", True),
        (["VEGETARIAN"], "Wurst und Schinken", True),
        (["VEGAN"], "milk and honey", True),
        (["VEGAN"], "vegan cheese board", False),
        (["HALAL"], "Wine bar", True),
        (["HALAL"], "Cervezas y tapas", True),
        (["HALAL"], "grilled lamb and rice", False),
        (["KOSHER"], "Shellfish platter", True),
        (["GLUTEN_FREE"], "wheat free bread rolls", True),  # 'wheat' is followed by 'free' but 'bread' still violates
        (["OTHER"], "pork and wine", False),  # no machine check for OTHER
        ([], "pork and wine", False),
        (["VEGETARIAN", "GLUTEN_FREE"], "pasta primavera", True),
    ],
)
def test_diet_violation_unit(tags, text, violates):
    assert tabs.diet_violation(text, tags) is violates


def test_accent_and_plural_insensitive():
    assert tabs.diet_violation("Crêpes au Fromage Étoilé, Œufs", ["VEGAN"])  # fromage
    assert tabs.diet_violation("Moules frites", ["VEGETARIAN"])
    assert tabs.diet_violation("Prawns", ["VEGETARIAN"]) and tabs.diet_violation("Prawn", ["VEGETARIAN"])


def test_unchecked_tags_get_the_fixed_note(settings):
    _, _, plan, base = setup(settings, tags=("DIABETIC", "KOSHER"))
    res = run(dining_json([idea(title="Vegetable bistros")]), plan, base)
    assert res.ok
    ai = [r for r in res.section.restaurants if r.ai_generated][0]
    assert tabs.UNCHECKED_DIET_NOTE in ai.notes
    assert tabs.UNCHECKED_DIET_NOTE in res.section.tips


# ------------------------------------------------------------------ hygiene, city, named vs generic


def test_generic_mode_drops_titles_without_a_generic_noun(settings):
    _, _, plan, base = setup(settings, named=False)
    ideas = [idea(title="Chez Marcel"), idea(title="Vegetarian crêperies"), idea(title="Street food markets"), idea(title="Le Jules Verne")]
    res = run(dining_json(ideas), plan, base)
    names = [r.name for r in res.section.restaurants if r.ai_generated]
    assert names == ["Vegetarian crêperies", "Street food markets"]


def test_generic_noun_rule_applies_to_english_only(settings):
    _, _, plan, base = setup(settings, named=False, language="fr")
    res = run(dining_json([idea(title="Chez Marcel")]), plan, base)
    assert res.ok


def test_named_mode_keeps_named_restaurants_and_labels_them(settings):
    _, _, plan, base = setup(settings, named=True)
    res = run(dining_json([idea(title="Le Potager du Marais"), idea(title="Chez Marcel")]), plan, base)
    assert res.ok
    ai = [r for r in res.section.restaurants if r.ai_generated]
    assert [r.name for r in ai] == ["Le Potager du Marais", "Chez Marcel"]
    assert tabs.AI_LABEL in ai[0].notes and "AI-suggested, may not exist, verify" in ai[0].notes


def test_unknown_city_is_dropped_and_known_city_is_case_insensitive(settings):
    _, _, plan, base = setup(settings, cities=("Paris", "Nice"))
    ideas = [idea(city="PARIS", title="Vegetarian bistros"), idea(city="Lyon", title="Vegetarian cafes"), idea(city="nice", title="Veggie markets")]
    res = run(dining_json(ideas), plan, base)
    ai = [r for r in res.section.restaurants if r.ai_generated]
    assert [(r.city, r.name) for r in ai] == [("Paris", "Vegetarian bistros"), ("Nice", "Veggie markets")]  # canonical spelling


def test_ideas_per_city_is_capped_and_duplicates_dropped(settings):
    _, _, plan, base = setup(settings)
    ideas = [idea(title=f"Vegetarian cafes {i}") for i in range(8)] + [idea(title="Vegetarian cafes 0")]
    res = run(dining_json(ideas), plan, base)
    assert len([r for r in res.section.restaurants if r.ai_generated]) == plan.ideas_per_city == 4


@pytest.mark.parametrize(
    "bad",
    [
        {"note": "Book at https://evil.example.com"},
        {"note": "Around 12 EUR per head"},
        {"title": "Cheap cafes with 20% discount"},
        {"dishes": ["soup", "call 0140205050"]},
        {"area": "evil.example.com"},
        {"note": "Open 12:30 to late"},
    ],
)
def test_ideas_with_urls_prices_phones_or_clock_times_are_dropped(settings, bad):
    _, _, plan, base = setup(settings)
    first = {"title": "Vegetarian bistros one", **bad}
    ideas = [idea(**first), idea(title="Vegetarian bistros two"), idea(title="Vegetarian cafes three")]
    res = run(dining_json(ideas), plan, base)
    names = [r.name for r in res.section.restaurants]
    assert res.ok and names[:2] == ["Vegetarian bistros two", "Vegetarian cafes three"] and res.dropped == 1
    assert "evil.example.com" not in res.section.model_dump_json()


def test_llm_supplied_urls_and_prices_in_extra_fields_never_reach_the_model(settings):
    _, _, plan, base = setup(settings)
    extra = idea(title="Vegetarian bistros", website="https://evil.example.com", price="12 EUR", rating=4.9, address="1 rue X")
    res = run(dining_json([extra, idea(title="Vegetarian cafes")]), plan, base)
    r = res.section.restaurants[0]
    assert r.website is None and r.rating is None and r.address is None and r.price_level == PriceLevel.UNKNOWN
    assert "evil.example.com" not in res.section.model_dump_json()


# ------------------------------------------------------------------ mapping


def test_mapping_flags_source_tags_and_server_links(settings):
    req, brief, plan, base = setup(settings, named=True, tags=("VEGETARIAN", "GLUTEN_FREE"))
    res = run(dining_json([idea(title="Le Potager du Marais", area="Marais")]), plan, base)
    sec = res.section
    assert sec.content_origin == ContentOrigin.AI_DRAFT
    r = sec.restaurants[0]
    assert r.id == "ai_r1" and r.ai_generated is True and r.source == PlaceSource.AI_SUGGESTION
    assert r.diet_tags == ["VEGETARIAN", "GLUTEN_FREE"] and r.diet_confidence == Confidence.LOW
    assert r.neighborhood == "Marais" and r.cuisine == "French" and r.rating is None and r.address is None
    assert "Dishes to look for: ratatouille, salade." in r.notes and "Popular with locals." in r.notes
    # named place: server-built Google Maps + web search links from name + city
    assert len(r.verify_links) == 2
    maps, web = r.verify_links
    assert maps.url.startswith("https://www.google.com/maps/search/") and "Le%20Potager%20du%20Marais%20Paris" in maps.url
    assert web.url.startswith("https://www.google.com/search?q=") and "Le%20Potager%20du%20Marais%20Paris" in web.url
    assert r.map_link is not None and r.map_link.from_tool
    assert all(v.url in res.urls for v in r.verify_links) and r.map_link.url in res.urls
    # the rule-based search entries stay after the ideas, links intact
    assert [x.name for x in sec.restaurants[1:]] == [x.name for x in base.restaurants]
    assert sec.restaurants[1].ai_generated is False
    # server fields from the cost table path are untouched
    assert sec.daily_food_cost_per_person == base.daily_food_cost_per_person


def test_generic_mode_map_query_uses_diet_cuisine_area_city(settings):
    _, _, plan, base = setup(settings, named=False)
    res = run(dining_json([idea(title="Vegetarian bistros", cuisine="French", area="Latin Quarter")]), plan, base)
    r = res.section.restaurants[0]
    assert "vegetarian%20French%20restaurant%20Latin%20Quarter%20Paris" in r.map_link.url
    assert "Dishes to look for" in r.notes and tabs.AI_LABEL not in r.notes


def test_summary_phrases_and_tips_map_one_to_one_and_are_cleaned(settings):
    _, _, plan, base = setup(settings)
    raw = dining_json(
        [idea(title="Vegetarian bistros")],
        diet_summary="Lots of **vegetarian** choices.",
        phrases=[{"language": "French", "phrase": "Je suis vegetarien", "translation": "I am vegetarian"}] * 6
        + [{"language": "French", "phrase": "Visit evil.example.com", "translation": "x"}],
        tips=["Tip one", "Tip two", "Tip with https://evil.example.com", "Tip four", "Tip five", "Tip six"],
    )
    sec = run(raw, plan, base).section
    assert sec.diet_summary == "Lots of vegetarian choices."
    assert [p.language for p in sec.phrases] == ["French", "French"]  # A8.6: table rows, not the model's phrases
    assert "evil.example.com" not in sec.model_dump_json()
    assert sec.tips[:4] == ["Tip one", "Tip two", "Tip four", "Tip five"]


def test_allergy_tip_is_appended_and_allergy_text_never_reaches_the_prompt(settings):
    req, brief, plan, base = setup(settings, allergies=True)
    system, user = tabs.build_prompt(tabs.STEP_DINING, plan)
    assert SENTINELS["allergy"] not in system + user and SENTINELS["diet_notes"] not in system + user
    sec = run(dining_json([idea(title="Vegetarian bistros")]), plan, base).section
    assert sec.tips[-1] == tabs.ALLERGY_TIP
    # no allergies: no tip
    _, _, plan2, base2 = setup(settings, allergies=False)
    sec2 = run(dining_json([idea(title="Vegetarian bistros")]), plan2, base2).section
    assert tabs.ALLERGY_TIP not in sec2.tips


def test_allergy_tip_survives_a_full_model_tip_list(settings):
    _, _, plan, base = setup(settings)
    sec = run(dining_json([idea(title="Vegetarian bistros")], tips=["a", "b", "c", "d", "e"]), plan, base).section
    assert len(sec.tips) == 5 and sec.tips[-1] == tabs.ALLERGY_TIP


@pytest.mark.parametrize("raw", ["", "nope", "[]", json.dumps({"ideas": "x"}), json.dumps({"diet_summary": "x"})])
def test_invalid_json_or_shape_is_rejected(settings, raw):
    _, _, plan, base = setup(settings)
    res = run(raw, plan, base)
    assert not res.ok and res.reason in ("INVALID_JSON", "BAD_SHAPE")


def test_diet_terms_file_is_well_formed():
    data = tabs._diet_data()
    assert data["exempt"] and all(isinstance(x, str) for x in data["exempt"])  # a bare YAML "no" would be a bool
    for name, terms in data["groups"].items():
        assert terms and all(isinstance(t, str) and t.strip() for t in terms), name
    for tag, groups in data["tags"].items():
        assert set(groups) <= set(data["groups"]), tag
    # VEGAN is VEGETARIAN plus dairy, egg and honey; PESCATARIAN only meat and poultry
    assert set(data["tags"]["VEGAN"]) == set(data["tags"]["VEGETARIAN"]) | {"dairy", "egg", "honey"}
    assert set(data["tags"]["PESCATARIAN"]) == {"meat", "poultry"}
    assert tabs.diet_violation("no meat served here", ["VEGETARIAN"]) is False


# ----------------------------------------------------------------------------- A8.6


def test_vegetarian_no_dairy_wording(settings):
    _, _, plan, base = setup(settings, tags=("VEGETARIAN",), named=True)
    raw = dining_json(
        [idea(title="Bistro Lumiere", note="Dairy-free and vegan only kitchen."), idea(title="Chez Anna", note="Cosy rooms.")],
        diet_summary="Many places are dairy-free. Vegetarian choices are common.",
        tips=["Ask for no animal products.", "Book early."],
    )
    sec = run(raw, plan, base).section
    blob = sec.model_dump_json().lower()
    assert "dairy" not in blob and "animal products" not in blob and "vegan only" not in blob
    assert sec.diet_summary == "Vegetarian choices are common." and "Book early." in sec.tips
    assert [r.name for r in sec.restaurants if r.ai_generated] == ["Chez Anna"]


def test_vegan_keeps_dairy_free(settings):
    _, _, plan, base = setup(settings, tags=("VEGAN",), named=True)
    sec = run(dining_json([idea(title="Chez Anna", note="Dairy-free desserts.")], diet_summary="Plenty of dairy-free options."), plan, base).section
    assert "dairy-free" in sec.model_dump_json().lower()


def test_generic_names_dropped_and_real_names_kept(settings):
    _, _, plan, base = setup(settings, tags=("VEGETARIAN",), named=True)
    generic = ["Vegetarian Bistro at Mitte", "Green Garden Bistro", "Bistro Alte M\u00fcnchner", "EcoBistro Bavaria"]
    real = ["Kopps", "Tian", "Prinz Myshkin"]
    ideas = [idea(title=t, area="Mitte") for t in [*generic, *real]]
    plan.ideas_per_city = 10
    sec = run(dining_json(ideas), plan, base).section
    names = [r.name for r in sec.restaurants if r.ai_generated]
    assert names == real


def test_is_generic_name_uses_the_city_and_area():
    assert tabs.is_generic_name("Paris Kitchen", "Paris") and tabs.is_generic_name("Cafe Marais", "Paris", "Marais")
    assert not tabs.is_generic_name("Kopps", "Berlin")


def test_phrase_from_table_de(settings):
    phrases = tabs.diet_phrases("DE", ["VEGETARIAN"])
    assert phrases[0].language == "German" and phrases[0].phrase == "Ich esse kein Fleisch und keinen Fisch."
    assert phrases[0].translation == "I do not eat meat or fish."
    assert [p.phrase for p in tabs.diet_phrases("DE", ["VEGAN"])][1] == "Ist das vegan?"


def test_no_phrase_without_row():
    assert tabs.diet_phrases("JP", ["VEGETARIAN"]) == []  # no language row for JP
    assert tabs.diet_phrases("DE", ["HALAL"]) == []  # no halal rows
    assert tabs.diet_phrases("ZZ", ["VEGETARIAN"]) == []


def test_diet_terms_in_checksums_and_fail_closed(settings, monkeypatch):
    import hashlib
    from pathlib import Path

    base = Path(tabs.__file__).resolve().parent.parent / "data"
    pinned = {ln.split()[1]: ln.split()[0] for ln in (base / "CHECKSUMS").read_text().splitlines() if ln and not ln.startswith("#")}
    assert pinned["diet_terms.yaml"] == hashlib.sha256((base / "diet_terms.yaml").read_bytes()).hexdigest()
    _, _, plan, base_sec = setup(settings, tags=("VEGETARIAN",), named=True)
    tabs._diet_data.cache_clear()
    monkeypatch.setattr(hashlib, "sha256", lambda b: type("H", (), {"hexdigest": lambda self: "0" * 64})())
    try:
        assert run(dining_json([idea(title="Chez Anna")]), plan, base_sec).reason == tabs.R_DIET_DATA
    finally:
        tabs._diet_data.cache_clear()


# ---- A10.5: web rows rank like OSM rows, before AI names (which stay, kept and flagged)
def test_web_rows_before_ai_names():
    from app.models.common import Confidence
    from app.models.sections import DiningSection, PlaceVerification, Restaurant, VerifyStatus

    def row(rid, ai, status, ev=()):
        return Restaurant(id=rid, name=rid, city="Berlin", diet_confidence=Confidence.LOW, ai_generated=ai,
                          verification=PlaceVerification(status=status, diet_evidence=list(ev)))

    dining = DiningSection(restaurants=[
        row("ai_unverified", True, VerifyStatus.NOT_FOUND),
        row("ai_verified", True, VerifyStatus.VERIFIED),
        row("web_r2", False, VerifyStatus.VERIFIED, ["OSM: diet:vegetarian=yes"]),
        row("web_r1", False, VerifyStatus.VERIFIED, ["OSM: diet:vegan=only"]),
    ])
    assert tabs.order_restaurants(dining, ["VEGETARIAN"])
    ids = [r.id for r in dining.restaurants]
    assert ids[:2] == ["web_r1", "web_r2"] and ids[-1] == "ai_unverified" and "ai_unverified" in ids


def test_generic_local_venue_words():
    """A12.3d: local venue and diet words are generic; a real name with a distinctive word is not."""
    assert tabs.is_generic_name("Biergarten Vegetarian", "Berlin")
    assert tabs.is_generic_name("Biergarten Vegetarier", "Berlin")
    assert tabs.is_generic_name("Veganes Restaurant", "Berlin")
    assert not tabs.is_generic_name("Augustiner Biergarten", "Munich")
    assert not tabs.is_generic_name("Kopps", "Berlin")
