# Recompute after paste Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** after a pasted entry rule, recompute the visa-dated timeline items, lead-time warning and (option a) the budget visa-fee line.

**Architecture:** one pure helper in `postprocess.py` for the timeline and warning; one pure helper in `budget.py` for the fee line, using the status rule extracted from `_compute`; `visa_paste_apply._apply` calls both before it swaps warnings.

**Tech Stack:** Python 3.12, pytest in docker (`pt.sh`).

**Spec:** `docs/superpowers/specs/2026-12-10-recompute-after-paste-design.md`

## Global Constraints
- No network, no async, no logging of pasted text. Contract unchanged (1.14).
- Tests: `.superpowers/sdd/2026-12-07-human-pasted-sources-visa/pt.sh pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py`; ruff and mypy as in the handoff.

## Review Focus
- Paste says "no visa": no VISA timeline item, no `VISA_LEAD_TIME`, no fee line, `BUDGET_OVER` and the funds notice consistent with the new status.
- Paste says "visa needed" with no processing time known: no invented date, no invented fee.
- Confirmed row kept: the timeline and budget are unchanged.
- Two travellers, one paste: dates still cover the traveller who needs a visa.
- A second paste replaces the first result (no duplicate items or warnings).

### Task 1: Timeline and lead-time warning
**Files:** Modify `agent/app/orchestration/postprocess.py`, `agent/app/services/visa_paste_apply.py`; Test `agent/tests/test_visa_paste_apply.py`.
**Interfaces:** Produces `refresh_visa_dates(timeline: list[TimelineItem], req, brief, visa, today) -> tuple[list[Warning_], list[TimelineItem]]` (warnings = new `VISA_LEAD_TIME` ones; items = merged timeline).
- [ ] Tests: `test_paste_no_visa_drops_visa_timeline_and_lead_warning` (a trip about 10 days out with a draft visa-needed row, paste "do not need": no item with category VISA, no `VISA_LEAD_TIME`, insurance item text without "before the visa appointment"); `test_paste_visa_needed_adds_visa_item_with_dates` (unknown row, paste visa needed, processing time known: a VISA item exists); `test_second_paste_does_not_duplicate_items`; `test_confirmed_row_kept_leaves_timeline_equal`. Run: FAIL.
- [ ] Implement the helper (strip VISA-category items, tasks starting "Check passport validity now" and "Buy travel insurance", then `deterministic_timeline` + `_merge_timeline`) and wire it in `_apply`: set `result.checklist.timeline`, drop `VISA_LEAD_TIME` in `swap` and add the new ones. Run: PASS.
- [ ] Commit.

### Task 2: Budget visa-fee line
**Files:** Modify `agent/app/services/budget.py`, `agent/app/services/visa_paste_apply.py`; Test `agent/tests/test_budget_visa_fee_drop.py`, `test_visa_paste_apply.py`.
**Interfaces:** Produces `budget.status_for(total_scope, budget_total, not_estimated, mixed) -> BudgetStatus | None` (the rule moved out of `_compute`) and `budget.without_visa_fee(section: BudgetSection, visa: VisaSection) -> BudgetSection` (unchanged when any traveller needs a fee or no VISA_FEES line exists).
- [ ] Tests: line removed and totals, difference, status, share recomputed; OVER leaving OVER clears savings tips, lean plan and fit explanation; still OVER clears lean plan and fit explanation only; a fee-needing traveller leaves it unchanged; in `_apply`, `BUDGET_OVER` and `FUNDS_PLAN_MISMATCH` match the new status. Run: FAIL.
- [ ] Implement; wire in `_apply` before `apply_budget` (assign `result.budget` with the plan); drop `BUDGET_OVER` in `swap` when the status is no longer OVER. Run: PASS.
- [ ] Commit.

### Task 3: Wording, docs, full suites
- [ ] `NOTICE_TEXT` says only the overview was written before the paste (Java test text already matches); update the notice assertions that name dates or budget.
- [ ] `docs/STATUS.md` first bullet and the `CLAUDE.md` handoff line (also the browser click-through and phone-width check done).
- [ ] Full Python suite, ruff, mypy, Java suite. Commit.
