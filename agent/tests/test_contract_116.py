"""Contract 1.16: FLIGHT_MONTH_HINT notice code (additive; no model field change)."""

import re
from pathlib import Path

from app.models.common import Severity
from app.models.result import PlanResult
from app.orchestration.orchestrator import MONTH_HINT_TEXT

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def _schema_block(name: str) -> str:
    m = re.search(rf"^    {name}:\n(.*?)(?=^    [A-Za-z]+:\n)", SPEC, re.S | re.M)
    assert m, name
    return m.group(1)


def test_openapi_version_116_and_code_documented():
    assert 'version: "1.20"' in SPEC and "FLIGHT_MONTH_HINT" in _schema_block("Warning")


def test_example_116_month_hint_matches_server_text():
    r = PlanResult.model_validate(load_example("plan_result_1_16.json"))
    w = next(w for w in r.overview.warnings if w.code == "FLIGHT_MONTH_HINT")
    assert w.severity == Severity.INFO and "web-seen, unverified" in w.message
    assert w.message == MONTH_HINT_TEXT.format(cheap_month="April 2027", other_month="March 2027",
                                               cheap="USD 400", other="USD 520")


def test_old_examples_still_parse():
    PlanResult.model_validate(load_example("plan_result_1_12.json"))
