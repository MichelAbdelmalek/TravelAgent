# Flight Pick And Re-plan: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A traveller picks one of the flight choices (`flight_choices`, `fp_4` and up) and gets a NEW plan linked to the old one: same dates means a seconds-long re-price (no LLM, no fare request); nearby dates means a full new plan on EXACT dates taken from the pick, with that fare pinned as the one flight figure.

**Architecture:** With `FLIGHT_REPLAN_ENABLED` the agent's `JobStore` keeps `(request, brief)` of a finished job in memory (`Job.replan_context`) until expiry or delete. One signed route `POST /v1/plans/{job_id}/picks/{pick_id}/replan` (body exactly `{}`) reads the pick from the stored result: `dates_differ=False` makes a deep copy of the result, sets `FlightSection.chosen_flight_id`, re-runs the budget and the rule-based summary and highlights, and stores it as a new finished job; `dates_differ=True` submits a new job through the runner with dates set EXACT, `skip_dates` cleared, no HITL question, and `Job.pinned_choice`, which makes the flight agent skip every fare request and install the pick. One choke point in `flight_figure.py` makes a chosen pick win over Best balance and Cheapest everywhere. The web posts a CSRF form per choice row, copies the ref-to-name map to the new job in `JobOwnershipRegistry`, redirects 303 to the new status page and shows "Based on an earlier plan".

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, pytest, ruff, mypy; Java 21, Spring Boot 3.5, Thymeleaf, Spring Security (CSRF), Bucket4j, JUnit, MockMvc.

**Spec:** `docs/superpowers/specs/2026-12-19-flight-pick-and-replan-design.md` (context: plan `2026-12-18-flight-nearby-dates.md`, contract 1.20)

**Branch:** execute on a new worktree branch `claude/flight-pick-replan` from `main` (9c46eb5), created with superpowers:using-git-worktrees. Do not push.

## Decisions this plan makes (spec "left to the builder" and gaps)

- **Where the request lives:** a new `Job.replan_context: tuple[PlanRequest, TripBrief] | None`, filled by `JobStore._scrub` only when the store was built with `keep_request=True` (`main.py` passes `settings.flight_replan_enabled`). `job.request` is still set to `None` at finish, so every existing reader behaves as today. Memory only; it does NOT survive a restart (a restart loses all jobs anyway). `set_failed` and `_drop` clear it. With the flag off nothing is kept: exactly today's behaviour.
- **`chosen_flight_id` goes on `FlightSection`, not on `PlanResult`** (spec line 40 says section, line 46 says result; the section is what `flight_figure.py`, the budget and the templates already receive). `based_on_job_id` goes on `PlanResult` and is set by `postprocess.assemble` from `job.based_on_job_id` (and directly by the re-price).
- **How the pin beats Best balance:** `flight_figure.chosen_pick(flights)` returns the pick whose id equals `flights.chosen_flight_id` (searched in `fare_picks` then `flight_choices`). `fare_pick_option(flights, <any label>)` returns the chosen pick when there is one, so the budget line, `pick_flight_option`, `pick_cheapest_option` (lean plan), the savings-tip comparison (cur == cheap, so no flight tip), `budget_tier` and `best_balance_pick_text` all follow it. Every `flights.fare_picks and ...` guard in `flight_figure.py` and `budget.py` (lines ~479, ~769) becomes `(flights.fare_picks or flights.chosen_flight_id)`.
- **Texts (exact):** lead sentence `CHOSEN_LEAD = "Your chosen flight: {who} around {amount} {ccy} per person ({when})."` (same `who`/`when` rules as the Best balance text); budget line desc prefix `"Your chosen flight, "` instead of `"Best balance fare pick, "` when `opt.id == flights.chosen_flight_id`; INFO notice code `FLIGHT_CHOSEN` with `CHOSEN_SAME_DATES_TEXT = "This plan uses the flight you chose on an earlier plan. Only the flight figure, the budget and the summary were recalculated, by fixed rules; the other tabs are unchanged."` and `CHOSEN_NEW_DATES_TEXT = "This plan was made again for the dates of the flight you chose on an earlier plan. The fare is a cached price and may have changed; check it before you book."`
- **Same-dates re-price (no LLM, no fare request, no runner):** done inline in the route under `asyncio.wait_for(..., 20)`. New job via `store.create(deepcopy(req))`; every agent progress set to SUCCEEDED with message `"Reused from the earlier plan"` (BUDGET: `"Costs recalculated"`); `result = old.result.model_copy(deep=True)`; `job_id`, `generated_at`, `based_on_job_id` set; flights: `chosen_flight_id`, `picks_summary = f"{lead} {old picks_summary}"[:600]` (a country-only plan has no `fare_picks`, so the old summary never holds a Best balance sentence); budget recomputed with `BudgetCalculator(fx, lean=LeanParams.from_settings(settings)).compute_with_warnings(req, brief, visa=..., flights=..., hotels=..., itinerary=..., dining=..., essentials=...)` from the copied result; visa funds info via `visa_checklist.apply_budget`; overview `summary` and `highlights` from `fallbacks.deterministic_overview` / `deterministic_highlights`, `title` kept. Warnings: drop codes `BUDGET_OVER`, `BUDGET_INCOMPLETE`, `W_FUNDS`, `BUDGET_INTERCITY_MAY_NOT_FIT`, `BUDGET_INTERCITY_MISSING`, `OVERVIEW_RULE_BASED`, `FLIGHTS_SUMMARY_RULE_BASED`, `FLIGHT_CHOSEN`, then add the new budget and funds warnings, `BUDGET_OVER` (text `"The estimated in-scope cost exceeds the budget."`) when status is OVER, `OVERVIEW_RULE_BASED` ("The trip overview is rule-based (no AI text).") and `FLIGHTS_SUMMARY_RULE_BASED` ("The flight explanation is rule-based (no AI text).") as INFO, and `FLIGHT_CHOSEN`; stable sort by severity (HIGH, MEDIUM, LOW, INFO). The copy keeps `replan_context` (deep copies) so a re-plan of a re-plan works, copies `fare_offers` for its pick ids, and does NOT take a visa paste (`visa_inputs` stays None, the paste route answers its existing `NO_INPUTS`).
- **Different-dates re-plan:** `start = date(outbound.depart_at_local[:10])`, `end = date(inbound.depart_at_local[:10])` (the departure day of each leg); unusable (no inbound, no time, unparseable, `end <= start`, start in the past, more than 60 days) is 404 `NOT_FOUND` and no job is created. New request: `req.model_copy(deep=True)` with `dates = Dates(mode=EXACT, start_date=start, end_date=end)` (window fields None, `skip_dates=[]`), re-validated with `PlanRequest.model_validate`. Submitted with `JobRunner.submit(request, prepare=...)`; `prepare` runs before the task starts and sets `based_on_job_id`, `pinned_choice` (copy with `dates_differ=False`, `rank_reasons=[]`), `hitl_asked=True` (so `_hitl_detect` returns None in both orchestrators: no question and no flight scan at all), and copies `fare_offers[pick_id]` when present (a Duffel pick keeps its Book button).
- **Pinned flight section:** `flight_pin.apply_pin(section, pin, currency)` sets `fare_picks=[]`, `flight_choices=[pin]`, `chosen_flight_id=pin.pick.id`, `flight_notice=None`, `picks_summary=` the chosen lead. `FlightAgent._add_fare_picks` calls it (after `_safe_book_links([pin.pick], trace)` so the Book URL is in the trace) INSTEAD of the main-pair and hub fare calls, drops the `WARN_FLIGHT_NO_AIRPORT` pref warning and adds the `FLIGHT_CHOSEN` INFO notice with `CHOSEN_NEW_DATES_TEXT`. Web flight research still runs (no Aviasales request). `AgentContext.pinned_choice` carries it; `Orchestrator._ctx(job)` sets it. `PIPELINE_MODE=agentic` never produces `flight_choices`, so the route finds no pick there (404); no agentic support is built.
- **Limits:** agent `LinkLimiter(REPLAN_PER_JOB_PER_HOUR=10, REPLAN_PER_HOUR=60)` stored as `app.state.replan_limiter`, keyed by the OLD job id, consulted only after the pick and its dates are known to be usable (a 404 never consumes a slot); refused is 429 `RATE_LIMITED`. Web: a replan POST consumes the same `submit-ip` and `submit-owner` buckets as `POST /plan` (default 5 per hour), because a re-plan is a new job.
- **Errors:** flag off, bad pick id, unknown or expired job, no `replan_context`, pick not in `flight_choices`, unusable dates: 404 `NOT_FOUND`. Job not finished: 409 `NOT_READY`. Body not exactly `{}` or over 1000 bytes: 422 `VALIDATION_ERROR`. Queue full: the runner's 503 `QUEUE_FULL`. Web: 404 shows the error page with status 404 and message "This plan is no longer available."; 429 the existing "Too many requests" page; anything else a 503 error page "The planning service is busy right now. Please try again in a few minutes."
- **Web wording:** `fares.choices.use=Use this flight` (same dates), `fares.choices.replan=Re-plan with these dates` (`datesDiffer`), `fares.choices.chosen=Your choice` (badge on the row whose id is `chosenFlightId`, which gets no button), `plan.based_on=Based on an earlier plan`, `plan.based_on.open=Open it`. The "Based on" link is shown whenever `basedOnJobId` parses as a UUID; ownership is checked when it is opened (a deleted or foreign parent gives the existing 404 page).
- **Web flag:** the same env var `FLIGHT_REPLAN_ENABLED` feeds `app.fares.replan-enabled` (`AppProperties.Fares.replanEnabled`, default false). Off: no button, and the controller answers 404 without calling the agent.
- **Logs:** one `flight_replan` line with `status` in `SAME_DATES`, `NEW_DATES`, `NOT_FOUND`, `RATE_LIMITED` and the job ids only; never dates, prices, airports, refs or URLs.

## Global Constraints

- Contract 1.21, additive: route `POST /v1/plans/{job_id}/picks/{pick_id}/replan`, `FlightReplanRequest` (empty object, no extra keys), `FlightSection.chosen_flight_id` (server-only, `^fp_[1-9][0-9]?$`), `PlanResult.based_on_job_id` (server-set uuid), warning code `FLIGHT_CHOSEN`. Change `contracts/openapi.yaml`, `agent/app/models`, `web/.../contract` together, then run both suites.
- `FLIGHT_REPLAN_ENABLED` default false; with it off the request is dropped at finish exactly as today and the button is not shown.
- Body exactly `{}`; the pick id uses `fp_[1-9][0-9]?`; the route takes no name, ref map or traveller data.
- The agent never receives names; the ref-to-name map is copied in the web registry only.
- Same dates: no LLM call, no fare request. Different dates: no Aviasales or Duffel request for flights; dates EXACT from the pick, `skip_dates` cleared, flexible-dates question and scan skipped.
- The original plan never changes; a copy has its own expiry; Delete my data on one plan leaves the other working.
- No change to HMAC, CSRF, SSRF guard, link provenance; no new outbound host. No PII in logs. Do not collect passport numbers.
- Deploy the agent before the web. Rollback: `FLIGHT_REPLAN_ENABLED=false` (both services).
- Python tests: `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py <paths>`. Lint: same image, `sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`. Java: `caffeinate -i make test-java`.
- Test dates are relative to `date.today()` (for example start `today + 60`), never fixed calendar dates, so the suite does not rot.
- Daily spend cap 25 USD; subagents must not start further agents.

## Review Focus

1. The old plan is deleted or expires between page render and click, or while the different-dates job runs: click gives 404 and "This plan is no longer available"; a running or finished new plan is unaffected. Pinned in Task 5 (`test_delete_old_keeps_new`) and Task 7 (`delete_one_plan_leaves_the_other`).
2. A nearby pick with no inbound leg, a bare date without time, dates now in the past, or `end <= start`: 404, no job created, no limiter slot used. Pinned in Task 5 (`test_pick_dates_unusable`) and Task 6 (`test_unusable_pick_does_not_consume_limit`).
3. The chosen flight is overridden somewhere (lean plan uses Cheapest, savings tip compares with another fare, `budget_tier`, highlights or the LLM facts still say "Best balance"). Pinned in Task 3 (`test_chosen_wins_everywhere`).
4. With the flag off anything changes (request kept, route reachable, button shown). Pinned in Task 1 (`test_flag_off_drops_request_as_today`), Task 6 (`test_flag_off_is_404`), Task 8 (`replan_disabled_shows_no_button`).
5. A re-plan of a re-priced copy fails (copy has no context), or the 11th re-plan of a job in an hour is accepted. Pinned in Task 5 (`test_replan_of_copy`) and Task 6 (`test_eleventh_is_429`).

---

### Task 1: Flag and keeping the request in the job store

**Files:**
- Modify: `agent/app/config.py` (after `fare_nearby_length_days`, ~line 198), `agent/app/jobs/store.py` (`Job`, `JobStore.__init__`, `_scrub`, `set_failed`, `_drop`), `agent/app/main.py:121`, `docker-compose.yml` (agent env after `FARE_NEARBY_LENGTH_DAYS`, ~line 89; web env after `RATE_LIMIT_REQUESTS_PER_MINUTE`, ~line 28), `.env.example` (after `FARE_NEARBY_LENGTH_DAYS`, ~line 265)
- Test: `agent/tests/test_job_store.py`, `agent/tests/test_fares_config.py`

**Interfaces:**
- Produces: `Settings.flight_replan_enabled: bool = False` (env `FLIGHT_REPLAN_ENABLED`).
- Produces: `Job.replan_context: tuple[PlanRequest, TripBrief] | None = None`, `Job.based_on_job_id: UUID | None = None`, `Job.pinned_choice: FlightChoice | None = None` (import under `TYPE_CHECKING` like `BudgetSection`).
- Produces: `JobStore(ttl_seconds: int, max_tokens_per_job: int, keep_request: bool = False)`; `_scrub` becomes an instance method: when `self._keep_request` and `job.request` and `job.brief` are not None, `job.replan_context = (job.request, job.brief)` before the existing clearing. `set_failed` and `_drop` set `replan_context = None` and `pinned_choice = None`.

- [ ] **Step 1: Write failing tests** in `test_job_store.py`:
  - `test_flag_off_drops_request_as_today`: `JobStore(3600, 10_000)`, create, set `job.brief`, `set_result`: `job.request is None and job.brief is None and job.replan_context is None`.
  - `test_keep_request_keeps_context_until_delete`: `keep_request=True`: after `set_result`, `job.request is None` and `job.replan_context == (req, brief)`; after `store.delete(id)`, `replan_context is None`.
  - `test_keep_request_dropped_on_expiry_and_failure`: expired job via `get` drops it; `set_failed` leaves `replan_context is None`.
  - In `test_fares_config.py`, `test_replan_flag_default_and_parity`: `Settings(...).flight_replan_enabled is False`; `"FLIGHT_REPLAN_ENABLED: ${FLIGHT_REPLAN_ENABLED:-false}"` appears twice in `docker-compose.yml` (agent and web); `FLIGHT_REPLAN_ENABLED=false` in `.env.example`.
- [ ] **Step 2: Run to see FAIL** (`tests/test_job_store.py tests/test_fares_config.py`).
- [ ] **Step 3: Implement** the setting, the fields, the constructor flag, `_scrub`, the clears, `main.py` passing `keep_request=settings.flight_replan_enabled`, the two compose lines (comment `# contract 1.21, off by default; deploy the agent before the web`) and the `.env.example` line (comment: "contract 1.21: a flight choice can start a new plan; keeps the trip request in agent memory until the plan expires or is deleted; same value for agent and web").
- [ ] **Step 4: Run** `tests/test_job_store.py tests/test_fares_config.py tests/test_api.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): FLIGHT_REPLAN_ENABLED keeps the request of a finished plan in memory`

### Task 2: Contract 1.21

**Files:**
- Modify: `agent/app/models/sections.py` (`FlightSection`, after `flight_notice`), `agent/app/models/result.py` (`PlanResult`, after `sources`), `agent/app/models/fares.py` (new `FlightReplanRequest`), `agent/app/orchestration/postprocess.py` (`assemble`, the `PlanResult(...)` call ~line 376), `contracts/openapi.yaml` (`info.version`, new path after the book-link path ~line 114, `FlightSection`, `PlanResult`, `contract_version` description, warning code list), `web/src/main/java/com/travelagent/web/contract/PlanResult.java` (`PlanResult` and `FlightSection` records), every Python test that asserts `'version: "1.20"'` (`grep -rln 'version: "1.20"' agent/tests`, 11 files), the one `new PlanResult(` and the `new FlightSection(` call sites in `web/src/test` (`FlightsTemplateTest.java`)
- Create: `contracts/examples/plan_result_1_21.json` (copy of `plan_result_1_20.json`: `contract_version` "1.21", `fare_picks: []`, choice ids `fp_4` and `fp_5`, `chosen_flight_id: "fp_4"`, `based_on_job_id` a fixed uuid, one `FLIGHT_CHOSEN` INFO warning with `CHOSEN_SAME_DATES_TEXT`), `agent/tests/test_contract_121.py`
- Test: `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`

**Interfaces:**
- Produces (Python): `FlightSection.chosen_flight_id: str | None = Field(default=None, pattern=r"^fp_[1-9][0-9]?$", json_schema_extra=SERVER_ONLY)`; `PlanResult.based_on_job_id: UUID | None = None`; `class FlightReplanRequest(BaseModel)` with `extra="forbid"`; `assemble` passes `based_on_job_id=job.based_on_job_id`.
- Produces (OpenAPI): path with `operationId: replanFromPick`, request `FlightReplanRequest` (`type: object, additionalProperties: false`), responses 202 `PlanAccepted`, 401, 404 `NOT_FOUND: no such plan or pick, the plan's data is gone, or the feature is off`, 409 `NOT_READY`, 422 `VALIDATION_ERROR`, 429 `RATE_LIMITED`, 503 `QUEUE_FULL`; `chosen_flight_id: { type: string, pattern: "^fp_[1-9][0-9]?$", description: "1.21, server-only. The flight choice this plan was made from; it is the one flight figure." }`; `based_on_job_id: { type: string, format: uuid, description: "1.21, server-set. The plan this one was made from." }`; version "1.21"; `contract_version` text starts "1.21 adds POST /v1/plans/{job_id}/picks/{pick_id}/replan with FlightReplanRequest, FlightSection.chosen_flight_id and PlanResult.based_on_job_id (additive and server-only; the request is unchanged)."; warning codes add `FLIGHT_CHOSEN (1.21, INFO, the plan uses a flight chosen on an earlier plan)`.
- Produces (Java): `PlanResult(..., List<Source> sources, String basedOnJobId)`; `FlightSection(..., FlightNotice flightNotice, String chosenFlightId)`; same `@JsonProperty` style as neighbours (snake_case via the mapper as today).

- [ ] **Step 1: Write failing tests:**
  - `test_contract_121.py`: `'version: "1.21"' in SPEC`; the 1.21 sentence and `operationId: replanFromPick` in SPEC; the 1.21 example parses with `flights.chosen_flight_id == "fp_4"` and `based_on_job_id` set; the 1.20 example parses with both None; `chosen_flight_id` is not in `tool_schema(FlightSection)` (same helper as `test_contract_120.py`); `FlightSection(chosen_flight_id="fp_0")` and `"x"` raise `ValidationError`; `FlightReplanRequest.model_validate({"a": 1})` raises; a result from `assemble` for a job with `based_on_job_id=u` has `based_on_job_id == u` (reuse the assemble fixture of `test_contract_120.py` or `test_plan_snapshot_cycle2.py`).
  - `ContractExamplesTest.plan_result_1_21_parses_replan_fields`: contract "1.21", `chosenFlightId() == "fp_4"`, `basedOnJobId()` not null; the 1.20 test still passes with both null.
- [ ] **Step 2: Run both to see FAIL.**
- [ ] **Step 3: Implement** fields, model, `assemble`, OpenAPI, example, Java records; bump the 11 `version:` asserts from "1.20" to "1.21" (not the examples' own `contract_version`); add `null` at the Java call sites.
- [ ] **Step 4: Run** `tests/test_contract*.py` and `make test-java`. Expected: all pass, 0 failures.
- [ ] **Step 5: Commit** `feat(contracts): 1.21 re-plan route, chosen_flight_id and based_on_job_id (additive)`

### Task 3: A chosen pick is the one flight figure

**Files:**
- Modify: `agent/app/services/flight_figure.py` (`fare_pick_option` ~83, `best_balance_pick_text` ~109, `pick_flight_option` ~122, `pick_cheapest_option` ~144, new `chosen_pick`, `CHOSEN_LEAD`), `agent/app/services/budget.py` (~479, ~501, ~769)
- Test: `agent/tests/test_budget_flight_picks.py` (extend; reuse `opt`, `flight_line`, `_with_choices`, `_flight_texts`)

**Interfaces:**
- Consumes: `FlightSection.chosen_flight_id` (Task 2).
- Produces: `chosen_pick(flights: FlightSection) -> FarePick | None`; `fare_pick_option(flights, label, currency=None)` returns the chosen pick's option for every label when `chosen_pick` is not None (same currency rule, id = the pick id); `best_balance_pick_text` uses `CHOSEN_LEAD` when the option is the chosen pick and finds the pick in `flight_choices` too; the guards named in "Decisions".

- [ ] **Step 1: Write failing tests:**
  - `test_chosen_choice_is_the_budget_line`: a section with no `fare_picks`, no options, two choices (fp_4 at 400 USD, fp_5 at 300) and `chosen_flight_id="fp_4"`: the budget FLIGHTS line is 400 × payers, desc starts `"Flights: Your chosen flight, "`; with `chosen_flight_id=None` the budget equals today's (no flight line from choices; distance estimate).
  - `test_chosen_wins_everywhere`: with `fare_picks` (Best balance at 500, Cheapest at 350) and `chosen_flight_id="fp_5"` (300 choice): `pick_flight_option`, `pick_cheapest_option` and `fare_pick_option(..., CHEAPEST)` all return id `fp_5`; `best_balance_pick_text` starts "Your chosen flight:"; `_flight_texts` summary and highlights contain "Your chosen flight" and not "Best balance fare pick"; an OVER budget has no flight savings tip; the lean plan's flight line uses fp_5.
  - `test_chosen_in_other_currency_without_conversion_is_ignored`: a EUR choice without `price_converted` in a USD plan gives no chosen figure (falls back to today's rule).
  - `test_unknown_chosen_id_changes_nothing`: `chosen_flight_id="fp_9"` (not present): every figure equals the unpinned section's.
- [ ] **Step 2: Run to see FAIL** (`tests/test_budget_flight_picks.py`).
- [ ] **Step 3: Implement** `chosen_pick`, the label override, the lead text, the desc prefix and the guards. Check with `grep -n "fare_picks" app/services/budget_tier.py app/services/flight_figure.py app/services/budget.py` that no guard was missed.
- [ ] **Step 4: Run** `tests/test_budget_flight_picks.py tests/test_flight_choices*.py` and every `tests/test_budget*.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): a chosen flight choice is the one flight figure`

### Task 4: Pinned pick in the flight agent (no fare requests)

**Files:**
- Create: `agent/app/services/flight_pin.py` (no orchestration imports)
- Modify: `agent/app/agents/base.py` (`AgentContext`, after `fares`), `agent/app/orchestration/orchestrator.py` (`_ctx` ~141), `agent/app/agents/flights.py` (`_add_fare_picks` ~243)
- Test: `agent/tests/test_flight_choices_agent.py` (extend; reuse `_req` and its fake fare service)

**Interfaces:**
- Consumes: `Job.pinned_choice` (Task 1), `chosen_flight_id` and `CHOSEN_LEAD` text through `best_balance_pick_text` (Tasks 2, 3).
- Produces: `FLIGHT_CHOSEN = "FLIGHT_CHOSEN"`, `CHOSEN_SAME_DATES_TEXT`, `CHOSEN_NEW_DATES_TEXT` (exact texts in "Decisions") in `flight_pin.py`; `apply_pin(section: FlightSection, pin: FlightChoice, currency: str) -> None`; `pinned(choice: FlightChoice) -> FlightChoice` (copy, `dates_differ=False`, `rank_reasons=[]`).
- Produces: `AgentContext.pinned_choice: FlightChoice | None = None`; `_ctx(job)` passes `job.pinned_choice`.
- Changes: `_add_fare_picks`: when `self.ctx.pinned_choice` is not None, `safe = self._safe_book_links([pin.pick], trace)`, `apply_pin(section, pin.model_copy(update={"pick": safe[0]}), req.budget.currency)`, remove `WARN_FLIGHT_NO_AIRPORT` from `_pref_warnings`, append `Warning_(severity=INFO, code=FLIGHT_CHOSEN, message=CHOSEN_NEW_DATES_TEXT)`, return `{}`; the fare service is never called.

- [ ] **Step 1: Write failing tests:**
  - `test_pinned_skips_every_fare_call`: fake fares that records calls; ctx with `pinned_choice`: `build_deterministic` makes 0 `picks_for` calls; `section.fare_picks == []`, `[c.pick.id for c in section.flight_choices] == ["fp_5"]`, `chosen_flight_id == "fp_5"`, `flight_notice is None`, `picks_summary.startswith("Your chosen flight:")`, warnings contain exactly one `FLIGHT_CHOSEN` with `CHOSEN_NEW_DATES_TEXT` and no `FLIGHT_NO_AIRPORT`.
  - `test_pinned_book_link_keeps_host_check`: a pin whose `book_link` is on `www.aviasales.com` keeps it; one on `evil.example` ends with `book_link is None`.
  - `test_no_pin_unchanged`: without a pin the existing hub tests pass unchanged (run the file).
  - `test_ctx_carries_pin`: `Orchestrator(svc)._ctx(job).pinned_choice is job.pinned_choice`.
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** `flight_pin.py`, the context field, `_ctx`, the branch in `_add_fare_picks`.
- [ ] **Step 4: Run** `tests/test_flight_choices*.py tests/test_fare_service.py tests/test_budget_flight_picks.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): a pinned flight choice replaces the fare search of a re-plan`

### Task 5: Re-plan service (same-dates re-price, different-dates job)

**Files:**
- Create: `agent/app/services/flight_replan.py`
- Modify: `agent/app/jobs/runner.py` (`submit`)
- Test: create `agent/tests/test_flight_replan.py` (helper `_finished(store, choices)`: `store = JobStore(3600, 10_000, keep_request=True)`, request from `plan-request.json` (FLEXIBLE, FR with cities), result from `plan_result_1_21.json` with `chosen_flight_id=None`, `fare_picks=[]`, choices fp_4 exact and fp_5 nearby with dates `today+60`/`today+65` and `today+62`/`today+70`; brief from `fallbacks.deterministic_brief`; `set_result`)

**Interfaces:**
- Consumes: Tasks 1 to 4.
- Produces: `class ReplanError(Exception)` with `.code` (`"NOT_FOUND"`); `REPLAN_PER_JOB_PER_HOUR = 10`, `REPLAN_PER_HOUR = 60`.
- Produces: `find_choice(job: Job, pick_id: str) -> FlightChoice | None`; `pick_dates(choice: FlightChoice, today: date) -> tuple[date, date] | None` (rules in "Decisions"); `replan_request(req: PlanRequest, start: date, end: date) -> PlanRequest` (raises `ReplanError` on validation failure).
- Produces: `resolve(job: Job, pick_id: str, today: date) -> tuple[FlightChoice, tuple[date, date] | None]` (raises `ReplanError("NOT_FOUND")` when `job.replan_context` or `job.result` is None or the pick is absent, and when `dates_differ` and `pick_dates` is None); the route calls it before the limiter.
- Produces: `async def reprice(old: Job, choice: FlightChoice, *, store: JobStore, fx: FxService, settings: Settings) -> Job` (the stored, finished copy; algorithm in "Decisions").
- Produces: `def start_new_dates(old: Job, choice: FlightChoice, dates: tuple[date, date], *, runner: JobRunner) -> Job`.
- Changes: `JobRunner.submit(self, request: PlanRequest, *, prepare: Callable[[Job], None] | None = None) -> Job`: `prepare(job)` runs after `store.create` and before `asyncio.create_task`.

- [ ] **Step 1: Write failing tests:**
  - `test_pick_dates_unusable` (parametrized): inbound None, `depart_at_local="2027-05-12"` without time, unparseable, end equal to start, start yesterday, 61 days: `None`; a good pick gives the two departure days.
  - `test_resolve_not_found`: unknown id, a main `fare_picks` id, no `replan_context` (store without `keep_request`), nearby with unusable dates: `ReplanError` code `NOT_FOUND`.
  - `test_reprice_same_dates`: new job id differs, `status` SUCCEEDED, `result.job_id == new.job_id`, `based_on_job_id == old.job_id`, `flights.chosen_flight_id == "fp_4"`, budget FLIGHTS line is the fp_4 figure, `summary` equals `deterministic_overview(...)[1]`, warnings hold one `FLIGHT_CHOSEN`, one `OVERVIEW_RULE_BASED`, one `FLIGHTS_SUMMARY_RULE_BASED`; `old.result` is unchanged (`model_dump` equal to a copy taken before); the fake LLM and fake fare service record 0 calls; `new.replan_context` is not None and is not the same object as old's.
  - `test_delete_old_keeps_new`: after `store.delete(old.job_id)`, `store.get(new.job_id).result` is intact and `resolve(new, "fp_5", today)` still works.
  - `test_replan_of_copy`: `copy = reprice(old, fp_4)`; `resolve(copy, "fp_5", today)` succeeds and `start_new_dates(copy, ...)` prepares a job with `based_on_job_id == copy.job_id`; `reprice(copy, fp_4)` also works (no depth limit).
  - `test_new_dates_request`: `start_new_dates` with a fake runner records the request: `dates.mode == EXACT`, start and end from the pick, `window_start is None`, `skip_dates == []`, travelers and every other field equal to the old request; the prepared job has `hitl_asked is True`, `pinned_choice.pick.id == "fp_5"`, `pinned_choice.dates_differ is False`, `based_on_job_id == old.job_id`, `fare_offers == {"fp_5": "off_x"}` when the old job had it.
  - `test_submit_prepare_runs_before_task` (in `test_flight_replan.py`): `prepare` sees `job.task is None`.
  - `test_new_dates_job_runs_without_question_or_fare_calls` using the `orchestrator_cls` fixture (classic and graph) with `HITL_ENABLED` and `FLIGHT_SCAN_ENABLED` on and a recording fare service: the finished result has `chosen_flight_id == "fp_5"`, resolved dates equal the pick's, `based_on_job_id` set, no `AWAITING_INPUT` status seen, 0 fare calls.
- [ ] **Step 2: Run to see FAIL** (`tests/test_flight_replan.py`).
- [ ] **Step 3: Implement** the module and the runner keyword; log `flight_replan` with `status` only (see "Decisions").
- [ ] **Step 4: Run** `tests/test_flight_replan.py tests/test_job_store.py tests/test_hitl_a13.py tests/test_visa_paste_apply.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): re-price a same-dates pick, re-plan a nearby-dates pick`

### Task 6: Agent route

**Files:**
- Modify: `agent/app/api/routes.py` (new route after `fare_book_link`, ~line 144)
- Test: create `agent/tests/test_routes_replan.py` (fixture: `api` with `settings.model_copy(update={"flight_replan_enabled": True})`, a store built with `keep_request=True`, the `_finished` helper from Task 5, `_put` like `test_routes_fare_link.py`)

**Interfaces:**
- Consumes: `resolve`, `reprice`, `start_new_dates`, `ReplanError`, the two limit constants (Task 5); `FlightReplanRequest` (Task 2); `LinkLimiter` from `fare_links`.
- Produces: `@v1.post("/plans/{job_id}/picks/{pick_id}/replan", status_code=202) async def replan_pick(request, job_id, pick_id) -> JSONResponse` returning `new.to_accepted()`; order: flag and `_PICK_ID` (404), `_job_or_404`, body (422, same parsing as book-link), not finished (409 `NOT_READY`), `resolve` (404), limiter (429 `RATE_LIMITED`), then `reprice` (`dates is None`) or `start_new_dates`.

- [ ] **Step 1: Write failing tests:**
  - `test_route_requires_hmac`: unsigned POST is 401.
  - `test_flag_off_is_404`: default settings, valid job and pick: 404 `NOT_FOUND`, no job created (`store.active_count()` and job count unchanged).
  - `test_same_dates_202`: fp_4: 202, body has `job_id` different from the old id, `GET /v1/plans/{new}/result` is 200 with `chosen_flight_id == "fp_4"` and `based_on_job_id == old`.
  - `test_new_dates_202`: fp_5: 202 and a QUEUED or RUNNING new job.
  - `test_body_and_ids`: `{"x":1}`, `[]`, `not json`, 1001 bytes: 422; `fp_0`, `fp_100`, `FP_4`, `../x`: 404; unknown job uuid and a non-uuid: 404.
  - `test_not_finished_is_409`: a RUNNING job: 409 `NOT_READY`.
  - `test_eleventh_is_429`: 10 accepted fp_4 calls on one job, the 11th is 429 `RATE_LIMITED`; another job is still accepted.
  - `test_unusable_pick_does_not_consume_limit`: 12 calls on an unusable nearby pick are all 404, then fp_4 is 202.
  - `test_route_logs_no_pii`: with `caplog`, the `flight_replan` record has no traveller ref, no ISO date, no price and no IATA code.
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** the route.
- [ ] **Step 4: Run** `tests/test_routes_replan.py tests/test_routes_fare_link.py tests/test_api.py`, then the full Python suite and lint. Expected: all pass, ruff and mypy clean.
- [ ] **Step 5: Commit** `feat(agent): POST /v1/plans/{job_id}/picks/{pick_id}/replan (contract 1.21)`

### Task 7: Web client, flag, controller, rate limit

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/client/AgentServiceClient.java` (new method after `fareBookLink`, ~line 119), `web/src/main/java/com/travelagent/web/config/AppProperties.java` (`Fares`), `web/src/main/resources/application.yml` (`app.fares`), `web/src/main/java/com/travelagent/web/security/RateLimitFilter.java` (~line 60), `web/src/test/java/com/travelagent/web/client/AgentServiceClientTest.java:65` (constructor call)
- Create: `web/src/main/java/com/travelagent/web/controller/FlightReplanController.java`
- Test: create `web/src/test/java/com/travelagent/web/controller/FlightReplanControllerTest.java` (pattern: `FareBookControllerTest`), extend `AgentServiceClientTest`, `RateLimitFilterTest`

**Interfaces:**
- Consumes: agent route (Task 6), `PlanAccepted`, `JobOwnershipRegistry.register`, `PlanAccess.require`.
- Produces: `PlanAccepted replanFromPick(UUID jobId, String pickId)`: POST `/v1/plans/{id}/picks/{pickId}/replan`, body `{}`, never retried; 429 to `RateLimited`, 404 to `NotFound` (via `mapError`), 202 parsed.
- Produces: `AppProperties.Fares(List<String> bookHosts, @DefaultValue("false") boolean replanEnabled)`; `application.yml`: `replan-enabled: ${FLIGHT_REPLAN_ENABLED:false}`.
- Produces: `@PostMapping("/plans/{id}/picks/{pickId}/replan") ModelAndView replan(@PathVariable String id, @PathVariable String pickId, HttpSession session, HttpServletResponse response)`: `Cache-Control: no-store`; flag off: 404; `access.require` (404 for a stranger); `PICK_ID` `^fp_[1-9][0-9]?$` else 400; call; `registry.register(job.ownerToken(), newId, job.refToName())`; 303 to `/plans/{newId}/status`. Error views per "Decisions" (404 message "This plan is no longer available.").
- Changes: `RateLimitFilter`: `REPLAN_PATH = ^/plans/[^/]+/picks/[^/]+/replan$`; a POST to it consumes the `submit-ip` and `submit-owner` buckets (extract the existing `/plan` block into one private method used by both).

- [ ] **Step 1: Write failing tests:**
  - `post_without_csrf_is_403`, `other_session_is_404`, `bad_pick_id_is_400` (`fp_0`, `fp_100`, `x`): agent never called.
  - `flag_off_is_404_and_agent_not_called` (default properties).
  - `accepted_registers_names_and_redirects`: with the flag on (`@TestPropertySource(properties = "app.fares.replan-enabled=true")`), agent returns a new id: 303 `Location` `/plans/{new}/status`; `registry.find(ownerToken, new)` has the same `refToName` as the old job; the old job is still registered.
  - `agent_404_shows_no_longer_available`: 404 status, page contains "This plan is no longer available."
  - `agent_429_is_429`.
  - `delete_one_plan_leaves_the_other`: after a successful replan, `POST /plans/{old}/delete` (with CSRF): `registry.find(owner, new)` still present and `GET /plans/{new}` renders.
  - `AgentServiceClientTest.replan_posts_empty_body_and_maps_codes`: request body `{}` and path; 202 parsed; 404 throws `NotFound`; 429 throws `RateLimited`.
  - `RateLimitFilterTest.replan_counts_as_submit`: with `submits-per-hour=2`, two replans then a `POST /plan` from the same IP is 429.
- [ ] **Step 2: Run to see FAIL** (`make test-java`).
- [ ] **Step 3: Implement** client method, property, controller, filter.
- [ ] **Step 4: Run** `make test-java`. Expected: 0 failures.
- [ ] **Step 5: Commit** `feat(web): re-plan from a flight choice (CSRF, ownership, name map copied in the registry)`

### Task 8: Web buttons, chosen badge, "Based on" line

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/view/FlightView.java` (`ChoiceRow` ~89, `choiceRows` ~127), `web/src/main/java/com/travelagent/web/view/PlanViewSupport.java` (constructor: add `AppProperties`; `variables`), `web/src/main/resources/templates/plan/flights.html` (Book cell of the choices row, ~140), `web/src/main/resources/templates/plan.html` (header, after the dates line ~26), `web/src/main/resources/messages.properties` (after `fares.choices.title.generic`), `web/src/test/resources/fixtures/plan-result-flight-choices.json` (ids fp_4 and up if not already, one with `dates_differ: true`)
- Test: `web/src/test/java/com/travelagent/web/view/FlightsChoicesTemplateTest.java`, `web/src/test/java/com/travelagent/web/controller/PlanViewControllerTest.java`

**Interfaces:**
- Consumes: `FlightSection.chosenFlightId()`, `PlanResult.basedOnJobId()` (Task 2), `Fares.replanEnabled()` (Task 7).
- Produces: `ChoiceRow(..., boolean datesDiffer, boolean chosen)`; template variables `replanEnabled` (boolean) and `basedOnJobId` (String, only when it parses as a UUID, else null).
- Template: in the choices row, when `replanEnabled and !c.chosen() and !(printView == true or pdf == true)`, a `<form method="post" class="flight-replan-form" th:action="@{/plans/{id}/picks/{p}/replan(id=${jobId},p=${r.id()})}">` with a submit button whose text is `#{fares.choices.replan}` when `c.datesDiffer()` else `#{fares.choices.use}` (Thymeleaf adds the CSRF hidden field to `th:action` POST forms); when `c.chosen()`, `<span class="badge text-bg-success flight-choice-chosen" th:text="#{fares.choices.chosen}">`. In `plan.html`: `<p class="mb-1 plan-based-on" th:if="${basedOnJobId != null}">` with `#{plan.based_on}` and a link `@{/plans/{id}(id=${basedOnJobId})}` text `#{plan.based_on.open}`, hidden in print by the existing `no-print` class.
- Messages: the five keys in "Decisions".

- [ ] **Step 1: Write failing tests:**
  - `replan_buttons_follow_dates_differ`: flag on: the exact row's form button says "Use this flight", the nearby row's says "Re-plan with these dates"; each form posts to `/plans/{jobId}/picks/{id}/replan` and contains an input named `_csrf`.
  - `replan_disabled_shows_no_button`: flag off: no `.flight-replan-form`.
  - `print_view_has_no_replan_form`.
  - `chosen_row_has_badge_and_no_form`: `chosenFlightId` = fp_4: that row has `.flight-choice-chosen` "Your choice" and no form; the other row keeps its form.
  - `PlanViewControllerTest.based_on_line_links_to_parent`: a result with `basedOnJobId` renders `.plan-based-on` with "Based on an earlier plan" and `href="/plans/<uuid>"`; a malformed `basedOnJobId` (`"javascript:x"`) renders no line; no `basedOnJobId` renders no line.
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** view, support variables, templates, messages.
- [ ] **Step 4: Run** `make test-java` (includes `MarkupSafetyTest` and `UiSnapshotTest`; update a snapshot only if the diff is exactly the new elements). Expected: 0 failures.
- [ ] **Step 5: Commit** `feat(web): Use this flight and Re-plan buttons, Your choice badge, Based on line`

### Task 9: Docs, full checks, handoff

**Files:**
- Modify: `README.md` (flights paragraph: the re-plan feature, the flag, the two levels, limits, rollback), `docs/STATUS.md` (new first bullet), `CLAUDE.md` (new first handoff bullet)

- [ ] **Step 1: Run** the full Python suite, lint and `make test-java`; record the counts.
- [ ] **Step 2: Update docs** with: contract 1.21 and the route; `FLIGHT_REPLAN_ENABLED` (off by default, both services); same dates = re-price, nearby = new plan on EXACT dates with the pick pinned and no fare request; request kept in agent memory only with the flag on, until expiry or delete, lost on restart; limits 10 per job and 60 overall per hour at the agent, web counts a re-plan as a submit; a re-priced copy takes no visa paste; deploy the agent before web; rollback `FLIGHT_REPLAN_ENABLED=false`; "not rebuilt, not run live"; counts.
- [ ] **Step 3: Commit** `docs: flight pick and re-plan, contract 1.21, handoff`

## Self-review

- Spec coverage: button per choice row (Task 8); new linked plan, original unchanged, per-plan delete (Tasks 5, 7); same-date re-price without LLM or fare request (Task 5); different-dates full plan, EXACT dates, `skip_dates` cleared, no question or scan, pinned figure (Tasks 4, 5); keeping the request behind the flag (Task 1); route, body `{}`, pick regex, 202 (Task 6); web CSRF POST, signed call, name map copy, redirect, "Based on" (Tasks 7, 8); errors and limits (Tasks 6, 7); contract 1.21 (Task 2); deploy order and rollback (Task 9, Global Constraints).
- Types defined once and reused by name: `replan_context`, `based_on_job_id`, `pinned_choice`, `keep_request`, `flight_replan_enabled`, `chosen_flight_id` / `chosenFlightId`, `basedOnJobId`, `FlightReplanRequest`, `chosen_pick`, `CHOSEN_LEAD`, `apply_pin`, `pinned`, `FLIGHT_CHOSEN`, `CHOSEN_SAME_DATES_TEXT`, `CHOSEN_NEW_DATES_TEXT`, `ReplanError`, `resolve`, `reprice`, `start_new_dates`, `pick_dates`, `replan_request`, `REPLAN_PER_JOB_PER_HOUR`, `REPLAN_PER_HOUR`, `replanFromPick`, `replanEnabled`.
- Known unknowns to read from code, not guess: the fake fare service and fake LLM helpers in `test_flight_choices_agent.py` and `test_hitl_a13.py`; how `test_contract_120.py` builds an assembled result (if it does not, use `test_plan_snapshot_cycle2.py`'s store setup); whether `AbstractWebTest` exposes the registry bean for `registry.find`; the exact `Fmt` date format in the choices table.
