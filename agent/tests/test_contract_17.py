"""Contract 1.7 (cycle 3): example validates, older payloads still parse, new fields hidden from LLM schemas."""

import json

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    BudgetSection,
    EssentialsSection,
    LeanItem,
    PlaceVerification,
    VerifyStatus,
)

from .conftest import load_example

NEW_HIDDEN = ("neutral", "not_priced", "intercity_at_risk", "transit_pass")


def test_example_17_validates_and_roundtrips():
    r = PlanResult.model_validate(load_example("plan_result_1_7.json"))
    assert r.contract_version == "1.7"
    assert r.itinerary.days[0].items[0].verification.status is VerifyStatus.DISTRICT
    assert r.budget.intercity_at_risk is True
    tp = r.essentials.transit_pass
    assert tp and tp.name == "Deutschlandticket" and float(tp.price.amount) == 66.8
    item = r.budget.lean_plan.days[0].items[-1]
    assert item.neutral and item.not_priced and item.estimated_cost is None
    again = PlanResult.model_validate(json.loads(r.model_dump_json()))
    assert again.essentials.transit_pass.source.url.startswith("https://www.bahn.de/")


def test_older_examples_still_parse():
    for name in ("plan_result_1_6.json", "plan_result_1_5.json", "plan_result_1_4.json", "plan-result.json"):
        r = PlanResult.model_validate(load_example(name))
        assert r.budget.intercity_at_risk is False
        assert r.essentials.transit_pass is None
    assert PlanResult.model_fields["contract_version"].default == "1.10"


def test_new_fields_absent_from_llm_tool_schemas():
    for model in (BudgetSection, EssentialsSection, LeanItem):
        text = json.dumps(tool_schema(model))
        for name in NEW_HIDDEN:
            assert f'"{name}"' not in text, (model.__name__, name)


def test_district_status_round_trips():
    v = PlaceVerification(status="DISTRICT")
    assert v.status is VerifyStatus.DISTRICT
    assert PlaceVerification.model_validate_json(v.model_dump_json()).status is VerifyStatus.DISTRICT
