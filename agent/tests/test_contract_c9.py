"""Contract 1.11 (A15): application facts, entry research reasons, residence.city. All additive."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.llm.schema import tool_schema
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.models.sections import ApplicationFactKind, EntryResearchReason, VisaApplication, VisaSection

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_1_11_example_validates():
    r = PlanResult.model_validate(load_example("plan_result_1_11.json"))
    assert r.contract_version == "1.11"
    app = r.visa.application
    assert [f.kind for f in app.facts] == [ApplicationFactKind.CENTRE, ApplicationFactKind.SERVICE_FEE]
    assert app.unknown_facts == [ApplicationFactKind.LEAD_TIME, ApplicationFactKind.BIOMETRICS]
    er = r.visa.entry_research[0]
    assert er.reason is EntryResearchReason.ROBOTS_DISALLOWED and er.start_link is not None and er.checked_on
    assert PlanResult.model_validate(load_example("plan_result_1_10.json")).visa.application.facts == []
    assert PlanRequest.model_validate(load_example("plan_request_1_11.json")).residence.city == "Cairo"
    assert PlanRequest.model_validate(load_example("plan-request.json")).residence.city is None


def test_server_only_fields_hidden_from_tool_schema():
    text = str(tool_schema(VisaSection))
    for name in ("facts", "unknown_facts", "start_link"):
        assert f"'{name}'" not in text, name


def test_openapi_parity():
    assert 'version: "1.17"' in SPEC and "ApplicationFact:" in SPEC and "city: { type: string, nullable: true, maxLength: 80" in SPEC
    m = re.search(r"ApplicationFactKind: \{ type: string, enum: \[([^\]]+)\]", SPEC)
    assert {x.strip() for x in m.group(1).split(",")} == {k.value for k in ApplicationFactKind}
    m = re.search(r"reason: \{ type: string, enum: \[([^\]]+)\], nullable: true, description: \"1.8", SPEC)
    assert {x.strip() for x in m.group(1).split(",")} == {k.value for k in EntryResearchReason}


def test_caps():
    app = VisaApplication.model_validate({"facts": [], "unknown_facts": ["CENTRE"] * 12})
    assert len(app.unknown_facts) == 7


def test_residence_city_is_bounded_and_cleaned():
    d = load_example("plan_request_1_11.json")
    d["residence"]["city"] = "x" * 81
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(d)
    d["residence"]["city"] = "  Beirut \x00"
    try:
        assert PlanRequest.model_validate(d).residence.city == "Beirut"
    except ValidationError:
        pass  # control characters may be rejected outright; either is safe
