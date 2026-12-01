import json

import pytest
from pydantic import ValidationError

from app.llm.schema import tool_schema
from app.models.brief import TripBrief
from app.models.common import ContentOrigin
from app.models.request import PlanRequest
from app.models.result import PlanResult, SynthesisDraft
from app.models.sections import (
    BudgetLine,
    BudgetSection,
    BudgetStatus,
    DiningSection,
    EssentialsSection,
    EstimateKind,
    FlightSection,
    HotelSection,
    ItinerarySection,
    PlaceSource,
    Restaurant,
    VisaSection,
)
from app.models.status import PlanAccepted, PlanStatus

from .conftest import load_example


def test_request_example_validates():
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    assert [t.ref for t in req.travelers] == ["t1", "t2"]
    assert req.destination.country == "FR"


def test_accepted_and_status_examples_validate():
    PlanAccepted.model_validate(load_example("plan-accepted.json"))
    st = PlanStatus.model_validate(load_example("plan-status.json"))
    assert st.agents[1].name.value == "VISA"


@pytest.mark.parametrize("name", ["plan-result.json", "plan-result-malicious.json"])
def test_result_examples_validate_and_roundtrip(name):
    result = PlanResult.model_validate(load_example(name))
    dumped = json.loads(json.dumps(result.model_dump(mode="json", by_alias=True)))
    again = PlanResult.model_validate(dumped)
    assert again.job_id == result.job_id
    if result.budget:
        assert dumped["budget"]["fx_rates_used"][0]["from"] == "EUR"  # alias preserved on the wire
        assert isinstance(dumped["budget"]["total_estimated"]["amount"], float)


def test_unknown_field_rejected(plan_request_json):
    plan_request_json["travelers"][0]["full_name"] = "Someone"
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_request_json)


def test_age_group_must_match_age(plan_request_json):
    plan_request_json["travelers"][1]["age_at_departure"] = 40
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_request_json)


def test_exact_dates_in_past_rejected(plan_request_json):
    plan_request_json["dates"] = {"mode": "EXACT", "start_date": "2020-01-01", "end_date": "2020-01-05"}
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_request_json)


def test_duplicate_refs_rejected(plan_request_json):
    plan_request_json["travelers"][1]["ref"] = "t1"
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(plan_request_json)


@pytest.mark.parametrize(
    "model",
    [VisaSection, FlightSection, HotelSection, ItinerarySection, DiningSection, EssentialsSection, SynthesisDraft, TripBrief],
)
def test_tool_schemas_are_inlined_and_hide_server_fields(model):
    text = json.dumps(tool_schema(model))
    assert "$ref" not in text and "$defs" not in text
    for forbidden in ('"trust"', '"from_tool"', '"verified"', '"accessed_at"'):
        assert forbidden not in text


def test_flight_server_fields_hidden_from_llm_schema():
    text = json.dumps(tool_schema(FlightSection))
    for name in (
        "labels", "price_basis", "price_low", "price_high", "price_observations", "price_score", "duration_score",
        "comfort_score", "value_score", "comfort_confidence", "reasons", "missing", "violates_prefs", "picks",
        "picks_summary", "airline_links", "research", "scoring", "route_facts", "server_only",
    ):
        assert f'"{name}"' not in text, name
    assert '"carriers"' in text and '"via_iata"' in text


def test_flight_option_defaults_and_carrier_validation():
    from app.models.sections import FlightOption, OfferKind, PriceBasis

    o = FlightOption.model_validate({"id": "f1", "carriers": ["ek", "<x>", "EK", "A1"]})
    assert o.carriers == ["EK", "A1"]
    assert o.kind is OfferKind.ROUTE_STRATEGY and o.price_basis is PriceBasis.OBSERVED_UNVERIFIED
    assert o.labels == [] and o.price_is_indicative is True


def test_contract_12_fields_hidden_from_llm_schemas_and_default_safely():
    for model in (HotelSection, ItinerarySection, DiningSection):
        text = json.dumps(tool_schema(model))
        for name in ("content_origin", "ai_generated", "verify_links", "server_only"):
            assert f'"{name}"' not in text, (model.__name__, name)
    # 1.0 / 1.1 JSON (no new fields) still parses with safe defaults
    assert HotelSection.model_validate({}).content_origin is ContentOrigin.RULES
    r = Restaurant.model_validate({"name": "X", "city": "Paris"})
    assert r.ai_generated is False and r.verify_links == [] and r.source is PlaceSource.WEB_SEARCH
    assert BudgetStatus.INCOMPLETE.value == "INCOMPLETE" and "not_estimated" in BudgetSection.model_fields
    assert "estimate_kind" in BudgetLine.model_fields and EstimateKind.COST_TABLE.value == "COST_TABLE"


def test_contract_12_example_has_ai_labels_and_incomplete_budget():
    res = PlanResult.model_validate(load_example("plan-result.json"))
    assert res.contract_version == "1.3"
    assert res.hotels.content_origin.value == "AI_DRAFT" and res.itinerary.content_origin.value == "AI_DRAFT"
    ai = [x for x in res.dining.restaurants if x.ai_generated]
    assert ai and ai[0].source.value == "AI_SUGGESTION" and ai[0].verify_links
    assert res.budget.status.value == "INCOMPLETE" and [b.value for b in res.budget.not_estimated] == ["LOCAL_TRANSPORT"]
    assert any(line.estimate_kind.value == "COST_TABLE" for line in res.budget.lines)
