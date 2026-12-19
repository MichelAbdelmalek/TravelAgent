"""Contract 1.3 (visa): server-only fields, safe defaults, 1.2 compatibility, examples."""

import json
import pathlib

import pytest
from pydantic import ValidationError

from app.llm.schema import tool_schema
from app.models.common import (
    AmountKind,
    ChecklistKind,
    ContentOrigin,
    DocGroup,
    FactOrigin,
    FactRef,
    VisaStepKind,
)
from app.models.result import PlanResult
from app.models.sections import (
    RequiredDocument,
    Requirement,
    TravelerVisa,
    VisaApplication,
    VisaFee,
    VisaSection,
    VisaStep,
)

from .conftest import load_example

NEW_VISA_KEYS = (
    "entry_data", "timeline", "tips", "funds_check", "extra_official_items", "explanation", "content_origin", "kb_version",
)
NEW_TRAVELER_KEYS = ("fact", "by_nationality", "best_nationality", "max_stay_days", "checklist_kind", "checker_link")
SERVER_ONLY_NAMES = (
    *NEW_TRAVELER_KEYS, *NEW_VISA_KEYS, "candidates", "channel_confirmed", "kind", "amount_kind", "id", "group",
    "status", "prepare_tips", "server_only",
)


def _props(node):
    if "properties" in node:
        return node["properties"]
    for opt in node.get("anyOf", []):
        if "properties" in opt:
            return opt["properties"]
    raise AssertionError(node)


def test_server_only_fields_hidden_from_llm_schema():
    schema = tool_schema(VisaSection)
    text = json.dumps(schema)
    props = schema["properties"]
    for name in SERVER_ONLY_NAMES:
        assert name not in props, name
    assert {"summary", "per_traveler", "application", "steps", "fees", "documents", "sources"} <= props.keys()
    for nested, hidden in (
        (props["per_traveler"]["items"], NEW_TRAVELER_KEYS),
        (props["application"], ("candidates", "channel_confirmed")),
        (props["steps"]["items"], ("kind", "fact")),
        (props["fees"]["items"], ("fact", "amount_kind")),
        (props["documents"]["items"], ("id", "group", "status", "prepare_tips", "fact")),
        (props["processing_time"], ("fact",)),
    ):
        assert not set(hidden) & _props(nested).keys(), hidden
    assert "required" in props["documents"]["items"]["properties"]
    for leaked in ("server_only", "origin", "last_checked", "stale", "upstream_terms_verified", "source_id"):
        assert f'"{leaked}"' not in text, leaked


def test_defaults_for_older_payloads():
    v = VisaSection.model_validate({"destination_country": "FR", "residence_country": "AE", "summary": "x"})
    assert v.entry_data is None and v.timeline == [] and v.tips == [] and v.funds_check is None
    assert v.extra_official_items == [] and v.explanation is None and v.kb_version is None
    assert v.content_origin is ContentOrigin.RULES
    t = TravelerVisa.model_validate({"traveler_ref": "t1", "requirement": "VISA_FREE"})
    assert t.checklist_kind is ChecklistKind.UNKNOWN and t.by_nationality == [] and t.fact is None
    assert t.best_nationality is None and t.checker_link is None and t.max_stay_days is None
    d = RequiredDocument.model_validate({"name": "Passport"})
    assert d.required is True and d.status is None and d.group is DocGroup.OTHER and d.prepare_tips == [] and d.id is None
    assert VisaFee.model_validate({"label": "x"}).amount_kind is AmountKind.OFFICIAL
    assert VisaStep.model_validate({"order": 1, "title": "x"}).kind is VisaStepKind.OTHER
    a = VisaApplication.model_validate({})
    assert a.candidates == [] and a.channel_confirmed is False
    assert Requirement("NO_ADMISSION") is Requirement.NO_ADMISSION
    assert FactRef.model_validate({"origin": "RULE"}).stale is False


def test_caps_truncate_instead_of_failing():
    v = VisaSection.model_validate(
        {
            "destination_country": "FR", "residence_country": "AE", "summary": "x",
            "documents": [{"name": f"d{i}"} for i in range(60)],
            "timeline": [{"id": f"t{i}", "date": "2027-01-01", "label": "x", "kind": "TRAVEL"} for i in range(9)],
            "tips": [{"id": f"g{i}", "title": "x", "text": "y"} for i in range(20)],
        }
    )
    assert len(v.documents) == 40 and len(v.timeline) == 6 and len(v.tips) == 12


def test_bad_source_id_rejected():
    with pytest.raises(ValidationError):
        FactRef.model_validate({"origin": "CURATED", "source_id": "Bad Id!"})


def test_example_validates_and_round_trips():
    res = PlanResult.model_validate(load_example("plan-result.json"))
    assert res.contract_version == "1.3"
    v = res.visa
    assert v is not None
    t1, t2 = v.per_traveler
    assert t1.checklist_kind is ChecklistKind.CONSULAR_VISA and t1.best_nationality == "LB"
    assert t1.checker_link is not None and t1.checker_link.trust.value == "COMMERCIAL"
    assert t2.best_nationality == "CA" and t2.checklist_kind is ChecklistKind.VISA_FREE_ENTRY
    assert any(e.fact and e.fact.origin is FactOrigin.DATASET for e in t2.by_nationality)
    assert v.entry_data is not None and v.entry_data.licence == "MIT"
    assert v.application is not None
    assert {a.domain for a in v.application.candidates} == {"visa.vfsglobal.com", "ae-fr.tlscontact.com"}
    assert [x.kind.value for x in v.timeline] == ["EARLIEST", "BOOK_APPOINTMENT", "LATEST", "TRAVEL"]
    assert v.tips and v.funds_check and v.funds_check.status.value == "VERIFY" and v.extra_official_items
    assert any(f.amount_kind is AmountKind.PROVIDER_SEE_LINK and f.fee is None for f in v.fees)
    assert {d.group for d in v.documents} >= {DocGroup.FINANCES, DocGroup.IDENTITY, DocGroup.MINORS}
    assert any(d.fact and d.fact.stale for d in v.documents)
    again = PlanResult.model_validate(json.loads(res.model_dump_json()))
    assert again == res


def test_malicious_example_validates():
    res = PlanResult.model_validate(load_example("plan-result-malicious.json"))
    assert res.contract_version == "1.3" and res.visa is not None
    assert res.visa.per_traveler[0].by_nationality[0].requirement is Requirement.NO_ADMISSION
    assert "javascript:" in res.model_dump_json()  # kept as data; the web app sanitises and re-validates


def test_contract_12_payload_still_parses():
    raw = load_example("plan-result.json")
    raw["contract_version"] = "1.2"
    v = raw["visa"]
    for k in NEW_VISA_KEYS:
        v.pop(k)
    for t in v["per_traveler"]:
        for k in NEW_TRAVELER_KEYS:
            t.pop(k)
    v["application"].pop("candidates")
    v["application"].pop("channel_confirmed")
    v["processing_time"].pop("fact")
    for s in v["steps"]:
        s.pop("kind")
        s.pop("fact")
    v["fees"] = [{k: x for k, x in f.items() if k not in ("fact", "amount_kind")} for f in v["fees"][:1]]
    v["documents"] = [
        {k: x for k, x in d.items() if k in ("name", "required", "applies_to", "detail", "tips")} for d in v["documents"][:2]
    ]
    res = PlanResult.model_validate(raw)
    assert res.visa is not None and res.visa.timeline == [] and res.visa.documents[0].status is None
    assert res.visa.per_traveler[0].checklist_kind is ChecklistKind.UNKNOWN
    assert res.visa.fees[0].amount_kind is AmountKind.OFFICIAL


def test_openapi_is_1_3_with_new_schemas():
    text = (pathlib.Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()
    assert 'version: "1.21"' in text  # superseded by 1.14 (entry-rule paste)
    for name in ("FactRef:", "NationalityEntry:", "VisaTimelineItem:", "VisaTip:", "FundsCheck:", "OfficialItem:",
                 "EntryDataInfo:", "NO_ADMISSION", "DocStatus:", "FactOrigin:", "maxItems: 40"):
        assert name in text, name
