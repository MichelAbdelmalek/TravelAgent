# Flexible dates flight scan (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** With FLEXIBLE dates, price about 5 candidate start dates before the plan is built, ask "Which dates?" with 2 to 4 rule-picked options, and build the plan once with the chosen dates as EXACT.

**Architecture:** One additive seam in `ResearchRequest` (optional `depart_date`/`return_date`) lets `research_flights` run per date. A new pure-plus-thin-adapter module `agent/app/services/flight_date_scan.py` picks candidates, reads per-date figures and picks options. `Orchestrator._hitl_detect` (shared by both orchestrators) runs the scan when eligible and returns a `DATES_FLIGHT` gap; the existing park/answer/resume path does the rest. The web renders the options from its message bundle.

**Tech Stack:** Python 3.12, FastAPI, Pydantic; Java 21, Spring Boot 3.5, Thymeleaf; pytest and Maven in Docker.

**Spec:** `docs/superpowers/specs/2026-12-10-flexible-dates-flight-scan-design.md`

## Global Constraints

- CLAUDE.md Rules bind every task: secrets from env only; no PII in logs; HMAC between web and agent; SSRF guard (`netguard.py`, `tools/web.py`), official-domain allowlist, URL provenance check and web output sanitization stay; no passport numbers; only `web` publishes a port.
- Flags: `HITL_ENABLED` (off) and `FLIGHT_SCAN_ENABLED` (off). Caps: `FLIGHT_SCAN_MAX_DATES=5` (2..7), `FLIGHT_SCAN_SEARCHES_PER_DATE=3` (1..`FLIGHT_RESEARCH_MAX_SEARCHES`), `FLIGHT_SCAN_DEADLINE_S=90` (10..300, below `JOB_TIMEOUT_SECONDS`), `FLIGHT_SCAN_GOOD_PRICE_PCT=15` (0..100).
- Only `DATED` observations with a stated departure day count; undated/month-only prices never count.
- The agent sends codes and structured values only; every web string comes from `messages.properties`; every value via `th:text`; no link built from scan data.
- Logs: allowlisted keys only (`event`, `status`, `reason`, `items_kept`, `items_dropped`, `seconds`, `web_searches`); no dates, prices, names or text.
- Contract 1.15 additive: `contracts/openapi.yaml`, `contracts/examples/`, `agent/app/models/status.py`, `web/.../contract/PlanStatus.java` together; both suites; deploy agent before web.
- Do not rewrite `flight_extract.py`, `flight_scoring.py`, `flight_figure.py` or `agents/flights.py` logic.
- Tests offline only. Commands (repo root):
  - Python file: `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider tests/<file>`
  - Python full (about 4 min): same with `pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py`
  - Lint: same image, `sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`
  - Java: `caffeinate -i make test-java`

## Review Focus

1. Every priced date sits at one end of the window (fixtures only state prices for the first and last start): the extras rule must not add a near-duplicate, and the question still shows exactly the two ends (Task 2, `test_pick_two_ends_only`).
2. Observations in two currencies (EUR page, budget in USD, no FX): unconverted prices are left out, never compared raw (Task 2, `test_price_for_date_other_currency_without_conversion_left_out`).
3. A forged or stale option whose dates fall outside the possible start range, or whose end is not start + `length_days`: rejected server side, request unchanged (Task 4, `test_apply_dates_flight_rejects_out_of_range`).
4. Double submit of the answer (two tabs, back button): first wins, second gets 409 and the web redirects with the flash, the plan runs once (Task 4, `test_dates_flight_double_answer_second_409`; Task 6, existing conflict test extended).
5. The scan hits `FLIGHT_SCAN_DEADLINE_S` or research raises: the job never parks with zero options and never stays in `AWAITING_INPUT` past the HITL timeout; it falls back with `FLIGHT_SCAN_NO_PRICE` or parks only on the dates already priced (Task 3, `test_scan_deadline_returns_partial`; Task 4, `test_scan_error_falls_back_today`).

## File structure

- Modify `agent/app/tools/flight_research.py` (`ResearchRequest`, query label, cache key); `agent/app/agents/flights.py` (one public helper).
- Create `agent/app/services/flight_date_scan.py`; fixtures `agent/tests/fixtures/flight_scan/*.json`; tests `agent/tests/test_flight_date_scan.py`, `agent/tests/test_flight_scan_hitl.py`, `agent/tests/test_contract_115.py`.
- Modify `agent/app/config.py`, `agent/app/orchestration/gaps.py`, `agent/app/orchestration/orchestrator.py`, `agent/app/jobs/store.py`, `agent/app/models/status.py`.
- Modify `contracts/openapi.yaml`; create `contracts/examples/plan-status-awaiting-dates.json`.
- Web: `web/src/main/java/com/travelagent/web/contract/PlanStatus.java`, `.../controller/PlanQuestionController.java`, `templates/question.html`, `messages.properties`; tests `ContractExamplesTest.java`, `PlanQuestionControllerTest.java`.
- Docs: `README.md`, `docs/STATUS.md`, `.env.example`, `docker-compose.yml`, `CLAUDE.md` handoff.

### Task 1: Dated research seam

**Files:**
- Modify: `agent/app/tools/flight_research.py` (`ResearchRequest` ~line 121; cache key ~1302; `ml` ~1330)
- Modify: `agent/app/agents/flights.py` (after `_research_request`, ~line 141)
- Test: `agent/tests/test_flight_research.py` (append)

**Interfaces:**
- Produces: `ResearchRequest.depart_date: date | None = None`, `ResearchRequest.return_date: date | None = None` (last fields, so positional callers are unchanged); `date_label(d: date) -> str` ("14 March 2027"); `FlightAgent.scan_request(self, req: PlanRequest, brief: TripBrief) -> ResearchRequest | None` = `_research_request(req, _with_airports(brief))` with `alt_dest_iata=None`.

- [ ] **Step 1: Write failing tests**

```python
async def test_dated_request_puts_date_in_first_query(web_recording):
    await fr.research_flights(req(month="2027-03", depart_date=date(2027, 3, 14), return_date=date(2027, 3, 21)), web=web_recording, settings=cfg, host_state=host_state())
    assert "14 March 2027" in web_recording.queries[0]

def test_dated_request_has_own_cache_key():
    assert key_for(req(depart_date=date(2027, 3, 14))) != key_for(req()) != key_for(req(depart_date=date(2027, 3, 15)))

async def test_undated_request_queries_unchanged(web_recording):  # month label as before
    await fr.research_flights(req(month="2027-03"), web=web_recording, settings=cfg, host_state=host_state())
    assert "March 2027" in web_recording.queries[0] and "14 March" not in web_recording.queries[0]
```
(`key_for` calls `flight_research_key` the way `research_flights` does; `web_recording` is the file's existing fake web plus a `queries` list.)

- [ ] **Step 2: Run** the Python file command on `tests/test_flight_research.py`. Expected: FAIL (`unexpected keyword argument 'depart_date'`).
- [ ] **Step 3: Implement.** `ml = date_label(req.depart_date) if req.depart_date else month_label(req.month)`; cache key gets `req.month` replaced by `f"{req.month}:{req.depart_date}:{req.return_date}"` only when `depart_date` is set (undated keys stay byte-identical). `month` stays the depart month so `_date_evidence` and extraction are unchanged.
- [ ] **Step 4: Run** the file, then the Python full suite. Expected: all pass (existing count plus 3).
- [ ] **Step 5: Commit** `feat(flights): optional dated research request for the date scan`

### Task 2: Pure scan rules

**Files:**
- Create: `agent/app/services/flight_date_scan.py`
- Test: `agent/tests/test_flight_date_scan.py`

**Interfaces:**
- Consumes: `FlightResearchResult`, `PriceObservation` (`date_evidence`, `outlier`, `scope`, `trip_kind`, `amount`, `amount_converted`, `stops`, `carriers`, `travel_dates_text`); `gaps._slack` (make it public as `gaps.slack_days`, keep the old name as an alias); `ScoringPrefs.from_flight_prefs`; the airline name to IATA code lookup behind `flight_research.carriers_named` (`airlines.yaml`; drop names without a code).
- Produces:
  - `candidate_starts(req: PlanRequest, max_dates: int) -> list[date]` (empty when slack < 1 or not FLEXIBLE)
  - `stated_departure_day(text: str | None, month: str) -> int | None`
  - `@dataclass(frozen=True) DatePrice(start: date, end: date, price: Money, stops: int | None, carriers: tuple[str, ...])`
  - `price_for_date(res: FlightResearchResult, start: date, length_days: int, currency: str) -> DatePrice | None`
  - `class OptionTag(StrEnum): CHEAPEST, GOOD_FEW_STOPS, OTHER_DATES`
  - `@dataclass(frozen=True) DateOption(price: DatePrice, tags: tuple[OptionTag, ...])`
  - `pick_options(prices: list[DatePrice], *, max_stops: int | None, good_pct: float) -> list[DateOption]` (0 to 4, cheapest first in the list)

- [ ] **Step 1: Write failing tests** (observations built in the test; values from the spec)

```python
def test_candidates_30_day_window_7_days():  # window 2027-03-01..03-30, length 7 -> slack 23
    assert candidate_starts(flex(date(2027,3,1), date(2027,3,30), 7), 5) == [date(2027,3,1), date(2027,3,7), date(2027,3,13), date(2027,3,18), date(2027,3,24)]
def test_candidates_single_start_is_empty():  # window length == length_days, no flex
    assert candidate_starts(flex(date(2027,3,1), date(2027,3,7), 7), 5) == []
def test_candidates_two_starts():
    assert candidate_starts(flex(date(2027,3,1), date(2027,3,8), 7), 5) == [date(2027,3,1), date(2027,3,2)]
def test_window_shorter_than_length_is_invalid():
    with pytest.raises(ValidationError): flex(date(2027,3,1), date(2027,3,3), 7)
def test_stated_departure_day():
    assert stated_departure_day("Mar 14 - 21", "2027-03") == 14
    assert stated_departure_day("Apr 14", "2027-03") is None and stated_departure_day(None, "2027-03") is None
def test_price_for_date_needs_dated_and_same_day():
    res = result(obs(300, "USD", dated=False, dates="Mar 14"), obs(320, "USD", dates="Mar 15"), obs(350, "USD", dates="Mar 14", stops=1, carriers=["Lufthansa"]))
    p = price_for_date(res, date(2027,3,14), 7, "USD")
    assert p == DatePrice(date(2027,3,14), date(2027,3,21), Money(amount=Decimal("350"), currency="USD"), 1, ("LH",))
def test_price_for_date_skips_outlier_one_way_and_total_scope(): ...  # each returns None
def test_price_for_date_other_currency_without_conversion_left_out():
    assert price_for_date(result(obs(280, "EUR", dates="Mar 14")), date(2027,3,14), 7, "USD") is None
def test_pick_cheapest_and_good_few_stops():
    opts = pick_options([dp(1, 400, 0), dp(7, 300, None), dp(13, 330, 1), dp(18, 500, 0)], max_stops=1, good_pct=15)
    assert [(o.price.start.day, o.tags) for o in opts][:2] == [(7, (OptionTag.CHEAPEST,)), (13, (OptionTag.GOOD_FEW_STOPS,))]
def test_pick_tie_prefers_earlier(): assert pick_options([dp(13, 300, None), dp(7, 300, None)], max_stops=None, good_pct=15)[0].price.start.day == 7
def test_pick_cheapest_can_also_be_good(): assert pick_options([dp(7, 300, 0), dp(13, 400, 0)], max_stops=1, good_pct=15)[0].tags == (OptionTag.CHEAPEST, OptionTag.GOOD_FEW_STOPS)
def test_pick_stops_unknown_everywhere_has_no_good_tag():
    assert all(OptionTag.GOOD_FEW_STOPS not in o.tags for o in pick_options([dp(1,300,None), dp(13,320,None), dp(24,350,None)], max_stops=1, good_pct=15))
def test_pick_extras_need_3_days_apart_and_max_4(): ...  # dp(7) cheapest, dp(8) skipped, dp(1), dp(24) added; never more than 4
def test_pick_two_ends_only(): assert [o.price.start.day for o in pick_options([dp(1,300,0), dp(24,310,0)], max_stops=1, good_pct=15)] == [1, 24]
def test_pick_single_and_empty(): assert len(pick_options([dp(7,300,0)], max_stops=1, good_pct=15)) == 1 and pick_options([], max_stops=1, good_pct=15) == []
```

- [ ] **Step 2: Run** the file. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the signatures. Rules from the spec: offsets `round(i*slack/(n-1))` de-duplicated; a counted observation is `DATED`, not outlier, `PER_PERSON`, trip kind `ROUND_TRIP` or `UNKNOWN`, same departure day, currency equal to `currency` (use `amount_converted` when `amount` is in another currency, else skip); lowest price wins, ties earlier; good = price <= cheapest*(1+pct/100), stops not None and <= (max_stops if set else 1), sorted by (stops, price, start); extras only >= 3 days from every chosen start.
- [ ] **Step 4: Run** the file; then lint. Expected: PASS; ruff and mypy clean.
- [ ] **Step 5: Commit** `feat(flights): date scan rules (candidates, per-date figure, option pick)`

### Task 3: Scan runner, settings and caps

**Files:**
- Modify: `agent/app/services/flight_date_scan.py`, `agent/app/config.py` (fields near line 65; bounds in `_hitl_bounds` ~line 321)
- Create: `agent/tests/fixtures/flight_scan/` (one recorded search-result JSON per candidate date, e.g. `LHR-CDG-2027-03-01.json`)
- Test: `agent/tests/test_flight_date_scan.py` (append)

**Interfaces:**
- Consumes: Task 1 `FlightAgent.scan_request`, `research_flights`; Task 2 functions.
- Produces: `Settings.flight_scan_enabled: bool = False`, `flight_scan_max_dates: int = 5`, `flight_scan_searches_per_date: int = 3`, `flight_scan_deadline_s: float = 90`, `flight_scan_good_price_pct: float = 15`; `@dataclass(frozen=True) ScanOutcome(checked: int, priced: tuple[DatePrice, ...], options: tuple[DateOption, ...])`; `async def scan_dates(base: ResearchRequest, req: PlanRequest, *, web: WebToolkit, settings: Settings, fx: Any, cache: ResultCache | None, clock: Callable[[], float] = time.monotonic) -> ScanOutcome`.

- [ ] **Step 1: Write failing tests** (fake web serves the fixture whose date label appears in the query; no network)

```python
async def test_scan_prices_each_candidate_once(fixture_web):
    out = await scan_dates(base_rr(), flex(date(2027,3,1), date(2027,3,30), 7), web=fixture_web, settings=scan_cfg(), fx=None, cache=None)
    assert out.checked == 5 and len(out.priced) == 3 and 2 <= len(out.options) <= 4
    assert fixture_web.searches_per_date() <= {d: 3 for d in fixture_web.dates()}  # FLIGHT_SCAN_SEARCHES_PER_DATE
async def test_scan_no_price_anywhere(fixture_web_undated): assert (await scan(...)).priced == () and (await scan(...)).checked == 5
async def test_scan_deadline_returns_partial(slow_web, fake_clock):  # deadline 10 s, each date 4 s
    out = await scan_dates(..., settings=scan_cfg(flight_scan_deadline_s=10), clock=fake_clock)
    assert out.checked < 5 and fake_clock.elapsed <= 10.5
async def test_scan_research_error_counts_as_unpriced(raising_web): assert (await scan(...)).priced == ()
async def test_scan_logs_counts_only(fixture_web, caplog):
    await scan(...); rec = [r for r in caplog.records if getattr(r, "event", "") == "flight_scan"][0]
    assert (rec.items_kept, rec.items_dropped) == (3, 2) and "2027" not in caplog.text and "LHR" not in caplog.text
def test_settings_scan_bounds():
    with pytest.raises(ValidationError): Settings(flight_scan_max_dates=1)
    with pytest.raises(ValidationError): Settings(flight_scan_deadline_s=400, job_timeout_seconds=300)
    with pytest.raises(ValidationError): Settings(flight_scan_searches_per_date=9, flight_research_max_searches=8)
```

- [ ] **Step 2: Run** the file. Expected: FAIL (`scan_dates` missing).
- [ ] **Step 3: Implement.** Dates run one after another (host spacing applies across them); each call gets `settings.model_copy(update={"flight_research_max_searches": per_date, "flight_research_deadline_s": min(research_deadline, remaining)})` and `dataclasses.replace(base, month=start.strftime("%Y-%m"), depart_date=start, return_date=end, alt_dest_iata=None)`; stop starting new dates when the remaining budget is under 5 s; any exception from one date counts as unpriced. One log line `event="flight_scan"`, `status` in `PRICED|NONE|PARTIAL`, `items_kept`, `items_dropped`, `seconds`, `web_searches`.
- [ ] **Step 4: Run** the file and lint. Expected: PASS, clean.
- [ ] **Step 5: Commit** `feat(flights): bounded date scan runner and settings`

### Task 4: Contract 1.15 and the DATES_FLIGHT gap (agent)

**Files:**
- Modify: `contracts/openapi.yaml` (`info.version` "1.15"; `QuestionChoice`, `PendingQuestion` ~lines 442-457); create `contracts/examples/plan-status-awaiting-dates.json`
- Modify: `agent/app/models/status.py`, `agent/app/orchestration/gaps.py`, `agent/app/jobs/store.py` (`set_awaiting` ~line 193)
- Test: `agent/tests/test_contract_115.py`, `agent/tests/test_gaps_a13.py` (append)

**Interfaces:**
- Produces (wire, all additive and nullable): `QuestionChoice.start_date: date | None`, `end_date: date | None`, `price: Money | None`, `figure_basis: Literal["OBSERVED","FLOOR"] | None`, `stops: int | None (0..5)`, `carriers: list[str]` (pattern `^[A-Z0-9]{2}$`, max 3), `tags: list[Literal["CHEAPEST","GOOD_FEW_STOPS","OTHER_DATES"]]` (max 3); `PendingQuestion.code` adds `"DATES_FLIGHT"`; `PendingQuestion.dates_checked: int | None (0..7)`, `dates_priced: int | None (0..7)`; `PendingQuestion.choices` min stays 2.
- Produces (agent): `GapCode.DATES_FLIGHT` (first in `GAP_PRIORITY`); `Choice` gains `date_option: DateOption | None = None`; `Gap` gains `dates_checked: int | None = None`, `dates_priced: int | None = None`; `dates_flight_gap(outcome: ScanOutcome) -> Gap | None` (None below 2 options; ids `d_YYYYMMDD`; default = cheapest id); `apply_answer` for `DATES_FLIGHT` returns EXACT `start_date`/`end_date`, `window_*`, `length_days`, `flex_days` cleared; `answer_label` gives "the trip dates you chose".

- [ ] **Step 1: Write failing tests**

```python
def test_example_awaiting_dates_validates_against_model_and_schema():
    PlanStatus.model_validate(load_example("plan-status-awaiting-dates.json")); validate_against_openapi("PlanStatus", ...)
def test_openapi_version_115(): assert openapi()["info"]["version"] == "1.15"
def test_question_choice_rejects_bad_carrier_and_tag():
    with pytest.raises(ValidationError): QuestionChoice(id="d_20270314", carriers=["<b>"])
    with pytest.raises(ValidationError): QuestionChoice(id="d_20270314", tags=["FREE_TEXT"])
def test_old_question_shape_still_valid(): PendingQuestion.model_validate(load_example("plan-status-awaiting.json")["question"])
def test_dates_flight_gap_ids_default_and_counts():
    g = dates_flight_gap(outcome(checked=5, options=[opt(7, 300), opt(13, 330)]))
    assert [c.id for c in g.choices] == ["d_20270307", "d_20270313"] and g.default_choice == "d_20270307" and (g.dates_checked, g.dates_priced) == (5, 2)
def test_dates_flight_gap_none_below_two(): assert dates_flight_gap(outcome(checked=5, options=[opt(7, 300)])) is None
def test_apply_dates_flight_sets_exact():
    r = apply_answer(flex_req(), g, "d_20270313"); assert (r.dates.mode, r.dates.start_date, r.dates.end_date) == (DatesMode.EXACT, date(2027,3,13), date(2027,3,20))
def test_apply_dates_flight_rejects_out_of_range():  # forged choice with start outside 0..slack or end != start+length
    with pytest.raises(ValueError): apply_answer(flex_req(), forged_gap(start=date(2027,4,30)), "d_20270430")
def test_apply_dates_flight_rejects_unknown_id():
    with pytest.raises(ValueError): apply_answer(flex_req(), g, "d_20270399")
def test_set_awaiting_maps_option_fields(store, job): store.set_awaiting(job, g, 600); q = job.question
    assert q.choices[0].price.currency == "USD" and q.choices[0].figure_basis == "OBSERVED" and q.dates_checked == 5
```

- [ ] **Step 2: Run** `tests/test_contract_115.py tests/test_gaps_a13.py`. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces; `set_awaiting` copies the option fields into `QuestionChoice` (carriers already IATA codes from Task 2, `figure_basis="OBSERVED"`). `config._hitl_bounds` accepts `DATES_FLIGHT` in `HITL_GAPS` (not in the default list; the flag gates it).
- [ ] **Step 4: Run** the two files, then `tests/test_contract_110.py tests/test_hitl_a13.py tests/test_job_store.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(contract): 1.15 DATES_FLIGHT question with dated price options`

### Task 5: Orchestrator wiring, fallbacks and notices (both orchestrators)

**Files:**
- Modify: `agent/app/orchestration/orchestrator.py` (`_hitl_detect` ~line 181, `apply_hitl` ~line 206)
- Test: `agent/tests/test_flight_scan_hitl.py` (patterned on `test_hitl_a13.py`, parametrized over `orchestrator_cls` classic and graph)

**Interfaces:**
- Consumes: Tasks 1 to 4. `graph/nodes.py` already calls `_hitl_detect` and `_hitl_park`, so no graph change is expected; if the parity test shows one, keep the graph state to `hitl_code` only.
- Produces: `Orchestrator._flight_scan_gap(self, job: Job, req: PlanRequest, brief: TripBrief) -> gaps.Gap | None`; `Job.scan_notice: str | None = None` (code of a pending INFO notice). Notices (INFO, fixed text): `FLIGHT_SCAN_ONE_DATE` "Only one date in your window had a flight price we could read, so the plan uses it.", `FLIGHT_SCAN_NO_PRICE` "We checked {n} dates in your window but found no flight price tied to a date, so the plan starts at the start of your window.", `FLIGHT_SCAN_DEFAULT_USED` "No answer was given in time, so the plan uses the cheapest dates we found."

- [ ] **Step 1: Write failing tests**

```python
async def test_scan_parks_with_dates_question_before_specialists(orchestrator_cls, fixture_web): ...
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_FLIGHT" and llm.calls == 0 and specialists_started == 0
async def test_answer_builds_plan_once_with_exact_dates(orchestrator_cls, ...):
    assert result.brief.resolved_dates.start_date == date(2027,3,13) and run_count == 2 and "HITL_ANSWER_APPLIED" in codes(result)
async def test_timeout_uses_cheapest_with_notice(...): assert start == date(2027,3,7) and "FLIGHT_SCAN_DEFAULT_USED" in codes(result)
async def test_one_priced_date_no_question(...): assert job.question is None and start == date(2027,3,13) and "FLIGHT_SCAN_ONE_DATE" in codes(result)
async def test_no_priced_date_today_behaviour(...): assert start == date(2027,3,1) and "FLIGHT_SCAN_NO_PRICE" in codes(result)
async def test_scan_error_falls_back_today(...): ...  # research raises on every date; same as no price
async def test_flag_off_no_scan_dates_start_as_before(...): assert fixture_web.searches_before_specialists == 0
async def test_single_start_no_scan(...): assert fixture_web.searches_before_specialists == 0 and job.question is None
async def test_flights_section_off_no_scan(...): ...
def test_dates_flight_tampered_choice_400(hitl_api_scan): assert post_answer(choice_id="d_20990101").status_code == 400
def test_dates_flight_double_answer_second_409(hitl_api_scan): assert [post_answer().status_code, post_answer().status_code] == [202, 409]
def test_scan_logs_no_pii(caplog, ...): assert traveller_name not in caplog.text and "nationalit" not in caplog.text.lower()
```

- [ ] **Step 2: Run** `tests/test_flight_scan_hitl.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `_hitl_detect`, before `detect_gaps`: if eligible (both flags, FLEXIBLE, `candidate_starts` non-empty, `Section.FLIGHTS` selected, `FlightAgent.scan_request` not None) run `scan_dates`; 2+ options: return `dates_flight_gap`; 1 option: apply it now (`apply_answer` with its id), set `job.scan_notice`, return None and skip `DATES_START`; 0: set `FLIGHT_SCAN_NO_PRICE`, continue with the other gaps minus `DATES_START`. `job.hitl_asked` stays the single-question guard. `apply_hitl`: on timeout for `DATES_FLIGHT` apply the default choice and add `FLIGHT_SCAN_DEFAULT_USED` instead of `HITL_DEFAULT_USED`; any pending `scan_notice` is appended once.
- [ ] **Step 4: Run** the file, then `tests/test_hitl_a13.py tests/test_graph_parity.py tests/test_orchestrator_hybrid.py`, then the full suite and lint. Expected: all pass, clean.
- [ ] **Step 5: Commit** `feat(hitl): flight date scan asks "Which dates?" before the plan is built`

### Task 6: Web question page for DATES_FLIGHT

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/contract/PlanStatus.java` (`Choice`, `Question`), `web/src/main/java/com/travelagent/web/controller/PlanQuestionController.java` (`CODES`, `show`, `ChoiceView`), `web/src/main/resources/templates/question.html`, `web/src/main/resources/messages.properties`
- Test: `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`, `web/src/test/java/com/travelagent/web/controller/PlanQuestionControllerTest.java`

**Interfaces:**
- Consumes: the 1.15 example JSON from Task 4.
- Produces: `PlanStatus.Choice(String id, String country, String startDate, String endDate, Money price, String figureBasis, Integer stops, List<String> carriers, List<String> tags)` with a 2-arg constructor kept for old callers; `Question` gains `Integer datesChecked, Integer datesPriced` (old constructor kept); `ChoiceView(String id, String label, List<String> details)`. Bundle keys: `question.DATES_FLIGHT.title`, `.help` ("We checked {0} dates in your window; {1} had a flight price we could read."), `.choice.dates` ("{0} to {1}"), `.price` ("about {0} per person, price seen on the web, unverified"), `.stops.n`, `.stops.unknown` ("stops not stated"), `.carriers` ("Airlines: {0}"), `.tag.CHEAPEST`, `.tag.GOOD_FEW_STOPS`, `.tag.OTHER_DATES`.

- [ ] **Step 1: Write failing tests**

```java
@Test void awaitingDatesExampleParses() { PlanStatus s = read("plan-status-awaiting-dates.json"); assertEquals("DATES_FLIGHT", s.question().code()); assertEquals(5, s.question().datesChecked()); assertNotNull(s.question().choices().get(0).price()); }
@Test void getRendersDateOptionsFromBundle() throws Exception { /* status stub with DATES_FLIGHT */ mvc.perform(get(q)).andExpect(content().string(containsString("stops not stated"))).andExpect(content().string(containsString("We checked 5 dates"))).andExpect(content().string(containsString("unverified"))); }
@Test void getEscapesCarrierValues() throws Exception { /* stub carriers ["<s>"] */ mvc.perform(get(q)).andExpect(content().string(not(containsString("<s>")))); }
@Test void getRedirectsWhenDateChoiceMissesDates() throws Exception { /* startDate null */ mvc.perform(get(q)).andExpect(redirectedUrl(status)); }
@Test void postDatesWithoutCsrfIsForbidden() throws Exception { mvc.perform(post(q).param("choiceId", "d_20270307")).andExpect(status().isForbidden()); }
@Test void postDateNotOfferedIsRejectedWithoutAgentCall() throws Exception { /* d_20990101 */ verify(client, never()).answer(any(), any()); }
```

- [ ] **Step 2: Run** `caffeinate -i make test-java`. Expected: FAIL (compile error on the new constructor).
- [ ] **Step 3: Implement.** Dates formatted `d MMM yyyy` with `java.time` (parse failure means redirect); price via `BigDecimal.toPlainString()` plus currency code; carriers kept only if they match `^[A-Z0-9]{2}$`; all text through `th:text` in a `<ul>` under each radio label.
- [ ] **Step 4: Run** `caffeinate -i make test-java`. Expected: BUILD SUCCESS, previous count plus 6.
- [ ] **Step 5: Commit** `feat(web): "Which dates?" question page for the flight date scan`

### Task 7: Configuration, docs and full verification

**Files:**
- Modify: `.env.example` (after `HITL_ENABLED`, line ~245), `docker-compose.yml` (agent env, after line 76), `README.md` ("Ask only what is missing", line 177: the scan does searches before specialists; deploy order; rollback `FLIGHT_SCAN_ENABLED=false`), `docs/STATUS.md` (first bullet), `CLAUDE.md` (handoff line)

- [ ] **Step 1:** Add the five `FLIGHT_SCAN_*` variables with the defaults from Global Constraints to `.env.example` and `docker-compose.yml` (`${FLIGHT_SCAN_ENABLED:-false}` style; no new network, no new port).
- [ ] **Step 2: Run** the Python full suite and lint. Expected: all pass (previous count plus the new tests), ruff and mypy clean.
- [ ] **Step 3: Run** `caffeinate -i make test-java`. Expected: BUILD SUCCESS.
- [ ] **Step 4: Run** `grep -rn "FLIGHT_SCAN" agent/app/config.py .env.example docker-compose.yml README.md`. Expected: all five names in each of the first three.
- [ ] **Step 5: Commit** `docs: flight date scan flags, deploy order and status`

## Self-review

- Spec coverage: scan before specialists (T3, T5); stated-price rule (T2); options rule and counts (T2, T4, T6); answer to EXACT (T4); one/zero price and timeout (T5); flags and caps (T3, T7); contract 1.15 both sides (T4, T6); HMAC, CSRF, tampered id, revalidation (T4, T5, T6); both orchestrators (T5); PII-free logs (T3, T5); non-goals untouched.
- Types: `DatePrice`, `DateOption`, `OptionTag`, `ScanOutcome`, `dates_flight_gap`, `scan_request` are named the same in every task.
- Proportion: bodies left to the builder; only the spread formula and the pick rule are spelled out.
