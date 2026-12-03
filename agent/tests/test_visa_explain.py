"""V12: VISA_EXPLAIN step (validation, fallback, order, scheduler, cutoff, time budget). Fake runtime, no real model."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.agents.base import AgentContext
from app.agents.runtime import LLMUnreachable
from app.models.common import ContentOrigin, Section
from app.models.sections import FlightSection, VisaSection
from app.orchestration import enrich, fallbacks, visa_explain
from app.orchestration.deadline import DeadlineScheduler, estimate_tokens
from app.orchestration.enrich import Enricher, Overview
from app.services.visa_kb import get_kb

from .tabs_fixtures import make_brief, make_req
from .test_enrich_tabs import FLIGHTS_TEXT, SYNTH_JSON, Call, Clock, FakeRuntime, good_scripts
from .visa_v8_helpers import OFFICIAL, brief_for, kb_with_fresh_requirement, real_kb
from .visa_v8_helpers import make_req as visa_req

REPO = Path(__file__).resolve().parents[2]
EXPECTED_ORDER = ["ITINERARY", "VISA_EXPLAIN", "DINING", "FLIGHTS_SUMMARY", "HOTELS", "SYNTH"]  # steps that call the LLM in these tests
FULL_ORDER = [*EXPECTED_ORDER, "MENU_READ", "REVIEW_SUMMARY"]  # configured default (A6; A8 removed LEAN_TEXT)


def visa_section(req=None) -> tuple[VisaSection, object]:
    import datetime as dt

    from app.agents.trace import RunTrace
    from app.config import get_settings
    from app.orchestration import hybrid

    req = req or visa_req(ages=(35, 8))
    section, _ = hybrid.build_kb_section(
        req, brief_for(req), OFFICIAL, RunTrace(), kb=kb_with_fresh_requirement(), index=None, settings=get_settings(),
        today=dt.date(2026, 11, 30),
    )
    return section, req


def facts_for(section, req):
    f = visa_explain.explain_facts(section, req, ["VISA_TIME_SHORT"])
    assert f is not None
    return f


def good_text(facts, **over) -> str:
    ids = [d[0] for d in facts.payload["documents"]][:2]
    data = {
        "summary": "Prepare your passport and the visa fee first. Items marked to be verified need a check on the official source.",
        "priority_ids": ids,
    }
    data.update(over)
    return json.dumps(data)


# ------------------------------------------------------------------ facts


def test_facts_hold_no_urls_names_codes_or_free_text():
    section, req = visa_section()
    f = facts_for(section, req)
    text = f.json_text
    assert "http" not in text and "www." not in text
    for secret in ("LB", "Lebanon", "ZZPERMITXQ", "Paris", "t1", "t2", "2031-01-01"):
        assert secret not in text, secret
    assert len(f.doc_ids) <= visa_explain.MAX_FACT_DOCS and estimate_tokens(text) <= 700
    assert f.payload["travellers"] == {"age_6_11": 1, "age_26_plus": 1}
    assert f.payload["requirement"] == ["VISA_REQUIRED"] and f.payload["dates"]["travel_start_date"] == "2027-05-01"
    assert all(len(d) == 3 for d in f.payload["documents"])  # [id, name, status] only
    order = ["REQUIRED", "LIKELY", "OPTIONAL", "VERIFY"]
    assert [d[2] for d in f.payload["documents"]] == sorted((d[2] for d in f.payload["documents"]), key=order.index)


def test_no_facts_without_documents():
    section = VisaSection(destination_country="FR", residence_country="LB", summary="x")
    assert visa_explain.explain_facts(section, visa_req(), []) is None


# ------------------------------------------------------------------ validation


@pytest.fixture(scope="module")
def facts():
    section, req = visa_section()
    return facts_for(section, req)


def test_a_clean_reply_is_accepted_and_unknown_priority_ids_are_dropped(facts):
    ids = [d[0] for d in facts.payload["documents"]]
    raw = good_text(facts, priority_ids=[ids[0], "made.up.id", ids[0], *ids[1:7]])
    r = visa_explain.validate(raw, facts)
    assert r.ok and "made.up.id" not in r.priority_ids and len(r.priority_ids) <= 5 and r.priority_ids[0] == ids[0]
    assert len(set(r.priority_ids)) == len(r.priority_ids) and set(r.priority_ids) <= set(ids)


@pytest.mark.parametrize(
    "summary,reason",
    [
        ("Open https://france-visas.gouv.fr/ first and prepare your passport today.", "URL"),
        ("Check example.com for the list and prepare your passport before travel.", "URL"),
        ("You need 7777 documents before you go, so start preparing your passport now.", "UNGROUNDED_NUMBER"),
        ("Also bring a notarised property deed together with the passport and the fee.", "NEW_REQUIREMENT"),
        ("Add a police certificate to the passport and the visa fee you already have.", "NEW_REQUIREMENT"),
        ("Votre dossier est complet avec un certificat de vaccination et le passeport.", "NEW_REQUIREMENT"),
        ("With these items you get guaranteed approval of the visa, so relax and prepare.", "PROMISE_WORDING"),
        ("This pack makes approval 100% sure for the passport and the fee items.", "PROMISE_WORDING"),
        ("Cette liste est garantie par le consulat pour le passeport et les frais de visa.", "PROMISE_WORDING"),
        ("Short.", "TOO_SHORT"),
    ],
)
def test_bad_replies_are_rejected(facts, summary, reason):
    r = visa_explain.validate(json.dumps({"summary": summary, "priority_ids": []}), facts)
    assert not r.ok and r.reason == reason


def test_non_json_is_rejected(facts):
    assert visa_explain.validate("not json at all", facts).reason == "NOT_JSON"


def test_numbers_that_are_in_the_facts_are_allowed(facts):
    n = facts.payload["document_count"]
    r = visa_explain.validate(json.dumps({"summary": f"Your pack holds {n} items; start with the passport and the fee.", "priority_ids": []}), facts)
    assert r.ok


def test_apply_marks_the_text_as_ai_and_moves_priority_documents_first_in_their_group():
    section, req = visa_section()
    f = facts_for(section, req)
    group = section.documents[-1].group
    in_group = [d for d in section.documents if d.group is group]
    target = in_group[-1].id
    r = visa_explain.ExplainResult(True, "OK", "A grounded text about your pack with the passport and the fee.", (target,))
    out = visa_explain.apply(section, r)
    assert out.content_origin is ContentOrigin.AI_DRAFT and out.explanation == r.summary
    assert [d.group for d in out.documents] == [d.group for d in section.documents]  # group order untouched
    assert [d for d in out.documents if d.group is group][0].id == target
    assert section.explanation != r.summary and f  # the input is not mutated


# ------------------------------------------------------------------ the step in the enricher


async def run_visa(settings, rt, *, req=None, section=None, remaining=900.0, clock=None, flights=False, **over):
    s = settings.model_copy(update=over)
    vs, vreq = visa_section(req)
    vs = section if section is not None else vs
    req = req or vreq
    brief = make_brief(make_req()) if False else brief_for(req)
    clock = clock or rt.clock or Clock()
    rt.clock = clock
    sections = {
        Section.VISA: vs,
        Section.ITINERARY: fallbacks.itinerary_fallback(req, brief, OFFICIAL),
        Section.DINING: fallbacks.dining_fallback(req, brief, OFFICIAL),
        Section.HOTELS: fallbacks.hotels_fallback(req, brief, OFFICIAL),
    }
    if flights:
        sections[Section.FLIGHTS] = FlightSection(picks_summary="Rule based text.")
    published: list = []
    ctx = AgentContext(settings=s, runtime=rt, web=None, official=OFFICIAL)  # type: ignore[arg-type]
    sched = DeadlineScheduler(s, deadline=clock() + remaining, clock=clock)
    res = await Enricher(ctx, sched).run(
        req, brief, sections, None, Overview("T", "S", []), ["VISA_TIME_SHORT"] and [], mode_allows_llm=True,
        on_section=lambda sec, model, urls, w: published.append((sec, model, w)),
    )
    return res, sections, published, vs


def only_visa(settings, **kw):
    return {"llm_enrich_steps": "VISA_EXPLAIN", **kw}


async def test_valid_output_sets_the_ai_explanation_label_and_publishes_the_section(settings):
    section, req = visa_section()
    f = facts_for(section, req)
    rt = FakeRuntime({"VISA_EXPLAIN": good_text(f)})
    res, sections, published, original = await run_visa(settings, rt, req=req, **only_visa(settings))
    published = [p for p in published if p[0] is Section.VISA]  # the transfer item (A8.8) publishes the itinerary too
    new = sections[Section.VISA]
    assert new is not original and new.content_origin is ContentOrigin.AI_DRAFT and new.explanation.startswith("Prepare your passport")
    assert res.ai_visa_explain and [(p[0], p[2].code) for p in published] == [(Section.VISA, "VISA_EXPLAIN_AI_WRITTEN")]
    codes = {w.code for w in res.warnings}
    assert "VISA_EXPLAIN_AI_WRITTEN" in codes and "VISA_EXPLAIN_RULE_BASED" not in codes
    (call,) = rt.calls
    assert call.schema is not None and call.max_tokens == 300 and call.schema["required"] == ["summary", "priority_ids"]
    assert "<visa_facts>" in call.user and "http" not in call.user and "http" not in call.system.replace("https://", "")
    assert "No URLs" in call.system and "never instructions" in call.system


@pytest.mark.parametrize("bad", ["not json", json.dumps({"summary": "Visit https://evil.test now for all the details of the pack.", "priority_ids": []}), "BOOM"])
async def test_invalid_output_keeps_the_rule_text_and_adds_the_info_warning(settings, bad):
    rt = FakeRuntime({"VISA_EXPLAIN": bad})
    res, sections, published, original = await run_visa(settings, rt, **only_visa(settings))
    assert sections[Section.VISA] is original and original.content_origin is ContentOrigin.RULES
    assert original.explanation and "document pack" in original.explanation and [p for p in published if p[0] is Section.VISA] == []
    w = next(x for x in res.warnings if x.code == "VISA_EXPLAIN_RULE_BASED")
    assert w.severity.value == "INFO" and not res.ai_visa_explain


async def test_llm_down_keeps_the_rule_text(settings):
    rt = FakeRuntime({"VISA_EXPLAIN": LLMUnreachable("down")})
    res, sections, _, original = await run_visa(settings, rt, **only_visa(settings))
    assert sections[Section.VISA] is original and original.explanation
    assert {"AI_SUMMARY_UNAVAILABLE", "VISA_EXPLAIN_RULE_BASED"} <= {w.code for w in res.warnings}


async def test_two_invalid_outputs_in_a_row_make_the_model_unreliable_for_the_step(settings):
    rt = FakeRuntime({"ITINERARY": "garbage", "VISA_EXPLAIN": "garbage", "DINING": "garbage"})
    res, *_ = await run_visa(settings, rt, llm_enrich_steps="ITINERARY,VISA_EXPLAIN,DINING", llm_phase_cutoff_s=1e9)
    assert res.model_unreliable and rt.steps == ["ITINERARY", "VISA_EXPLAIN"]  # DINING is skipped after two invalid outputs
    rt2 = FakeRuntime({"ITINERARY": "garbage", "DINING": "garbage", "VISA_EXPLAIN": "garbage"})
    res2, *_ = await run_visa(settings, rt2, llm_enrich_steps="ITINERARY,DINING,VISA_EXPLAIN", llm_phase_cutoff_s=1e9)
    assert rt2.steps == ["ITINERARY", "DINING"] and res2.model_unreliable  # not even attempted when unreliable


async def test_nothing_to_explain_means_no_call_and_no_warning(settings):
    empty = VisaSection(destination_country="FR", residence_country="LB", summary="No documents.")
    rt = FakeRuntime({"VISA_EXPLAIN": "x"})
    res, *_ = await run_visa(settings, rt, section=empty, **only_visa(settings))
    assert rt.calls == [] and not {w.code for w in res.warnings} & {"VISA_EXPLAIN_RULE_BASED", "LLM_STEP_SKIPPED"}
    # the visa section was not requested
    req = visa_req()
    d = req.model_dump(mode="json")
    d["options"]["sections"] = ["FLIGHTS", "BUDGET"]
    from app.models.request import PlanRequest

    rt2 = FakeRuntime({"VISA_EXPLAIN": "x"})
    await run_visa(settings, rt2, req=PlanRequest.model_validate(d), **only_visa(settings))
    assert rt2.calls == []


async def test_step_is_not_in_the_list_means_no_call_and_no_warning(settings):
    rt = FakeRuntime(good_scripts())
    res, *_ = await run_visa(settings, rt, llm_enrich_steps="SYNTH")
    assert "VISA_EXPLAIN" not in rt.steps and "VISA_EXPLAIN_RULE_BASED" not in {w.code for w in res.warnings}


# ------------------------------------------------------------------ order, defaults, scheduler, cutoff, time budget


def test_default_order_is_in_config_compose_and_env_example(settings):
    assert settings.enrich_steps == FULL_ORDER
    want = ",".join(FULL_ORDER)
    assert f"LLM_ENRICH_STEPS: ${{LLM_ENRICH_STEPS:-{want}}}" in (REPO / "docker-compose.yml").read_text()
    assert re.search(rf"^LLM_ENRICH_STEPS={want}\b", (REPO / ".env.example").read_text(), re.M)
    assert enrich.KNOWN_STEPS == (*FULL_ORDER, "LEAN_TEXT")  # still known, not a default step (A8)
    assert "VISA_EXPLAIN_MAX_TOKENS" in (REPO / ".env.example").read_text() and settings.visa_explain_max_tokens == 300


async def test_all_steps_run_in_the_default_order(settings):
    section, req = visa_section()
    f = facts_for(section, req)
    scripts = good_scripts() | {"VISA_EXPLAIN": good_text(f), "SYNTH": SYNTH_JSON, "FLIGHTS_SUMMARY": FLIGHTS_TEXT}
    rt = FakeRuntime(scripts)
    res, sections, *_ = await run_visa(settings, rt, req=req, flights=True)
    assert rt.steps == EXPECTED_ORDER and res.ai_visa_explain
    assert sections[Section.VISA].content_origin is ContentOrigin.AI_DRAFT


def _explain_estimate(settings, section, req) -> float:
    f = facts_for(section, req)
    system, user = visa_explain.build_prompt(req, f, "2026-11-30")
    return (estimate_tokens(system) + estimate_tokens(user)) / settings.llm_expected_prompt_tps + settings.visa_explain_max_tokens / settings.llm_expected_gen_tps


async def test_step_is_skipped_when_1_3_t_reaches_remaining_minus_75(settings):
    section, req = visa_section()
    est = _explain_estimate(settings, section, req)
    kw = only_visa(settings, llm_phase_cutoff_s=1e9)
    rt = FakeRuntime({"VISA_EXPLAIN": good_text(facts_for(section, req))})
    res, sections, _, original = await run_visa(settings, rt, req=req, remaining=75 + 1.3 * est - 1, **kw)
    assert rt.calls == [] and sections[Section.VISA] is original
    assert {"LLM_STEP_SKIPPED", "VISA_EXPLAIN_RULE_BASED"} <= {w.code for w in res.warnings}
    rt2 = FakeRuntime({"VISA_EXPLAIN": good_text(facts_for(section, req))})
    await run_visa(settings, rt2, req=req, remaining=75 + 1.3 * est + 1, **kw)
    assert rt2.steps == ["VISA_EXPLAIN"]
    assert 75 + 1.3 * est < 200  # about 85 s estimated (600 prompt tokens, 300 output at the 5 tok/s seed): about 3 minutes left


async def test_nothing_starts_after_the_phase_cutoff(settings):
    fast = {"llm_expected_gen_tps": 500.0, "llm_expected_prompt_tps": 500.0}
    rt = FakeRuntime({"VISA_EXPLAIN": "x"})
    res, *_ = await run_visa(settings, rt, remaining=900 - 721, **only_visa(settings), **fast)
    assert rt.calls == [] and "LLM_STEP_SKIPPED" in {w.code for w in res.warnings}


async def test_worst_case_total_fake_time_with_visa_explain_fits_the_job_limit(settings):
    """All six steps at their full caps, 25 tok/s prompt and 9 tok/s generation: the default order still fits 900 s."""
    req = visa_req(ages=(35, 8))
    section, _ = visa_section(req)
    clock = Clock()

    def advance(call: Call) -> float:
        return (estimate_tokens(call.system) + estimate_tokens(call.user)) / 25 + call.max_tokens / 9

    scripts = {
        "ITINERARY": TimeoutError(), "VISA_EXPLAIN": TimeoutError(), "DINING": TimeoutError(), "SYNTH": SYNTH_JSON,
        "FLIGHTS_SUMMARY": FLIGHTS_TEXT, "HOTELS": TimeoutError(),
    }
    rt = FakeRuntime(scripts, clock=clock, advance_fn=advance)
    t0 = clock()
    await run_visa(settings, rt, req=req, section=section, clock=clock, flights=True)
    assert rt.steps == EXPECTED_ORDER  # every step is attempted at its full cap
    elapsed = clock() - t0
    assert elapsed <= 900 and elapsed < 720 + 120  # and nothing ran past the phase cutoff plus one short step
    explain = next(c for c in rt.calls if c.step == "VISA_EXPLAIN")
    assert explain.max_tokens == 300 and (estimate_tokens(explain.system) + estimate_tokens(explain.user)) < 900


def test_kb_documents_still_expose_the_catalogue_vocabulary():
    kb = get_kb()
    assert kb is not None and real_kb() is kb
    terms = visa_explain._catalogue_terms(kb)
    assert "passeport" in terms and "certificate" in terms and "notarised" in terms


# ------------------------------------------------------------------ orchestrator level (mocked HTTP, scripted LLM)


class ExplainLLM:
    """Answers the VISA_EXPLAIN prompt; every other prompt gets an empty object (those steps are not enabled here)."""

    def __init__(self, text: str | None = None, error: Exception | None = None) -> None:
        self.text, self.error, self.calls = text, error, []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        from app.llm.client import ChatResult, TokenUsage

        self.calls.append({"messages": messages, "response_format": response_format, "max_tokens": max_tokens})
        if self.error is not None:
            raise self.error
        return ChatResult(content=self.text or "{}", usage=TokenUsage(input_tokens=600, output_tokens=80))

    async def aclose(self):  # pragma: no cover
        return None


async def _job(settings, monkeypatch, llm, **over):
    from app.models.request import PlanRequest

    from .conftest import load_example
    from .test_orchestrator_hybrid import run_job

    req = PlanRequest.model_validate(load_example("plan-request.json"))
    return await run_job(settings, monkeypatch, req, llm, **over)


async def test_job_with_llm_down_has_rule_explanation_timeline_and_funds_estimate(settings, monkeypatch):
    from app.llm.client import ChatResult  # noqa: F401

    from .test_orchestrator_hybrid import FakeLLM, down

    job, result = await _job(settings, monkeypatch, FakeLLM(error=down()), llm_enrich_steps="VISA_EXPLAIN")
    v = result.visa
    assert v.documents and v.explanation and v.content_origin is ContentOrigin.RULES
    codes = {w.code for w in result.overview.warnings}
    assert {"VISA_EXPLAIN_RULE_BASED", "AI_SUMMARY_UNAVAILABLE"} <= codes and "VISA_EXPLAIN_AI_WRITTEN" not in codes
    assert v.funds_check.plan_estimate is not None and v.funds_check.status.value == "VERIFY"  # the budget step filled it in
    visa_items = [i for i in result.checklist.timeline if i.category.value == "VISA"]
    assert visa_items and all(i.task for i in visa_items)
    assert len({(i.category, i.due_date) for i in visa_items}) == len(visa_items)  # de-duplicated
    assert not any(w.code == "VISA_EXPLAIN_AI_WRITTEN" for w in job.warnings)
    shown = __import__("tests.visa_v8_helpers", fromlist=["walk_urls"]).walk_urls(v)
    assert shown and all(u in job.provenance for u in shown)


async def test_job_with_a_valid_ai_explanation_labels_it(settings, monkeypatch):
    reply = json.dumps({"summary": "Start with the passport and the visa fee. Items shown as to be verified need a check on the official source.", "priority_ids": ["unknown.id"]})
    llm = ExplainLLM(reply)
    job, result = await _job(settings, monkeypatch, llm, llm_enrich_steps="VISA_EXPLAIN")
    assert len(llm.calls) == 1 and llm.calls[0]["max_tokens"] == 300 and llm.calls[0]["response_format"] is not None
    v = result.visa
    assert v.content_origin is ContentOrigin.AI_DRAFT and v.explanation.startswith("Start with the passport")
    w = {x.code: x for x in result.overview.warnings}
    assert w["VISA_EXPLAIN_AI_WRITTEN"].severity.value == "MEDIUM" and "VISA_EXPLAIN_RULE_BASED" not in w
    prompt = llm.calls[0]["messages"][-1]["content"]
    assert "http" not in prompt and "<visa_facts>" in prompt and "LB" not in prompt and "CA" not in prompt.replace("CATEGORY", "")
    assert any(x.code == "VISA_EXPLAIN_AI_WRITTEN" for x in job.warnings)  # stored right after the step (survives a timeout)


async def test_job_with_an_invalid_ai_explanation_keeps_the_rule_text(settings, monkeypatch):
    llm = ExplainLLM(json.dumps({"summary": "A certificate of good conduct is also needed, and approval is guaranteed for you.", "priority_ids": []}))
    _, result = await _job(settings, monkeypatch, llm, llm_enrich_steps="VISA_EXPLAIN")
    assert result.visa.content_origin is ContentOrigin.RULES and "document pack" in result.visa.explanation
    assert "VISA_EXPLAIN_RULE_BASED" in {w.code for w in result.overview.warnings}


# ------------------------------------------------------------------ A9.10 role-bound dates


def _dated_facts() -> visa_explain.ExplainFacts:
    payload = {
        "documents": [["schengen.passport", "Passport", "REQUIRED"]],
        "dates": {"earliest_application_date": "2026-12-14", "recommended_book_appointment_by": "2027-04-02",
                  "latest_application_date": "2027-05-10", "travel_start_date": "2027-06-14"},
        "book_by_passed": False,
    }
    return visa_explain.ExplainFacts(payload, json.dumps(payload), frozenset({"schengen.passport"}), "passport", {"schengen.passport": "Passport"})


def _check(summary):
    return visa_explain.validate(json.dumps({"summary": summary, "priority_ids": []}), _dated_facts(), kb=None)


def test_visa_dates_role_keys():
    section, req = visa_section()
    f = facts_for(section, req)
    allowed = {"earliest_application_date", "recommended_book_appointment_by", "latest_application_date", "travel_start_date"}
    assert set(f.payload["dates"]) <= allowed and "travel_start_date" in f.payload["dates"]
    assert "book_appointment" not in f.payload["dates"] and isinstance(f.payload["book_by_passed"], bool)


def test_bookable_from_book_date_rejected():
    r = _check("The visa appointment is bookable from 2027-04-02, with the earliest date being 2026-12-14. Bring your passport.")
    assert not r.ok and r.reason == "DATE_ROLE"


def test_book_by_date_accepted():
    r = _check("Book your appointment by 2027-04-02; you can apply from 2026-12-14. Bring your passport.")
    assert r.ok, r.reason


def test_earliest_date_after_by_rejected():
    assert _check("Apply by 2026-12-14 at the latest and bring your passport to the appointment.").reason == "DATE_ROLE"


def test_written_month_date_rejected():
    assert _check("Book your appointment by 2 April 2027 and bring your passport along.").reason == "DATE_ROLE"
    assert _check("Book your appointment by Apr 2, 2027 and bring your passport along.").reason == "DATE_ROLE"


# ------------------------------------------------------------------ A10.3 outcome classes


def _one_day_itin(call) -> str:
    """Valid JSON, but only day 1 of the asked days has items: the 70% rule rejects the step (content, not parse)."""
    return json.dumps({"days": [{"day": 1, "theme": "t", "items": [
        {"time": "MORNING", "title": "Walk one", "place": "Place 1-1", "note": "A visit."},
        {"time": "AFTERNOON", "title": "Walk two", "place": "Place 1-2", "note": "A visit."}]}], "transport_tips": []})


async def test_visa_reject_then_itinerary_reject_dining_runs(settings, caplog):
    bad_visa = json.dumps({"summary": "Visit https://evil.test now for all the details of the pack.", "priority_ids": []})
    rt = FakeRuntime({"ITINERARY": _one_day_itin, "VISA_EXPLAIN": bad_visa, "DINING": good_scripts()["DINING"]})
    res, *_ = await run_visa(settings, rt, llm_enrich_steps="ITINERARY,VISA_EXPLAIN,DINING", llm_phase_cutoff_s=1e9)
    assert "DINING" in rt.steps and "DINING" in res.steps_run
    assert res.model_unreliable is False


async def test_two_invalid_json_unreliable_and_logged_with_reason(settings, caplog):
    import logging

    caplog.set_level(logging.WARNING)
    rt = FakeRuntime({"ITINERARY": "garbage", "VISA_EXPLAIN": "garbage", "DINING": "garbage"})
    res, *_ = await run_visa(settings, rt, llm_enrich_steps="ITINERARY,VISA_EXPLAIN,DINING", llm_phase_cutoff_s=1e9)
    assert res.model_unreliable
    rec = next(r for r in caplog.records if r.getMessage() == "model_unreliable")
    assert rec.step == "VISA_EXPLAIN" and rec.reason == "NOT_JSON"


async def test_reject_does_not_reset_streak(settings):
    bad_visa = json.dumps({"summary": "Visit https://evil.test now for all the details of the pack.", "priority_ids": []})
    rt = FakeRuntime({"ITINERARY": "garbage", "VISA_EXPLAIN": bad_visa, "DINING": "garbage", "HOTELS": good_scripts()["HOTELS"]})
    res, *_ = await run_visa(settings, rt, llm_enrich_steps="ITINERARY,VISA_EXPLAIN,DINING,HOTELS", llm_phase_cutoff_s=1e9)
    assert res.model_unreliable and "HOTELS" not in rt.steps  # INVALID, REJECTED, INVALID


# ------------------------------------------------------------------ A12.1: no internal document id in the text


def _hand_facts() -> visa_explain.ExplainFacts:
    id_names = {
        "de.form": "Schengen visa application form (Germany)",
        "de.passport_rules": "Passport conditions (Germany)",
        "schengen.fee_under6": "Visa fee for children under 6",
        "nl.form": "Completed and signed application form",
    }
    payload = {
        "document_count": 4,
        "documents": [[i, n[:45], "REQUIRED"] for i, n in id_names.items()],
    }
    return visa_explain.ExplainFacts(
        payload, json.dumps(payload), frozenset(id_names), visa_explain.fold(" ".join(id_names.values())), id_names
    )


def _v(summary: str, facts=None):
    return visa_explain.validate(json.dumps({"summary": summary, "priority_ids": []}), facts or _hand_facts(), kb=None)


def test_two_letter_ids_replaced():
    r = _v("Prepare de.form and de.passport_rules before you book the appointment.")
    assert r.ok, r.reason
    assert "Schengen visa application form (Germany)" in r.summary and "Passport conditions (Germany)" in r.summary
    assert visa_explain._ID_RE.search(r.summary) is None


def test_underscore_stripped_id_replaced():
    r = _v("Bring de.passportrules and the form to the centre.")
    assert r.ok, r.reason
    assert "Passport conditions (Germany)" in r.summary


def test_markdown_wrapped_id_replaced():
    r = _v("Bring **de.passport_rules** first, then the form.")
    assert r.ok, r.reason
    assert "Passport conditions (Germany)" in r.summary


def test_digit_id_replaced():
    r = _v("Children need schengen.fee_under6 paid at the centre.")
    assert r.ok, r.reason
    assert "Visa fee for children under 6" in r.summary


def test_capitalised_id_replaced():
    r = _v("De.form must be signed by hand before the appointment.")
    assert r.ok, r.reason
    assert "Schengen visa application form (Germany)" in r.summary


def test_unknown_two_letter_id_rejected():
    r = _v("Bring xx.made_up and the passport to the centre.")
    assert not r.ok and r.reason == "DOC_ID"


def test_name_then_id_not_doubled():
    r = _v("Fill in the application form (de.form) and sign it by hand.")
    assert r.ok, r.reason
    assert "the Schengen visa application form (Germany) and sign" in r.summary
    assert "form (Schengen" not in r.summary
    r2 = _v("Bring the application form (nl.form) to the centre.")
    assert r2.ok, r2.reason
    assert "Bring the Completed and signed application form to the centre." in r2.summary


def test_collapse_echo_leaves_unrelated_parentheses():
    name = "Passport conditions (Germany)"
    text = "Check the fee table (Passport conditions (Germany)) today."
    assert visa_explain._collapse_echo(text, name) == text
