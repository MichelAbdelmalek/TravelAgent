"""Contract 1.6 (cycle 2): example validates, 1.5/1.4/1.3 payloads still parse, new fields hidden from LLM schemas."""

import json

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    BudgetLine,
    CityStay,
    FlightOption,
    FlightSection,
    ItineraryItem,
    LeanItem,
    PlaceVerification,
)

from .conftest import load_example

NEW_HIDDEN = ("figure_basis", "return_stops", "open_jaw_suggestion", "coverage_note", "item_kind", "line_kind", "osm_class")


def test_example_16_validates_and_roundtrips():
    r = PlanResult.model_validate(load_example("plan_result_1_6.json"))
    assert r.contract_version == "1.6"
    o = r.flights.options[0]
    assert o.figure_basis == "FLOOR" and o.return_stops is None and o.label == "OTHER"
    assert r.flights.open_jaw_suggestion and r.hotels.city_stays[0].coverage_note
    assert r.itinerary.days[0].items[0].item_kind == "TRANSFER"
    assert r.budget.lines[0].line_kind == "INTERCITY"
    again = PlanResult.model_validate(json.loads(r.model_dump_json()))
    assert again.flights.options[0].figure_basis == "FLOOR"


def test_older_examples_still_parse():
    for name in ("plan_result_1_5.json", "plan_result_1_4.json", "plan-result.json"):
        r = PlanResult.model_validate(load_example(name))
        assert r.flights.options[0].figure_basis is None and r.flights.options[0].return_stops is None
        assert r.itinerary.days[0].items[0].item_kind is None
    assert PlanResult.model_fields["contract_version"].default == "1.10"


def test_new_fields_absent_from_llm_tool_schemas():
    for model in (FlightSection, FlightOption, CityStay, ItineraryItem, BudgetLine, PlaceVerification):
        text = json.dumps(tool_schema(model))
        for name in NEW_HIDDEN:
            assert f'"{name}"' not in text, (model.__name__, name)


def test_flight_label_other_in_flights_tool_schema():
    assert '"OTHER"' in json.dumps(tool_schema(FlightOption))


def test_lean_item_cost_unknown_default():
    assert LeanItem(title="x").cost_unknown is False
