"""Contract 1.21: re-plan route, FlightSection.chosen_flight_id, PlanResult.based_on_job_id (additive, server-only)."""

import datetime as dt
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.jobs.store import JobStore
from app.llm.schema import tool_schema
from app.models.common import Section, SectionStatus
from app.models.fares import FlightReplanRequest
from app.models.result import PlanResult
from app.models.sections import FlightSection
from app.orchestration import fallbacks
from app.orchestration.postprocess import assemble

from .conftest import load_example
from .test_orchestrator import OFFICIAL, req

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_openapi_version_121_and_route_documented():
    assert 'version: "1.22"' in SPEC
    assert (
        "1.21 adds POST /v1/plans/{job_id}/picks/{pick_id}/replan with FlightReplanRequest, "
        "FlightSection.chosen_flight_id and PlanResult.based_on_job_id (additive and server-only; the request is unchanged)."
    ) in SPEC
    assert "operationId: replanFromPick" in SPEC
    assert "FLIGHT_CHOSEN (1.21, INFO, the plan uses a flight chosen on an earlier plan)" in SPEC
    assert 'chosen_flight_id: { type: string, nullable: true, pattern: "^fp_[1-9][0-9]?$"' in SPEC
    assert "based_on_job_id: { type: string, format: uuid, nullable: true" in SPEC
    assert "REPLAN_UNAVAILABLE" in next(ln for ln in SPEC.splitlines() if ln.startswith("    ErrorCode:"))


def test_example_121_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_21.json"))
    assert r.contract_version == "1.21"
    assert r.flights.chosen_flight_id == "fp_4"
    assert r.based_on_job_id is not None
    assert r.flights.fare_picks == []
    assert [c.pick.id for c in r.flights.flight_choices] == ["fp_4", "fp_5"]
    assert any(w.code == "FLIGHT_CHOSEN" for w in r.overview.warnings)


def test_example_120_parses_with_both_none():
    r = PlanResult.model_validate(load_example("plan_result_1_20.json"))
    assert r.flights.chosen_flight_id is None and r.based_on_job_id is None


def test_chosen_flight_id_hidden_from_llm_schema():
    assert "chosen_flight_id" not in str(tool_schema(FlightSection))


@pytest.mark.parametrize("bad", ["fp_0", "x", "fp_100"])
def test_chosen_flight_id_pattern(bad):
    with pytest.raises(ValidationError):
        FlightSection(chosen_flight_id=bad)


def test_replan_request_forbids_extra_keys():
    FlightReplanRequest.model_validate({})
    with pytest.raises(ValidationError):
        FlightReplanRequest.model_validate({"a": 1})


def test_assemble_passes_based_on_job_id():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    job = JobStore(3600, 10_000).create(r)
    u = UUID("3f2b8c1e-5d4a-4e7b-9a60-1c2d3e4f5a6b")
    job.based_on_job_id = u
    sections = {s: fallbacks.section_fallback(s, r, brief, OFFICIAL) for s in (Section.VISA, Section.FLIGHTS)}
    for s in sections:
        job.section_status[s] = SectionStatus.FALLBACK
    result = assemble(job=job, req=r, brief=brief, sections=sections, budget=None, synth=None, official=OFFICIAL,
                      today=dt.date(2026, 11, 30))
    assert result.based_on_job_id == u
