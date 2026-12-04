"""Contract 1.8 (cycle 4): example validates, older payloads still parse, new fields hidden from LLM schemas."""

import json

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    EntryResearchInfo,
    EntryResearchReason,
    FlightOption,
    ItemKind,
    ItineraryItem,
    VisaSection,
)

from .conftest import load_example

NEW_HIDDEN = ("figure_low", "event_source")


def test_example_18_validates_and_roundtrips():
    r = PlanResult.model_validate(load_example("plan_result_1_8.json"))
    assert r.contract_version == "1.8"
    assert r.visa.entry_research[0].reason is EntryResearchReason.NO_MATCH
    assert r.flights.options[0].figure_low is not None
    ev = [i for d in r.itinerary.days for i in d.items if i.item_kind is ItemKind.EVENT]
    assert len(ev) == 1 and ev[0].event_source is not None
    again = PlanResult.model_validate(json.loads(r.model_dump_json()))
    assert again.itinerary.days[1].items[-1].event_source.url.startswith("https://")


def test_older_examples_still_parse():
    for name in ("plan_result_1_7.json", "plan_result_1_6.json", "plan_result_1_5.json", "plan_result_1_4.json",
                 "plan-result.json"):
        r = PlanResult.model_validate(load_example(name))
        assert all(o.figure_low is None for o in r.flights.options)
        assert all(e.reason is None for e in (r.visa.entry_research or []))
    assert PlanResult.model_fields["contract_version"].default == "1.10"


def test_new_fields_absent_from_llm_tool_schemas():
    for model in (FlightOption, ItineraryItem, EntryResearchInfo, VisaSection):
        text = json.dumps(tool_schema(model))
        for name in NEW_HIDDEN + ("reason",) if model is EntryResearchInfo else NEW_HIDDEN:
            assert f'"{name}"' not in text, (model.__name__, name)


def test_event_kind_and_reason_round_trip():
    assert ItemKind("EVENT") is ItemKind.EVENT
    info = EntryResearchInfo(nationality="EG", destination="NL", outcome="NOT_FOUND", reason="NO_RESULTS")
    assert EntryResearchInfo.model_validate_json(info.model_dump_json()).reason is EntryResearchReason.NO_RESULTS
    for r in EntryResearchReason:
        assert EntryResearchReason(r.value) is r
