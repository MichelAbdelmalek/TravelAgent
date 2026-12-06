"""Contract 1.9 (cycle 8): the optional request fields `arranged` and `skip_dates`; the result schema is unchanged."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.llm.schema import tool_schema
from app.models.brief import TripBrief
from app.models.request import PlanRequest
from app.models.result import PlanResult

from .conftest import load_example


def _with_dates(**kw):
    d = load_example("plan_request_1_9.json")
    d["dates"] = {**d["dates"], **kw}
    return d


def test_request_19_example_validates():
    r = PlanRequest.model_validate(load_example("plan_request_1_9.json"))
    assert r.preferences.accommodation.arranged is True
    assert [d.isoformat() for d in r.dates.skip_dates] == ["2027-10-24", "2027-10-29"]
    again = PlanRequest.model_validate(json.loads(r.model_dump_json()))
    assert again == r


def test_request_10_example_still_validates_with_defaults():
    r = PlanRequest.model_validate(load_example("plan-request.json"))
    assert r.preferences.accommodation.arranged is False and r.dates.skip_dates == []


def test_skip_dates_are_sorted_on_input():
    r = PlanRequest.model_validate(_with_dates(skip_dates=["2027-10-29", "2027-10-24"]))
    assert [d.isoformat() for d in r.dates.skip_dates] == ["2027-10-24", "2027-10-29"]


@pytest.mark.parametrize("skip", [
    ["2027-10-20"],                       # first day
    ["2027-11-05"],                       # last day
    ["2027-10-19"],                       # before the trip
    ["2027-11-06"],                       # after the trip
    ["2027-10-24", "2027-10-24"],         # duplicate
    [f"2027-10-{d}" for d in range(21, 32)],  # more than 10
])
def test_bad_skip_dates_rejected(skip):
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(_with_dates(skip_dates=skip))


def test_skip_dates_rejected_in_flexible_mode():
    d = load_example("plan-request.json")
    d["dates"]["skip_dates"] = ["2027-05-10"]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(d)


def test_arranged_rejects_non_bool_and_unknown_fields():
    d = load_example("plan_request_1_9.json")
    d["preferences"]["accommodation"]["arranged"] = "yes"
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(d)
    d["preferences"]["accommodation"]["arranged"] = [1]
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(d)
    d = load_example("plan_request_1_9.json")
    d["preferences"]["accommodation"]["address"] = "x"
    with pytest.raises(ValidationError):
        PlanRequest.model_validate(d)


def test_result_19_example_and_older_results_parse():
    r = PlanResult.model_validate(load_example("plan_result_1_9.json"))
    assert r.contract_version == "1.9"
    assert r.hotels.city_stays[0].coverage_note and not r.hotels.city_stays[0].recommendations
    assert r.itinerary.days[-1].items[0].title == "Already planned by you"
    for name in ("plan_result_1_8.json", "plan_result_1_7.json", "plan-result.json"):
        PlanResult.model_validate(load_example(name))
    assert PlanResult.model_fields["contract_version"].default == "1.12"


def test_skip_dates_absent_from_the_planner_tool_schema():
    assert "skip_dates" in TripBrief.model_fields
    assert "skip_dates" not in json.dumps(tool_schema(TripBrief))
