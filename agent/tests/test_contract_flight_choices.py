"""Contract 1.19: flight_choices and flight_notice on FlightSection (additive, server-only)."""

import re
from pathlib import Path

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import FlightChoice, FlightNotice, FlightNoticeCode, FlightSection

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def _schema_block(name: str) -> str:
    m = re.search(rf"^    {name}:\n(.*?)(?=^    [A-Za-z]+:\n)", SPEC, re.S | re.M)
    assert m, name
    return m.group(1)


def _pick(i: int) -> dict:
    return {
        "id": f"fp_{i}",
        "source": "DUFFEL_LIVE",
        "price_basis": "QUOTED",
        "price_per_person": {"amount": 300 + i, "currency": "USD"},
        "outbound": {"from_iata": "BEY", "to_iata": "BER"},
    }


def _choice(i: int) -> dict:
    return {"airport_iata": "BEY", "airport_city": "Beirut", "pick": _pick(i), "rank_reasons": ["CHEAPEST"]}


def test_openapi_version_119_and_schemas():
    assert 'version: "1.19"' in SPEC
    assert "1.19 adds" in SPEC
    for name in ("FlightChoice", "FlightNotice"):
        assert "1.19, server-only" in _schema_block(name)
    assert "FlightNoticeCode:" in SPEC and "BUDGET_CUT_SHORT" in SPEC
    fs = _schema_block("FlightSection")
    assert "flight_choices: { type: array, maxItems: 6" in fs and "flight_notice:" in fs


def test_round_trip_two_choices_and_notice():
    s = FlightSection.model_validate(
        {
            "flight_choices": [_choice(1), _choice(2)],
            "flight_notice": {"code": "NO_FARES", "text": "No fares found."},
        }
    )
    assert [c.pick.id for c in s.flight_choices] == ["fp_1", "fp_2"]
    assert s.flight_notice.code == FlightNoticeCode.NO_FARES
    again = FlightSection.model_validate(s.model_dump(mode="json"))
    assert again == s
    assert isinstance(again.flight_choices[0], FlightChoice) and isinstance(again.flight_notice, FlightNotice)


def test_choices_capped_at_six_and_reasons_at_three():
    c = _choice(1)
    c["rank_reasons"] = ["CHEAPEST", "FEWEST_STOPS", "BEST_PER_HOUR", "EXTRA"]
    s = FlightSection.model_validate({"flight_choices": [c] + [_choice(i) for i in range(2, 9)]})
    assert len(s.flight_choices) == 6
    assert s.flight_choices[0].rank_reasons == ["CHEAPEST", "FEWEST_STOPS", "BEST_PER_HOUR"]


def test_notice_codes():
    assert {c.value for c in FlightNoticeCode} == {"NO_ORIGIN_AIRPORT", "NO_DEST_AIRPORT", "NO_FARES", "BUDGET_CUT_SHORT"}


def test_118_payload_without_new_keys_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_17.json"))
    assert r.flights.flight_choices == [] and r.flights.flight_notice is None


def test_example_119_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_19.json"))
    assert r.contract_version == "1.19"
    assert len(r.flights.flight_choices) == 2 and r.flights.flight_notice is not None


def test_new_fields_hidden_from_llm_schema():
    text = str(tool_schema(FlightSection))
    assert "flight_choices" not in text and "flight_notice" not in text
