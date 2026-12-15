# Flight fare sources (Aviasales, then Duffel): three picks with Book links, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For an exact-dates plan on the main origin/destination pair, ask the fare sources (Aviasales Data API in milestone 1, Duffel in milestone 2) for the route, merge and rank the answers into up to three picks (Best balance, Cheapest, Non-stop), and show them with a Book link above today's Flights options, with today's web-search path unchanged as the fallback.

**Architecture:** A new agent package `app/tools/fares/` holds one `FareSourceClient` protocol, a shared gate (hourly budget plus circuit breaker), a host-pinned JSON client on top of `netguard.safe_request`, and one module per provider. A pure module `app/services/fare_picks.py` converts (existing `FxService`), deduplicates and ranks offers into `FarePick` rows. `FlightAgent.build_deterministic` (hybrid/deterministic pipeline, both orchestrators) calls a `FareService` and writes the new server-only `FlightSection.fare_picks` and `fare_search` fields (contract 1.17). The web renders a new block from its message bundle; Aviasales Book links are plain affiliate links through the existing provenance check and `LinkHelper`; Duffel Book links (milestone 2) are created at click time through a CSRF-protected web POST and a new HMAC-signed agent route (contract 1.18).

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, httpx, respx (tests); Java 21, Spring Boot 3.5, Thymeleaf, Bucket4j/Caffeine (existing `RateLimitFilter`); pytest and Maven in Docker.

**Spec:** `docs/superpowers/specs/2026-12-14-flight-fare-sources-design.md` (binding; read it in full, especially "Calls made after the builder check").

## Global Constraints

- CLAUDE.md Rules bind every task: security first; secrets from env only (`SecretStr`); no PII (names, DOB, nationality) in logs; keep the HMAC between web and agent; keep the SSRF guard (`agent/app/services/netguard.py`, `tools/web.py`); keep the official-domain allowlist for visa fetches; keep the URL provenance check (`services/link_policy.process_links`) and the web output sanitization; no passport numbers; only `web` publishes a port, on 127.0.0.1.
- Flags off by default: `FARE_SOURCES_ENABLED=false`; milestone 2 adds `DUFFEL_ENV=test` (default) and `DUFFEL_LINKS_ENABLED=false`. Duffel offers reach a traveller only when `DUFFEL_TOKEN` starts with `duffel_live_` AND `DUFFEL_ENV=live` AND every offer has `live_mode: true`.
- Secrets: `TRAVELPAYOUTS_TOKEN`, `DUFFEL_TOKEN` are `SecretStr | None` (empty string means None). `TRAVELPAYOUTS_MARKER` is not a secret but is never logged, never in a cache key, never in an error. None of the three appears in logs, exceptions, prompts, cache keys, `repr(settings)` or `settings.model_dump()` output used for logging. The local `.env` is never edited; only `.env.example` and `docker-compose*.yml` get new lines.
- Sent to a provider: IATA codes, dates, passenger counts by type (Duffel: ages only for children/infants), cabin class, currency. Nothing else (no names, nationalities, DOB, emails, notes).
- Outbound hosts (exact, no suffix match): `api.travelpayouts.com`, `api.duffel.com`. Every call goes through `safe_request` with `max_redirects=0` and a `url_check` that rejects any other host. Book-link hosts: `aviasales.com` (web commercial list; agent link built only on `https://www.aviasales.com`), `links.duffel.com` (milestone 2, exact host, both web and agent).
- Ranking uses only the traveller's total price converted to the plan currency, stops and times. Never commission or markup. Duffel markup is 0 in version 1. No text says "best price" or "cheapest on the market"; pick names are "Best balance", "Cheapest", "Non-stop".
- A cached Aviasales price is never shown as live or as a quote: `price_basis=OBSERVED_UNVERIFIED`, `source=AVIASALES_CACHED`, freshness line "seen N hours ago, may have changed" (or "cached price, may have changed" when no time is stated). Any field the data does not state is shown as "not stated", never guessed.
- The agent emits structured data and codes only; every new web sentence comes from `web/src/main/resources/messages.properties` (keys `fares.*`) and every value is rendered with `th:text`. The only provider text shown is a carrier name normalised through our own `agent/app/data/airlines.yaml` (`flight_data.get_airline`); an unknown code shows the code.
- Picks only for: `req.dates.mode == EXACT` (the flight scan re-dates the request to EXACT), not open-jaw, origin and destination IATA known. Aviasales is skipped for a party with children or infants (`PARTY_HAS_MINORS`). Picks only in the hybrid/deterministic pipeline (`FlightAgent.build_deterministic`); the agentic pipeline is unchanged.
- Rate and cost: fare sources share one hourly budget per source `FARE_MAX_REQUESTS_PER_HOUR=60` (1..300) across all plans and scans; breaker `FARE_BREAKER_TTL_S=900` (60..7200) on 429/5xx/timeout; cache `FARE_CACHE_TTL_S=3600` (0..21600); per-call timeout `FARE_TIMEOUT_S=8` (1..20); all fare work for one plan inside `FARE_DEADLINE_S=20` (5..60). At most 2 Aviasales requests per plan (one round-trip query any stops, one `direct=true`), plus at most `FLIGHT_SCAN_MAX_DATES` scan requests.
- Logs: allowlisted keys only: `event`, `source`, `status`, `reason`, `items_kept`, `items_dropped`, `seconds`, `requests`, `cached`. No dates, prices, IATA codes, offer ids, URLs, tokens, marker.
- Contract: milestone 1 is 1.17 (additive, server-only fields); milestone 2 is 1.18 (one new route plus two schemas, additive). Each time: `contracts/openapi.yaml`, a new example, Pydantic models, Java records together, then both suites. Deploy the agent before the web. Every existing test that pins `version: "1.16"` is updated to the new version in the same task.
- Tests use recorded fixtures only (`agent/tests/fixtures/fares/`), `--network none`, DNS stubbed by monkeypatching `netguard.resolve_host` (style of `tests/test_web.py`), HTTP by respx on the pinned IP URL. No live call from code or tests. The live check is a separate manual step (Tasks 13 and 21), run by Michel.
- Commands (repo root):
  - Python file: `caffeinate -i docker run --rm --network none -v "$PWD":/repo:ro -w /repo/agent -e PYTHONPATH=/repo/agent -e PYTHONDONTWRITEBYTECODE=1 travelagent-agent:test-c10 pytest -q -p no:cacheprovider tests/<file>`
  - Python full (about 4 min): same with `pytest -q -p no:cacheprovider --ignore=tests/test_bench_tasks.py`
  - Lint: same image, `sh -c "ruff check --no-cache . && mypy --cache-dir=/tmp/mypy app"`
  - Java: `caffeinate -i make test-java`
- Do not rewrite `flight_research.py`, `flight_extract.py`, `flight_scoring.py` logic; the web-search options, picks (`FlightPicks`) and scoring stay as they are. `app/tools/providers.py` (`FlightProvider`, Amadeus) is left untouched; the new protocol lives in the new package (ruling R1).

## Pinned provider facts (from the official docs, read 2026-12-14)

Aviasales / Travelpayouts. The help-centre article pages returned HTTP 403 to the agent's fetcher; facts come from the search-result extracts of those pages and the v1/v2 docs. Everything marked VERIFY is checked in Task 4 against a fixture that Michel records by hand with his token (Task 13) before the flag goes on.

- Host `api.travelpayouts.com`; token in the `X-Access-Token` header (the docs allow header or `token` param; header only, never the query). Source: https://travelpayouts.github.io/slate/ ("About").
- `GET /aviasales/v3/prices_for_dates` with `origin`, `destination`, `departure_at` (YYYY-MM or YYYY-MM-DD), `return_at`, `one_way`, `direct`, `currency` (default RUB, so always sent), `sorting`, `limit`, `page`, `market`. Source: https://support.travelpayouts.com/hc/en-us/articles/203956163-Aviasales-Data-API.
- `GET /aviasales/v3/grouped_prices` with `origin`, `destination`, `currency`, `group_by` (`departure_at` default, or `month`), `departure_at`, `return_at`, `direct`, `market`, `min_trip_duration`, `max_trip_duration` (days). Same source.
- Rate limit: the "API rate limits" page lists 600 requests per minute for these methods (measured per minute since 14 June 2024): https://support.travelpayouts.com/hc/en-us/articles/4402565416594-API-rate-limits. The spec quotes about 100 per hour from another page; our own cap (60 per hour) sits below both.
- VERIFY (response shape): `{"success": true, "currency": "...", "data": [{"origin", "destination", "origin_airport", "destination_airport", "price", "airline", "flight_number", "departure_at", "return_at", "transfers", "return_transfers", "duration", "duration_to", "duration_back", "link"}]}`; `link` is a path relative to `https://www.aviasales.com`; the affiliate parameter is `marker` (article "Aviasales affiliate links", https://support.travelpayouts.com/hc/en-us/articles/5711895629714-Aviasales-affiliate-links). No "found at" time is assumed: if the recorded fixture has none, freshness is UNKNOWN.

Duffel.

- Host `api.duffel.com`; headers `Authorization: Bearer <token>`, `Duffel-Version: v2`, `Content-Type: application/json`, `Accept: application/json`. Source: https://duffel.com/docs/guides/duffel-links.
- `POST /air/offer_requests?return_offers=true&supplier_timeout=<ms>` body `{"data": {"slices": [{"origin", "destination", "departure_date"}], "passengers": [{"type": "adult"} | {"age": N}], "cabin_class", "max_connections"}}`. VERIFY the default of `max_connections` against the fixture; we send `1` for the any-stops query in v1 (ruling R6). Source: https://duffel.com/docs/api/v2/offer-requests (search-result extract).
- Offer fields: `id`, `live_mode`, `expires_at`, `total_amount`, `total_currency`, `owner{iata_code,name}`, `slices[].segments[]` with `origin.iata_code`, `destination.iata_code`, `departing_at`, `arriving_at`, `marketing_carrier.iata_code`, `marketing_carrier_flight_number`, `operating_carrier.iata_code`, `passengers[].baggages[]{type,quantity}`. `GET /air/offers/{id}`. Source: https://duffel.com/docs/api/v2/offers/schema.
- Duffel Links: `POST /links/sessions`, body under `data`: `reference`, `success_url`, `failure_url`, `abandonment_url`, `traveller_currency`, `markup_amount`, `markup_currency`, `markup_rate`, `logo_url`, `primary_color`, `flights.enabled`. Unused sessions expire after 24 h; one user per link. The page does NOT name the response field or its host, does NOT accept an offer id (the traveller searches and selects on Duffel's page), and says legacy Duffel Links "is no longer supported for new integrations". Source: https://duffel.com/docs/guides/duffel-links. See rulings R9 and R10.

## Rulings on spec ambiguities (for Michel to check)

- R1 `FlightProvider` in `providers.py` is left as is (Amadeus precedent); a new `FareSourceClient` protocol is added in `app/tools/fares/base.py`.
- R2 The existing `FlightPicks` name is taken (1.1); the new fields are `FlightSection.fare_picks: list[FarePick]` (max 3) and `FlightSection.fare_search: FareSearch | None`.
- R3 Aviasales: a round-trip `prices_for_dates` query (`one_way=false`, `return_at`) covers both directions, so a plan costs 2 requests (any stops, `direct=true`), not 4.
- R4 Budget: the new picks feed the budget through one helper `fare_pick_option()` that turns the Best balance pick into a transient `FlightOption` (QUOTED for a live Duffel offer, OBSERVED/OBSERVED_UNVERIFIED for Aviasales); `pick_flight_option` prefers it, `pick_cheapest_option` prefers the Cheapest pick the same way. No new budget basis; the options list is not changed.
- R5 Currency: each source is asked in the plan currency; any other currency is converted with `FxService`; an offer that cannot be converted is left out of ranking (counted in `items_dropped`), never compared raw.
- R6 Duffel any-stops query sends `max_connections=1` (Best balance and Cheapest stay within 1 stop for Duffel in v1); Non-stop is the cheapest offer of the same response with 0 stops on both legs, so Duffel is one request per plan.
- R7 Contract: milestone 2's route is contract 1.18 (milestone 1 ships 1.17 alone and may be deployed first).
- R8 Duffel offer ids never leave the agent: the job keeps `pick_id -> offer_id` in memory; the web sends only `job_id` and `pick_id` (`fp_1`..`fp_3`).
- R9 Duffel Links takes no offer id: at click time the agent re-reads the offer (`GET /air/offers/{id}`); gone, expired or price changed means `OFFER_EXPIRED`; otherwise it creates a Links session and the traveller completes search and payment on Duffel's page. The web says so in one line next to the Duffel Book button.
- R10 Because Duffel says Links is not offered to new integrations, `DUFFEL_LINKS_ENABLED` stays false until Duffel confirms Links for Michel's account; without it a Duffel pick shows no Book button, only the existing airline and search links. The Links response field is read as `data.url` and checked against `DUFFEL_LINKS_HOSTS` (default `links.duffel.com`), both VERIFY in Task 21.
- R11 Rate limits for the click-time endpoint: web 10 per hour per IP; agent 5 per job per hour and 60 per hour overall.
- R12 Print view and Markdown show the picks without any Book link or button (spec non-goal: no booking from exports).

## Review Focus

1. Book link host spoofing: an Aviasales `link` such as `//evil.example/x`, `https://evil.example/`, `/\evil.example` or with `@` must never produce a link off `www.aviasales.com`; a Duffel Links URL on any host other than the exact allowlisted one, on `http`, with userinfo or a port, is refused by both agent and web, and the web never redirects to it (Task 4 `test_book_link_rejects_offsite_paths`; Task 18 `test_links_url_off_allowlist_refused`; Task 19 `test_book_redirect_refuses_other_host`).
2. Mixed currencies with FX down: an EUR Aviasales row and a USD plan with `FxService.rate` returning None: the row is left out of ranking and never ranked by raw amount; with every row dropped the block is absent and the tab is today's (Task 5 `test_unconvertible_offer_left_out`).
3. Same offer in several picks and cross-source duplicates: cheapest is also non-stop and best balance gives one row with three labels; an Aviasales row without times next to a Duffel offer with the same carrier stays as two rows (Task 5 `test_one_offer_three_labels`, `test_aviasales_without_times_not_merged`; Task 16 `test_duffel_and_aviasales_same_flight_merged`).
4. Shared budget exhausted or breaker open mid-scan: a flexible-dates scan that spends the hourly budget falls back to today's web scan for the remaining dates, and the plan built after it still gets the cached picks or today's tab, never an error (Task 3 `test_budget_spent_refuses_without_call`; Task 12 `test_scan_budget_spent_falls_back_to_web`).
5. Secrets leaking through errors: an httpx error, a 401 body echoing the token, or a validation error never puts the token or marker into a log record, an exception message or a cache key (Task 1 `test_secrets_not_in_repr_or_dump`; Task 4 `test_token_and_marker_never_logged`; Task 15 `test_duffel_token_never_logged`).

## File structure

Milestone 1
- Create `agent/app/tools/fares/__init__.py`, `base.py` (protocol, query/offer dataclasses, gate, JSON client), `aviasales.py`; `agent/app/services/fare_picks.py` (pure convert/dedupe/rank); `agent/app/services/fare_service.py` (eligibility, cache, deadline, orchestration of sources).
- Modify `agent/app/config.py`, `agent/app/main.py`, `agent/app/orchestration/orchestrator.py` (`Services`, `_ctx`), `agent/app/agents/base.py` (`AgentContext.fares`), `agent/app/agents/flights.py` (`build_deterministic` only), `agent/app/models/sections.py`, `agent/app/services/flight_figure.py`, `agent/app/services/flight_date_scan.py`, `agent/app/services/netguard.py` (one `content` keyword).
- Contracts: `contracts/openapi.yaml`, `contracts/examples/plan_result_1_17.json`.
- Web: `web/src/main/java/com/travelagent/web/contract/PlanResult.java`, `view/FlightView.java` (new `FareRow`), `security/LinkPolicy.java` (`aviasales.com` in `DEFAULT_COMMERCIAL`), `export/MarkdownExporter.java`, `templates/plan/flights.html`, `messages.properties`.
- Config files: `.env.example`, `docker-compose.yml` (agent environment only).
- Tests: `agent/tests/test_fares_config.py`, `test_contract_117.py`, `test_fares_base.py`, `test_fares_aviasales.py`, `test_fare_picks.py`, `test_fare_service.py`, `test_flights_fare_picks.py`, `test_budget_fare_picks.py`, `test_flight_scan_fares.py`; fixtures `agent/tests/fixtures/fares/aviasales_*.json`; web `FlightsFarePicksTemplateTest.java`, `MarkdownExporterTest.java` (extend), `ContractExamplesTest.java` (extend), `LinkPolicyTest.java` (extend).

Milestone 2
- Create `agent/app/tools/fares/duffel.py`, `agent/app/services/fare_links.py`; web `controller/FareBookController.java`, `contract/FareBookLink.java`.
- Modify `agent/app/api/routes.py`, `agent/app/jobs/store.py` (`Job.fare_offers`), `agent/app/models/status.py` or a new `agent/app/models/fares.py` (route schemas), `web/.../client/AgentServiceClient.java`, `config/AppProperties.java`, `security/RateLimitFilter.java`, `application.yml`.
- Tests: `test_fares_duffel.py`, `test_fare_links.py`, `test_routes_fare_link.py`, `test_contract_118.py`; fixtures `fixtures/fares/duffel_*.json`; web `FareBookControllerTest.java`.

---

# Milestone 1: Aviasales, picks, contract 1.17, web

### Task 1: Settings, secrets and env parity

**Files:**
- Modify: `agent/app/config.py` (new block after the flight scan block; `_empty_to_none` field list; new properties)
- Modify: `.env.example`, `docker-compose.yml` (agent `environment:` block, next to `FLIGHT_SCAN_*`)
- Test: `agent/tests/test_fares_config.py`

**Interfaces:**
- Produces: `Settings.fare_sources_enabled: bool = False`, `travelpayouts_token: SecretStr | None = None`, `travelpayouts_marker: str | None = Field(default=None, repr=False)`, `travelpayouts_base_url: str = "https://api.travelpayouts.com"`, `aviasales_book_base_url: str = "https://www.aviasales.com"`, `fare_max_requests_per_hour: int = 60`, `fare_breaker_ttl_s: int = 900`, `fare_cache_ttl_s: int = 3600`, `fare_timeout_s: float = 8.0`, `fare_deadline_s: float = 20.0`; property `aviasales_enabled -> bool` (flag on AND token set AND marker set).

- [ ] **Step 1: Write the failing tests** (copy `_settings` / env parity helpers from `tests/test_research_config.py`)

```python
def test_fare_defaults_off(settings):
    assert settings.fare_sources_enabled is False and settings.aviasales_enabled is False
    assert (settings.fare_max_requests_per_hour, settings.fare_breaker_ttl_s, settings.fare_cache_ttl_s) == (60, 900, 3600)
    assert (settings.fare_timeout_s, settings.fare_deadline_s) == (8.0, 20.0)

def test_aviasales_needs_flag_token_and_marker(settings):
    s = settings.model_copy(update={"fare_sources_enabled": True, "travelpayouts_token": SecretStr("tp-tok-123")})
    assert s.aviasales_enabled is False
    assert s.model_copy(update={"travelpayouts_marker": "777"}).aviasales_enabled is True

def test_empty_token_is_none():
    assert _settings(travelpayouts_token="").travelpayouts_token is None

def test_secrets_not_in_repr_or_dump():
    s = _settings(travelpayouts_token="tp-tok-123", travelpayouts_marker="mk-456")
    assert "tp-tok-123" not in repr(s) and "mk-456" not in repr(s)
    assert "tp-tok-123" not in str(s.model_dump())

@pytest.mark.parametrize(("field", "bad"), [("fare_max_requests_per_hour", 0), ("fare_max_requests_per_hour", 301),
    ("fare_breaker_ttl_s", 59), ("fare_cache_ttl_s", 21601), ("fare_timeout_s", 21), ("fare_deadline_s", 4)])
def test_fare_bounds(field, bad):
    with pytest.raises(ValidationError):
        _settings(**{field: bad})

def test_base_url_must_be_the_provider_host():
    with pytest.raises(ValidationError):
        _settings(travelpayouts_base_url="https://api.travelpayouts.com.evil.example")

def test_fare_compose_and_env_parity():
    # FARE_SOURCES_ENABLED=false and the five FARE_* defaults appear in .env.example and docker-compose.yml with the
    # same default; TRAVELPAYOUTS_TOKEN and TRAVELPAYOUTS_MARKER appear empty (`${TRAVELPAYOUTS_TOKEN:-}`).
```

- [ ] **Step 2: Run to verify they fail**

Run: Python file command with `tests/test_fares_config.py`. Expected: FAIL, `AttributeError: 'Settings' object has no attribute 'fare_sources_enabled'`.

- [ ] **Step 3: Implement the fields, bounds (`Field(ge=, le=)`), the `aviasales_enabled` property, the host validator** (`urlsplit(...).hostname == "api.travelpayouts.com"` and scheme `https`; same for `aviasales_book_base_url` with `www.aviasales.com`), add `travelpayouts_token` to `_empty_to_none`; add the env lines with a one-line comment each (`# off by default; contract 1.17; deploy the agent before the web`).

- [ ] **Step 4: Run to verify they pass.** Expected: 8 passed. Also run `tests/test_research_config.py` (parity tests still green).

- [ ] **Step 5: Commit**

```bash
git add agent/app/config.py agent/tests/test_fares_config.py .env.example docker-compose.yml
git commit -m "feat(fares): settings and env for fare sources (off by default)"
```

### Task 2: Contract 1.17 on both sides

**Files:**
- Modify: `agent/app/models/sections.py` (enums near `FlightLabel`; models before `FlightSection`; two fields on `FlightSection`)
- Modify: `contracts/openapi.yaml` (`info.version: "1.17"`, new schemas, `FlightSection` properties, the `contract_version` description gets a 1.17 sentence)
- Create: `contracts/examples/plan_result_1_17.json` (copy of `plan_result_1_16.json` plus `flights.fare_picks` with three Aviasales picks for BEY to BER, one carrying `labels: ["BEST_BALANCE","NON_STOP"]`, and `flights.fare_search`)
- Modify: `web/src/main/java/com/travelagent/web/contract/PlanResult.java` (records; two components appended to `FlightSection` after `airportComparison`)
- Modify: every test asserting `version: "1.16"` (`test_contract_13.py`, `_110`, `_114`, `_115`, `_116`, `_c9`, `_c10`) to `"1.17"`
- Test: `agent/tests/test_contract_117.py`; `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java` (extend)

**Interfaces:**
- Produces (Python, all fields server-only via `json_schema_extra=SERVER_ONLY`, `_Lenient` base):
  - `class FareSource(StrEnum): DUFFEL_LIVE, AVIASALES_CACHED`
  - `class FarePickLabel(StrEnum): BEST_BALANCE, CHEAPEST, NON_STOP`
  - `class FareSkipReason(StrEnum): NOT_CONFIGURED, NOT_LIVE, NOT_EXACT_DATES, OPEN_JAW, NO_AIRPORT, PARTY_HAS_MINORS, BUDGET_SPENT, BREAKER_OPEN, TIMEOUT, ERROR, NO_RESULT, NOT_CONVERTIBLE`
  - `class FareLeg(_Lenient)`: `from_iata: str`, `to_iata: str`, `depart_at_local: str | None`, `arrive_at_local: str | None`, `stops: int | None (ge=0, le=5)`, `via_iata: list[str] (cap 4)`, `carriers: list[str] (IATA2, cap 4)`, `carrier_names: list[Short] (cap 4)`, `flight_numbers: list[Short] (cap 6)`, `duration_minutes: int | None`
  - `class FarePick(_Lenient)`: `id: str` (`fp_1`..), `labels: list[FarePickLabel]`, `source: FareSource`, `price_basis: PriceBasis`, `price_per_person: Money`, `price_total: Money | None`, `price_converted: Money | None` (per person, plan currency), `outbound: FareLeg`, `inbound: FareLeg | None`, `checked_bags_included: int | None`, `cabin_bag_included: bool | None`, `seen_at: dt.datetime | None`, `expires_at: dt.datetime | None`, `book_link: Link | None`, `book_via_agent: bool = False`
  - `class FareSkip(_Lenient)`: `source: FareSource`, `reason: FareSkipReason`
  - `class FareSearch(_Lenient)`: `asked: list[FareSource]`, `answered: list[FareSource]`, `skipped: list[FareSkip] (cap 4)`, `generated_at: dt.datetime | None`
  - `FlightSection.fare_picks: Annotated[list[FarePick], BeforeValidator(_cap(3))] = []`, `FlightSection.fare_search: FareSearch | None = None`
- Produces (Java, `PlanResult` nested records, same order, camelCase): `FareLeg`, `FarePick`, `FareSkip`, `FareSearch`; enums as `String`.

- [ ] **Step 1: Write the failing tests** (style of `test_contract_116.py`; `_schema_block` copied)

```python
def test_openapi_version_117_and_schemas():
    assert 'version: "1.17"' in SPEC
    for name in ("FarePick", "FareLeg", "FareSearch", "FareSkip"):
        assert "1.17, server-only" in _schema_block(name)
    fs = _schema_block("FlightSection")
    assert "fare_picks: { type: array, maxItems: 3" in fs and "fare_search:" in fs
    assert "AVIASALES_CACHED" in SPEC and "BEST_BALANCE" in SPEC and "PARTY_HAS_MINORS" in SPEC

def test_example_117_parses_with_picks():
    r = PlanResult.model_validate(load_example("plan_result_1_17.json"))
    picks = r.flights.fare_picks
    assert len(picks) == 3 and picks[0].labels == [FarePickLabel.BEST_BALANCE, FarePickLabel.NON_STOP]
    assert all(p.source == FareSource.AVIASALES_CACHED and p.price_basis == PriceBasis.OBSERVED_UNVERIFIED for p in picks)
    assert all(p.book_link and p.book_link.url.startswith("https://www.aviasales.com/") for p in picks)
    assert r.flights.fare_search.answered == [FareSource.AVIASALES_CACHED]

def test_fare_picks_capped_at_three():
    s = FlightSection.model_validate({"fare_picks": [_pick(i) for i in range(5)]})
    assert [p.id for p in s.fare_picks] == ["fp_0", "fp_1", "fp_2"]

def test_fare_fields_hidden_from_llm_schema():
    schema = json.dumps(tool_schema(FlightSection))  # app.llm.schema helper used by test_contract_c10.py
    assert "fare_picks" not in schema and "fare_search" not in schema

def test_old_examples_still_parse():
    for n in ("plan_result_1_16.json", "plan_result_1_12.json"):
        assert PlanResult.model_validate(load_example(n)).flights.fare_picks == []
```

Java (`ContractExamplesTest`): `plan_result_1_17_parses_fare_picks()` asserts `flights().farePicks().size() == 3`, `get(0).labels()` equals `List.of("BEST_BALANCE","NON_STOP")`, `get(0).outbound().fromIata()` equals `"BEY"`; and `plan_result_1_16_has_no_fare_picks()` asserts `farePicks()` is null or empty.

- [ ] **Step 2: Run both to verify they fail.** Expected: Python FAIL on `version: "1.17"` and `ImportError: FarePickLabel`; Java FAIL to compile (`farePicks()` undefined).
- [ ] **Step 3: Implement models, openapi schemas (each `description: "1.17, server-only. ..."`), example, Java records; bump the version pins in the seven older tests.**
- [ ] **Step 4: Run** `tests/test_contract_117.py`, all `tests/test_contract*.py`, and `caffeinate -i make test-java`. Expected: all pass.
- [ ] **Step 5: Commit**

```bash
git add agent/app/models/sections.py contracts/ web/src/main/java/com/travelagent/web/contract/PlanResult.java \
  web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java agent/tests/test_contract*.py
git commit -m "feat(contract): 1.17 fare picks and fare search (additive, server-only)"
```

### Task 3: Fare-source interface, gate (budget and breaker) and host-pinned JSON client

**Files:**
- Create: `agent/app/tools/fares/__init__.py`, `agent/app/tools/fares/base.py`
- Modify: `agent/app/services/netguard.py` (`safe_request` gets `content: bytes | None = None`, passed to `client.stream`)
- Test: `agent/tests/test_fares_base.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class FareQuery`: `origin: str`, `dest: str`, `depart: date`, `ret: date | None`, `adults: int`, `child_ages: tuple[int, ...] = ()`, `infants: int = 0`, `cabin: str = "ECONOMY"`, `currency: str = "USD"`. Method `cache_key(self, source: FareSource) -> str` (sha256 of the fields joined by `|`; no secret, no marker).
  - `@dataclass(frozen=True) class FareOffer` (internal, not a contract model): `source: FareSource`, `price_per_person: Money`, `price_total: Money | None`, `outbound: FareLeg`, `inbound: FareLeg | None`, `checked_bags: int | None`, `cabin_bag: bool | None`, `seen_at: datetime | None`, `expires_at: datetime | None`, `book_url: str | None`, `offer_ref: str | None` (Duffel offer id; never serialised to the result).
  - `class FareSourceClient(Protocol)`: `source: FareSource`; `async def search(self, q: FareQuery) -> list[FareOffer]`.
  - `class FareUnavailable(Exception)` with `reason: FareSkipReason` (message is the reason value only).
  - `class FareGate`: `__init__(self, max_per_hour: int, breaker_ttl_s: float, clock: Callable[[], float] = time.monotonic)`; `def acquire(self, source: FareSource) -> FareSkipReason | None` (None = allowed and counted; `BREAKER_OPEN` or `BUDGET_SPENT` otherwise; sliding 3600 s window); `def trip(self, source: FareSource) -> None`; `def remaining(self, source: FareSource) -> int`. Uses `politeness.CircuitBreaker` keyed by the source value. One process-wide instance via `shared_fare_gate(settings) -> FareGate`.
  - `async def fare_json(http: httpx.AsyncClient, method: str, url: str, *, allowed_hosts: frozenset[str], headers: dict[str, str], body: dict | None, timeout: float) -> tuple[int, dict]`: `safe_request(..., max_redirects=0, allowed_content_types={"application/json"}, max_bytes=1_000_000, url_check=<exact host in allowed_hosts and https>)`; raises `FareUnavailable(ERROR)` on any `netguard` exception or non-JSON body; returns status and the decoded dict.

- [ ] **Step 1: Write the failing tests**

```python
def test_gate_counts_and_refuses_when_spent():
    t = [0.0]; g = FareGate(max_per_hour=2, breaker_ttl_s=900, clock=lambda: t[0])
    assert g.acquire(FareSource.AVIASALES_CACHED) is None and g.acquire(FareSource.AVIASALES_CACHED) is None
    assert g.acquire(FareSource.AVIASALES_CACHED) == FareSkipReason.BUDGET_SPENT
    t[0] = 3601.0
    assert g.acquire(FareSource.AVIASALES_CACHED) is None

def test_budget_spent_refuses_without_call(respx_mock):  # gate refusal happens before any HTTP route is hit
def test_breaker_open_then_closes_after_ttl():  # trip at t=0 -> BREAKER_OPEN at t=899, None at t=900
def test_sources_have_separate_budgets():       # spending AVIASALES leaves DUFFEL_LIVE.remaining == 2

async def test_fare_json_refuses_other_host(monkeypatch):
    with pytest.raises(FareUnavailable) as e:
        await fare_json(httpx.AsyncClient(), "GET", "https://evil.example/x", allowed_hosts=frozenset({"api.travelpayouts.com"}),
                        headers={}, body=None, timeout=1)
    assert e.value.reason == FareSkipReason.ERROR

async def test_fare_json_does_not_follow_redirect(monkeypatch, respx_mock):  # 302 to another host -> FareUnavailable(ERROR)
async def test_fare_json_posts_json_body(monkeypatch, respx_mock):          # request.content == b'{"data":{"a":1}}'
async def test_fare_json_private_ip_blocked(monkeypatch):                   # resolve_host -> ["10.0.0.5"] -> FareUnavailable

def test_cache_key_has_no_secret_and_differs_by_source():
    q = FareQuery("BEY", "BER", date(2027, 5, 12), date(2027, 5, 22), 2)
    assert q.cache_key(FareSource.AVIASALES_CACHED) != q.cache_key(FareSource.DUFFEL_LIVE) and len(q.cache_key(FareSource.DUFFEL_LIVE)) == 64
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: app.tools.fares`).
- [ ] **Step 3: Implement `base.py` and the `content` keyword in `safe_request`** (default None keeps every existing caller unchanged).
- [ ] **Step 4: Run** `tests/test_fares_base.py`, `tests/test_web.py`, `tests/test_link_checker.py`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(fares): source protocol, hourly gate with breaker, host-pinned JSON client"`

### Task 4: Aviasales provider

**Files:**
- Create: `agent/app/tools/fares/aviasales.py`
- Create: `agent/tests/fixtures/fares/aviasales_bey_ber_any.json`, `aviasales_bey_ber_direct.json`, `aviasales_empty.json`, `aviasales_eur.json`, `aviasales_bad_links.json` (shape per "Pinned provider facts"; prices in USD; `link` values like `/search/BEY1205BER22051?t=...`)
- Test: `agent/tests/test_fares_aviasales.py`

**Interfaces:**
- Consumes: `FareQuery`, `FareOffer`, `FareSourceClient`, `FareGate`, `fare_json` (Task 3); `Settings` (Task 1); `flight_data.get_airline(code)` for names.
- Produces: `class AviasalesClient` implementing `FareSourceClient` with `source = FareSource.AVIASALES_CACHED`; `__init__(self, http: httpx.AsyncClient, settings: Settings, gate: FareGate)`; `async def search(self, q: FareQuery) -> list[FareOffer]` (2 requests: `direct=false` and `direct=true`, each through `gate.acquire`); `async def day_prices(self, origin: str, dest: str, month: str, length_days: int, currency: str) -> dict[date, FareOffer]` (one `grouped_prices` request, `group_by=departure_at`, `min_trip_duration=max_trip_duration=length_days`; used by Task 12); `def book_url(self, link: str | None) -> str | None`; `def parse_prices(body: dict, q: FareQuery, *, base: str) -> list[FareOffer]` (module-level, pure).
- Request params (both calls): `origin`, `destination`, `departure_at=YYYY-MM-DD`, `return_at=YYYY-MM-DD`, `one_way=false`, `direct`, `currency=<plan currency lower-case>`, `sorting=price`, `limit=10`, `page=1`; header `X-Access-Token`. Never the `token` query param.
- Mapping: `price` is per adult; `price_total = price * adults`; `transfers`/`return_transfers` -> `stops`; `airline` -> `carriers=[code]`, `carrier_names=[table name or code]`; `flight_number` -> `flight_numbers=[f"{airline}{flight_number}"]`; `departure_at`/`return_at` -> `depart_at_local` only when the string carries a time (else None); `arrive_at_local`, `via_iata`, bags = None ("not stated"); `seen_at` from a stated found-at field only (VERIFY), else None.
- `book_url(link)`: accept only a path matching `^/[A-Za-z0-9/_\-]+(\?[A-Za-z0-9=&%_.\-]*)?$` (no `//`, `\`, `@`, `:`); build `base + path`, add `marker=<marker>` with `urllib.parse` (replace an existing `marker`); final `urlsplit(...).hostname` must equal `www.aviasales.com`, else None.

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_prices_maps_fixture():
    offers = parse_prices(load_fixture("aviasales_bey_ber_any.json"), Q, base="https://www.aviasales.com")
    o = offers[0]
    assert o.source == FareSource.AVIASALES_CACHED and o.price_per_person == Money(amount=Decimal("412"), currency="USD")
    assert o.price_total == Money(amount=Decimal("824"), currency="USD")  # Q has adults=2
    assert o.outbound.stops == 1 and o.outbound.carriers == ["TK"] and o.outbound.carrier_names == ["Turkish Airlines"]
    assert o.outbound.arrive_at_local is None and o.outbound.via_iata == [] and o.checked_bags is None

def test_unknown_carrier_shows_code(): ...  # airline "ZZ" -> carrier_names == ["ZZ"]

async def test_search_sends_only_allowed_params(monkeypatch, respx_mock):
    # two calls recorded; params of each == {"origin","destination","departure_at","return_at","one_way","direct",
    # "currency","sorting","limit","page"}; direct values {"false","true"}; header X-Access-Token == token;
    # "token" not in any query string; currency == "usd"

def test_book_link_rejects_offsite_paths():
    c = _client(marker="777")
    for bad in ("//evil.example/x", "https://evil.example/", "/\\evil.example", "/a@evil.example", "", None, "/a:b"):
        assert c.book_url(bad) is None
    assert c.book_url("/search/BEY1205BER22051?t=ab") == "https://www.aviasales.com/search/BEY1205BER22051?t=ab&marker=777"

async def test_429_trips_breaker_and_raises(monkeypatch, respx_mock):  # FareUnavailable(BREAKER_OPEN); gate.acquire -> BREAKER_OPEN
async def test_500_and_timeout_raise_error(monkeypatch, respx_mock):   # FareUnavailable(ERROR) and breaker tripped
async def test_success_false_or_empty_returns_empty(monkeypatch, respx_mock):  # [] for aviasales_empty.json

async def test_token_and_marker_never_logged(monkeypatch, respx_mock, caplog):
    # 401 whose body echoes the token; then httpx.ConnectError
    assert "tp-tok-123" not in caplog.text and "777" not in caplog.text
    assert all(set(r.__dict__) & {"token", "marker", "url"} == set() for r in caplog.records)

async def test_day_prices_maps_grouped_fixture(monkeypatch, respx_mock):  # {date(2027,3,1): offer(USD 380, stops 1), ...}
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: app.tools.fares.aviasales`).
- [ ] **Step 3: Implement `aviasales.py`.** Log one line per call: `fare_source` with `source`, `status`, `items_kept`, `seconds`.
- [ ] **Step 4: Run, expect PASS** (11 tests).
- [ ] **Step 5: Commit** `git commit -m "feat(fares): Aviasales Data API client against recorded fixtures"`

### Task 5: Merge, dedupe and rank into picks

**Files:**
- Create: `agent/app/services/fare_picks.py`
- Test: `agent/tests/test_fare_picks.py`

**Interfaces:**
- Consumes: `FareOffer` (Task 3); `FarePick`, `FarePickLabel`, `FareSource` (Task 2); `FxService.rate(from, to) -> FxRate | None`.
- Produces:
  - `async def convert_offers(offers: list[FareOffer], currency: str, fx: FxService | None) -> tuple[list[tuple[FareOffer, Decimal]], int]` (pairs of offer and per-person amount in `currency`, rounded to 2 places; second value = dropped count).
  - `def dedupe_key(o: FareOffer) -> tuple | None`: `(carriers of outbound, outbound depart_at_local, inbound depart_at_local)` when both times are stated, else None (never merged).
  - `def build_fare_picks(priced: list[tuple[FareOffer, Decimal]], currency: str) -> list[FarePick]`.
- Rules (spec "Goals"): Best balance = lowest converted price among offers with `max(outbound.stops, inbound.stops) <= 1`; if none, lowest price among offers with the fewest stops. Cheapest = lowest price, any stops. Non-stop = lowest among offers with both legs `stops == 0`; absent when none. Unknown stops count as "not at most 1" and never as non-stop. Ties: `DUFFEL_LIVE` before `AVIASALES_CACHED`, then earlier outbound time, then input order. Duplicates (same `dedupe_key`): keep the `DUFFEL_LIVE` one, else the cheaper. Same offer in several picks gives one row with labels in the order BEST_BALANCE, CHEAPEST, NON_STOP. Row order: Best balance row first, then Cheapest, then Non-stop. Ids `fp_1`.. in row order. `price_basis`: `QUOTED` for `DUFFEL_LIVE`, `OBSERVED_UNVERIFIED` for `AVIASALES_CACHED`. `price_converted` set only when the source currency differs.

- [ ] **Step 1: Write the failing tests**

```python
def test_three_distinct_picks():
    rows = build_fare_picks([(off(500, 1), D(500)), (off(380, 2), D(380)), (off(610, 0), D(610))], "USD")
    assert [(r.id, r.labels) for r in rows] == [("fp_1", [BEST_BALANCE]), ("fp_2", [CHEAPEST]), ("fp_3", [NON_STOP])]
    assert [r.price_per_person.amount for r in rows] == [Decimal(500), Decimal(380), Decimal(610)]

def test_one_offer_three_labels():
    rows = build_fare_picks([(off(300, 0), D(300)), (off(450, 1), D(450))], "USD")
    assert len(rows) == 1 and rows[0].labels == [BEST_BALANCE, CHEAPEST, NON_STOP]

def test_best_balance_falls_back_to_fewest_stops():  # only 2- and 3-stop offers -> BEST_BALANCE is the cheapest 2-stop
def test_no_nonstop_row_when_none():                 # labels never contain NON_STOP
def test_unknown_stops_never_nonstop_or_best():      # stops None offer at 200 -> only CHEAPEST
def test_aviasales_without_times_not_merged():       # same carrier, no times, two sources -> two rows kept
def test_duplicate_keeps_duffel():                   # same key, Duffel 420 vs Aviasales 400 -> the Duffel one survives
def test_rank_ignores_everything_but_price_stops_times():
    # FareOffer has no commission field; assert build_fare_picks signature has exactly (priced, currency)

async def test_unconvertible_offer_left_out():
    fx = FakeFx({("EUR", "USD"): None})
    priced, dropped = await convert_offers([off(300, 0, ccy="EUR"), off(500, 1)], "USD", fx)
    assert dropped == 1 and [p[1] for p in priced] == [Decimal("500.00")]

async def test_converted_amount_and_original_kept():  # EUR 400 at 1.10 -> price_converted USD 440.00, price_per_person EUR 400
def test_empty_input_gives_no_rows():                 # build_fare_picks([], "USD") == []
```

- [ ] **Step 2: Run, expect FAIL** (module missing).
- [ ] **Step 3: Implement `fare_picks.py`** (pure apart from the awaited FX call; no logging).
- [ ] **Step 4: Run, expect PASS** (11 tests).
- [ ] **Step 5: Commit** `git commit -m "feat(fares): deterministic merge, dedupe and three picks"`

### Task 6: Fare service: eligibility, cache, deadline, fallback

**Files:**
- Create: `agent/app/services/fare_service.py`
- Test: `agent/tests/test_fare_service.py`

**Interfaces:**
- Consumes: Tasks 3 to 5; `ResultCache.register/get/put`; `PlanRequest`, `TripBrief`.
- Produces:
  - `FARES_CACHE = "FARES"`; cached value model `class CachedOffers(BaseModel): offers: list[dict]` (FareOffer as dicts; `offer_ref` excluded for Duffel, so a cached Duffel offer is never bookable and is re-searched; Duffel results are never cached, Task 16).
  - `def fare_query(req: PlanRequest, brief: TripBrief) -> FareQuery | tuple[None, FareSkipReason]`: `NOT_EXACT_DATES` unless `req.dates.mode == DatesMode.EXACT`; `OPEN_JAW` when `flight_search_params(req, brief).trip_type == OPEN_JAW`; `NO_AIRPORT` when origin/destination is not IATA; party counts from `brief.party` (adults, `children_ages`, infants); cabin from `req.preferences.flights.cabin_class`; currency `req.budget.currency`.
  - `@dataclass class FareOutcome`: `picks: list[FarePick]`, `search: FareSearch`, `offer_refs: dict[str, str]` (pick id -> Duffel offer id), `urls: list[str]` (book URLs for provenance).
  - `class FareService`: `__init__(self, clients: Sequence[FareSourceClient], *, settings: Settings, fx: FxService | None, cache: ResultCache | None, clock=time.monotonic)`; `async def picks_for(self, req: PlanRequest, brief: TripBrief) -> FareOutcome | None` (None when no client is configured or the query is not eligible; the caller then leaves the section untouched); clients run concurrently under `asyncio.wait_for(..., settings.fare_deadline_s)`; one failing client records its `FareSkip` and the others still answer; Aviasales is skipped with `PARTY_HAS_MINORS` when `child_ages` or `infants`; every exception other than `CancelledError` becomes `ERROR`; result with no offers sets `NO_RESULT`.
  - `def build_fare_service(http, settings, fx, cache) -> FareService | None` (None unless `settings.fare_sources_enabled` and at least one source is enabled; milestone 1 wires only `AviasalesClient`).
  - Log one line `fare_picks` with `status` (`PICKED`/`NONE`/`SKIPPED`), `items_kept`, `items_dropped`, `seconds`, `requests`, `cached`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_flexible_dates_not_eligible():           # fare_query(flex_req) == (None, NOT_EXACT_DATES); service returns None, no client called
async def test_open_jaw_not_eligible():                 # OPEN_JAW, no call
async def test_minors_skip_aviasales():
    out = await svc([FakeClient(AVIASALES, offers=[off(400, 1)])]).picks_for(req_with_child(age=8), brief)
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AVIASALES, reason=PARTY_HAS_MINORS)]
async def test_one_source_fails_other_answers():        # Duffel fake raises -> skipped ERROR; Aviasales picks present; answered == [AVIASALES]
async def test_deadline_gives_timeout_and_no_picks():   # fake sleeps 30 s, fare_deadline_s=5 with fake clock -> TIMEOUT
async def test_second_call_served_from_cache():         # two picks_for calls -> FakeClient.calls == 1, log cached=True
async def test_cache_key_has_no_marker_or_token(): ...  # every key stored in ResultCache FARES lacks "tp-tok-123" and "777"
async def test_cancellation_propagates():               # CancelledError from a client is re-raised
async def test_no_pii_in_logs(caplog):                  # MARKER_NAME from notes, "BEY", "BER", "412" absent from caplog.text
def test_build_service_none_when_flag_off(settings):    # build_fare_service(..., settings) is None
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement `fare_service.py`.**
- [ ] **Step 4: Run, expect PASS** (10 tests).
- [ ] **Step 5: Commit** `git commit -m "feat(fares): fare service with eligibility, cache, deadline and per-source fallback"`

### Task 7: Wire into the Flights section (both orchestrators)

**Files:**
- Modify: `agent/app/main.py` (build `FareService` in `lifespan`, pass to `Services`), `agent/app/orchestration/orchestrator.py` (`Services.fares: FareService | None = None`; `_ctx` passes it), `agent/app/agents/base.py` (`AgentContext.fares: Any | None = None`), `agent/app/agents/flights.py` (`build_deterministic` only), `agent/app/jobs/store.py` (`Job.fare_offers: dict[str, str] = field(default_factory=dict)`, in memory only, used in milestone 2)
- Test: `agent/tests/test_flights_fare_picks.py`

**Interfaces:**
- Consumes: `FareService.picks_for` (Task 6).
- Produces: `FlightAgent.build_deterministic(...)` sets `section.fare_picks`, `section.fare_search` after `_finish` and before `process_links`; every `book_link` is built with `link_policy.make_link(url, "Book", LinkKind.BOOKING, official)` and its URL is added with `trace.add_url` so `process_links` keeps it; `SpecialistResult` gains `fare_offer_refs: dict[str, str] = field(default_factory=dict)` that the orchestrator copies into `job.fare_offers`. A `picks_for` exception is caught (`fare_picks_failed` log, `reason` only) and the section stays exactly as today. Progress line reuses `"Researching flight prices"` (no new status string).

- [ ] **Step 1: Write the failing tests** (reuse `make_env` / `FakeLLM` from `test_orchestrator_hybrid.py`, and a `FakeFares` returning a fixed `FareOutcome`)

```python
async def test_picks_added_above_unchanged_options():
    base = await build(fares=None); withp = await build(fares=FakeFares(three_picks()))
    assert withp.fare_picks and [o.model_dump() for o in withp.options] == [o.model_dump() for o in base.options]
    assert withp.picks == base.picks and withp.picks_summary == base.picks_summary

async def test_no_fare_service_section_identical():
    a, b = await build(fares=None), await build(fares=FakeFares(None))
    assert a.model_dump(exclude={"research"}) == b.model_dump(exclude={"research"}) and a.fare_picks == [] and a.fare_search is None

async def test_book_link_survives_provenance():   # fare_picks[0].book_link.url startswith "https://www.aviasales.com/" and kind == BOOKING
async def test_offsite_book_url_dropped():        # FakeFares returns book_url "https://evil.example/x" -> book_link is None, link_dropped logged
async def test_fares_exception_keeps_today():     # FakeFares raises -> fare_picks == [], section equals base
@pytest.mark.parametrize("orch", ["classic", "graph"])
async def test_both_orchestrators_carry_picks(orch):  # PlanResult.flights.fare_picks has 3 rows on both
async def test_offer_refs_kept_on_job_not_in_result(): # job.fare_offers == {"fp_1": "off_123"}; "off_123" not in result JSON
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement the wiring.**
- [ ] **Step 4: Run** the new file plus `tests/test_flights_agent_hybrid.py`, `tests/test_orchestrator_hybrid.py` and the five cycle snapshot tests (`pytest -q -k snapshot`). Expected: all pass, snapshots unchanged.
- [ ] **Step 5: Commit** `git commit -m "feat(fares): fare picks on the Flights section in the hybrid pipeline"`

### Task 8: Budget and lean plan read the picks (no new basis)

**Files:**
- Modify: `agent/app/services/flight_figure.py`
- Test: `agent/tests/test_budget_fare_picks.py`

**Interfaces:**
- Produces: `def fare_pick_option(flights: FlightSection, label: FarePickLabel) -> FlightOption | None` (transient option, id `"fp"`, `price_figure = price_converted or price_per_person` (per person), `price_scope=PER_PERSON` as the observed figures use, `figure_basis = QUOTED` for `DUFFEL_LIVE` else `OBSERVED`, `price_basis` copied, `stops`, `carriers`); `pick_flight_option` returns `fare_pick_option(f, BEST_BALANCE)` first when present; `pick_cheapest_option` returns `fare_pick_option(f, CHEAPEST)` first when present. A pick in a currency other than the plan currency without `price_converted` is not used (returns None).

- [ ] **Step 1: Write the failing tests**

```python
def test_best_balance_feeds_budget_as_observed():
    f = section_with(options=[web_option(figure=520)], picks=[pick(BEST_BALANCE, 480, AVIASALES)])
    o = pick_flight_option(f)
    assert flight_figure(o) == (Decimal("480"), "USD") and o.figure_basis == FigureBasis.OBSERVED and o.price_basis == PriceBasis.OBSERVED_UNVERIFIED

def test_duffel_live_best_balance_is_quoted(): ...       # figure_basis QUOTED, price_basis QUOTED
def test_lean_uses_cheapest_pick(): ...                  # pick_cheapest_option -> 380 pick
def test_no_picks_budget_unchanged():                    # identical result to today's pick_flight_option on plan_result_1_16 flights
def test_budget_lines_from_picks_end_to_end():           # services.budget with a section carrying picks: flight line amount == 480 * 2 payers, basis text unchanged ("observed")
def test_other_currency_pick_without_conversion_ignored(): # EUR pick, plan USD, no price_converted -> falls back to the web option
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file plus `tests/test_budget*.py`, `tests/test_lean*.py`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(fares): budget and lean plan read the Best balance and Cheapest picks"`

### Task 9: Web Flights tab block

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/view/FlightView.java` (new `FareRow`, `FareLegView` records, `fareRows()`, `showFares()`), `security/LinkPolicy.java` (`"aviasales.com"` in `DEFAULT_COMMERCIAL`), `templates/plan/flights.html` (new block above `flight-picks`, reusing the `card section-card` markup), `messages.properties`
- Test: `web/src/test/java/com/travelagent/web/view/FlightsFarePicksTemplateTest.java`; extend `security/LinkPolicyTest.java`; fixture `web/src/test/resources/fixtures/plan-result-fare-picks.json` (copy of `contracts/examples/plan_result_1_17.json`)

**Interfaces:**
- Consumes: `PlanResult.FarePick` (Task 2), `LinkHelper.view(Link)`.
- Produces: `public record FareRow(String id, List<String> labelKeys, String sourceKey, String price, String priceConverted, FareLegView out, FareLegView back, String bags, String freshnessKey, Long freshnessHours, LinkView book, boolean bookViaAgent)`; `public record FareLegView(String route, String depart, String arrive, String stops, String via, String carriers)` (each value is a formatted string or null for "not stated"); `FlightView.fareRows(): List<FareRow>`; `showFares(): boolean`.
- Message keys (exact English copy):
  - `fares.title=Flight picks`
  - `fares.label.BEST_BALANCE=Best balance` / `fares.label.CHEAPEST=Cheapest` / `fares.label.NON_STOP=Non-stop`
  - `fares.source.AVIASALES_CACHED=Aviasales (cached price)` / `fares.source.DUFFEL_LIVE=Duffel (checked live)`
  - `fares.fresh.live=Checked live` / `fares.fresh.hours=Seen {0} hours ago, may have changed` / `fares.fresh.unknown=Cached price, may have changed`
  - `fares.not_stated=not stated`
  - `fares.per_person={0} per person`
  - `fares.book=Book`
  - `fares.commission=We may earn a commission when you book through these links. It never changes which flights we show or their order.`
  - `fares.explain=Best balance is the lowest price with at most one stop. Prices are what the source states; check them on the booking page.`

- [ ] **Step 1: Write the failing tests** (style of `FlightsTemplateTest`)

```java
@Test void picks_block_renders_three_rows_above_options() {
    String tab = flightsTab(render(fixture("plan-result-fare-picks.json"), "10.60.0.41"));
    assertTrue(tab.indexOf("fare-picks") < tab.indexOf("flight-picks"));
    assertEquals(3, count(tab, "class=\"card section-card fare-pick\""));
    assertTrue(tab.contains("Best balance") && tab.contains("Non-stop") && tab.contains("Aviasales (cached price)"));
    assertTrue(tab.contains("Cached price, may have changed") && tab.contains("We may earn a commission"));
    assertFalse(tab.toLowerCase().contains("best price") || tab.toLowerCase().contains("cheapest on the market"));
}
@Test void not_stated_fields_say_so() { /* arrival time, via and bags -> "not stated" 3 times per Aviasales row */ }
@Test void book_link_is_https_aviasales_with_rel_noopener() { /* href starts "https://www.aviasales.com/", rel="noopener noreferrer nofollow", target="_blank" */ }
@Test void no_picks_tab_unchanged() { /* render plan_result_1_16 -> no "fare-picks", HTML equals the existing UiSnapshotTest flights snapshot */ }
@Test void provider_values_are_escaped() { /* carrier name "<script>" in fixture -> "&lt;script&gt;" */ }
@Test void book_link_off_allowlist_not_rendered() { /* book_link url https://evil.example -> no Book anchor for that row */ }
```

`LinkPolicyTest.aviasales_is_commercial()`: `classify("www.aviasales.com") == COMMERCIAL`, `classify("aviasales.com.evil.example") == UNKNOWN`.

For the last test: `FlightView` renders the Book anchor only when `LinkView.host()` equals `www.aviasales.com` or (milestone 2) an allowlisted Duffel host, i.e. Book needs a host match, not just a valid URL.

- [ ] **Step 2: Run** `caffeinate -i make test-java`. Expected: FAIL to compile (`fareRows()` undefined).
- [ ] **Step 3: Implement the view, template block (`th:if="${v.showFares()}"`, `th:text` everywhere, `#{fares.*}` messages) and message keys.**
- [ ] **Step 4: Run** `caffeinate -i make test-java`. Expected: all pass (MarkupSafetyTest, UiSnapshotTest, SecurityHeadersTest unchanged).
- [ ] **Step 5: Commit** `git commit -m "feat(web): flight picks block with affiliate Book links on the Flights tab"`

### Task 10: Print view and Markdown export

**Files:**
- Modify: `templates/plan/flights.html` (Book anchor wrapped in `th:unless="${printView or pdf}"`), `export/MarkdownExporter.java` (`flights()` gets a "Flight picks" sub-block before the existing picks)
- Test: extend `web/src/test/java/com/travelagent/web/export/MarkdownExporterTest.java` and `controller/ExportControllerTest.java`

**Interfaces:**
- Consumes: `FlightView.fareRows()` (Task 9).
- Produces: Markdown lines, exact format:
  - `### Flight picks`
  - `- **Best balance, Non-stop**: USD 412 per person, Turkish Airlines, BEY to BER, 1 stop, depart 2027-05-12 08:35, arrive not stated. Aviasales (cached price). Cached price, may have changed.`
  - after the rows: the `fares.commission` line. No URL, no "Book".

- [ ] **Step 1: Write the failing tests**: `markdown_lists_picks_without_links()` asserts the line above appears verbatim, `!md.contains("aviasales.com")`, `!md.contains("Book")`; `print_view_has_picks_but_no_book_link()` asserts the print HTML contains `Best balance` and no `href="https://www.aviasales.com`; `markdown_without_picks_unchanged()` compares to the current golden output for `plan_result_1_16.json`.
- [ ] **Step 2: Run** `caffeinate -i make test-java`. Expected: FAIL (no "Flight picks").
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `caffeinate -i make test-java`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(web): flight picks in print and Markdown, no Book links in exports"`

### Task 11: End-to-end fallback and full-suite check for milestone 1 core

**Files:**
- Test: extend `agent/tests/test_flights_fare_picks.py`

- [ ] **Step 1: Write the failing tests**

```python
async def test_e2e_aviasales_fixture_bey_ber(monkeypatch, respx_mock):
    # real AviasalesClient + FareService (FARE_SOURCES_ENABLED=true, token/marker set), DNS stubbed, respx serving
    # aviasales_bey_ber_any.json and aviasales_bey_ber_direct.json; EXACT 2027-05-12..2027-05-22, 2 adults
    r = await run_plan(...)
    assert [p.labels[0] for p in r.flights.fare_picks] == [BEST_BALANCE, CHEAPEST, NON_STOP]
    assert respx_mock.calls.call_count == 2

async def test_e2e_tokens_removed_tab_unchanged(): # flag on, no token -> fare_picks == [], fare_search is None, flights equals flag-off run
async def test_e2e_provider_down_tab_unchanged():  # respx 503 on both calls -> fare_picks == [], skipped == [BREAKER_OPEN or ERROR], options equal today
```

- [ ] **Step 2: Run, expect FAIL** where wiring gaps remain; fix only wiring (no new behaviour).
- [ ] **Step 3: Run the Python full suite, lint and Java suite.** Expected: Python all pass (about 2483 plus the new tests), ruff and mypy clean, Java all pass.
- [ ] **Step 4: Commit** `git commit -m "test(fares): end-to-end Aviasales fixture, removed-token and outage fallbacks"`

### Task 12: Flexible-dates scan uses Aviasales per-day prices (last task of milestone 1)

**Files:**
- Modify: `agent/app/services/flight_date_scan.py` (`scan_dates` gets `fares: AviasalesClient | None = None`), `agent/app/orchestration/orchestrator.py` (`_flight_scan_gap` passes `self.svc.fares.aviasales` when present)
- Modify: `agent/app/services/fare_service.py` (`FareService.aviasales: AviasalesClient | None` property)
- Test: `agent/tests/test_flight_scan_fares.py` (style of `test_flight_scan_hitl.py`: `flex_req`, `FixtureWeb`, `MARKER_NAME`)

**Interfaces:**
- Consumes: `AviasalesClient.day_prices` (Task 4).
- Produces: in `scan_dates`, when `fares` is given and the party is adults only: one `day_prices` call per distinct month of the candidate starts (cached by `FareService` cache key, counted against the gate; at most `FLIGHT_SCAN_MAX_DATES`); a candidate start with a day price becomes `DatePrice(start, end, price=<converted per person>, stops=<max of both legs>, carriers=(code,))`; a candidate without a day price, or every candidate when the gate refuses (`BUDGET_SPENT`/`BREAKER_OPEN`) or the call fails, goes through today's `research_flights` path unchanged. Unconvertible prices are skipped. Log key `fare_dates` added to the existing `flight_scan` line (count only).

- [ ] **Step 1: Write the failing tests**

```python
async def test_scan_prefers_aviasales_day_prices():
    web = FixtureWeb(prices={1: (900, 1)}); av = FakeAviasales({date(2027,3,1): 380, date(2027,3,13): 420})
    out = await scan(web, fares=av)
    assert {p.start.day: p.price.amount for p in out.priced}[1] == Decimal(380) and web.events.count("scan") == 3  # 5 candidates - 2 priced by Aviasales
async def test_scan_budget_spent_falls_back_to_web():   # FakeAviasales raises FareUnavailable(BUDGET_SPENT) -> web.scan_searches == 5, outcome as today
async def test_scan_minors_do_not_use_aviasales():      # request with a child -> FakeAviasales.calls == 0
async def test_scan_without_fares_unchanged():          # fares=None -> ScanOutcome equals today's for the same FixtureWeb
async def test_scan_question_uses_aviasales_prices():   # HITL on, FLIGHT_SCAN on: question choices carry USD 380 / 420 with figure_basis OBSERVED
async def test_scan_logs_no_pii(caplog):                # MARKER_NAME, "380", "2027-03" absent
```

- [ ] **Step 2: Run, expect FAIL** (`unexpected keyword argument 'fares'`).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the new file, `tests/test_flight_date_scan.py`, `tests/test_flight_scan_hitl.py`. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(scan): flexible-dates scan prices days from Aviasales when enabled"`

### Task 13: Milestone 1 docs and the manual live check

**Files:**
- Modify: `README.md` ("Current status" and configuration table: the new env vars, off by default), `docs/STATUS.md` (new first bullet), `CLAUDE.md` (one handoff line at the top of "Current status (handoff)")

- [ ] **Step 1: Write the docs.** STATUS bullet states: contract 1.17, flags and defaults, the hosts (`api.travelpayouts.com`, `www.aviasales.com`), rate budget, picks only for exact dates and the main pair, adults-only Aviasales, deploy the agent before the web, rollback `FARE_SOURCES_ENABLED=false`, the rulings R1 to R5 and R12, test counts from Task 11, "not rebuilt, not run live" until Step 2 is done.
- [ ] **Step 2: Manual live check (Michel, not code, separate session).** With his own token and marker in `.env`: record one `prices_for_dates` and one `grouped_prices` response for BEY to BER into `agent/tests/fixtures/fares/aviasales_recorded_*.json` (remove the token; keep the shape), and confirm the VERIFY items (field names, `link` format, any found-at field, affiliate parameter). If anything differs, open a fix task against Task 4 with the recorded fixture before the flag goes on. Then `make up`, plan Beirut to Berlin with exact dates, check up to three picks with Book links in the existing job time, then remove the token and check the tab is today's.
- [ ] **Step 3: Commit** `git commit -m "docs: flight fare sources milestone 1 (contract 1.17) handoff"`

---

# Milestone 2: Duffel provider and click-time Duffel Links

### Task 14: Duffel settings and the live gate

**Files:**
- Modify: `agent/app/config.py`, `.env.example`, `docker-compose.yml`
- Test: extend `agent/tests/test_fares_config.py`

**Interfaces:**
- Produces: `duffel_token: SecretStr | None = None`, `duffel_env: Literal["test", "live"] = "test"`, `duffel_base_url: str = "https://api.duffel.com"` (host validator: exactly `api.duffel.com`, https), `duffel_version: str = "v2"`, `duffel_supplier_timeout_ms: int = 10000` (2000..20000), `duffel_links_enabled: bool = False`, `duffel_links_hosts: str = "links.duffel.com"`, `web_public_base_url: str = "http://127.0.0.1:8080"`, `fare_link_max_per_job_per_hour: int = 5` (1..20), `fare_link_max_per_hour: int = 60` (1..300); properties `duffel_enabled -> bool` (flag and token), `duffel_live_ready -> bool` (`duffel_enabled` and token starts with `duffel_live_` and `duffel_env == "live"`).

- [ ] **Step 1: Write the failing tests**: `test_duffel_defaults_test_env_links_off`; `test_live_ready_needs_live_token_and_env` (table: `duffel_test_x`/live -> False, `duffel_live_x`/test -> False, `duffel_live_x`/live -> True); `test_live_token_with_test_env_rejected_at_startup_or_false` (False); `test_duffel_token_not_in_repr`; `test_duffel_bounds`; `test_duffel_compose_and_env_parity`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `git commit -m "feat(fares): Duffel settings and live gate (test env by default)"`

### Task 15: Duffel provider against fixtures

**Files:**
- Create: `agent/app/tools/fares/duffel.py`; fixtures `agent/tests/fixtures/fares/duffel_offer_request.json` (test-environment shape, fake "Duffel Airways" `ZZ`, `live_mode: false`), `duffel_offer_request_live.json` (same with `live_mode: true`, carriers TK/LH), `duffel_offer.json`, `duffel_offer_404.json`
- Test: `agent/tests/test_fares_duffel.py`

**Interfaces:**
- Consumes: Task 3 base, Task 14 settings.
- Produces: `class DuffelClient` (`source = FareSource.DUFFEL_LIVE`), `__init__(self, http, settings, gate)`; `async def search(self, q: FareQuery) -> list[FareOffer]` (one `POST /air/offer_requests?return_offers=true&supplier_timeout=<ms>`, `max_connections=1`, two slices for a round trip, passengers: `{"type": "adult"}` per adult, `{"age": n}` per child age, `{"age": 0}` per infant; `cabin_class` lower-case); `async def get_offer(self, offer_id: str) -> FareOffer | None` (None on 404/410/422); `def parse_offers(body: dict) -> list[FareOffer]` (pure). Mapping: `total_amount`/`total_currency` -> `price_total`; `price_per_person = total / passenger count`; legs from segments (`stops = len(segments) - 1`, `via_iata` = intermediate destinations, `carriers` = marketing carrier codes, `flight_numbers` = code + number, `depart_at_local` = first `departing_at` trimmed to `YYYY-MM-DDTHH:MM`, `arrive_at_local` = last `arriving_at`); `checked_bags` = minimum over passengers of the first slice's `baggages` of type `checked` quantity; `cabin_bag` = any `carry_on` with quantity > 0; `expires_at`; `offer_ref = id`. **Offers with `live_mode` false are dropped unless the caller passes `allow_test=True` (tests and manual test-env runs only); `search` drops all offers when `settings.duffel_live_ready` is False.**

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_offer_fields():
    o = parse_offers(load_fixture("duffel_offer_request_live.json"))[0]
    assert o.price_total == Money(amount=Decimal("1240.00"), currency="EUR") and o.price_per_person.amount == Decimal("620.00")
    assert o.outbound.stops == 1 and o.outbound.via_iata == ["IST"] and o.outbound.flight_numbers == ["TK827", "TK1723"]
    assert o.outbound.depart_at_local == "2027-05-12T08:35" and o.checked_bags == 1 and o.offer_ref == "off_0000AbCdEf"

async def test_body_carries_only_codes_dates_counts_cabin(monkeypatch, respx_mock):
    body = json.loads(respx_mock.calls[0].request.content)["data"]
    assert set(body) == {"slices", "passengers", "cabin_class", "max_connections"}
    assert body["passengers"] == [{"type": "adult"}, {"type": "adult"}, {"age": 8}]
async def test_headers_version_and_bearer(monkeypatch, respx_mock):  # Duffel-Version v2, Authorization "Bearer duffel_live_x"
async def test_test_offers_never_returned_when_not_live_ready():   # duffel_test_ token -> search() == [] and no HTTP call
async def test_live_ready_drops_live_mode_false_offers():          # live token+env but fixture live_mode false -> []
async def test_get_offer_gone_returns_none():                      # 404 fixture -> None
async def test_duffel_token_never_logged(caplog):                  # 401 echoing token -> "duffel_live_x" not in caplog.text
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `git commit -m "feat(fares): Duffel offers client against recorded test-environment fixtures"`

### Task 16: Duffel in the fare service and the picks

**Files:**
- Modify: `agent/app/services/fare_service.py` (`build_fare_service` adds `DuffelClient` when `duffel_enabled`; skip reason `NOT_LIVE` when not `duffel_live_ready`; Duffel results never cached, `offer_refs` filled for Duffel picks; `book_via_agent = settings.duffel_links_enabled` for Duffel picks, no `book_link`)
- Test: extend `agent/tests/test_fare_service.py`, `agent/tests/test_fare_picks.py`

- [ ] **Step 1: Write the failing tests**

```python
async def test_duffel_and_aviasales_same_flight_merged():
    # Duffel TK827 08:35 / 18:10 at USD 430 and Aviasales TK 08:35 / 18:10 at USD 412 -> one row, source DUFFEL_LIVE, price 430
async def test_duffel_not_live_skipped():           # test token -> skipped [FareSkip(DUFFEL_LIVE, NOT_LIVE)], Aviasales still answers
async def test_duffel_picks_get_offer_refs_not_links(): # offer_refs == {"fp_1": "off_0000AbCdEf"}; picks[0].book_link is None
async def test_book_via_agent_follows_links_flag(): # duffel_links_enabled False -> book_via_agent False; True -> True
async def test_duffel_child_party_allowed():        # child party: Aviasales PARTY_HAS_MINORS, Duffel answers
async def test_duffel_results_not_cached():         # two picks_for -> FakeDuffel.calls == 2
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the two files plus `tests/test_flights_fare_picks.py`, `tests/test_budget_fare_picks.py`. Expected: all pass (Duffel live Best balance is QUOTED in the budget per Task 8).
- [ ] **Step 5: Commit** `git commit -m "feat(fares): Duffel offers compared with Aviasales in the picks"`

### Task 17: Contract 1.18: the book-link route

**Files:**
- Modify: `contracts/openapi.yaml` (`version: "1.18"`; path `POST /v1/plans/{job_id}/fares/{pick_id}/book-link`; schemas `FareBookLinkRequest` (empty object, `additionalProperties: false`) and `FareBookLink` (`url`, `expires_at` nullable); error codes `OFFER_EXPIRED` (409), `FARE_LINK_RATE_LIMITED` (429), `FARE_LINK_UNAVAILABLE` (503), `NOT_FOUND` (404))
- Create: `agent/app/models/fares.py` (`FareBookLink(BaseModel)`: `url: str`, `expires_at: dt.datetime | None`); `contracts/examples/fare-book-link.json`; `web/src/main/java/com/travelagent/web/contract/FareBookLink.java` (`record FareBookLink(String url, String expiresAt)`)
- Modify: the version pins in older contract tests to `"1.18"`
- Test: `agent/tests/test_contract_118.py`; extend `ContractExamplesTest.java`

- [ ] **Step 1: Write the failing tests**: `test_openapi_version_118_route_and_codes` (route path, the four codes, `pick_id` pattern `^fp_[1-3]$`); `test_example_book_link_parses` (`url == "https://links.duffel.com/..."`); Java `fare_book_link_example_parses`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** contract tests and `caffeinate -i make test-java`. Expected: pass.
- [ ] **Step 5: Commit** `git commit -m "feat(contract): 1.18 fare book-link route (additive)"`

### Task 18: Agent click-time endpoint

**Files:**
- Create: `agent/app/services/fare_links.py`
- Modify: `agent/app/api/routes.py` (route on the HMAC-protected `v1` router)
- Test: `agent/tests/test_fare_links.py`, `agent/tests/test_routes_fare_link.py` (style of `test_routes_paste_entry.py`, signed requests via the HMAC test vectors helper)

**Interfaces:**
- Consumes: `Job.fare_offers` (Task 7), `DuffelClient.get_offer` (Task 15), job's `PlanResult.flights.fare_picks` for the price shown.
- Produces:
  - `class LinkLimiter`: `__init__(self, per_job: int, overall: int, clock=time.monotonic)`; `def allow(self, job_id: UUID) -> bool` (sliding hour).
  - `class FareLinkError(Exception)` with `code: Literal["OFFER_EXPIRED", "FARE_LINK_RATE_LIMITED", "FARE_LINK_UNAVAILABLE", "NOT_FOUND"]`.
  - `async def create_book_link(job: Job, pick_id: str, *, duffel: DuffelClient, settings: Settings, limiter: LinkLimiter, http) -> FareBookLink`: order of checks: `duffel_links_enabled` and `duffel_live_ready` else `FARE_LINK_UNAVAILABLE`; `pick_id` in `job.fare_offers` else `NOT_FOUND`; limiter else `FARE_LINK_RATE_LIMITED`; `get_offer` None, `expires_at` in the past, `live_mode` false, or `total_amount`/`total_currency` different from the shown pick else `OFFER_EXPIRED`; then `POST /links/sessions` with `data = {reference: <random uuid4 hex, not the job id>, success_url, failure_url, abandonment_url (all f"{web_public_base_url}/plans/{job_id}/flights" with `?booked=1`, `?book_failed=1`, `?book_abandoned=1`), traveller_currency: pick currency, markup_amount: "0", markup_currency: pick currency, flights: {enabled: "true"}, stays: {enabled: "false"}}`; response `data.url` must be https, no userinfo, no port, host exactly in `duffel_links_hosts` else `FARE_LINK_UNAVAILABLE`. Never logs the URL, offer id or reference.
  - Route returns 200 `FareBookLink`, 409/429/503/404 `ApiError` with the code. Body must be `{}` (any other key: 422).

- [ ] **Step 1: Write the failing tests**

```python
async def test_happy_path_returns_allowlisted_url():  # fixture links session data.url "https://links.duffel.com/s/abc" -> FareBookLink.url equal
async def test_expired_or_changed_offer_is_409():      # get_offer None / expires_at past / total 1300 vs shown 1240 -> OFFER_EXPIRED
async def test_links_url_off_allowlist_refused():
    for u in ("https://evil.example/s", "http://links.duffel.com/s", "https://u@links.duffel.com/s",
              "https://links.duffel.com:8443/s", "https://links.duffel.com.evil.example/s"):
        with pytest.raises(FareLinkError) as e: await create(u)
        assert e.value.code == "FARE_LINK_UNAVAILABLE"
async def test_rate_limit_per_job_and_overall():       # 6th call same job within the hour -> FARE_LINK_RATE_LIMITED
async def test_links_disabled_or_not_live_unavailable(): # no HTTP call made
async def test_unknown_pick_404():                     # "fp_9" -> NOT_FOUND
async def test_reference_is_not_job_id_and_no_pii():   # session body reference != str(job.id); body keys exactly as listed
async def test_route_requires_hmac(client):            # unsigned POST -> 401
async def test_route_maps_codes(client):               # 409 {"code": "OFFER_EXPIRED"}, 429, 503, 404
async def test_logs_have_no_url_or_ids(caplog):        # "links.duffel.com", "off_", job id absent
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `git commit -m "feat(fares): HMAC-signed click-time Duffel Links endpoint with offer re-check"`

### Task 19: Web book endpoint (CSRF, ownership, rate limit, no open redirect)

**Files:**
- Create: `web/src/main/java/com/travelagent/web/controller/FareBookController.java`
- Modify: `client/AgentServiceClient.java` (`public FareBookLink fareBookLink(UUID jobId, String pickId)`; 409 -> `AgentServiceException.Conflict`, 429 -> new `AgentServiceException.RateLimited`, other -> `mapError`), `config/AppProperties.java` (`Fares(@DefaultValue("links.duffel.com") List<String> bookHosts)`, `RateLimit.fareLinksPerHour` default 10), `security/RateLimitFilter.java` (bucket `fare-ip:<ip>` for `POST /plans/*/fares/*/book`), `application.yml`, `messages.properties`
- Test: `web/src/test/java/com/travelagent/web/controller/FareBookControllerTest.java`, extend `security/RateLimitFilterTest.java`

**Interfaces:**
- Produces: `@PostMapping("/plans/{id}/fares/{pickId}/book") public String book(@PathVariable String id, @PathVariable String pickId, HttpSession session, Model model)`: `access.require(id, session)` (ownership, 404 otherwise); `pickId` must match `^fp_[1-3]$` else 400; calls the client; validates the returned URL with `LinkPolicy.validate` plus: scheme `https`, `getPort() == -1`, no userinfo, host in `app.fares.book-hosts` (exact, case-insensitive); then `"redirect:" + uri.toASCIIString()` with status 303 (via `RedirectView` with `setStatusCode(SEE_OTHER)` and `setExposeModelAttributes(false)`); a refused URL or `Unavailable` renders the plan with `fareNotice=unavailable`; `Conflict` renders with `fareNotice=expired`; `RateLimited` -> 429 page.
- Message keys: `fares.notice.expired=The price changed or the offer is gone. Search again on the booking site or start a new plan.`, `fares.notice.unavailable=Booking through Duffel is not available right now. Use the airline or search links below.`, `fares.duffel.note=You choose and pay for the flight on Duffel's page.`

- [ ] **Step 1: Write the failing tests** (style of `PlanPasteEntryControllerTest`, Mockito client)

```java
@Test void post_without_csrf_is_403() { /* no .with(csrf()) -> 403, client never called */ }
@Test void other_session_is_404() { }
@Test void bad_pick_id_is_400() { /* "fp_9", "../x" */ }
@Test void book_redirects_303_to_allowlisted_host() { /* Location == "https://links.duffel.com/s/abc" */ }
@Test void book_redirect_refuses_other_host() {
    for (String u : List.of("https://evil.example/s", "http://links.duffel.com/s", "https://links.duffel.com:8443/s",
            "https://a@links.duffel.com/s", "javascript:alert(1)", "//evil.example")) { /* 200 plan page, fareNotice unavailable, no Location header */ }
}
@Test void expired_offer_shows_notice() { /* Conflict -> page contains fares.notice.expired text */ }
@Test void eleventh_post_in_an_hour_is_429() { /* RateLimitFilterTest */ }
```

- [ ] **Step 2: Run** `caffeinate -i make test-java`. Expected: FAIL to compile.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `caffeinate -i make test-java`. Expected: all pass (SecurityHeadersTest still green: CSP unchanged, no inline script).
- [ ] **Step 5: Commit** `git commit -m "feat(web): CSRF-protected Duffel book endpoint with host allowlist and rate limit"`

### Task 20: Duffel rows on the Flights tab

**Files:**
- Modify: `templates/plan/flights.html` (for `bookViaAgent` rows: a `<form method="post" th:action="@{/plans/{id}/fares/{p}/book(id=${jobId},p=${r.id()})}">` with the CSRF hidden input and a Book button; `fares.duffel.note` beside it; hidden in print/pdf), `view/FlightView.java` (Duffel freshness key `fares.fresh.live`; source key `fares.source.DUFFEL_LIVE`; bags "1 checked bag" via `fares.bags.checked={0} checked bag(s) per person`, `fares.bags.none=No checked bag`), `messages.properties`
- Test: extend `FlightsFarePicksTemplateTest.java`, `MarkdownExporterTest.java`; fixture `plan-result-fare-picks-duffel.json`

- [ ] **Step 1: Write the failing tests**: `duffel_row_has_post_form_with_csrf_and_no_href()` (form action ends `/fares/fp_1/book`, contains `name="_csrf"`, row has no `href` to duffel); `duffel_row_says_checked_live()`; `duffel_row_without_links_flag_has_no_button()` (`bookViaAgent` false -> no form); `print_and_markdown_have_no_duffel_button()`; `fare_notice_expired_rendered()` (model `fareNotice=expired` -> notice text at the top of the block).
- [ ] **Step 2: Run** `caffeinate -i make test-java`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `caffeinate -i make test-java`, the Python full suite and lint. Expected: all pass.
- [ ] **Step 5: Commit** `git commit -m "feat(web): Duffel picks with click-time Book button"`

### Task 21: Milestone 2 docs and the manual live switch-on

**Files:**
- Modify: `README.md`, `docs/STATUS.md`, `CLAUDE.md` (handoff line)

- [ ] **Step 1: Write the docs.** STATUS bullet: contract 1.18, `DUFFEL_ENV`, `DUFFEL_LINKS_ENABLED`, live gate rule, hosts `api.duffel.com` and `links.duffel.com`, click-time endpoint limits (web 10/h per IP; agent 5/h per job, 60/h overall), rulings R6 to R11, deploy the agent before the web, rollback `DUFFEL_LINKS_ENABLED=false` then `DUFFEL_TOKEN=` (empty), test counts, "not run live".
- [ ] **Step 2: Manual steps (Michel, separate session, not code).** (a) With a Duffel test token and `allow_test` only in a local shell: record an offer request, a single offer and a Links session response into `agent/tests/fixtures/fares/duffel_recorded_*.json` (token removed); confirm the VERIFY items (`max_connections` default, `data.url` field and its host); fix Tasks 15/18 against the recording if they differ. (b) Get written confirmation from Duffel that Duffel Links is available to the account (R10) and settle account, verification and merchant of record with Duffel. (c) Only then set the live token, `DUFFEL_ENV=live`, `DUFFEL_LINKS_ENABLED=true`, rebuild (agent first), run one BEY to BER plan and click Book once, check the redirect host, then the expired-offer path by waiting past `expires_at`.
- [ ] **Step 3: Commit** `git commit -m "docs: flight fare sources milestone 2 (contract 1.18) handoff"`

---

## Self-review (done while writing)

- Spec coverage: three picks and their rules (Task 5); fields shown and "not stated" (Tasks 4, 9); freshness wording (Tasks 2, 9); FX ranking, no commission (Task 5); one-source failure and no-token fallback (Tasks 6, 11); scan prefers Aviasales per-day prices, last task of milestone 1 (Task 12); non-goals respected (no stopover, no payment data, no exports booking: Task 10, R12); anti-goals each have a test (cached-as-live: Tasks 2, 9; ranking by earnings: Task 5; PII: Tasks 6, 12, 18; open redirect: Tasks 4, 18, 19; weakened rules: Tasks 3, 7); constraints: contract additive both sides (Tasks 2, 17), secrets (Tasks 1, 14), hosts (Tasks 3, 9, 18, 19), provider payload limits (Tasks 4, 15), message bundle (Tasks 9, 19, 20), click-time Duffel flow (Tasks 18, 19), Aviasales caps, breaker and cache (Tasks 3, 6), minors (Task 6), test-offer guard (Tasks 14, 15), fixtures only (all), commission line (Task 9); builder calls: milestones, fewer facts, dedupe rule, two queries (R3), plain affiliate link, main pair only, beside not instead (Task 7), budget (Task 8), passengers (Task 15), shared limits (Tasks 3, 12).
- Type names used across tasks: `FareQuery`, `FareOffer`, `FareSourceClient`, `FareGate`, `fare_json`, `AviasalesClient.search/day_prices/book_url`, `build_fare_picks`, `convert_offers`, `FareService.picks_for`, `FareOutcome.offer_refs`, `Job.fare_offers`, `fare_pick_option`, `DuffelClient.search/get_offer`, `create_book_link`, `LinkLimiter`, `FareBookLink`: consistent.
- Proportion: signatures, rules and assertions only; no bodies.
