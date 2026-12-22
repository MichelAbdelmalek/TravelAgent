"""Contract 1.10 (A13 Part 2): awaiting status example, answer model, enum and schema parity."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.models.common import JobStatus
from app.models.request import PlanAnswer
from app.models.result import PlanResult
from app.models.status import Capabilities, PlanStatus

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_awaiting_example_validates():
    s = PlanStatus.model_validate(load_example("plan-status-awaiting.json"))
    assert s.status is JobStatus.AWAITING_INPUT and s.question is not None
    assert [c.id for c in s.question.choices] == ["start", "middle", "end"]


def test_old_status_still_parses_without_question():
    assert PlanStatus.model_validate(load_example("plan-status.json")).question is None


def test_result_110_example_and_default():
    assert PlanResult.model_validate(load_example("plan_result_1_10.json")).contract_version == "1.10"
    assert PlanResult.model_fields["contract_version"].default == "1.12"  # bumped by A15


def test_capabilities_default_off():
    assert Capabilities.model_fields["hitl_enabled"].default is False


def test_job_status_enum_parity_with_openapi():
    m = re.search(r"JobStatus: \{ type: string, enum: \[([^\]]+)\]", SPEC)
    assert {x.strip() for x in m.group(1).split(",")} == {s.value for s in JobStatus}
    assert "NOT_AWAITING_INPUT" in SPEC and "/v1/plans/{job_id}/answer:" in SPEC and 'version: "1.22"' in SPEC


@pytest.mark.parametrize(
    "body",
    [
        {"question_id": "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f", "choice_id": "mid dle"},
        {"question_id": "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f", "choice_id": "x" * 25},
        {"question_id": "not-a-uuid", "choice_id": "start"},
        {"question_id": "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f", "choice_id": "start", "extra": 1},
    ],
)
def test_plan_answer_rejects_bad_bodies(body):
    with pytest.raises(ValidationError):
        PlanAnswer.model_validate(body)


def test_plan_answer_accepts_valid():
    assert PlanAnswer.model_validate({"question_id": "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f", "choice_id": "nat_2"}).choice_id == "nat_2"
