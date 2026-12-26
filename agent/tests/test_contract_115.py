"""Contract 1.15: DATES_FLIGHT question with dated price options (additive, nullable fields)."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.models.status import PendingQuestion, PlanStatus, QuestionChoice

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def _schema_block(name: str) -> str:
    m = re.search(rf"^    {name}:\n(.*?)(?=^    [A-Za-z]+:\n)", SPEC, re.S | re.M)
    assert m, name
    return m.group(1)


def test_example_awaiting_dates_validates_against_model_and_schema_text():
    s = PlanStatus.model_validate(load_example("plan-status-awaiting-dates.json"))
    q = s.question
    assert q is not None and q.code == "DATES_FLIGHT" and 2 <= len(q.choices) <= 6
    assert (q.dates_checked, q.dates_priced) == (5, 3)
    for c in q.choices:
        assert c.start_date and c.end_date and c.price and c.figure_basis == "OBSERVED"
    assert q.default_choice in {c.id for c in q.choices}
    block = _schema_block("QuestionChoice") + _schema_block("PendingQuestion")
    for field in ("start_date", "end_date", "price", "figure_basis", "stops", "carriers", "tags", "dates_checked", "dates_priced"):
        assert f"{field}:" in block
    assert "DATES_FLIGHT" in block


def test_openapi_version_current():
    assert 'version: "1.23"' in SPEC


def test_question_choice_rejects_bad_carrier_and_tag():
    with pytest.raises(ValidationError):
        QuestionChoice(id="d_20270314", carriers=["<b>"])
    with pytest.raises(ValidationError):
        QuestionChoice(id="d_20270314", tags=["FREE_TEXT"])
    with pytest.raises(ValidationError):
        QuestionChoice(id="d_20270314", stops=6)
    with pytest.raises(ValidationError):
        QuestionChoice(id="d_20270314", carriers=["LH", "AF", "KL", "BA"])


def test_old_question_shape_still_valid():
    q = PendingQuestion.model_validate(load_example("plan-status-awaiting.json")["question"])
    assert q.dates_checked is None and q.choices[0].price is None and q.choices[0].carriers == []
