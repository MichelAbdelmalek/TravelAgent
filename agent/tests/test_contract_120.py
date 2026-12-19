"""Contract 1.20: FlightChoice.dates_differ (additive, server-only)."""

from pathlib import Path

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import FlightChoice, FlightSection

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_openapi_version_120_and_field_documented():
    assert 'version: "1.21"' in SPEC
    assert "1.20 adds FlightChoice.dates_differ (additive and server-only; the request is unchanged)." in SPEC
    assert "dates_differ: { type: boolean, default: false" in SPEC
    assert "FLIGHT_NEARBY_DATES (1.20, INFO, every flight choice is a nearby-dates fare)" in SPEC


def test_example_120_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_20.json"))
    assert r.contract_version == "1.20"
    c = r.flights.flight_choices
    assert c[0].dates_differ is False and c[1].dates_differ is True
    sp = r.flights.search_params
    assert c[1].pick.outbound.depart_at_local[:10] != sp.depart_date.isoformat()


def test_example_119_parses_with_dates_differ_false():
    r = PlanResult.model_validate(load_example("plan_result_1_19.json"))
    assert r.flights.flight_choices and all(c.dates_differ is False for c in r.flights.flight_choices)


def test_default_false_and_round_trip():
    assert FlightChoice.model_fields["dates_differ"].default is False
    r = PlanResult.model_validate(load_example("plan_result_1_20.json"))
    again = FlightSection.model_validate(r.flights.model_dump(mode="json"))
    assert again.flight_choices[1].dates_differ is True


def test_dates_differ_hidden_from_llm_schema():
    assert "dates_differ" not in str(tool_schema(FlightSection))
