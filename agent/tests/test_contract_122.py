"""Contract 1.22: warning FLIGHT_FARES_FLEX_BASIS (additive, documentation-level; the warning code is a free string)."""

from pathlib import Path

from app.models.result import PlanResult

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_openapi_version_122_and_code_documented():
    assert 'version: "1.22"' in SPEC
    assert "FLIGHT_FARES_FLEX_BASIS (1.22, INFO, fares priced for the dates the plan uses in a flexible-dates plan)" in SPEC


def test_example_122_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_22.json"))
    assert r.contract_version == "1.22"
    assert any(w.code == "FLIGHT_FARES_FLEX_BASIS" for w in r.overview.warnings)
