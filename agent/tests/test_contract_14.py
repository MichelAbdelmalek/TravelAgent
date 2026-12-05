"""Contract 1.4 (research): example validates, 1.3 payloads still parse, new fields hidden from LLM schemas."""

import json

from app.llm.schema import tool_schema
from app.models.common import FactOrigin, FactRef, Link, LinkCheck
from app.models.result import PlanResult
from app.models.sections import (
    DiningSection,
    HotelSection,
    ItinerarySection,
    PlaceVerification,
    Restaurant,
    VerifyStatus,
    VisaSection,
)

from .conftest import load_example

NEW_HIDDEN = (
    "provenance_summary", "entry_research", "verification", "menu", "review_points", "review_links", "meals",
    "check_status", "source_kind", "method", "quote", "draft",
)


def test_example_14_validates_and_roundtrips():
    r = PlanResult.model_validate(load_example("plan_result_1_4.json"))
    assert r.contract_version == "1.4"
    assert r.visa.provenance_summary.researched_official == 1
    assert r.visa.entry_research[0].outcome == "FOUND_OFFICIAL"
    rest = r.dining.restaurants[0]
    assert rest.verification.status is VerifyStatus.VERIFIED and rest.menu.dishes[0].fits == ["VEGAN"]
    assert r.itinerary.days[0].meals[0].slot == "LUNCH"
    again = PlanResult.model_validate(json.loads(r.model_dump_json()))
    assert again.dining.restaurants[0].review_points[0].source.url.startswith("https://blog.example")


def test_old_13_example_still_parses_with_defaults():
    r = PlanResult.model_validate(load_example("plan-result.json"))
    assert r.visa.provenance_summary is None and r.visa.entry_research is None
    assert r.dining.restaurants[0].verification is None and r.dining.restaurants[0].review_points == []
    assert PlanResult.model_fields["contract_version"].default == "1.11"


def test_defaults_are_safe():
    link = Link(url="https://example.org/", label="x")
    assert link.check_status is LinkCheck.NOT_CHECKED
    f = FactRef(origin=FactOrigin.RESEARCHED)
    assert f.draft is False and f.quote is None and f.method is None and f.source_kind is None
    assert PlaceVerification().status is VerifyStatus.UNCHECKED


def test_new_fields_absent_from_llm_tool_schemas():
    for model in (VisaSection, HotelSection, ItinerarySection, DiningSection, Restaurant):
        text = json.dumps(tool_schema(model))
        for name in NEW_HIDDEN:
            assert f'"{name}"' not in text, (model.__name__, name)
