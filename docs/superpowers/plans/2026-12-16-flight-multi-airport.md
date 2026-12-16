# Flights From Any Airport Of The Destination Country: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Resolve the origin airport from the origin city, search flights to a country's main airports when the destination is a country, list up to 6 good flights with full data, and say plainly when flights cannot be searched.

**Architecture:** Two small resolvers in `flight_data.py`, a curated hub list per country, a multi-hub loop around the existing `FareService.picks_for` in the flights agent that merges and ranks offers into a new additive server-only `flight_choices` list (contract 1.19), and a new `flight_notice`. The web renders notice, picks and a choices table. Everything new is behind `FLIGHT_HUBS_ENABLED` (default false); the origin resolver and the notice are always on.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, pytest, ruff, mypy; Java 21, Spring Boot 3.5, Thymeleaf, JUnit.

**Spec:** `docs/superpowers/specs/2026-12-16-flight-multi-airport-design.md`

## Global Constraints

- Contract 1.19 is additive and server-only. Change `contracts/openapi.yaml` (and its `contract_version` text), the Pydantic models and the Java records together, then run both suites.
- Wire format is snake_case. Deploy the agent before the web. Rollback: `FLIGHT_HUBS_ENABLED=false`.
- Hub cap `FLIGHT_HUB_MAX` = 6 (config, `ge=1, le=6`), `flight_choices` cap 6 (`_cap(6)`), `flight_choices` ids `fp_N` with N up to 99 so they reuse the `FarePick` id pattern and the existing `offer_refs` and book-link route.
- The fare request budget (`fare_max_requests_per_hour`, 60) is shared; the hub loop must stop asking when `RequestCap.take()` is False and say so in the notice.
- No guessed airports. Unknown stays unknown and the notice says so. No PII in logs (log codes and IATA only).
- Offer ids never leave the agent; the web keeps its https and exact-host check on Book links.
- Python tests: `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py <paths>`. Lint: same image, `sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`. Java: `caffeinate -i make test-java`.
- Daily spend cap 25 USD; subagents must not start further agents.

## Review Focus

1. Origin city unknown or ambiguous (two cities with the same folded name): no airport, notice `NO_ORIGIN_AIRPORT`, never a guess. Pinned in Task 1.
2. Country with no hub list or a hub code missing from `airports.csv`: notice `NO_DEST_AIRPORT`, no crash. Pinned in Tasks 2 and 4.
3. Request budget runs out after the second hub: the first two hubs' rows are shown and the notice says the search was cut short. Pinned in Task 4.
4. Same flight offered from two hubs' queries or two sources: shown once (existing `dedupe_key`). Pinned in Task 4.
5. Flexible dates or a party with minors (fare sources skip): no choices, notice names the reason, the rest of the tab is unchanged. Pinned in Task 4.

---

### Task 1: Origin airport resolver

**Files:**
- Modify: `agent/app/services/flight_data.py` (after `airport_for_stay`)
- Modify: `agent/app/orchestration/planner.py:139-140` and `agent/app/orchestration/fallbacks.py:124,146`
- Test: `agent/tests/test_flight_origin_resolver.py`

**Interfaces:**
- Produces: `resolve_origin_airport(city: str | None, country: str | None) -> Airport | None` in `flight_data.py`: `city_airport` result, else the first `country_facts.nearest_airports`, else None; None when the folded city matches more than one airport city of that country with different IATA only if no exact-city airport exists (never guess).
- Consumes: `req.origin.city`, `req.origin.country` (read their exact field names in `agent/app/models/request.py`).

- [ ] **Step 1: Write failing tests** in `test_flight_origin_resolver.py`: `resolve_origin_airport("Beirut","LB").iata == "BEY"`; `resolve_origin_airport("Cairo","EG").iata == "CAI"`; `resolve_origin_airport("Atlantis","EG") is None`; `resolve_origin_airport(None,"EG") is None`; a planner-level test that a request with origin Cairo/EG and no `airport_iata` yields `brief.origin_iata == "CAI"` and one with a given `airport_iata="HBE"` keeps `"HBE"`.
- [ ] **Step 2: Run to see FAIL** (`pytest tests/test_flight_origin_resolver.py`): expected `AttributeError`/import failure.
- [ ] **Step 3: Implement** `resolve_origin_airport` as a thin wrapper over `airport_for_stay`; in `planner.py` and both `fallbacks.py` sites use `req.origin.airport_iata or resolve_origin_airport(...)` (explicit user code always wins).
- [ ] **Step 4: Run tests, then the whole `tests/test_flight*.py` and planner tests.** Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): resolve the origin airport from the origin city`.

### Task 2: Country hub data

**Files:**
- Create: `agent/app/data/country_hubs.yaml`
- Modify: `agent/app/services/flight_data.py` (add `country_hubs`)
- Test: `agent/tests/test_country_hubs.py`

**Interfaces:**
- Produces: `country_hubs(country: str | None) -> list[Airport]`: ordered, max 6, only codes found in `load_airports()` with the same country; `[]` for unknown country.
- File format: `FR: {checked_by: draft, airports: [CDG, NCE, LYS, MRS, ORY, TLS]}`; covers at least the 31 Schengen/EEA countries plus GB, US, TR, EG, LB, AE where `airports.csv` has the codes (drop codes it lacks, do not add rows to `airports.csv`).

- [ ] **Step 1: Write failing tests**: `[a.iata for a in country_hubs("FR")][:2] == ["CDG","NCE"]`; `country_hubs("ZZ") == []`; every code of every entry exists in `airports.csv` with matching country; no entry has more than 6 codes; no duplicate codes.
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** the loader with `lru_cache`, reading the YAML next to `airports.csv`; write the YAML by ranking each country's `airports.csv` entries by well-known traffic order; keep `checked_by: draft` on every entry.
- [ ] **Step 4: Run tests.** Expected: pass. Also run `make check-visa-kb`-style data checks if a checksum list covers `app/data` (update it if it fails).
- [ ] **Step 5: Commit** `feat(agent): curated hub airports per country (draft)`.

### Task 3: Contract 1.19 models and notice

**Files:**
- Modify: `agent/app/models/sections.py` (after `FarePick`/`FlightSection`), `contracts/openapi.yaml`, `contracts/examples/` (add a result example), `web/src/main/java/com/travelagent/web/contract/PlanResult.java`
- Test: `agent/tests/test_contract_flight_choices.py`, `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`

**Interfaces:**
- Produces (Python): `class FlightNoticeCode(StrEnum): NO_ORIGIN_AIRPORT, NO_DEST_AIRPORT, NO_FARES, BUDGET_CUT_SHORT`; `class FlightNotice(_Lenient): code: FlightNoticeCode; text: Txt`; `class FlightChoice(_Lenient): airport_iata: str; airport_city: Short | None; pick: FarePick; rank_reasons: list[Short]` (cap 3; values `CHEAPEST`, `FEWEST_STOPS`, `BEST_PER_HOUR` as plain strings); `FlightSection.flight_choices: list[FlightChoice]` (cap 6) and `FlightSection.flight_notice: FlightNotice | None`, all `SERVER_ONLY`.
- Produces (Java): matching records `FlightChoice`, `FlightNotice` with `@JsonProperty` snake_case names, nullable/empty-safe like `FarePick`.

- [ ] **Step 1: Write failing tests**: Python round-trips a `FlightSection` with 2 choices and a notice; a 7th choice is truncated to 6; a 1.18 payload without the new keys still parses; the Java example test loads the new example and asserts `flightChoices().size()==2` and `flightNotice().code()`.
- [ ] **Step 2: Run both to see FAIL.**
- [ ] **Step 3: Implement** the models, the OpenAPI schemas (`FlightChoice`, `FlightNotice`, `FlightNoticeCode`, the two new `FlightSection` properties) and a 1.19 line in the `contract_version` description; add the Java records.
- [ ] **Step 4: Run** the new Python test, `make test-java` for the contract examples test. Expected: pass.
- [ ] **Step 5: Commit** `feat(contracts): 1.19 flight_choices and flight_notice (additive)`.

### Task 4: Multi-hub search in the flights agent

**Files:**
- Create: `agent/app/services/flight_choices.py`
- Modify: `agent/app/agents/flights.py` (around lines 248 and 441-445), `agent/app/config.py` (add `flight_hubs_enabled: bool = False`, `flight_hub_max: int = Field(default=6, ge=1, le=6)`), `.env.example`/docs list of flags
- Test: `agent/tests/test_flight_choices.py`

**Interfaces:**
- Consumes: `FareService.picks_for(req, brief) -> FareOutcome | None` (`FareOutcome.picks`, `.search`, `.offer_refs`, `.urls`), `country_hubs`, `resolve_origin_airport`, `fd.airport_for_stay`, existing `dedupe_key`, `RequestCap`.
- Produces: `async def build_flight_choices(req: PlanRequest, brief: TripBrief, fares: FareService, hubs: list[Airport], max_choices: int = 6) -> ChoicesOutcome` with `ChoicesOutcome(choices: list[FlightChoice], notice: FlightNotice | None, offer_refs: dict[str,str], urls: list[str])`; and `rank_choices(rows) -> list[FlightChoice]` (pure): order by the union of the three keys (cheapest per person, fewest stops outbound+return, lowest price per travel hour), de-duplicated, first 6, each row's `rank_reasons` listing the keys it leads.
- Behaviour: for each hub run `picks_for` with `brief.model_copy(update={"arrival_airport_iata": hub.iata, "departure_airport_iata": hub.iata})`; ids are renumbered `fp_4..` after the 3 existing picks so they never clash; stop when the cap is spent (notice `BUDGET_CUT_SHORT`); no hubs → notice `NO_DEST_AIRPORT`; origin unknown → notice `NO_ORIGIN_AIRPORT` and no search; `picks_for` returning None (flags off, flexible dates, minors) → notice `NO_FARES` naming the skip reason from `FareSearch.skipped`.
- In `flights.py`: when `flight_hubs_enabled` and the plan's destination has no `cities`, use `country_hubs(req.destination.country)`; otherwise keep the single arrival airport and still call the always-on notice logic. The existing `FLIGHT_NO_AIRPORT` path now sets `flight_notice` too (`NO_DEST_AIRPORT`) and keeps its INFO warning.

- [ ] **Step 1: Write failing tests** with a fake `FareService`: (a) 3 hubs, 2 offers each, returns 6 choices ranked, first has `CHEAPEST`; (b) the same offer from two hubs once; (c) cap spent after 2 hubs → 2 hubs' rows and `BUDGET_CUT_SHORT`; (d) empty hubs → `NO_DEST_AIRPORT`, no calls; (e) unknown origin → `NO_ORIGIN_AIRPORT`, no calls; (f) `picks_for` returns None with a skip reason → `NO_FARES`; (g) `rank_choices` is stable for equal prices (tie-break: fewer stops, then hub order); (h) flag off → agent output equals today's (no `flight_choices`).
- [ ] **Step 2: Run to see FAIL.**
- [ ] **Step 3: Implement** `flight_choices.py` and wire it in `flights.py`; log only codes and IATA.
- [ ] **Step 4: Run** the new test, `tests/test_flight*.py`, `tests/test_budget_flight_picks.py`, then the full Python suite plus lint. Expected: all pass.
- [ ] **Step 5: Commit** `feat(agent): search the destination country's hub airports and rank the choices`.

### Task 5: Single flight figure and offers stay consistent

**Files:**
- Modify: `agent/app/services/fare_picks.py` or the budget/summary callers that read `fare_picks` (find with `grep -rn "fare_picks" app`)
- Test: `agent/tests/test_budget_flight_picks.py` (extend)

- [ ] **Step 1: Write failing test**: with `flight_choices` present, the Best balance pick (still `fare_picks`) remains the one flight figure in summary, budget and highlights; choices never change the budget.
- [ ] **Step 2: Run to see FAIL or pass.** If it already passes, keep the test as a pin and skip Steps 3 to 4.
- [ ] **Step 3: Fix** any reader that sums or picks from `flight_choices`.
- [ ] **Step 4: Run** the full Python suite. Expected: pass.
- [ ] **Step 5: Commit** `test(agent): flight_choices never change the single flight figure`.

### Task 6: Web view, print and Markdown

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/view/FlightView.java`, the Flights Thymeleaf fragment (find with `grep -rl "farePicks" web/src/main/resources/templates`), print template, `web/src/main/java/com/travelagent/web/export/MarkdownExporter.java`
- Test: `web/src/test/java/com/travelagent/web/view/FlightsChoicesTemplateTest.java`, `MarkdownExporterTest.java`

**Interfaces:**
- Consumes: `PlanResult` `FlightChoice`, `FlightNotice` (Task 3).
- Produces: a notice box at the very top of the Flights tab (text only, `th:text`, never `th:utext`); the existing picks; a table "Flights from <country> airports" with columns airport and city, price per person with source and age, stops and where, duration, outbound and return times, airline, baggage, Book (only when the link passes the existing provenance check). Print and Markdown render the same rows without Book links.

- [ ] **Step 1: Write failing tests**: a result with 3 choices renders 3 rows and the notice; a choice with no book link renders no button; a notice with markup in the text is escaped; Markdown contains the table rows; a result without the new fields renders exactly as before.
- [ ] **Step 2: Run to see FAIL** (`make test-java` or the single test classes).
- [ ] **Step 3: Implement** view model and templates; reuse the existing fare-pick row fragment where possible.
- [ ] **Step 4: Run** `make test-java`. Expected: 0 failures.
- [ ] **Step 5: Commit** `feat(web): flights tab shows the notice and the choices table`.

### Task 7: Docs, checks, handoff

**Files:**
- Modify: `docs/STATUS.md` (first bullet), `CLAUDE.md` handoff line, `README.md` flags, `agent` `.env.example` list; add human task H-F5 (confirm the hub lists) to STATUS.

- [ ] **Step 1: Run** full Python suite, ruff, mypy, `make test-java`; record counts.
- [ ] **Step 2: Update docs** with counts, flag `FLIGHT_HUBS_ENABLED`, contract 1.19, deploy order, rollback, and "not rebuilt, not run live".
- [ ] **Step 3: Commit** `docs: flight hubs, contract 1.19, handoff`.

## Self-review

- Spec coverage: goal 1 Task 1; goal 2 Tasks 2 and 4; goal 3 Tasks 3, 4, 6; goal 4 Tasks 3, 4, 6; single flight figure Task 5; docs Task 7. Piece 3 (re-plan) is out of scope by design.
- Types: `FlightChoice`, `FlightNotice`, `FlightNoticeCode`, `build_flight_choices`, `ChoicesOutcome`, `country_hubs`, `resolve_origin_airport` are defined once (Tasks 1 to 4) and reused by name.
- Known unknowns for the implementer to read from code, not guess: the origin field names in `PlanRequest`, where `offer_refs` merge for the book-link route, the Thymeleaf fragment names.
