"""Contract 1.5 (cycle 1): example validates, 1.4 and 1.3 payloads still parse, new fields hidden from LLM schemas."""

import json

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    BudgetLine,
    BudgetSection,
    DiningSection,
    FlightOption,
    HotelSection,
    ItineraryItem,
    ItinerarySection,
    PriceObservation,
    VisaApplication,
    VisaSection,
)

from .conftest import load_example

NEW_HIDDEN = (
    "date_evidence", "price_max_seen", "price_figure", "day_trip", "distance_km", "interest_tags", "channel_origin",
    "channel_quote", "channel_checked_on", "daily_rule", "cost_tier", "tier_reason", "share_of_budget_pct",
    "fit_explanation", "minimum_estimate", "minimum_note", "lean_plan", "unit_note",
)


def test_example_15_validates_and_roundtrips():
    r = PlanResult.model_validate(load_example("plan_result_1_5.json"))
    assert r.contract_version == "1.5"
    b = r.budget
    assert b.status == "OVER" and b.cost_tier == "BUDGET" and b.tier_reason == "BUDGET_LEVEL"
    assert b.lean_plan is not None and b.minimum_estimate == b.lean_plan.total_in_scope
    assert b.share_of_budget_pct == 184 and b.lean_plan.trade_offs[0].code == "HOSTEL_BED"
    assert b.lean_plan.shorter_trip.note.startswith("A suggestion only")
    assert r.visa.application.channel_origin == "OFFICIAL_PAGE" and r.visa.funds_check.daily_rule is not None
    obs = r.flights.options[0].price_observations
    assert [o.date_evidence for o in obs] == ["DATED", "DATED", "ROUTE_MINIMUM"]
    assert r.flights.options[0].price_max_seen.amount == 1610
    again = PlanResult.model_validate(json.loads(r.model_dump_json()))
    assert again.budget.lean_plan.days[1].items[0].rule_based is True


def test_older_examples_still_parse_with_defaults():
    for name in ("plan_result_1_4.json", "plan-result.json"):
        r = PlanResult.model_validate(load_example(name))
        assert r.budget.lean_plan is None and r.budget.cost_tier is None and r.budget.share_of_budget_pct is None
        assert r.visa.application.channel_origin is None
        assert r.itinerary.interest_tags == [] and r.itinerary.days[0].items[0].day_trip is False
        assert r.flights.options[0].price_figure is None
    assert PlanResult.model_fields["contract_version"].default == "1.12"


def test_new_fields_absent_from_llm_tool_schemas():
    for model in (VisaSection, VisaApplication, HotelSection, ItinerarySection, ItineraryItem, DiningSection,
                  FlightOption, PriceObservation, BudgetSection, BudgetLine):
        text = json.dumps(tool_schema(model))
        for name in NEW_HIDDEN:
            assert f'"{name}"' not in text, (model.__name__, name)
