# Live check of person-confirmed visa rows Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Visa data stays current without a manual re-read every six months: on every plan the agent also reads the official page for a pair our list has already confirmed, and tells the traveller when the page disagrees. The confirmed answer is never replaced by an automatic reading.

**Architecture:** The live research (`entry_research`) and the conflict handling (`_researched_conflicts`: a fresh confirmed row wins, a stale or draft row is outranked by an official page) already exist. Only two things are missing: pairs with a fresh person-confirmed row are deliberately skipped (A15.2.1), so a disagreement is never found for them, and the conflict is only an INFO line. This plan (1) researches those pairs last, within the existing per-plan budget, (2) reports their result without noise, (3) raises the conflict warning for a confirmed row from INFO to MEDIUM with "may have changed" wording.

**Tech Stack:** Python 3.12 (FastAPI agent, pytest, ruff, mypy). No YAML data, no Java.

**Spec:** none written. Brainstormed with the user on 2026-12-08: the user rejected a scheduled source watcher ("use plan B only", always read the live page) and said "do the plan". Rulings made while planning are in "Decisions".

## Global Constraints

- Contract stays 1.13: no new field, no new enum value (`EntryResearchReason.CONFIRMED_CURATED` already exists), no Java or web change.
- A person-confirmed row (`checked_by: person`) is never overwritten, downgraded or re-labelled by an automatic reading. Nothing in this plan writes `checked_by`.
- No new host, dependency, setting or fetch path: the same `research_entries` pipeline, the same caps (`entry_research_max_pairs`, `entry_research_deadline_s`, per-pair search and fetch limits), the same cache.
- Logs carry ISO2 codes, enum values, counts and milliseconds only (no new free text, no page text).
- Own country and free movement pairs stay unresearched (`pair[0] == dest or free_movement(...)`).
- Test infra: `.superpowers/sdd/<plan-basename>/pt.sh <cmd>` runs the agent image with `--network none`; lint with `ruff check --no-cache`, `mypy --cache-dir=/tmp/mypy app`, `python /repo/scripts/probe_visa_sources.py --check`. `test_bench_tasks.py` takes about 130 s on its own; run the suite with `--ignore` for it, then alone.

## Decisions (mine; the maintainer can overrule)

1. **Confirmed row wins.** The user did not name a side; I took my recommendation (the user said "do the plan"). A live disagreement shows a MEDIUM warning and the confirmed answer stays.
2. **Order and budget.** Confirmed pairs are researched after UNKNOWN, draft or stale, and the remaining pairs, so they only use budget nobody else needs. The existing cap (4 pairs) and 20 s deadline apply. No new setting.
3. **No LLM fallback for a confirmed pair.** A model misreading a page must not raise a false alarm on a correct, confirmed row. Only the deterministic extractor counts. A value found by the LLM is not used for such a pair.
4. **Quiet when the check cannot run.** For a confirmed pair every result except a deterministic FOUND_OFFICIAL is reported as the existing `SKIPPED` / `CONFIRMED_CURATED` row, with no start link and no "could not be read" text. The confirmed answer is still valid; only the extra check did not happen. This also covers a pair the cap or the deadline never reached.
5. **Stale rows need no change.** A stale confirmed row that the live page agrees with is already answered from the live reading (the A6.1 ladder), and one the page disagrees with is already outranked by it. A test pins both.
6. **Not done:** the scheduled source watcher, hashes for the requirements lists, a per-row "valid from" date, and any change to `VISA_KB_STALE_DAYS`.

## Review Focus

1. A party with many nationalities: confirmed pairs must never push an UNKNOWN or draft pair out of the 4-pair cap. (Task 1)
2. The deadline or the cap stops the run before a confirmed pair: it must show the CONFIRMED_CURATED row, not TIMEOUT and not a start link. (Task 2)
3. The live page is misread (by the rules or the LLM) or blocked: the confirmed answer must stay unchanged and the traveller must not see a false alarm or a "could not read" line. (Tasks 2 and 3)
4. The live page really disagrees: the confirmed answer stays, the warning is MEDIUM, and it says the rule may have changed. (Task 3)
5. Own-country and free-movement pairs must still make no search or fetch. (Task 1)

---

### Task 1: Research confirmed pairs last

**Files:**
- Modify: `agent/app/orchestration/hybrid.py` (`pairs_to_check`, about line 721; docstring and the return line)
- Test: `agent/tests/test_entry_research_c9.py`, `agent/tests/test_free_movement_no_research.py`

**Interfaces:**
- Consumes: `pairs_to_check(req, kb, idx, settings, day) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]` as it is today.
- Produces: the same signature. The first list (`to_research`) now ends with the confirmed pairs, after UNKNOWN, draft or stale, and the rest. The second list (`confirmed`) is unchanged and still names exactly the confirmed pairs, so Task 2 can tell them apart.

- [ ] **Step 1: Update and add tests.** In `test_entry_research_c9.py`, change `test_pairs_to_check_person_row_confirmed_others_rest` to assert `confirmed == [("EG", "GR")]`, `pairs[-1] == ("EG", "GR")` and `("US", "GR") in pairs[:-1]`. Add `test_confirmed_pairs_come_last_after_unknown_draft_rest` (a party with one UNKNOWN, one draft, one plain and one confirmed nationality: the order of `pairs` is that order, and `confirmed` has only the last). Add `test_confirmed_pairs_never_displace_unknown_under_the_cap`: with `entry_research_max_pairs=2`, five nationalities of which three are confirmed and two UNKNOWN, `pairs[:2]` is exactly the two UNKNOWN pairs. In `test_free_movement_no_research.py` keep the existing assertion and add `test_own_country_and_free_movement_are_in_neither_list`.
- [ ] **Step 2: Run them.** Run: `pytest agent/tests/test_entry_research_c9.py agent/tests/test_free_movement_no_research.py -q`. Expected: the first two new or changed tests FAIL (confirmed pair absent from `pairs`).
- [ ] **Step 3: Implement.** In `pairs_to_check` return `[*unknown, *draft, *rest, *confirmed], confirmed`; update the docstring to say confirmed pairs are researched last as a check.
- [ ] **Step 4: Run them again.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: check person-confirmed visa pairs last against the live page`.

### Task 2: Report a confirmed pair's check quietly, without the LLM

**Files:**
- Modify: `agent/app/tools/entry_research.py` (`_Run.pair`, `research_entries` and its outcome loop around lines 330-400)
- Test: `agent/tests/test_entry_research_c9.py`

**Interfaces:**
- Consumes: `research_entries(pairs, ..., confirmed: Collection[tuple[str, str]] = ())` as today; `pairs` may now contain pairs that are also in `confirmed` (Task 1).
- Produces: `_Run.pair(nat, dest, residence, deadline, *, allow_llm: bool = True)`; `research_entries` calls it with `allow_llm=False` for a pair in `confirmed`. For a pair in `confirmed` the reported `EntryResearchInfo` is either `FOUND_OFFICIAL` (deterministic result, with `checked_on` and `source`, as for any researched pair) or `outcome=SKIPPED, reason=CONFIRMED_CURATED` with `checked_on=None`, `source=None` and `start_link=None`. Never `NOT_FOUND`, never `TIMEOUT`.

- [ ] **Step 1: Write the failing tests** with the existing fake `Web` and `run()` helpers: `test_confirmed_pair_found_officially_is_reported_found` (the page states the rule; outcome FOUND_OFFICIAL, `source` set); `test_confirmed_pair_not_found_is_reported_confirmed_curated` (no match or blocked or robots: SKIPPED, CONFIRMED_CURATED, `start_link is None`); `test_confirmed_pair_cut_by_cap_or_deadline_is_confirmed_curated` (cap 1 with an UNKNOWN pair first; and a deadline of 1 s with a slow fake; the confirmed row is CONFIRMED_CURATED, not TIMEOUT); `test_confirmed_pair_never_uses_the_llm` (an LLM stub that fails the test if called, with a page the rules cannot read; the row is CONFIRMED_CURATED and the stub was not called). Keep `test_person_confirmed_pair_is_skipped_with_reason` passing (it passes `pairs=()`).
- [ ] **Step 2: Run them.** Expected: FAIL (NOT_FOUND or TIMEOUT rows, start link set, LLM called).
- [ ] **Step 3: Implement.** Add the `allow_llm` keyword to `_Run.pair` (guard the existing LLM fallback with it); in `research_entries` pass `allow_llm=(nat, dest) not in confirmed`, and in the report loop map every non-FOUND_OFFICIAL result of a pair in `confirmed` (including pairs not in `todo` and pairs with no recorded outcome) to the SKIPPED / CONFIRMED_CURATED row with no link. A confirmed pair whose entry was found must still be stored in `run.result.entries` so the classifier sees it. Keep the log line unchanged.
- [ ] **Step 4: Run the whole file, then `test_free_movement_no_research.py`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat: report the live check of a confirmed visa pair without noise or LLM`.

### Task 3: MEDIUM warning when the live page disagrees with a confirmed row

**Files:**
- Modify: `agent/app/services/visa_requirements.py` (`_researched_conflicts`, about line 285)
- Test: `agent/tests/test_visa_research_wiring.py`

**Interfaces:**
- Consumes: `meta[n] = (_FRESH | _STALE | ..., KbEntry | ...)` and `KbEntry.checked_by` / `PERSON`.
- Produces: unchanged signature. When the winner is the fresh curated row and that row's `checked_by == PERSON`, the `VISA_DATA_CONFLICT` warning has severity `"MEDIUM"` and ends with: "The conflict was kept visible and our reviewed list applies; the rule may have changed, so check the official source before you travel." Every other case keeps today's INFO text unchanged.

- [ ] **Step 1: Write the failing tests.** Change the INFO assertion in `test_ladder_fetched_and_fresh_curated_beat_researched_but_researched_beats_stale_dataset_unknown` to expect `"MEDIUM"` for the person-confirmed fixture, and keep `"reviewed list applies"` in the message. Add `test_fresh_unconfirmed_row_conflict_stays_info` (same fixture with `checked_by="agent_curation"` is draft for a requirements row, so use a centre-free curated row via `dataclasses.replace`; the severity is INFO). Add `test_stale_confirmed_row_agreeing_with_live_page_is_answered_from_the_page` (stale row, live page says the same type: `origin is FactOrigin.RESEARCHED`, no `VISA_DATA_CONFLICT`). Add `test_confirmed_row_stays_the_answer_when_live_page_differs` (`entry_type` equals the row's, `origin is FactOrigin.CURATED`).
- [ ] **Step 2: Run them.** Expected: the MEDIUM assertion FAILS (INFO today); the others pass or fail only on the new wording.
- [ ] **Step 3: Implement** the severity and text rule in `_researched_conflicts` (the winner branch already knows `_FRESH`; read `checked_by` from `meta[n][1]`).
- [ ] **Step 4: Run** `pytest agent/tests/test_visa_research_wiring.py agent/tests/test_visa_requirements.py agent/tests/test_passport_index.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: medium warning when the live page disagrees with a confirmed row`.

### Task 4: Docs, lint, full suite

**Files:**
- Modify: `docs/STATUS.md` (new bullet above the free-movement bullet), `CLAUDE.md` (handoff line), `README.md` only if its "Current status" lists the A15 skip of confirmed pairs.

**Interfaces:** none.

- [ ] **Step 1: Search the docs for the old behaviour.** Run: `grep -rn "CONFIRMED_CURATED\|confirmed by a person.*research\|not researched" docs README.md docs/process/PLAN_AMENDMENT_CYCLE9.md | head`. Update any sentence that says confirmed pairs are never researched.
- [ ] **Step 2: Write the STATUS bullet and the CLAUDE.md handoff line**: what changed (checks last, quiet, no LLM, MEDIUM), what did not (no watcher, contract 1.13, no data change), and that a person still confirms every row.
- [ ] **Step 3: Lint and types.** Run `ruff check --no-cache`, `mypy --cache-dir=/tmp/mypy app`, `python /repo/scripts/probe_visa_sources.py --check`. Expected: all clean.
- [ ] **Step 4: Full suite** (`--ignore` `test_bench_tasks.py`, then it alone). Expected: all pass; record the count.
- [ ] **Step 5: Commit** `docs: live check of confirmed visa rows`.
