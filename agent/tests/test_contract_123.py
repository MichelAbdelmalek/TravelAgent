"""Contract 1.23: Google place facts, review summary and places to visit (additive, server-only)."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    CityPlaces,
    CityStay,
    DiningSection,
    GooglePlaceFacts,
    HotelRecommendation,
    HotelSection,
    PriceLevel,
    Restaurant,
    google_price_level,
)

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()

LINK = {"url": "https://www.google.com/maps/place/?q=place_id:X", "label": "Map", "kind": "MAP"}


def _facts(**kw):
    return {"place_id": "X", **kw}


def _hotel(i):
    return {"id": f"g{i}", "name": f"Hotel {i}", "google": _facts()}


def _attr(i):
    return {"id": f"a{i}", "name": f"Place {i}", "google": _facts()}


def test_openapi_version_123_and_codes():
    assert 'version: "1.23"' in SPEC
    for c in ("PLACES_CAP_REACHED", "PLACES_STORE_ERROR", "PLACES_KEY_MISSING", "PLACES_UNAVAILABLE", "PLACES_NO_CITY"):
        assert f"{c} (1.23, INFO" in SPEC
    for s in ("GooglePlaceFacts", "ReviewExcerpt", "GoogleReviewSummary", "Attraction", "CityPlaces", "PlacesToVisitSection"):
        assert f"    {s}:\n" in SPEC
    assert "places_to_visit:" in SPEC and "google_hotels:" in SPEC


def test_example_123_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_23.json"))
    assert r.contract_version == "1.23"
    h = r.hotels.city_stays[0].google_hotels[0]
    assert h.google.review_summary.disclosure == "Summarized with Gemini"
    assert len(r.hotels.city_stays[0].google_hotels) == 2
    assert len([x for x in r.dining.restaurants if x.google]) == 2
    c = r.places_to_visit.cities[0]
    assert len(c.top) == 2 and c.gems
    assert sum(1 for a in c.top + c.gems if a.google.review_summary) == 1
    assert r.places_to_visit.attribution == "Google Maps"


def test_example_122_still_parses_without_new_fields():
    r = PlanResult.model_validate(load_example("plan_result_1_22.json"))
    assert r.places_to_visit is None
    assert all(s.google_hotels == [] for s in r.hotels.city_stays)
    assert all(x.google is None for x in r.dining.restaurants)


def test_caps():
    f = GooglePlaceFacts.model_validate(_facts(excerpts=[{"text": "t", "author": "a"}] * 3))
    assert len(f.excerpts) == 2
    s = CityStay.model_validate(
        {"city": "Paris", "check_in": "2027-05-12", "check_out": "2027-05-13", "nights": 1,
         "google_hotels": [_hotel(i) for i in range(7)]}
    )
    assert len(s.google_hotels) == 5
    c = CityPlaces.model_validate({"city": "Paris", "top": [_attr(i) for i in range(7)], "gems": [_attr(i) for i in range(5)]})
    assert len(c.top) == 6 and len(c.gems) == 4


def test_field_limits():
    with pytest.raises(ValidationError):
        GooglePlaceFacts.model_validate(_facts(rating=5.5))
    with pytest.raises(ValidationError):
        GooglePlaceFacts.model_validate(_facts(excerpts=[{"text": "x" * 601, "author": "a"}]))
    with pytest.raises(ValidationError):
        GooglePlaceFacts.model_validate(_facts(excerpts=[{"text": "x", "author": "a", "rating": 6}]))
    GooglePlaceFacts.model_validate(_facts(maps_link=LINK, price_level="MODERATE", review_count=3))


def test_google_price_level_map():
    assert google_price_level("PRICE_LEVEL_INEXPENSIVE") == PriceLevel.BUDGET
    assert google_price_level("PRICE_LEVEL_MODERATE") == PriceLevel.MODERATE
    assert google_price_level("PRICE_LEVEL_EXPENSIVE") == PriceLevel.EXPENSIVE
    assert google_price_level("PRICE_LEVEL_VERY_EXPENSIVE") == PriceLevel.VERY_EXPENSIVE
    assert google_price_level("PRICE_LEVEL_FREE") is None
    assert google_price_level(None) is None


def test_google_field_on_hotel_and_restaurant():
    assert HotelRecommendation.model_validate({"name": "H", "google": _facts()}).google.place_id == "X"
    assert Restaurant.model_validate({"name": "R", "city": "Paris", "google": _facts()}).google.place_id == "X"
    assert HotelRecommendation.model_validate({"name": "H"}).google is None


def test_new_fields_server_only():
    for model, names in (
        (HotelSection, ("google_hotels", "google")),
        (DiningSection, ("google",)),
    ):
        schema = json.dumps(tool_schema(model))
        for n in names:
            assert f'"{n}"' not in schema, (model.__name__, n)


def test_summary_text_and_place_id_limits():
    from app.models.sections import GoogleReviewSummary

    link = {"url": "https://www.google.com/maps", "label": "L", "kind": "MAP"}
    ok = {"text": "s" * 1000, "disclosure": "d", "reviews_link": link, "flag_link": link}
    GoogleReviewSummary.model_validate(ok)
    with pytest.raises(ValidationError):
        GoogleReviewSummary.model_validate({**ok, "text": "s" * 1001})
    GooglePlaceFacts.model_validate({"place_id": "p" * 300})
    with pytest.raises(ValidationError):
        GooglePlaceFacts.model_validate({"place_id": "p" * 301})
