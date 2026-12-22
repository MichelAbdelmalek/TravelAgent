# Fares for flexible dates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fare features (airport table, main-pair picks, Duffel, nearby-date fares) work for flexible-dates plans, priced for the dates the brief already holds, with one INFO notice saying so.

**Architecture:** Remove the `DatesMode.EXACT` gate in `fare_query`. A flexible plan's brief already carries concrete dates (`brief.resolved_dates`, start of the window). The flights agent appends one INFO warning (server constant text) when the request is flexible and fare prices were added. Contract 1.22 is documentation-level: warning `code` is a free string, so there is no model or Java record change.

**Tech Stack:** Python 3.12 (FastAPI, Pydantic, pytest), contracts YAML/JSON, Java 21 (one example-parse test).

**Spec:** `docs/superpowers/specs/2026-12-22-flight-fares-flexible-dates-design.md`

## Global Constraints

- Exact-dates plans behave exactly as before and get no new notice.
- No change to flags, hosts, request budget (60/hour, up to 14 per plan), HMAC, CSRF, SSRF guard, link provenance.
- Notice code `FLIGHT_FARES_FLEX_BASIS`, severity INFO, text from a server constant only (no LLM, no user text beyond dates).
- `FareSkipReason.NOT_EXACT_DATES` stays in the enum and in `_NO_FARES_BY_REASON`; it is no longer produced.
- Contract 1.22 is additive. Deploy the agent before web. No secrets or `.env` edits. Commit only named files.
- Test commands (from the repo root): Python `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py <paths>`; lint `... sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`; Java `caffeinate -i make test-java`.

## Review Focus

1. Flexible plan, country-only destination, hubs on: choices appear and carry the notice (Task 2 test).
2. Flexible plan where no fare is found: no notice, no crash (Task 2 test).
3. Exact plan: no notice (Task 2 test).
4. Flexible plan with children or open-jaw: still skipped for their own reasons, not priced (Task 1 test).
5. The window text names the real brief dates and the real window (Task 2 test).

---

### Task 1: Lift the exact-dates gate

**Files:**
- Modify: `agent/app/services/fare_service.py:97-98`
- Test: `agent/tests/test_fare_service.py:109-115`

**Interfaces:**
- Consumes: `fare_query(req: PlanRequest, brief: TripBrief) -> FareQuery | tuple[None, FareSkipReason]` (unchanged signature); test helpers `make_req(exact=...)`, `make_brief()`, `svc`, `FakeClient`, `off` already in the test file.
- Produces: `fare_query` returns a `FareQuery` for a flexible request, dated from `flight_search_params` (`brief.resolved_dates`).

- [ ] **Step 1: Replace `test_flexible_dates_not_eligible` with two tests**
  `test_flexible_dates_use_brief_dates`: `req, brief = make_req(exact=False), make_brief()`; `q = fare_query(req, brief)`; assert `isinstance(q, FareQuery)`, `q.depart == brief.resolved_dates.start_date`, `q.ret == brief.resolved_dates.end_date`.
  `test_flexible_dates_are_priced`: with `FakeClient(offers=[off(400, 1)])` and `svc(settings, [c])`, `await svc.picks_for(req, brief)` is not None and `c.calls >= 1`.
- [ ] **Step 2: Run them and see them fail** — `pytest -q tests/test_fare_service.py -k flexible` — Expected: FAIL (gate returns `NOT_EXACT_DATES`).
- [ ] **Step 3: Implement** — delete the two lines `if req.dates.mode != DatesMode.EXACT: return None, FareSkipReason.NOT_EXACT_DATES` in `fare_query`; remove the `DatesMode` import from `fare_service.py` only if nothing else there uses it.
- [ ] **Step 4: Run** — `pytest -q tests/test_fare_service.py tests/test_flight_choices.py tests/test_flights_fare_picks.py` — Expected: all PASS. `tests/test_flight_choices.py:259` still passes because the message map keeps `NOT_EXACT_DATES`.
- [ ] **Step 5: Commit** — `git add agent/app/services/fare_service.py agent/tests/test_fare_service.py && git commit -m "feat(agent): price fares for flexible dates from the brief's dates"`

### Task 2: The basis notice

**Files:**
- Modify: `agent/app/agents/flights.py` (constants near `WARN_FLIGHT_NEARBY_DATES` at ~line 540; call at the end of `_add_fare_picks`, ~line 236-250)
- Test: `agent/tests/test_flights_fare_picks.py` (follow its existing agent/fake-fares fixtures)

**Interfaces:**
- Consumes: `req.dates.mode`, `req.dates.window_start`, `req.dates.window_end`, `brief.resolved_dates.start_date/end_date`, `section.fare_picks`, `section.flight_choices`, `self._pref_warnings: list[Warning_]`.
- Produces: `WARN_FLIGHT_FARES_FLEX_BASIS = "FLIGHT_FARES_FLEX_BASIS"`; `def flex_basis_text(start: date, end: date, window_start: date, window_end: date) -> str` returning exactly `"Fares are for {s} to {e}, the start of your flexible window ({ws} to {we}). Other dates in the window may cost less."` with dates formatted `1 Jun 2027` (`f"{d.day} {d:%b %Y}"`).

- [ ] **Step 1: Write failing tests** in `tests/test_flights_fare_picks.py`:
  `test_flex_basis_notice_added_for_flexible_with_fares` (flexible request, fake fares returning picks): the specialist result's warnings contain one `Warning_` with `code == "FLIGHT_FARES_FLEX_BASIS"`, severity INFO, message equal to `flex_basis_text(...)` for the brief and window dates.
  `test_flex_basis_notice_added_for_hub_choices` (flexible, country-only destination, hubs on, fake hub fares): same warning present.
  `test_no_flex_basis_notice_for_exact_dates` and `test_no_flex_basis_notice_when_no_fare_found` (flexible, fares return nothing): no warning with that code.
  `test_flex_text_pins_wording`: `flex_basis_text(date(2027,6,1), date(2027,6,8), date(2027,6,1), date(2027,6,20)) == "Fares are for 1 Jun 2027 to 8 Jun 2027, the start of your flexible window (1 Jun 2027 to 20 Jun 2027). Other dates in the window may cost less."`
- [ ] **Step 2: Run and see FAIL** — `pytest -q tests/test_flights_fare_picks.py -k flex` — Expected: FAIL (name not defined / no warning).
- [ ] **Step 3: Implement** the constant, `flex_basis_text`, and at the end of `_add_fare_picks` (after picks and hub choices are written): if `req.dates.mode == DatesMode.FLEXIBLE` and (`section.fare_picks` or `section.flight_choices`) and no warning with that code in `self._pref_warnings` yet, append `Warning_(severity=Severity.INFO, code=WARN_FLIGHT_FARES_FLEX_BASIS, message=flex_basis_text(...))`. Import `DatesMode` from `app.models.common`.
- [ ] **Step 4: Run** — `pytest -q tests/test_flights_fare_picks.py tests/test_flight_choices.py tests/test_flight_replan.py` — Expected: PASS (re-plan uses EXACT dates, so no notice there; assert that in one existing replan test only if cheap).
- [ ] **Step 5: Commit** — `git add agent/app/agents/flights.py agent/tests/test_flights_fare_picks.py && git commit -m "feat(agent): INFO notice when fares are priced for the start of a flexible window"`

### Task 3: Contract 1.22, example, docs

**Files:**
- Modify: `contracts/openapi.yaml` (version line 4; warning `code` description at ~line 267), `CLAUDE.md` (new first handoff bullet), `docs/STATUS.md` (new first bullet), `README.md` (one sentence in the flights paragraph)
- Create: `contracts/examples/plan_result_1_22.json` (copy of `plan_result_1_21.json` with `contract_version` "1.22" and one added INFO warning with the new code and the Task 2 text), `agent/tests/test_contract_122.py`
- Modify: `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java` (one test after the 1.21 one)

**Interfaces:**
- Consumes: Task 2 constant name and text; `load_example` from `tests/conftest.py`.

- [ ] **Step 1: Write failing tests.** `test_contract_122.py`: `'version: "1.22"' in SPEC`; the warning code description contains `FLIGHT_FARES_FLEX_BASIS (1.22, INFO, fares priced for the start of a flexible-dates window)`; `PlanResult.model_validate(load_example("plan_result_1_22.json")).contract_version == "1.22"` and its warnings include the code. Java: `plan_result_1_22_parses` reads `plan_result_1_22.json`, asserts `contractVersion()` is `"1.22"` and one warning has that code.
- [ ] **Step 2: Run both and see FAIL** — Python `pytest -q tests/test_contract_122.py`; Java `make test-java` filtered to `ContractExamplesTest` if the Makefile allows, else the full suite at Step 4.
- [ ] **Step 3: Implement** the YAML edits (append the code with its 1.22 note to the existing list, bump version, add a one-line 1.22 note beside the 1.21 note), the example file, and the three doc entries (feature, flag-free, deploy agent before web, rollback `FARE_SOURCES_ENABLED=false`, not yet run live until Task 4 of the session's live run).
- [ ] **Step 4: Run everything** — full Python suite, lint (ruff and mypy), `make test-java`. Expected: Python all passed; ruff and mypy clean; Java "Failures: 0, Errors: 0".
- [ ] **Step 5: Commit** — `git add contracts/openapi.yaml contracts/examples/plan_result_1_22.json agent/tests/test_contract_122.py web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java CLAUDE.md docs/STATUS.md README.md docs/superpowers/specs/2026-12-22-flight-fares-flexible-dates-design.md docs/superpowers/plans/2026-12-22-flight-fares-flexible-dates.md && git commit -m "feat: contract 1.22, fares for flexible dates"`

## Self-review notes (rulings against the spec)

- Spec said "the dates you chose" wording when the traveller answered the "Which dates?" question. Ruling: dropped. After an answer the request is already EXACT (`orchestrator._apply_dates_flight`), so the notice never shows for it; only the "start of your flexible window" text exists.
- Spec said the notice shows whenever a search was attempted. Ruling: only when fares or choices were added; with no fare there is nothing to mislead.
- Spec listed Java records/enums: warning `code` is a free string in both languages, so only the example-parse test changes in Java.
