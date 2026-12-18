# Flight Choices: Nearby Dates When The Exact Dates Have No Cached Fare: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A hub airport whose exact dates have no cached Aviasales fare shows the cheapest cached fare close to the requested dates, labelled "Different dates" with its real dates; exact-date fares always rank first; the main pair, the summary figure and the budget never see a nearby fare.

**Architecture:** `FareQuery` gets two optional window fields. Only when they are set (the hub caller asks with `picks_for(..., nearby=True)`) and both exact Aviasales requests come back empty does `AviasalesClient.search` make ONE month request and keep the rows inside the window, marked `FareOffer.dates_differ=True`. `FareService` puts the window in the cache key and returns the nearby pick ids in `FareOutcome.nearby_ids`. `build_flight_choices` sets the new server-only `FlightChoice.dates_differ` (contract 1.20), and `rank_choices` ranks exact rows then nearby rows. The flights agent adds one INFO warning when every choice is nearby. The web, print and Markdown show a "Different dates" badge.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, httpx, pytest, ruff, mypy; Java 21, Spring Boot 3.5, Thymeleaf, JUnit.

**Spec:** `docs/superpowers/specs/2026-12-18-flight-nearby-dates-design.md` (context: `2026-12-16-flight-multi-airport-design.md`, plan `2026-12-16-flight-multi-airport.md`)

## Decisions this plan makes (spec "left to the builder")

- **How the hub caller asks:** a keyword `nearby: bool = False` on `FareService.picks_for`. The main-pair call in `flights.py` (`_add_main_fare_picks`) is not changed and keeps the default `False`, so its `FareQuery` has no window and the client never makes the month request for it. Only `build_flight_choices` passes `nearby=True`.
- **Where exact vs nearby is decided:** per offer, in the Aviasales client (`FareOffer.dates_differ`), carried to the pick ids in `FareOutcome.nearby_ids`, copied onto `FlightChoice.dates_differ` in `build_flight_choices`. The grouping for ranking is decided in one place, `rank_choices`: a stable split on `dates_differ`, exact group first; each group keeps today's interleave and tie-breaks (hub order), so ranking stays deterministic.
- **Month request parameters:** `GET /aviasales/v3/prices_for_dates` with `origin`, `destination`, `departure_at=YYYY-MM` (the requested start month), `one_way=false`, `direct=false`, `currency` (lower case), `sorting=price`, `limit=30`, `page=1`; no `return_at`. Round trips only: no month request when `q.ret` is None.
- **Row filter:** keep a month row only if both legs state a time (`depart_at_local` not None on outbound and inbound, so the real dates can be shown), departure date is not before today (UTC), `|departure - requested start| <= fare_nearby_depart_days`, return after departure, and `|trip length - requested length| <= fare_nearby_length_days`. At most 10 kept, in the response's price order. A row whose dates equal the requested dates keeps `dates_differ=False`.
- **Notice:** an INFO `Warning_` with code `FLIGHT_NEARBY_DATES` and this exact message: "Your exact dates had no cached fare, so the flights listed use nearby dates. Each row shows its real dates; check them before you book." Added only when there is at least one choice and every choice has `dates_differ=True`.
- **Rank reasons:** when the exact group is not empty, nearby rows get `rank_reasons=[]` (a nearby row must not say "Cheapest" above exact fares); when every row is nearby, they keep their reasons.
- **Time guard:** the month request is skipped (search returns `[]`) when the time already spent in `search` plus `fare_timeout_s` would exceed `fare_deadline_s`, so a third request never turns an empty answer into a hub-loop timeout.

## Global Constraints

- Main-pair `fare_picks`, the summary figure and the budget stay exact-dates only (a nearby fare must never reach them).
- Only hub choices use the month fallback.
- The fallback runs only when BOTH exact requests returned nothing, as ONE extra request for the requested start month (`departure_at=YYYY-MM`, round trip, sorted by price).
- Keep a row only if departure is within `fare_nearby_depart_days` of the requested start AND trip length within `fare_nearby_length_days` of the requested length; otherwise drop it.
- A window crossing a month boundary is not searched further.
- Exact-date choices rank before nearby ones; the cap of 6 is unchanged.
- Duffel stays exact-dates (`DuffelClient` is not changed and ignores the window fields).
- Contract 1.20 is additive and server-only: `FlightChoice.dates_differ: bool = False`. Change `contracts/openapi.yaml` (version and `contract_version` text), the Pydantic model and the Java record together, then run both suites.
- Web, print and Markdown show a "Different dates" badge or text with the real dates; no new Book rules (the Book link of a nearby fare is the cached Aviasales link and keeps the existing host and marker checks).
- One INFO notice sentence (exact text above) when every choice is a nearby fare.
- Settings: `fare_nearby_depart_days: int = Field(default=7, ge=1, le=14)` (env `FARE_NEARBY_DEPART_DAYS`), `fare_nearby_length_days: int = Field(default=3, ge=0, le=7)` (env `FARE_NEARBY_LENGTH_DAYS`), in `docker-compose.yml` and `.env.example`.
- Request cost: up to 3 Aviasales requests per hub when the exact dates are empty; 4 hubs can reach 12 of the 60 per hour. Documented next to the existing cost line in README.
- Rollback: `FLIGHT_HUBS_ENABLED=false` (removes the whole table, including nearby fares). Deploy the agent before web.
- Logs: codes, IATA and counts only; no dates, prices, URLs, tokens or the marker.
- Work on branch `claude/flight-nearby-dates` (superpowers:using-git-worktrees).
- Python tests: `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py <paths>`. Lint: same image, `sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`. Java: `caffeinate -i make test-java`.
- Daily spend cap 25 USD; subagents must not start further agents.

## Real probe facts used as fixtures (2026-12-18)

Shape taken from a real response on 2026-12-18, not recorded verbatim; mark the fixtures `# shape from a real response 2026-12-18, hand-written, not recorded verbatim`.
- Exact query CAI to CDG, 2027-03-10 / 2027-03-15: `{"data":[],"currency":"usd","success":true}` (both requests).
- Month query `departure_at=2027-03&one_way=false&currency=usd&sorting=price`: one row `origin_airport CAI`, `destination_airport CDG`, `price 247`, `departure_at 2027-03-10T..`, `return_at 2027-03-18T..`, `transfers 0`, `return_transfers 0`, plus a hand-written `link` path, airline, times and durations (marked hand-written). Requested length 5, row length 8: kept at `length_days=3`, dropped at `2`.

## Review Focus

1. A nearby fare reaches `fare_picks`, the budget or the summary figure (including through the fare cache: a hub's nearby result stored under the main pair's key). Pinned in Task 2 (`test_main_pair_never_gets_nearby`, `test_cache_key_differs_with_window`) and Task 4 (`test_nearby_choices_never_change_budget_or_summary`).
2. Empty month response, month row without `return_at`, row without times, row outside the window: nothing shown. Pinned in Task 1.
3. The month request runs when one exact request had rows, when the second exact request failed, for one-way trips, or more than once. Pinned in Task 1.
4. A nearby choice ranks above an exact one, or a nearby row says "Cheapest" above exact fares, or the cap changes. Pinned in Task 4.
5. The Book link of a nearby fare skips the host or marker check (off-host link kept, marker missing). Pinned in Task 1 (`test_nearby_book_link_keeps_host_and_marker`) and Task 5 (`book_link_off_allowlist_is_not_rendered` still passes with `dates_differ`).

---

### Task 1: Month fallback in the Aviasales client

**Files:**
- Modify: `agent/app/tools/fares/base.py` (`FareQuery`, `FareOffer`), `agent/app/tools/fares/aviasales.py` (`search`, new `nearby_offers`)
- Test: `agent/tests/test_fares_aviasales.py` (extend; reuse its MockTransport helper)

**Interfaces:**
- Produces: `FareQuery.nearby_depart_days: int | None = None`, `FareQuery.nearby_length_days: int | None = None`; `cache_key` appends `f"near{d}/{l}"` only when `nearby_depart_days is not None` (keys of queries without a window are unchanged).
- Produces: `FareOffer.dates_differ: bool = False` (last field, keyword default).
- Produces: `nearby_offers(offers: list[FareOffer], q: FareQuery, *, today: date) -> list[FareOffer]` (pure, module level): the filter from "Decisions", returns `dataclasses.replace(o, dates_differ=(dep, ret) != (q.depart, q.ret))`, at most 10.
- Changes: `AviasalesClient.search(q)`: after the existing two requests, if `out == []`, both requests answered (no exception), `q.ret is not None`, `q.nearby_depart_days is not None` and the time guard allows, make one `_get` with the month parameters, then `nearby_offers(self._offers(body, q), q, today=datetime.now(UTC).date())`. A failure of the month request raises its `FareUnavailable` (same as the first request; nothing to keep).

- [ ] **Step 1: Write failing tests:**
  - `test_month_fallback_when_both_exact_empty`: exact bodies empty, month body = probe row; window 7/3; one result, `dates_differ is True`, `outbound.depart_at_local[:10] == "2027-03-10"`, `inbound.depart_at_local[:10] == "2027-03-18"`, price 247; the third request's params are exactly `departure_at=2027-03`, `one_way=false`, `direct=false`, `sorting=price`, `currency=usd`, `limit=30`, `page=1`, no `return_at`; total requests 3.
  - `test_no_fallback_without_window`: same bodies, `FareQuery` without window: `[]`, 2 requests.
  - `test_no_fallback_when_exact_has_rows`: first exact body has a row: 2 requests, `dates_differ is False`.
  - `test_no_fallback_when_second_exact_failed`: first empty, second HTTP 500: raises `FareUnavailable`, no month request.
  - `test_no_fallback_one_way`: `ret=None`: 2 requests.
  - `test_month_empty_and_rows_without_return_or_times_dropped`: month body empty gives `[]`; a row without `return_at` gives `[]`; a row with bare dates (no time) gives `[]`.
  - `test_window_bounds`: departure 7 days off kept, 8 dropped; length diff 3 kept at `length_days=3`, dropped at `2`; a departure before `today` dropped (pure tests on `nearby_offers`).
  - `test_exact_dates_in_month_row_not_marked`: a month row with the requested dates has `dates_differ is False`.
  - `test_time_guard_skips_month_request`: monkeypatch `aviasales.time.monotonic` so the exact requests used `fare_deadline_s - fare_timeout_s + 1` seconds: `[]`, 2 requests.
  - `test_nearby_book_link_keeps_host_and_marker`: kept row's `book_url` host is `www.aviasales.com` and has `marker=<test marker>`; a row with link `//evil.example/x` has `book_url is None`.
  - `test_cache_key_unchanged_without_window`: `cache_key` of a query without window equals the value computed from today's part list (pin a literal hash from the current code before the change).
- [ ] **Step 2: Run to see FAIL** (`pytest tests/test_fares_aviasales.py`): `TypeError` on the new `FareQuery` fields / missing `nearby_offers`.
- [ ] **Step 3: Implement** the fields, `nearby_offers` and the fallback branch in `search`; log the month request with the existing `_log("ok"|"empty", kept=...)` and `status="month_ok"|"month_empty"`.
- [ ] **Step 4: Run** `tests/test_fares_aviasales.py tests/test_fare_service.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): Aviasales month fallback for nearby dates when the exact dates are empty`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

### Task 2: Fare service: `nearby` keyword, cache, settings

**Files:**
- Modify: `agent/app/services/fare_service.py`, `agent/app/config.py` (next to `flight_hub_max`), `docker-compose.yml` (agent env, next to `FLIGHT_HUB_MAX`), `.env.example` (next to `FLIGHT_HUB_MAX`)
- Test: `agent/tests/test_fare_service.py`, `agent/tests/test_fares_config.py` (extend bounds and compose/env parity)

**Interfaces:**
- Consumes: Task 1 `FareQuery` window fields, `FareOffer.dates_differ`.
- Produces: `async def picks_for(self, req: PlanRequest, brief: TripBrief, *, nearby: bool = False) -> FareOutcome | None`: when `nearby`, `q = dataclasses.replace(q, nearby_depart_days=s.fare_nearby_depart_days, nearby_length_days=s.fare_nearby_length_days)`; otherwise unchanged.
- Produces: `FareOutcome.nearby_ids: frozenset[str] = frozenset()` (pick ids whose offer has `dates_differ`, from the `build_fare_picks_with_offers` pairs).
- Changes: `_to_dict` writes `"dates_differ"`, `_from_dict` reads it with default `False` (old cache entries stay exact). The `fare_picks` log line counts 3 Aviasales requests when the query has a window and the source answered `NO_RESULT` or returned nearby offers, else today's `_REQUESTS_PER_SEARCH`.
- Settings: `fare_nearby_depart_days`, `fare_nearby_length_days` (Global Constraints values).

- [ ] **Step 1: Write failing tests:**
  - `test_main_pair_never_gets_nearby`: a fake Aviasales client records the `FareQuery` it gets; `picks_for(req, brief)` passes `nearby_depart_days is None`; `picks_for(req, brief, nearby=True)` passes `(7, 3)`.
  - `test_nearby_ids_from_offers`: the fake returns one offer with `dates_differ=True`: `outcome.nearby_ids == {outcome.picks[0].id}`; with `False`: empty.
  - `test_cache_key_differs_with_window`: a nearby result cached by a `nearby=True` call is NOT returned to a following `picks_for(req, brief)` on the same pair (the fake is called again).
  - `test_cached_nearby_offer_keeps_flag`: second `nearby=True` call is a cache hit and `nearby_ids` is still set; a cached dict without `dates_differ` loads as `False`.
  - `test_fare_nearby_bounds` in `test_fares_config.py`: defaults 7 and 3; `FARE_NEARBY_DEPART_DAYS` 0 and 15 rejected; `FARE_NEARBY_LENGTH_DAYS` -1 and 8 rejected; both names present in `docker-compose.yml` and `.env.example`.
- [ ] **Step 2: Run to see FAIL** (`pytest tests/test_fare_service.py tests/test_fares_config.py`).
- [ ] **Step 3: Implement** the keyword, `nearby_ids`, the cache dict field, the log count, the two settings, compose lines `FARE_NEARBY_DEPART_DAYS: ${FARE_NEARBY_DEPART_DAYS:-7}` and `FARE_NEARBY_LENGTH_DAYS: ${FARE_NEARBY_LENGTH_DAYS:-3}`, and `.env.example` lines with a one-line comment each (range, "hub choices only; the main pair stays exact dates").
- [ ] **Step 4: Run** `tests/test_fare_service.py tests/test_fares_config.py tests/test_fares_aviasales.py tests/test_budget_flight_picks.py`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): fare service asks for nearby dates only when the caller says so`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

### Task 3: Contract 1.20: `FlightChoice.dates_differ`

**Files:**
- Modify: `agent/app/models/sections.py` (`FlightChoice`), `contracts/openapi.yaml` (`info.version`, `FlightChoice` schema, `contract_version` description, warning `code` description), `web/src/main/java/com/travelagent/web/contract/PlanResult.java` (record `FlightChoice`), every Python test that asserts `'version: "1.19"'` (find with `grep -rln 'version: "1.19"' agent/tests`; about ten files), every Java `new PlanResult.FlightChoice(` / `new FlightChoice(` call site in tests
- Create: `contracts/examples/plan_result_1_20.json` (copy of `plan_result_1_19.json`, `contract_version` "1.20", second choice `dates_differ: true` with dates different from the request)
- Test: `agent/tests/test_contract_120.py`, `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`

**Interfaces:**
- Produces (Python): `FlightChoice.dates_differ: bool = Field(default=False, json_schema_extra=SERVER_ONLY)`.
- Produces (OpenAPI): `dates_differ: { type: boolean, default: false, description: "1.20, server-only. True when this fare is for nearby dates, not the requested ones; the pick's legs carry the real dates." }`; version "1.20"; `contract_version` text starts "1.20 adds FlightChoice.dates_differ (additive and server-only; the request is unchanged)."; warning codes list adds `FLIGHT_NEARBY_DATES (1.20, INFO, every flight choice is a nearby-dates fare)`.
- Produces (Java): `record FlightChoice(String airportIata, String airportCity, FarePick pick, List<String> rankReasons, Boolean datesDiffer)` (boxed, so a missing key is null; readers treat null as false) with the same `@JsonProperty` style as its neighbours.

- [ ] **Step 1: Write failing tests:**
  - `test_contract_120.py`: `'version: "1.20"' in SPEC`; the 1.20 example parses and `flight_choices[1].dates_differ is True`, `[0]` is `False`; the 1.19 example parses with every `dates_differ is False`; `dates_differ` is not in the LLM tool schema (same helper the 1.19 test uses).
  - `ContractExamplesTest.plan_result_1_20_parses_dates_differ`: `assertEquals("1.20", p.contractVersion())`, `assertEquals(Boolean.TRUE, choices.get(1).datesDiffer())`; the existing 1.19 test still passes with `datesDiffer()` null.
- [ ] **Step 2: Run both to see FAIL.**
- [ ] **Step 3: Implement** the field, the OpenAPI edits, the example, the Java record; bump the version string asserts from "1.19" to "1.20" (only the `version:` asserts, not the examples' own `contract_version`); fix Java constructor call sites with `null`.
- [ ] **Step 4: Run** `tests/test_contract*.py` and `make test-java`. Expected: all pass, 0 failures.
- [ ] **Step 5: Commit** `feat(contracts): 1.20 FlightChoice.dates_differ (additive, server-only)`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

### Task 4: Hub choices: ask for nearby, mark, rank, notice

**Files:**
- Modify: `agent/app/services/flight_choices.py` (`_Fares`, `build_flight_choices`, `rank_choices`, new constant), `agent/app/agents/flights.py` (`_add_hub_choices`, new `WARN_FLIGHT_NEARBY_DATES`)
- Test: `agent/tests/test_flight_choices.py`, `agent/tests/test_flight_choices_agent.py`, `agent/tests/test_budget_flight_picks.py` (extend)

**Interfaces:**
- Consumes: `FareService.picks_for(req, brief, *, nearby=True)`, `FareOutcome.nearby_ids` (Task 2), `FlightChoice.dates_differ` (Task 3).
- Changes: `_Fares.picks_for(self, req, brief, *, nearby: bool = False)`; `build_flight_choices` calls `fares.picks_for(req, hub_brief, nearby=True)` and builds `FlightChoice(..., dates_differ=p.id in outcome.nearby_ids)`.
- Changes: `rank_choices(rows: list[FlightChoice]) -> list[FlightChoice]` = `_rank_group(exact)` + `_rank_group(nearby)` (nearby `rank_reasons` cleared when `exact` is not empty), then `[:MAX_CHOICES]`; `_rank_group(rows) -> list[FlightChoice]` is today's body without the cap.
- Produces: `NEARBY_ONLY_TEXT = "Your exact dates had no cached fare, so the flights listed use nearby dates. Each row shows its real dates; check them before you book."` in `flight_choices.py`; `WARN_FLIGHT_NEARBY_DATES = "FLIGHT_NEARBY_DATES"` in `flights.py`. In `_add_hub_choices`, after `section.flight_choices` is set: if it is not empty and every row has `dates_differ`, append `Warning_(severity=Severity.INFO, code=WARN_FLIGHT_NEARBY_DATES, message=NEARBY_ONLY_TEXT)`; when the "Compared fares to the main airports..." summary is written and any row has `dates_differ`, append " Some are for nearby dates." to it.

- [ ] **Step 1: Write failing tests:**
  - `test_hub_calls_ask_nearby` (fake fares records the keyword): every hub call has `nearby=True`.
  - `test_dates_differ_copied_from_nearby_ids`: hub A outcome with `nearby_ids={its pick}` gives a choice with `dates_differ is True`; hub B exact gives `False`; ids are still renumbered `fp_4..`.
  - `test_exact_rank_before_nearby`: a nearby row at 100 and an exact row at 400: exact first; the nearby row has `rank_reasons == []`.
  - `test_all_nearby_keep_reasons_and_cap`: 8 nearby rows: 6 returned, first has `CHEAPEST`; result identical on two runs (deterministic).
  - `test_rank_unchanged_without_nearby`: existing `test_rank_reasons_and_cap` and tie tests still pass unchanged.
  - Agent tests: `test_nearby_only_adds_one_info_warning`: all choices nearby gives exactly one warning `FLIGHT_NEARBY_DATES`, severity INFO, message `== NEARBY_ONLY_TEXT`; one exact choice present gives no such warning; `test_main_pair_call_has_no_nearby`: the main-pair `picks_for` call is made without `nearby` (or `nearby=False`).
  - `test_nearby_choices_never_change_budget_or_summary` in `test_budget_flight_picks.py`: a plan whose `fare_picks` is empty and whose `flight_choices` are all nearby has the same budget flight line, summary flight figure and highlights as the same plan with `flight_choices=[]`; and with exact `fare_picks` present, nearby choices do not change the Best balance figure.
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** the keyword pass-through, the flag copy, `_rank_group` split, the warning and the summary clause. Check with `grep -rn "flight_choices" agent/app` that no new reader of `flight_choices` was added outside `flights.py`, `fare_links.py` and the models.
- [ ] **Step 4: Run** `tests/test_flight_choices*.py tests/test_budget_flight_picks.py tests/test_fare_service.py`, then the full Python suite and lint. Expected: all pass, ruff and mypy clean.
- [ ] **Step 5: Commit** `feat(agent): hub choices fall back to nearby dates, ranked after exact dates`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

### Task 5: Web, print and Markdown: "Different dates"

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/view/FlightView.java` (`ChoiceRow`, `choiceRows`), `web/src/main/resources/templates/plan/flights.html` (choices row, around line 104; print uses the same template with `printView`), `web/src/main/java/com/travelagent/web/export/MarkdownExporter.java` (`flightChoices`), `web/src/main/resources/messages.properties`, `web/src/test/resources/fixtures/plan-result-flight-choices.json` (one choice with `dates_differ: true`)
- Test: `web/src/test/java/com/travelagent/web/view/FlightsChoicesTemplateTest.java`, `web/src/test/java/com/travelagent/web/export/MarkdownExporterTest.java`

**Interfaces:**
- Consumes: `PlanResult.FlightChoice.datesDiffer()` (Task 3).
- Produces: `ChoiceRow(..., boolean datesDiffer)` (`Boolean.TRUE.equals(c.datesDiffer())`); message `fares.choices.dates_differ=Different dates`; template badge `<span class="badge text-bg-warning me-1 flight-choice-dates-differ" th:if="${c.datesDiffer()}" th:text="#{fares.choices.dates_differ}">Different dates</span>` in the airport cell (text only, `th:text`); the Outbound and Return cells already show the real dates. Markdown: the Airport cell gets `", " + msg("fares.choices.dates_differ")` when set. Book rendering unchanged.

- [ ] **Step 1: Write failing tests:**
  - `nearby_choice_shows_the_badge_and_its_real_dates`: the fixture choice with `dates_differ` renders `.flight-choice-dates-differ` with text "Different dates" in that row only, and the row's Outbound and Return cells contain "10 Mar" and "18 Mar".
  - `print_view_shows_the_badge_without_book`: print render has the badge and no Book form or link in that row.
  - `missing_dates_differ_renders_no_badge`: the 1.19-shaped fixture (no key) renders no badge.
  - `book_link_off_allowlist_is_not_rendered` still passes with `dates_differ: true` on that choice.
  - `MarkdownExporterTest.nearby_choice_says_different_dates`: the row's airport cell contains "Different dates"; no Book link anywhere in the choices table.
- [ ] **Step 2: Run to see FAIL** (the two test classes).
- [ ] **Step 3: Implement** view, template, Markdown and the message.
- [ ] **Step 4: Run** `make test-java`. Expected: 0 failures.
- [ ] **Step 5: Commit** `feat(web): Different dates badge on nearby-date flight choices`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

### Task 6: Docs, checks, handoff

**Files:**
- Modify: `README.md` (multi-airport paragraph: nearby dates, the two settings, the cost line "each hub search costs up to 3 Aviasales requests instead of 2 when the exact dates are empty; 4 hubs can reach 12 of the 60 per hour"), `docs/STATUS.md` (new first bullet), `CLAUDE.md` (handoff bullet)

- [ ] **Step 1: Run** the full Python suite, ruff, mypy and `make test-java`; record the counts.
- [ ] **Step 2: Update docs** with counts, contract 1.20, `FARE_NEARBY_DEPART_DAYS` / `FARE_NEARBY_LENGTH_DAYS`, the notice code `FLIGHT_NEARBY_DATES`, deploy the agent before web, rollback `FLIGHT_HUBS_ENABLED=false`, "fixtures hand-written from the 2026-12-18 probe, not recorded verbatim", "not rebuilt, not run live".
- [ ] **Step 3: Commit** `docs: nearby-date flight choices, contract 1.20, handoff`

  Trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`

## Self-review

- Spec coverage: month fallback and closeness Task 1; scope (hub only, main pair unchanged) Tasks 2 and 4; contract 1.20 Task 3; ranking and notice Task 4; badge in web, print and Markdown Task 5; cost note and rollback Task 6. Spec review focus: nearby never in `fare_picks`/budget/summary (Tasks 2, 4), empty/no `return_at`/outside window (Task 1), Book link checks (Tasks 1, 5). Duffel untouched (Global Constraints).
- Types defined once and reused by name: `FareQuery.nearby_depart_days` / `nearby_length_days`, `FareOffer.dates_differ`, `nearby_offers`, `picks_for(..., nearby=)`, `FareOutcome.nearby_ids`, `FlightChoice.dates_differ` / `datesDiffer`, `_rank_group`, `NEARBY_ONLY_TEXT`, `WARN_FLIGHT_NEARBY_DATES`, `fare_nearby_depart_days` / `fare_nearby_length_days`.
- Known unknowns to read from code, not guess: the MockTransport helper name in `test_fares_aviasales.py`, the LLM tool-schema helper used by the 1.19 contract test, the exact date format `Fmt` prints in the Outbound cell.
