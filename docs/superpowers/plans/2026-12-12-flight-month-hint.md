# Flight Month Hint Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When a flexible window crosses a month boundary, show one INFO notice `FLIGHT_MONTH_HINT` saying which month's web-seen, unverified month-level price looked cheaper, reusing what the flight date scan already found (no new searches).

**Architecture:** `scan_dates` already gets one `FlightResearchResult` per candidate start (local `res` in its loop, `agent/app/services/flight_date_scan.py:205`) and throws it away after `price_for_date`, whose `stated_departure_day(...) != start.day` filter (line 115) drops every month-level item (the live test had `travel_dates_text=None` everywhere). The plan reads the same `res` a second time, before and independent of that day filter, keeps the cheapest counted price per research month (`rr.month`, "YYYY-MM"; `_date_evidence` marks DATED only when the text names that month and year, or a date inside it), and returns it on `ScanOutcome.month_lows`. The orchestrator turns two or more months into at most one notice, on every scan exit (ASK, ONE_DATE/ONE_OPTION, NO_PRICE).

**Tech Stack:** Python 3.12 / Pydantic (agent), contract YAML and example JSON, Java 21 tests only (web has no production change).

**Spec:** `docs/superpowers/specs/2026-12-12-flight-month-hint-design.md`

## Global Constraints

- Security first. Secrets from env only; never print or commit `.env` values; do not touch the user's local `.env`.
- No PII in logs; the new log fields are counts and closed values only (no months, prices, dates, names).
- Keep the HMAC between web and agent, the SSRF guard (`netguard.py`, `tools/web.py`), the link provenance check and the web output sanitization. The notice text is built only from server constants, `month_label()` and `money_text()`; no web or model text enters it. Web renders it with `th:text` (escaped), as today.
- Contract change is additive, version `1.16`: one new notice code `FLIGHT_MONTH_HINT` carried in the existing `Warning` fields (`severity`, `code`, `message`); new example JSON. Contracts, Pydantic models and Java records change together (here: no model or record field changes; say so in the commit).
- Behind `FLIGHT_SCAN_ENABLED` (and therefore `HITL_ENABLED`); no new setting. Rollback: `FLIGHT_SCAN_ENABLED=false`. Deploy the agent before web.
- Counted observations are exactly the scan's existing filter: `DateEvidence.DATED`, not `outlier`, `PriceScope.PER_PERSON`, `trip_kind != ONE_WAY`, amount in the target currency or with a conversion to it (`_amount_in`); never compared raw across currencies.
- Gap rule: hint only when two or more months are priced, the cheapest is strictly lower than the second cheapest, and `second >= cheapest * (1 + FLIGHT_SCAN_GOOD_PRICE_PCT / 100)` (default 15).
- No per-day claim, no change of the chosen dates, no new question page, no new fare source, no new searches.
- Notice wording is English, server-built, in `message` (notices are not localized through `messages.properties` today; the four `FLIGHT_SCAN_*` texts live in `SCAN_NOTICES` in `orchestrator.py`).
- Tests: Python `make test-py AGENT_TEST_IMAGE=<own tag>` (or narrow `pytest` runs), `make lint AGENT_TEST_IMAGE=<own tag>` (ruff and mypy clean); Java `make test-java` (narrow Maven runs need `-Djacoco.skip=true`). Run tests under `caffeinate -i` on this Mac.

## Review Focus

1. Window across a year boundary (late December to January): months compare as "YYYY-MM" strings and both labels carry the year ("December 2027" vs "January 2028"). Test in Task 1.
2. The hint disagrees with the plan's dates (plan uses the window start in March, hint says April is cheaper; or the person picked a March date on the question page): the text must say the plan dates were not changed. Test in Task 2 (NO_PRICE path) asserts the fixed sentence.
3. A month whose only prices are `ONE_WAY`, `TOTAL_ALL_TRAVELERS` scope, `outlier`, ROUTE_MINIMUM (year missing) or another currency without conversion: that month is unpriced, so no hint. Test in Task 1.
4. Equal or near-equal months (same price, or a gap under 15%, or `FLIGHT_SCAN_GOOD_PRICE_PCT=0` with equal prices): silent. Test in Task 1.
5. NO_PRICE plus a hint: both notices show, NO_PRICE first, each once, even across the park/resume of the ASK path; flag off or HITL off: no hint. Tests in Task 2.

---

### Task 1: Month lows in the scan (pure rules)

**Files:**
- Modify: `agent/app/services/flight_date_scan.py` (module docstring lines 1-5, `price_for_date` 107-125, `ScanOutcome` 168-172, `scan_dates` 175-221)
- Test: `agent/tests/test_flight_date_scan.py`

**Interfaces:**
- Consumes: existing `_amount_in`, `FlightResearchResult.observations`, `ResearchRequest.month`, the test helpers `obs()`, `result()`, `flex()`, `scan_cfg()`, `base_rr()` in the test file.
- Produces:
  - `@dataclass(frozen=True) class MonthLow: month: str  # "YYYY-MM"; price: Money`
  - `def _counted(o: PriceObservation) -> bool` (the shared DATED / non-outlier / PER_PERSON / non-ONE_WAY predicate; `price_for_date` uses it too)
  - `def month_low(res: FlightResearchResult, currency: str) -> Money | None` (lowest counted amount in `currency`; no stated-day check)
  - `def month_hint(lows: Sequence[MonthLow], *, good_pct: float) -> tuple[MonthLow, MonthLow] | None` (returns `(cheaper, compared)`, `compared` = second-cheapest month; ties on price broken by earlier month)
  - `ScanOutcome.month_lows: tuple[MonthLow, ...] = ()` (new last field with a default, sorted by `month`, one entry per priced month; existing positional constructions in `tests/test_gaps_a13.py:206` and `tests/test_flight_scan_hitl.py:390` keep working)

- [ ] **Step 1: Write the failing tests**

```python
def test_month_low_reads_month_level_dated_text_without_a_day():
    r = result(obs(460, "USD", dates=None), obs(520, "USD", dates=None))
    assert month_low(r, "USD") == Money(amount=Decimal(460), currency="USD")

def test_month_low_skips_uncounted():  # Review Focus 3
    r = result(obs(100, "USD", kind=ObservedTripKind.ONE_WAY), obs(110, "USD", scope=PriceScope.TOTAL_ALL_TRAVELERS),
               obs(120, "USD", outlier=True), obs(130, "USD", dated=False), obs(140, "EUR"))
    assert month_low(r, "USD") is None
    assert month_low(result(obs(140, "EUR", converted=Money(amount=Decimal(150), currency="USD"))), "USD").amount == 150

def low(m, a): return MonthLow(m, Money(amount=Decimal(a), currency="USD"))

def test_month_hint_needs_two_months_and_15_pct():  # Review Focus 4
    assert month_hint([low("2027-03", 460)], good_pct=15) is None
    assert month_hint([], good_pct=15) is None
    assert month_hint([low("2027-03", 460), low("2027-04", 520)], good_pct=15) is None   # 13 %
    c, o = month_hint([low("2027-03", 460), low("2027-04", 529)], good_pct=15)          # exactly 15 %
    assert (c.month, o.month) == ("2027-03", "2027-04")
    assert month_hint([low("2027-03", 460), low("2027-04", 460)], good_pct=0) is None   # equal never hints

def test_month_hint_compares_cheapest_with_second_cheapest():
    c, o = month_hint([low("2027-03", 600), low("2027-04", 400), low("2027-05", 480)], good_pct=15)
    assert (c.month, o.month) == ("2027-04", "2027-05")

async def test_scan_collects_month_lows_before_day_filter_across_year(monkeypatch):  # Review Focus 1
    # fake research: one DATED month-level item per rr.month, travel_dates_text=None (no stated day)
    prices = {"2027-12": 700, "2028-01": 500}
    async def fake(rr, **kw):
        return result(obs(prices[rr.month], "USD", dates=None))
    monkeypatch.setattr(fds, "research_flights", fake)
    out = await scan_dates(base_rr(), flex(date(2027, 12, 20), date(2028, 1, 20), 7), web=None,
                           settings=scan_cfg(), fx=None, cache=None)
    assert out.priced == () and out.options == ()            # the day filter still finds nothing
    assert [(m.month, m.price.amount) for m in out.month_lows] == [("2027-12", 700), ("2028-01", 500)]

async def test_scan_one_month_window_has_one_month_low():
    out = await scan_dates(base_rr(), window(), web=FixtureWeb(), settings=scan_cfg(), fx=None, cache=None)
    assert [m.month for m in out.month_lows] == ["2027-03"]
```

Also extend `test_scan_logs_counts_only` to assert the `flight_scan` record has `months_priced` and that no message or extra value contains `"2027-03"` or a price.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd agent && pytest -q tests/test_flight_date_scan.py`
Expected: FAIL with `ImportError: cannot import name 'MonthLow'` (collection error).

- [ ] **Step 3: Implement in `agent/app/services/flight_date_scan.py`**

`_counted` replaces the inline condition in `price_for_date` (no behaviour change there). In `scan_dates`, inside the existing `try` right after `res` is obtained and before `price_for_date`, call `month_low(res, base.target_currency)` and keep the minimum per `rr.month` in a dict; an exception or an abandoned (overrun) date adds nothing. Build `month_lows` sorted by month. Add `"months_priced": len(month_lows)` to the existing `flight_scan` log extra. In `month_hint`, the threshold is `cheap.amount * (Decimal(1) + Decimal(str(good_pct)) / Decimal(100))`, same arithmetic as `pick_options`; return None unless `second.amount > cheap.amount and second.amount >= threshold`. Update the module docstring: month-level DATED prices count only for the month hint, never for a date.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd agent && pytest -q tests/test_flight_date_scan.py tests/test_gaps_a13.py`
Expected: all pass, including the existing `price_for_date` and `scan_dates` tests (unchanged behaviour).

- [ ] **Step 5: Commit**

```bash
git add agent/app/services/flight_date_scan.py agent/tests/test_flight_date_scan.py
git commit -m "feat(scan): keep the cheapest month-level price per scanned month"
```

### Task 2: The `FLIGHT_MONTH_HINT` notice in the orchestrator

**Files:**
- Modify: `agent/app/orchestration/orchestrator.py` (imports line 61; `SCAN_NOTICES` block 77-89; `_flight_scan_gap` 251-289; new static method beside `_scan_notice` 305-311)
- Test: `agent/tests/test_flight_scan_hitl.py`

**Interfaces:**
- Consumes: `ScanOutcome.month_lows`, `month_hint(lows, *, good_pct)`, `MonthLow` (Task 1); `month_label(month: str) -> str` from `app.tools.flight_research` ("March 2027"); `money_text(amount: Decimal, ccy: str) -> str` from `app.services.lean_plan` ("USD 1,234", whole units, HALF_UP; the existing server money format for fixed statements).
- Produces: `MONTH_HINT_CODE = "FLIGHT_MONTH_HINT"`, `MONTH_HINT_TEXT` (template below), `def _month_hint_notice(self, job: Job, outcome: ScanOutcome) -> None`.

Exact copy (one sentence pair, fills from `month_label` and `money_text` only):

```python
MONTH_HINT_TEXT = (
    "Flight prices by month (web-seen, unverified, month-level, not a price for a specific date): {cheap_month} "
    "looked cheaper than {other_month}, from about {cheap} vs {other} per person. The plan dates were not changed "
    "because of this."
)
```

Interaction rules (decided here):
- The hint is not a scan notice: it does not use or set `job.scan_notice`, so it can sit beside any `FLIGHT_SCAN_*` notice. It is added at most once per job (skip when a warning with this code is already in `job.warnings`).
- Order: on the ONE_DATE/ONE_OPTION and NO_PRICE exits it is appended right after that branch's `_scan_notice` call, so it reads "We checked 5 dates ... found no flight price tied to a date, so the plan starts at the start of your window." then the hint. "Tied to a date" and "not a price for a specific date" say the same thing from two sides; no NO_PRICE text change.
- ASK exit: appended before `return gap`; it lives on `job.warnings` across park and resume like `FLIGHT_SCAN_ONE_DATE` does, and the resumed run does not scan again (`job.hitl_asked`).
- `SCAN_ERROR` exit (whole scan failed or hit the outer deadline): no outcome, no hint.
- One closed-value log line when added: `flight_scan_hitl` with `reason="MONTH_HINT"`.

- [ ] **Step 1: Write the failing tests**

Extend the test `FixtureWeb` with `month_prices: dict[str, int] | None = None`: for `rr.month` in it, return (in addition to any day price) one DATED, PER_PERSON, ROUND_TRIP observation with `travel_dates_text=None`. Add `CROSS = dict(start=date(2027, 3, 20), end=date(2027, 4, 20))` (candidates 20 and 26 March, 1, 8 and 14 April).

```python
HINT = ("Flight prices by month (web-seen, unverified, month-level, not a price for a specific date): April 2027 "
        "looked cheaper than March 2027, from about USD 400 vs USD 520 per person. The plan dates were not changed "
        "because of this.")

async def test_no_price_with_month_hint_both_shown_plan_unchanged(settings, monkeypatch, orchestrator_cls):  # RF 2, 5
    web = FixtureWeb({}, month_prices={"2027-03": 520, "2027-04": 400})
    ... run flex_req(**CROSS) ...
    ws = [w for w in job.result.overview.warnings if w.code.startswith("FLIGHT_")]
    assert [w.code for w in ws] == ["FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT"]
    assert ws[1].severity.value == "INFO" and ws[1].message == HINT
    assert start_of(job) == date(2027, 3, 20)          # window start kept although April looked cheaper
    assert web.scan_searches == 5                       # no extra search for the hint

async def test_month_hint_survives_ask_and_answer(settings, monkeypatch, orchestrator_cls):  # RF 5
    web = FixtureWeb({20: (300, 1), 26: (320, 0)}, month_prices={"2027-03": 520, "2027-04": 400})
    ... run, answer "d_20270326", apply_hitl, run ...
    assert [w.code for w in job.result.overview.warnings].count("FLIGHT_MONTH_HINT") == 1
    assert start_of(job) == date(2027, 3, 26)

async def test_month_hint_silent_one_month_or_small_gap(settings, monkeypatch, orchestrator_cls):
    # flex_req() (March only) with month_prices={"2027-03": 400}; and CROSS with {"2027-03": 460, "2027-04": 420}
    assert "FLIGHT_MONTH_HINT" not in codes(result)   # both runs
```

Extend `test_flag_off_no_scan_dates_start_as_before` and `test_hitl_off_no_scan` to use `CROSS` dates with `month_prices` set and assert `"FLIGHT_MONTH_HINT" not in codes(result)` (RF 5). Extend `test_scan_logs_no_pii` (with `month_prices` set) to assert no log record text or extra value contains `"400"`, `"520"`, `"April"` or `MARKER_NAME`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd agent && pytest -q tests/test_flight_scan_hitl.py -k "month_hint or flag_off or hitl_off or no_pii"`
Expected: the new tests FAIL (`FLIGHT_MONTH_HINT` missing); the extended old tests pass already.

- [ ] **Step 3: Implement `_month_hint_notice(self, job: Job, outcome: ScanOutcome) -> None` and wire it into the three outcome exits of `_flight_scan_gap`**

Uses `self.settings.flight_scan_good_price_pct`; `Warning_(severity=Severity.INFO, code=MONTH_HINT_CODE, message=MONTH_HINT_TEXT.format(...))`. Prices are already in `base.target_currency` (Task 1), so both figures share one currency.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd agent && pytest -q tests/test_flight_scan_hitl.py tests/test_flight_date_scan.py tests/test_gaps_a13.py`
Expected: all pass on both orchestrators (the `orchestrator_cls` fixture runs classic and graph).

- [ ] **Step 5: Commit**

```bash
git add agent/app/orchestration/orchestrator.py agent/tests/test_flight_scan_hitl.py
git commit -m "feat(hitl): FLIGHT_MONTH_HINT notice from the scan's month-level prices"
```

### Task 3: Contract 1.16, example, web checks and docs

**Files:**
- Modify: `contracts/openapi.yaml` (line 4 `version: "1.15"` to `"1.16"`; `Warning.code` description line 231: append `FLIGHT_SCAN_ONE_DATE, FLIGHT_SCAN_ONE_OPTION, FLIGHT_SCAN_NO_PRICE, FLIGHT_SCAN_DEFAULT_USED, FLIGHT_MONTH_HINT (1.16, INFO, month-level web-seen price comparison; the two months and prices are in message)`)
- Create: `contracts/examples/plan_result_1_16.json` (copy of `plan_result_1_12.json` with `contract_version` `"1.16"` and `overview.warnings` = the 1.12 warnings plus `FLIGHT_SCAN_NO_PRICE` and `FLIGHT_MONTH_HINT`, messages exactly as Task 2 produces for the CROSS case)
- Create: `agent/tests/test_contract_116.py`
- Modify (version pin `'version: "1.15"'` to `"1.16"`): `agent/tests/test_contract_13.py:163`, `test_contract_114.py:20`, `test_contract_115.py:37` (rename `test_openapi_version_115` to `test_openapi_version_current`), `test_contract_c9.py:41`, `test_contract_110.py:41`, `test_contract_c10.py:51`
- Modify: `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`, `web/src/test/java/com/travelagent/web/view/PlanViewSupportTest.java`
- Modify: `README.md` (flight scan paragraph near line 195), `docs/STATUS.md` (first bullet)

**Interfaces:**
- Consumes: `MONTH_HINT_TEXT`, `MONTH_HINT_CODE` (Task 2); `PlanResult` (Pydantic, `agent/app/models/result.py`) and `PlanResult.Warning` (Java record, unchanged); `PlanViewSupport.groupOf(String)` and `warningGroups(PlanResult)`.
- Produces: nothing new for code; the example is the shared fixture.

No production web change: `groupOf` already puts every `FLIGHT*` code in the "Flights" group, `warningGroups` dedupes by code only, and `overview.html` renders `message` with `th:text`.

- [ ] **Step 1: Write the failing tests**

```python
# agent/tests/test_contract_116.py
def test_openapi_version_116_and_code_documented():
    assert 'version: "1.16"' in SPEC and "FLIGHT_MONTH_HINT" in _schema_block("Warning")

def test_example_116_month_hint_matches_server_text():
    r = PlanResult.model_validate(load_example("plan_result_1_16.json"))
    w = next(w for w in r.overview.warnings if w.code == "FLIGHT_MONTH_HINT")
    assert w.severity == Severity.INFO and "web-seen, unverified" in w.message
    assert w.message == MONTH_HINT_TEXT.format(cheap_month="April 2027", other_month="March 2027",
                                               cheap="USD 400", other="USD 520")

def test_old_examples_still_parse():
    PlanResult.model_validate(load_example("plan_result_1_12.json"))
```

```java
// ContractExamplesTest
@Test void contractOneSixteenExampleDeserializesStrictly()  // strict.readValue plan_result_1_16.json;
    // assertEquals("1.16", p.contractVersion()); the FLIGHT_MONTH_HINT warning is present with severity "INFO"; check(res, PlanResult.class)
// PlanViewSupportTest
@Test void monthHintGoesToFlightsBesideScanNotice()
    // withWarnings("FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT", "FLIGHT_MONTH_HINT"): one group "Flights",
    // codes in order ["FLIGHT_SCAN_NO_PRICE", "FLIGHT_MONTH_HINT"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd agent && pytest -q tests/test_contract_116.py` and `cd web && ./mvnw -B -q test -Djacoco.skip=true -Dtest='ContractExamplesTest,PlanViewSupportTest'`
Expected: Python FAIL (`version: "1.16"` absent, example file missing); Java FAIL on the missing example (the grouping test may already pass; that is fine, it pins behaviour).

- [ ] **Step 3: Make the contract and doc edits listed under Files**

README: one sentence after the four notice codes: `FLIGHT_MONTH_HINT` (INFO) compares the cheapest month-level web-seen price of the scanned months when the window crosses a month and the gap is at least `FLIGHT_SCAN_GOOD_PRICE_PCT`; no extra searches; can appear with `FLIGHT_SCAN_NO_PRICE`; contract 1.16; deploy the agent before web. STATUS: a new first bullet with plan path, contract 1.16, test counts from Step 4, "not rebuilt, not run live".

- [ ] **Step 4: Run the full suites and lint**

Run: `caffeinate -i make test-py AGENT_TEST_IMAGE=travelagent-agent:monthhint && make lint AGENT_TEST_IMAGE=travelagent-agent:monthhint && caffeinate -i make test-java`
Expected: all Python tests pass (2483 before this plan plus the new ones), ruff and mypy clean, all Java tests pass (373 before plus 2, 4 skipped).

- [ ] **Step 5: Commit**

```bash
git add contracts/openapi.yaml contracts/examples/plan_result_1_16.json agent/tests/test_contract_*.py \
  web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java \
  web/src/test/java/com/travelagent/web/view/PlanViewSupportTest.java README.md docs/STATUS.md
git commit -m "feat(contract): 1.16 FLIGHT_MONTH_HINT notice code (additive; no model or record field change)"
```

---

## Self-review

- Spec coverage: one INFO line with cheaper month, both prices and compared month (Task 2 text); no new searches (Task 2 asserts `scan_searches == 5`); silent for one month or one priced month (Task 1 `month_hint`, Task 2 silent test); "web-seen, unverified" and month-level basis in the wording (Task 2, Task 3); additive 1.16 with the notice in existing fields (Task 3); no PII in logs (Tasks 1 and 2 log tests); existing outlier, PER_PERSON and not-ONE_WAY filters reused via `_counted` (Task 1); behind `FLIGHT_SCAN_ENABLED` (flag-off and HITL-off tests); deploy order (README, STATUS). Builder choices fixed here: wording, whole-unit `money_text` rounding, 15 % via `FLIGHT_SCAN_GOOD_PRICE_PCT`, placement in the overview "Flights" notice group right after the scan notice.
- Type consistency: `MonthLow(month: str, price: Money)`, `month_low(res, currency)`, `month_hint(lows, *, good_pct)`, `ScanOutcome.month_lows`, `MONTH_HINT_TEXT`/`MONTH_HINT_CODE`, `_month_hint_notice(job, outcome)` are used with the same names in all tasks.
- Proportion: three tasks; code blocks are tests and the one fixed copy string.
