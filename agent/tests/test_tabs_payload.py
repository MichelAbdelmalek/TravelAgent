"""T26: what the model sees. Enums and numbers only: no names, DOB, passports, free text, allergy or accessibility data."""

from __future__ import annotations

import json

from app.orchestration import tabs
from app.orchestration.deadline import estimate_tokens

from .tabs_fixtures import SENTINELS, make_brief, make_req


def plans(settings, req=None, brief=None, **settings_over):
    s = settings.model_copy(update=settings_over)
    req = req or make_req()
    brief = brief or make_brief(req)
    return (
        req,
        brief,
        tabs.itinerary_plan(req, brief, s, "MID"),
        tabs.dining_plan(req, brief, s, "MID"),
        tabs.hotels_plan(req, brief, s, "MID"),
    )


def blobs(settings, **kw):
    req, brief, ip, dp, hp = plans(settings, **kw)
    out = {}
    for step, plan in ((tabs.STEP_ITINERARY, ip), (tabs.STEP_DINING, dp), (tabs.STEP_HOTELS, hp)):
        system, user = tabs.build_prompt(step, plan)
        out[step] = (tabs.compact_json(plan.payload()), system + "\n" + user)
    return out


def test_payloads_and_prompts_hold_no_urls_free_text_or_identifiers(settings):
    for step, (payload, prompt) in blobs(settings).items():
        for needle in SENTINELS.values():
            assert needle not in payload and needle not in prompt, (step, needle)
        for needle in ("http", "://", "www.", ".com"):
            assert needle not in payload.lower(), (step, needle)
            assert needle not in prompt.lower(), (step, needle)
        # no identifiers: traveler refs, nationalities, passport/DOB/age fields, residence permit
        for key in ("passport", "nationalit", "dob", "birth", "age", "ref", "name", "permit", "residence"):
            assert f'"{key}' not in payload.lower(), (step, key)
        assert '"t1"' not in payload and '"t2"' not in payload


def test_no_accessibility_or_allergy_fields_in_payloads(settings):
    for step, (payload, _) in blobs(settings).items():
        data = json.loads(payload)
        flat = json.dumps(data).lower()
        for key in ("wheelchair", "walking", "step_free", "accessib", "allerg", "notes", "interests"):
            if key == "allerg":
                continue  # the dining payload carries the boolean allergies_present only (checked below)
            assert key not in flat, (step, key)
    dining = json.loads(blobs(settings)[tabs.STEP_DINING][0])
    assert dining["allergies_present"] is True
    assert set(dining) == {"destination", "cities", "diet_tags", "allergies_present", "budget_level", "ideas_per_city", "output_language"}
    for step in (tabs.STEP_ITINERARY, tabs.STEP_HOTELS):
        assert "allerg" not in blobs(settings)[step][0]


def test_allergies_present_is_false_without_allergies(settings):
    req = make_req(allergies=False)
    dining = json.loads(tabs.compact_json(tabs.dining_plan(req, make_brief(req), settings).payload()))
    assert dining["allergies_present"] is False


def test_payload_sizes_for_a_14_night_4_city_trip(settings):
    req = make_req(cities=("Paris", "Lyon", "Nice", "Lille"), nights=14, tags=("VEGAN", "HALAL", "GLUTEN_FREE"))
    brief = make_brief(req)
    _, _, ip, dp, hp = plans(settings, req=req, brief=brief)
    for plan in (ip, dp, hp):
        assert estimate_tokens(tabs.compact_json(plan.payload())) <= tabs.PAYLOAD_MAX_TOKENS
    assert len(ip.payload()["days"]) == ip.n_gen == 10  # ITINERARY_AI_MAX_DAYS
    assert len(ip.days) == 15  # the rest keep the rule-based day


def test_budget_level_is_the_resolved_tier(settings):
    """A8.1: budget_level is exactly resolve_tier (so stars reach the model); the budget never derives HIGH."""
    from app.services import budget_tier as bt

    req = make_req(budget=7 * 2 * 100)  # 2 travelers, 7 nights: 100 USD per person-night, no flights in scope? (covers all)
    brief = make_brief(req)
    for rate in (1.0, 0.1, 50.0):
        tier, _ = bt.resolve_tier(req, brief, rate)
        assert tabs.budget_level(req, brief, rate) == {"budget": "LOW", "mid": "MID", "high": "HIGH"}[tier.value]
    acc = req.preferences.accommodation
    assert (acc.min_stars or acc.max_stars) and tabs.budget_level(req, brief, 0.0001) == "HIGH"  # the example asks for 4 stars: stars win
    no_stars = req.model_copy(update={"preferences": req.preferences.model_copy(update={"accommodation": acc.model_copy(update={"min_stars": None, "max_stars": None})})})
    assert tabs.budget_level(no_stars, brief, 50.0) == "MID"  # a huge budget is MID, never HIGH
    assert tabs.budget_level(no_stars, brief, 0.0001) == "LOW"
    assert tabs.budget_level(no_stars, brief, None) == "MID"  # no FX rate: neutral default


def test_day_kinds_and_server_dates(settings):
    req = make_req(cities=("Paris", "Nice"), nights=6)
    infos = tabs.day_infos(make_brief(req))
    assert len(infos) == 7
    assert infos[0].kind == "ARRIVAL" and infos[-1].kind == "DEPARTURE"
    transfers = [i for i in infos if i.kind == "TRANSFER"]
    assert len(transfers) == 1 and transfers[0].city == "Nice"
    assert [i.date.isoformat() for i in infos][0] == "2027-05-01" and infos[-1].date.isoformat() == "2027-05-07"


def test_token_formulas(settings):
    _, _, ip, dp, hp = plans(settings)
    assert ip.n_gen == 8 and ip.items_per_day == 3
    assert ip.max_tokens == 732  # min(900, 60 + 8 * (12 + 3 * 24))
    assert dp.max_tokens == 420 and dp.ideas_per_city == 4  # one city
    assert hp.max_tokens == 190  # A8.5: 40 + 1 city x HOTELS_TOKENS_PER_CITY (150)
    req = make_req(pace="PACKED")
    assert tabs.itinerary_plan(req, make_brief(req), settings).items_per_day == 4
    req = make_req(pace="RELAXED")
    assert tabs.itinerary_plan(req, make_brief(req), settings).items_per_day == 2
    big = make_req(cities=("Paris", "Lyon", "Nice", "Lille"), nights=14)
    _, _, ip2, dp2, hp2 = plans(settings, req=big)
    assert ip2.max_tokens <= 900 and dp2.max_tokens <= 600 and hp2.max_tokens <= 400


def test_prompts_are_versioned_files_and_fill_placeholders(settings):
    req, brief, ip, dp, hp = plans(settings)
    for step, plan in ((tabs.STEP_ITINERARY, ip), (tabs.STEP_DINING, dp), (tabs.STEP_HOTELS, hp)):
        system, user = tabs.build_prompt(step, plan)
        for token in ("{today}", "{output_language}", "{place_rule}", "{hotel_shape}"):
            assert token not in system
        assert "<trip_facts>" in user and user.rstrip().endswith("now.")
        assert "JSON" in system and "URLs" in system
    # the named/generic rule is chosen by LLM_ALLOW_NAMED_PLACES
    generic = settings.model_copy(update={"llm_allow_named_places": False})
    gdp = tabs.dining_plan(req, brief, generic)
    assert "never restaurant names" in tabs.build_prompt(tabs.STEP_DINING, gdp)[0]
    assert "Name only well-known restaurants" in tabs.build_prompt(tabs.STEP_DINING, dp)[0]
    ghp = tabs.hotels_plan(req, brief, generic)
    assert '"areas"' in tabs.build_prompt(tabs.STEP_HOTELS, ghp)[0]
    assert '"hotels"' in tabs.build_prompt(tabs.STEP_HOTELS, hp)[0]


def test_schemas_have_no_url_money_or_rating_fields(settings):
    for named in (True, False):
        for step in tabs.TAB_STEPS:
            blob = json.dumps(tabs.schema_for(step, named)).lower()
            for key in ("url", "link", "price", "rating", "hours", "address", "website", "cost"):
                assert f'"{key}' not in blob, (step, key)
