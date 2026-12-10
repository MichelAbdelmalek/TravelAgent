"""Task 4 of the pasted entry rule: one pasted entry rule changes one finished plan, nothing else."""

from __future__ import annotations

import logging

from app.agents.trace import RunTrace
from app.jobs.store import JobStore
from app.models.result import PlanResult
from app.orchestration.hybrid import VisaBuildInputs, build_kb_section
from app.services.visa_kb import get_kb
from app.services.visa_paste_apply import MAX_PASTES, NOTICE_CODE, apply_entry_paste

from .conftest import load_example
from .visa_v8_helpers import OFFICIAL, TODAY, brief_for, draft_real_kb, kb_without, make_req, real_kb

URL = "https://www.diplomatie.gouv.fr/en/entering-france"
EG_VISA = "Egyptian citizens need a visa to enter France."
EG_FREE = "Egyptian citizens do not need a visa to enter France."


def make_job(req, kb, store=None):
    job = (store or JobStore(3600, 10_000)).create(req)
    b = brief_for(req)
    section, w = build_kb_section(req, b, OFFICIAL, RunTrace(), kb=kb, index=None, today=TODAY)
    result = PlanResult.model_validate(load_example("plan-result.json"))
    result.visa, result.overview.warnings = section, list(w)
    job.warnings, job.result = list(w), result
    job.visa_inputs = VisaBuildInputs([], None, None, None, warnings=list(w))
    job.visa_context = (req, b)
    job.request = job.brief = None
    return job


def apply(job, kb, nat="EG", text=EG_VISA, url=URL):
    from app.config import get_settings

    return apply_entry_paste(job, nat, url, text, official=OFFICIAL, settings=get_settings(), today=TODAY, kb=kb, index=None)


def eg_req(**kw):
    return make_req(residence="EG", nats=("EG",), dest="FR", **kw)


def row(job, ref="t1"):
    return next(t for t in job.result.visa.per_traveler if t.traveler_ref == ref)


def test_unknown_pair_is_answered_by_the_paste():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    assert row(job).requirement.value == "UNKNOWN"
    res = apply(job, kb)
    assert res.status == "APPLIED" and res.entry == "VISA_REQUIRED" and res.comparison == "NO_ROW"
    t = row(job)
    assert t.requirement.value == "VISA_REQUIRED"
    assert t.fact.via_paste and t.fact.source is None and t.fact.confidence.value in ("MEDIUM", "LOW")


def test_draft_row_is_replaced_by_the_paste():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(), kb)
    res = apply(job, kb, text=EG_FREE)
    assert res.status == "APPLIED" and res.comparison == "REPLACED_DRAFT"
    assert row(job).requirement.value == "VISA_FREE" and row(job).fact.via_paste


def lb_job():
    kb = real_kb()
    return make_job(make_req(residence="LB", nats=("LB",), dest="FR"), kb), kb


def test_confirmed_row_wins_over_a_disagreeing_paste():
    job, kb = lb_job()
    res = apply(job, kb, nat="LB", text="Lebanese citizens do not need a visa to enter France.")
    assert res.status == "APPLIED" and res.comparison == "CONFIRMED_ROW_KEPT"
    assert row(job).requirement.value == "VISA_REQUIRED" and not row(job).fact.via_paste
    conflicts = [w for w in job.result.overview.warnings if w.code == "VISA_DATA_CONFLICT"]
    assert conflicts and conflicts[0].severity.value == "MEDIUM"


def test_confirmed_row_and_agreeing_paste_add_no_warning():
    job, kb = lb_job()
    res = apply(job, kb, nat="LB", text="Lebanese citizens need a visa to enter France.")
    assert res.status == "APPLIED"
    assert not [w for w in job.result.overview.warnings if w.code == "VISA_DATA_CONFLICT"]


def test_rule_pair_is_rejected_and_nothing_changes():
    for nat in ("FR", "DE"):
        kb = real_kb()
        job = make_job(make_req(residence=nat, nats=(nat,), dest="DE"), kb)
        before = job.result.model_dump()
        res = apply(job, kb, nat=nat, text=f"{nat} citizens need a visa to enter Germany.", url="https://www.auswaertiges-amt.de/x")
        assert res.status == "REJECTED" and job.result.model_dump() == before and job.pasted == {}


def test_nationality_not_in_the_party_is_rejected():
    job, kb = lb_job()
    assert apply(job, kb, nat="EG").status == "REJECTED"


def test_other_country_host_is_rejected():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    assert apply(job, kb, url="https://www.auswaertiges-amt.de/x").status == "REJECTED"
    assert apply(job, kb, url="http://www.diplomatie.gouv.fr/x").status == "REJECTED"


def test_needs_more_leaves_the_plan_unchanged():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    before, warns = job.result.model_dump(), list(job.warnings)
    res = apply(job, kb, text="Welcome to the website. Opening hours are 9 to 5.")
    assert res.status == "NEEDS_MORE" and res.missing and res.reason
    assert job.result.model_dump() == before and job.warnings == warns and job.pasted == {}


def test_second_paste_replaces_the_first():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    apply(job, kb, text=EG_VISA)
    apply(job, kb, text=EG_FREE)
    assert row(job).requirement.value == "VISA_FREE" and len(job.pasted) == 1


def test_seventh_pair_is_refused():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    job.pasted = {f"X{i}>FR": object() for i in range(MAX_PASTES)}  # type: ignore[misc]
    assert apply(job, kb).status == "REJECTED"


def test_overview_notice_is_added_once():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    apply(job, kb, text=EG_VISA)
    apply(job, kb, text=EG_FREE)
    for ws in (job.result.overview.warnings, job.warnings):
        assert [w.code for w in ws].count(NOTICE_CODE) == 1


def test_text_and_url_are_in_no_log_line(caplog):
    caplog.set_level(logging.DEBUG)
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    apply(job, kb, text=EG_VISA + " SECRETMARKER")
    assert "SECRETMARKER" not in caplog.text and "entering-france" not in caplog.text and "Egyptian citizens" not in caplog.text


def test_nothing_reaches_the_kb():
    kb = kb_without("req.eg.schengen")
    entries = kb.entries
    shared = get_kb()
    shared_entries = shared.entries if shared else None
    job = make_job(eg_req(), kb)
    apply(job, kb)
    assert kb.entries == entries and (get_kb().entries if shared else None) == shared_entries


def test_pasted_answer_is_never_called_found_by_search():  # final review I2
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    apply(job, kb)
    assert "ENTRY_RESEARCHED" not in [w.code for w in job.result.overview.warnings]
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(), kb)
    apply(job, kb, text=EG_FREE)
    texts = " ".join(w.message for w in job.result.overview.warnings)
    assert "found by search" not in texts and "found automatically" not in texts


def test_confirmed_row_kept_adds_no_changed_notice():  # final review I6a
    job, kb = lb_job()
    apply(job, kb, nat="LB", text="Lebanese citizens do not need a visa to enter France.")
    assert NOTICE_CODE not in [w.code for w in job.result.overview.warnings]


def test_a_nationality_already_answered_by_a_rule_in_the_party_is_rejected():  # final review I6b
    kb = real_kb()
    r = make_req(residence="LB", nats=("LB", "FR"), dest="DE")
    job = make_job(r, kb)
    res = apply(job, kb, nat="LB", text="Lebanese citizens need a visa to enter Germany.", url="https://www.auswaertiges-amt.de/x")
    assert res.status == "REJECTED" and job.pasted == {}


def test_notice_names_the_checklist_and_budget():  # final review I4
    from app.services.visa_paste_apply import NOTICE_TEXT

    assert "checklist" in NOTICE_TEXT and "budget" in NOTICE_TEXT


def test_apply_runs_under_the_job_lock(monkeypatch):  # final review I5
    from app.orchestration import hybrid

    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    seen = []
    real = hybrid.rebuild_visa_section

    def spy(*a, **k):
        seen.append(job.paste_lock.locked())
        return real(*a, **k)

    monkeypatch.setattr(hybrid, "rebuild_visa_section", spy)
    apply(job, kb)
    assert seen == [True]


def test_failed_job_drops_the_visa_copy():  # minor M1
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    store = JobStore(3600, 10_000)
    store._jobs[job.job_id] = job  # noqa: SLF001
    store.set_failed(job, "INTERNAL", "x")
    assert job.visa_inputs is None and job.visa_context is None and job.pasted == {}


def test_missing_build_inputs_get_their_own_reason():  # minor M2
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    job.visa_inputs = None
    res = apply(job, kb)
    assert res.status == "REJECTED" and "fallback was used" in (res.reason or "")


def test_swapped_warnings_stay_sorted_by_severity():  # minor M4
    job, kb = lb_job()
    apply(job, kb, nat="LB", text="Lebanese citizens do not need a visa to enter France.")
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "INFO": 3}
    sev = [order[w.severity.value] for w in job.result.overview.warnings]
    assert sev == sorted(sev)


def test_stale_ai_and_unavailable_notices_are_dropped():  # found in the real run
    from app.models.common import Severity, Warning_

    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(), kb)
    ai = Warning_(severity=Severity.MEDIUM, code="VISA_EXPLAIN_AI_WRITTEN", message="AI written")
    job.result.overview.warnings.append(ai)
    job.warnings.append(ai)
    assert "ENTRY_DATA_UNAVAILABLE" in [w.code for w in job.result.overview.warnings]
    apply(job, kb)
    for ws in (job.result.overview.warnings, job.warnings):
        codes = [w.code for w in ws]
        assert "VISA_EXPLAIN_AI_WRITTEN" not in codes and "ENTRY_DATA_UNAVAILABLE" not in codes


# ---- recompute after paste (2026-12-10): dated visa items and the lead-time warning follow the new answer


def _timeline(job):
    return job.result.checklist.timeline


def _visa_items(job):
    return [i for i in _timeline(job) if i.category.value == "VISA"]


def seed_dates(job):
    """What assemble() did when the plan was first built: the dated items and the lead-time warning of the first answer."""
    from app.orchestration.postprocess import _merge_timeline, deterministic_timeline

    req, brief = job.visa_context
    w, items = deterministic_timeline(req, brief, job.result.visa, False, TODAY)
    job.result.overview.warnings = [*job.result.overview.warnings, *w]
    job.result.checklist.timeline = _merge_timeline([], items)


def soon():
    import datetime as dt

    return TODAY + dt.timedelta(days=10)


def test_paste_no_visa_drops_visa_timeline_and_lead_warning():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    seed_dates(job)
    assert _visa_items(job) and any(w.code == "VISA_LEAD_TIME" for w in job.result.overview.warnings)
    apply(job, kb, text=EG_FREE)
    assert not _visa_items(job)
    assert not any(w.code == "VISA_LEAD_TIME" for w in job.result.overview.warnings + job.warnings)
    ins = [i for i in _timeline(job) if i.task.startswith("Buy travel insurance")]
    assert len(ins) == 1 and "visa appointment" not in ins[0].task


def test_paste_agreeing_with_a_draft_row_keeps_dated_visa_items():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    job.result.checklist.timeline = []  # the dates of the first build are gone
    apply(job, kb, text=EG_VISA)
    items = _visa_items(job)
    assert items and all(i.due_date is not None for i in items)
    assert any(w.code == "VISA_LEAD_TIME" for w in job.result.overview.warnings)


def test_paste_answering_an_unknown_row_invents_no_date():
    kb = kb_without("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    apply(job, kb, text=EG_VISA)
    assert all(i.due_date is not None for i in _visa_items(job))  # none, or dated by a known processing time


def test_second_paste_does_not_duplicate_items_or_warnings():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    seed_dates(job)
    apply(job, kb, text=EG_VISA)
    first = [(i.task, i.due_date) for i in _timeline(job)]
    apply(job, kb, text=EG_VISA)
    assert [(i.task, i.due_date) for i in _timeline(job)] == first
    assert [w.code for w in job.result.overview.warnings].count("VISA_LEAD_TIME") == 1


def test_confirmed_row_kept_leaves_the_dated_items_unchanged():
    job, kb = lb_job()
    seed_dates(job)
    before = [(i.task, i.due_date) for i in _timeline(job)]
    apply(job, kb, nat="LB", text="Lebanese citizens do not need a visa to enter France.")
    assert [(i.task, i.due_date) for i in _timeline(job)] == before


def over_budget_job(kb, **kw):
    from app.models.common import Severity, Warning_

    from .test_budget_visa_fee_drop import section

    job = make_job(eg_req(), kb)
    job.result.budget = section(**kw)
    over = Warning_(severity=Severity.MEDIUM, code="BUDGET_OVER", message="The estimated in-scope cost exceeds the budget.")
    job.result.overview.warnings = [*job.result.overview.warnings, over]
    return job


def codes(job):
    return [w.code for w in job.result.overview.warnings]


def test_paste_no_visa_drops_the_fee_line_and_the_over_budget_warning():
    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)  # 1000 planned against 950, 100 of it the visa fee
    apply(job, kb, text=EG_FREE)
    b = job.result.budget
    assert not [ln for ln in b.lines if ln.category.value == "VISA_FEES"]
    assert b.status.value != "OVER" and "BUDGET_OVER" not in codes(job) and "FUNDS_PLAN_MISMATCH" not in codes(job)
    assert job.result.visa.funds_check is None or job.result.visa.funds_check.plan_estimate == b.total_in_scope


def test_paste_visa_needed_keeps_the_budget_as_it_was():
    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)
    before = job.result.budget.model_dump()
    apply(job, kb, text=EG_VISA)
    assert job.result.budget.model_dump() == before and "BUDGET_OVER" in codes(job)


def test_plan_without_a_checklist_section_still_takes_the_paste():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    job.result.checklist = None
    assert apply(job, kb, text=EG_FREE).status == "APPLIED" and job.result.checklist is None


def fee_lines(job):
    return [ln for ln in job.result.budget.lines if ln.category.value == "VISA_FEES"]


def test_a_later_visa_needed_paste_brings_the_fee_line_back():
    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)
    original = job.result.budget.model_dump()
    apply(job, kb, text=EG_FREE)
    assert not fee_lines(job) and job.result.budget.status.value != "OVER"
    apply(job, kb, text=EG_VISA)
    assert fee_lines(job) and job.result.budget.model_dump() == original
    assert "BUDGET_OVER" in codes(job)
    assert job.result.visa.funds_check is None or job.result.visa.funds_check.plan_estimate == job.result.budget.total_in_scope


def test_visa_needed_then_no_visa_drops_the_fee_line_from_the_original_budget():
    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)
    original = job.result.budget.model_dump()
    apply(job, kb, text=EG_VISA)
    assert job.result.budget.model_dump() == original
    apply(job, kb, text=EG_FREE)
    assert not fee_lines(job) and job.result.budget.total_in_scope.amount == original["total_in_scope"]["amount"] - 100
    apply(job, kb, text=EG_FREE)  # the same paste again changes nothing
    assert not fee_lines(job) and job.result.budget.total_in_scope.amount == original["total_in_scope"]["amount"] - 100


def test_the_original_budget_is_kept_in_memory_only_and_dropped_with_the_job():
    kb = draft_real_kb("req.eg.schengen")
    store = JobStore(3600, 10_000)
    job = make_job(eg_req(), kb, store)
    from .test_budget_visa_fee_drop import section

    job.result.budget = section()
    apply(job, kb, text=EG_FREE)
    assert job.budget_original is not None and any(ln.category.value == "VISA_FEES" for ln in job.budget_original.lines)
    store.set_failed(job, "X", "failed")
    assert job.budget_original is None


# ---- review minors (2026-12-10)


def test_confirmed_row_kept_leaves_the_timeline_alone_even_on_another_day_with_an_ai_visa_item():
    import datetime as dt

    from app.config import get_settings

    job, kb = lb_job()
    seed_dates(job)
    ai = _timeline(job)[0].model_copy(update={"task": "Visa: AI-written step", "due_date": dt.date(2027, 1, 5)})
    job.result.checklist.timeline = [*_timeline(job), ai]
    before = [(i.task, i.due_date, i.category) for i in _timeline(job)]
    lead = [w for w in job.result.overview.warnings if w.code == "VISA_LEAD_TIME"]
    res = apply_entry_paste(job, "LB", URL, "Lebanese citizens do not need a visa to enter France.", official=OFFICIAL,
                            settings=get_settings(), today=TODAY + dt.timedelta(days=40), kb=kb, index=None)
    assert res.comparison == "CONFIRMED_ROW_KEPT"
    assert [(i.task, i.due_date, i.category) for i in _timeline(job)] == before
    assert [w for w in job.result.overview.warnings if w.code == "VISA_LEAD_TIME"] == lead


def test_the_insurance_item_survives_an_ai_booking_item_on_the_same_day():
    from app.orchestration.postprocess import refresh_visa_dates

    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon()), kb)
    req, brief = job.visa_context
    _w, first = refresh_visa_dates([], req, brief, job.result.visa, TODAY)
    ins = next(i for i in first if i.task.startswith("Buy travel insurance"))
    ai = ins.model_copy(update={"task": "Book the flights"})
    _w, merged = refresh_visa_dates([ai], req, brief, job.result.visa, TODAY)
    assert {"Book the flights", ins.task} <= {i.task for i in merged}


def test_two_travellers_one_paste_updates_both_rows_and_the_dates_for_both():
    kb = draft_real_kb("req.eg.schengen")
    job = make_job(eg_req(start=soon(), ages=(30, 31)), kb)
    seed_dates(job)
    assert apply(job, kb, text=EG_FREE).status == "APPLIED"
    assert row(job, "t1").requirement.value == "VISA_FREE" and row(job, "t2").requirement.value == "VISA_FREE"
    assert not _visa_items(job)
    apply(job, kb, text=EG_VISA)
    items = _visa_items(job)
    assert items and set(items[0].traveler_refs) == {"t1", "t2"}


def test_the_notice_does_not_claim_a_fee_update_it_cannot_make():
    from app.services.visa_paste_apply import NOTICE_TEXT

    assert "fee in the budget were updated" not in NOTICE_TEXT and "only when" in NOTICE_TEXT


def test_the_intercity_warning_follows_the_reduced_budget(monkeypatch):
    from app.models.common import Severity, Warning_
    from app.services import visa_paste_apply as vpa

    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)
    old = Warning_(severity=Severity.MEDIUM, code="BUDGET_INTERCITY_MAY_NOT_FIT", message="old margin")
    job.result.overview.warnings = [*job.result.overview.warnings, old]
    new = Warning_(severity=Severity.LOW, code="BUDGET_INTERCITY_MISSING", message="new")
    monkeypatch.setattr(vpa, "intercity_warning", lambda brief, section: new)
    apply(job, kb, text=EG_FREE)
    got = [w.message for w in job.result.overview.warnings if w.code.startswith("BUDGET_INTERCITY")]
    assert got == ["new"]


def test_a_later_paste_that_restores_the_budget_also_restores_its_intercity_warning(monkeypatch):
    from app.models.common import Severity, Warning_
    from app.services import visa_paste_apply as vpa

    seen = []

    def fake(brief, section):
        seen.append(section.status)
        return Warning_(severity=Severity.LOW, code="BUDGET_INTERCITY_MISSING", message=f"status {section.status.value}")

    monkeypatch.setattr(vpa, "intercity_warning", fake)
    kb = draft_real_kb("req.eg.schengen")
    job = over_budget_job(kb)
    apply(job, kb, text=EG_FREE)
    apply(job, kb, text=EG_VISA)
    got = [w.message for w in job.result.overview.warnings if w.code.startswith("BUDGET_INTERCITY")]
    assert got == ["status OVER"]
