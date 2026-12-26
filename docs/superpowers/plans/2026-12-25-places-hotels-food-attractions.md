# Real places from Google Places (hotels, restaurants, attractions, hidden gems) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Per stay city, show real named hotels, restaurants, top attractions and hidden gems from Google Places (New) Text Search, with rating, review count, price level, up to 2 review excerpts and Google's own `reviewSummary`, and never leave Google's free monthly allowance.

**Architecture:** A persisted monthly call counter (`places_budget.py`) gates a rewritten Places client (`tools/places.py`) that makes at most three Text Search calls per city (hotels, restaurants, attractions). A pure rules module ranks results and picks hidden gems. One new step in `Enricher.finalize` (after every LLM step that reads the dining section) attaches the places to the hotels and food sections and to a new top-level `places_to_visit` block; anything that fails leaves today's output and adds one INFO notice. Contract 1.23 is additive and server-only.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, httpx, pytest; Java 21, Spring Boot 3.5, Thymeleaf, JUnit 5; Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-25-hotels-google-places-design.md` (v2, approved 2026-12-25).

## Global Constraints

- `PLACES_ENABLED` default `false`; `GOOGLE_PLACES_API_KEY` secret (SecretStr, env only, never logged, never in a URL); `PLACES_MONTHLY_CAP` default `800`, validated `1..900`, ONE counter shared by all categories; `PLACES_MAX_CITIES_PER_PLAN` default `3`.
- Count every call against the SMALLEST free cap of any pricing tier the field mask touches; assume 1,000 free per month (Enterprise + Atmosphere) until the SKU details page proves otherwise. A failed or timed-out call still counts. No retries.
- Fail closed: counter file unreadable, unwritable or corrupt, cap reached, key missing, flag off, breaker open: no Google call, today's content, one INFO notice (none when the flag is off).
- Only host `places.googleapis.com`, https, through `netguard.safe_request` (no redirects, JSON only, 1 MB cap).
- Only city, country and a generic category phrase go to Google. No traveller data.
- No caching of Google content beyond one job; nothing Google returns is ever sent to the local LLM.
- Logs: counts, status and seconds only. No query text, place names, review text or key.
- Display rules: `reviewSummary` shows "Summarized with Gemini" (Google's `disclosureText`), a link to `reviewsUri` and the flag link `flagContentUri`; excerpts show the author name and are labelled "Sample of reviews"; review and summary text are never edited, truncated or paraphrased (too long = not shown).
- Ranking uses Google's rating and review count only. A price level never enters the budget.
- Contract change is additive (1.23): `contracts/openapi.yaml`, Pydantic models, Java records and an example change together; both suites run.
- Only `web` publishes a port. The agent stays read-only; the counter lives on a new named volume.
- Fixtures are hand-written from Google's documented Text Search response and carry `"_comment": "UNVERIFIED: hand-written from Google docs, not a recorded response"`.
- Deploy the agent before web. Rollback: `PLACES_ENABLED=false`.

## Review Focus

1. **Counter file unreadable or corrupt** (bad JSON, wrong month format, negative or non-integer count, permission denied, volume missing): no call, notice `PLACES_STORE_ERROR`; a missing file in an existing writable directory starts at 0 (first use). Owner: Task 2.
2. **Cap reached mid-plan and two plans at once**: two concurrent plans never push the stored count above the cap; the call that would exceed it is refused, the plan keeps whatever succeeded and shows `PLACES_CAP_REACHED`. Owner: Task 2 (counter) and Task 6 (plan level).
3. **Month rollover** (UTC): the first reservation in a new UTC month resets the count to 1 and writes the new month key; local time zone is irrelevant. Owner: Task 2.
4. **Google 4xx/5xx/timeout/bad shape, places with no reviews or missing fields, no `reviewSummary`, review text with markup**: the call counts, the breaker trips on any non-200 or timeout, a place without `id` or `displayName` is dropped, a place without reviews shows no excerpts, a missing or incomplete summary (any of text, disclosure, reviews link, flag link missing or off-host) shows no summary, markup is shown as literal text in web, print and Markdown. Owner: Tasks 3, 4, 9.
5. **Country-only destination, `arranged` accommodation, key missing, flag off**: country-only makes zero calls (`PLACES_NO_CITY`); arranged makes no hotels call but still restaurants and attractions; flag on with no key makes zero calls (`PLACES_KEY_MISSING`); flag off gives web, print and Markdown output identical to today and no notice. Owner: Tasks 1, 6, 9.
6. **Google text never reaches the LLM**: a recording fake LLM sees no fixture place name or review text in any prompt. Owner: Task 6.

---

## File map

- Modify `agent/app/config.py`: new fields and validators; `places_enabled` property now means flag AND key.
- Create `agent/app/services/places_budget.py`: monthly counter.
- Rewrite `agent/app/tools/places.py`: new client; the LLM-facing `places_tool` and `PlacesSearchIn` are removed (the spec forbids feeding Google text to the LLM; today the tool does exactly that whenever a key is set).
- Modify `agent/app/agents/base.py` (`places_tools()` removed and its callers in `agents/dining.py`, `agents/itinerary.py`), `agent/app/main.py:142`, `agent/app/orchestration/orchestrator.py:110-152`.
- Create `agent/app/services/place_rank.py`: pure rules.
- Modify `agent/app/models/sections.py`, `agent/app/models/result.py`, `contracts/openapi.yaml`; create `contracts/examples/plan_result_1_23.json`.
- Modify `web/src/main/java/com/travelagent/web/contract/PlanResult.java` and every `new HotelRecommendation(`, `new Restaurant(`, `new CityStay(`, `new PlanResult(` call in `web/src/test`.
- Create `agent/app/orchestration/real_places.py`: fetch per city, apply to sections, notices. Hook in `agent/app/orchestration/enrich.py:540` (`Enricher.finalize`).
- Modify `web/src/main/resources/templates/plan/hotels.html`, `plan/food.html`, `plan/itinerary.html` (new "Places to visit" block), `plan-print.html`, `web/.../export/MarkdownExporter.java`; create `templates/fragments/google-place.html`.
- Modify `docker-compose.yml`, `agent/Dockerfile`, `.env.example`, `README.md`, `CLAUDE.md`, `docs/STATUS.md`.

Commands (local, no Docker): Python `cd agent && pytest -q <path>`; lint `cd agent && ruff check . && mypy app`; Java `cd web && ./mvnw -B -q test -Dtest=<Class>`.

---

### Task 1: Settings and flags, retire the LLM places tool

**Files:**
- Modify: `agent/app/config.py` (fields near line 103, secrets validator at 325, property at 547)
- Modify: `agent/app/agents/base.py:26,161,174-177`, `agent/app/agents/dining.py:28,50-62`, `agent/app/agents/itinerary.py:31`
- Test: `agent/tests/test_places_settings.py`; update `agent/tests/test_providers.py` (drop the old `PlacesClient` tests; Task 3 adds new ones)

**Interfaces:**
- Produces on `Settings`: `places_flag: bool = Field(False, validation_alias="PLACES_ENABLED")`, `google_places_api_key: SecretStr | None` (exists), `places_monthly_cap: int = Field(800, ge=1, le=900)`, `places_max_cities_per_plan: int = Field(3, ge=1, le=6)`, `places_timeout_s: float = Field(8.0, ge=2, le=20)`, `places_breaker_ttl_s: int = Field(900, ge=60, le=86400)`, `places_counter_path: str = "/data/places/usage.json"`, `places_base_url: str = "https://places.googleapis.com"`.
- Produces: property `places_enabled -> bool` = `places_flag and google_places_api_key is not None` (keeps the `/healthz` and capabilities field name); property `places_key_missing -> bool` = `places_flag and key is None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_places_defaults(monkeypatch):            # base env only
    s = make_settings()
    assert (s.places_flag, s.places_monthly_cap, s.places_max_cities_per_plan) == (False, 800, 3)
    assert s.places_enabled is False

@pytest.mark.parametrize("cap", ["0", "901", "-1"])
def test_places_cap_bounds(cap):                  # PLACES_MONTHLY_CAP out of 1..900
    with pytest.raises(ValidationError): make_settings(PLACES_MONTHLY_CAP=cap)

def test_key_alone_does_not_enable():             # today a key alone turned Places on
    assert make_settings(GOOGLE_PLACES_API_KEY="k" * 39).places_enabled is False

def test_flag_without_key_is_key_missing():
    s = make_settings(PLACES_ENABLED="true")
    assert s.places_enabled is False and s.places_key_missing is True

def test_places_base_url_pinned():
    with pytest.raises(ValidationError): make_settings(PLACES_BASE_URL="https://evil.example")

def test_key_not_in_repr():
    assert "k" * 39 not in repr(make_settings(PLACES_ENABLED="true", GOOGLE_PLACES_API_KEY="k" * 39))

def test_no_llm_places_tool(agent_ctx_with_places):   # dining and itinerary tool lists
    assert "places_text_search" not in tool_names(DiningAgent, agent_ctx_with_places)
```

Use the settings helper already in `agent/tests/conftest.py` (`make_settings` or its equivalent there).

- [ ] **Step 2: Run, expect FAIL**

Run: `cd agent && pytest -q tests/test_places_settings.py`
Expected: FAIL (`places_flag` unknown, key alone enables).

- [ ] **Step 3: Implement.** Add the fields; add `("PLACES_BASE_URL", self.places_base_url, "places.googleapis.com")` to `_fare_hosts`; the empty-string-to-None secrets validator already lists `google_places_api_key`. Delete `places_tools()` from `BaseSpecialist` and its two callers; in `DiningAgent.finalize` `used_places` becomes `False` permanently, so delete it and keep `r.source = PlaceSource.WEB_SEARCH` and no attribution (same as today without a key).

- [ ] **Step 4: Run, expect PASS**

Run: `cd agent && pytest -q tests/test_places_settings.py tests/test_agents.py tests/test_providers.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add agent/app/config.py agent/app/agents agent/tests/test_places_settings.py agent/tests/test_providers.py
git commit -m "feat(agent): Places flag and cap settings; retire the LLM places tool"
```

---

### Task 2: Monthly free-tier counter

**Files:**
- Create: `agent/app/services/places_budget.py`
- Test: `agent/tests/test_places_budget.py`

**Interfaces:**
- Produces:
  - `class Reserve(StrEnum): OK, CAP_REACHED, STORE_ERROR`
  - `class PlacesBudget: __init__(self, path: Path, cap: int, clock: Callable[[], datetime] = lambda: datetime.now(UTC))`
  - `async def reserve(self) -> Reserve` (one call; increments BEFORE the call is made)
  - `def used(self) -> int | None` (None on read error; for `/healthz` only)
  - `def shared_places_budget(settings: Settings) -> PlacesBudget` (one per process, like `shared_fare_gate`)
- File format: `{"month": "YYYY-MM", "count": <int>}` and nothing else.

Algorithm (the part tests do not fully fix): under an `asyncio.Lock` AND an exclusive `fcntl.flock` on `<path>.lock` (covers several workers), read the file; missing file in an existing directory = `{"month": now, "count": 0}`; any other read error, invalid JSON, extra keys, month not `^\d{4}-\d{2}$`, count not an int or negative: `STORE_ERROR`. If month differs from `now.strftime("%Y-%m")` (UTC) the count restarts at 0. If `count + 1 > cap`: `CAP_REACHED` (no write). Else write `count + 1` to a temp file in the same directory, `fsync`, `os.replace`, then return `OK`; any write error: `STORE_ERROR`. The blocking file work runs in `asyncio.to_thread`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_first_use_creates_file(tmp_path):
    b = PlacesBudget(tmp_path / "u.json", cap=2, clock=at("2026-12-25"))
    assert await b.reserve() is Reserve.OK
    assert json.loads((tmp_path / "u.json").read_text()) == {"month": "2026-12", "count": 1}

async def test_cap_reached_no_write(tmp_path):        # count stays 2
    ...; assert [await b.reserve() for _ in range(3)] == [Reserve.OK, Reserve.OK, Reserve.CAP_REACHED]
    assert read(tmp_path)["count"] == 2

@pytest.mark.parametrize("content", ["{", "[]", '{"month":"2026-12"}', '{"month":"12-2026","count":1}',
                                     '{"month":"2026-12","count":-1}', '{"month":"2026-12","count":"3"}',
                                     '{"month":"2026-12","count":1,"x":1}'])
async def test_corrupt_file_fails_closed(tmp_path, content): ...  # Reserve.STORE_ERROR, file unchanged

async def test_missing_directory_fails_closed(tmp_path):   # path under a non-existent dir
    assert await PlacesBudget(tmp_path / "no" / "u.json", 5).reserve() is Reserve.STORE_ERROR

async def test_unwritable_fails_closed(tmp_path):          # chmod 0o500 on the dir; skip if root
    ...; assert await b.reserve() is Reserve.STORE_ERROR

async def test_month_rollover_utc(tmp_path):              # file {"2026-12", 800}, clock 2027-01-01T00:00:01Z
    assert await b.reserve() is Reserve.OK and read(tmp_path) == {"month": "2027-01", "count": 1}

async def test_rollover_uses_utc_not_local(tmp_path):     # clock 2026-12-31T23:30-05:00 -> month "2027-01"

async def test_concurrent_reserves_never_exceed_cap(tmp_path):
    b = PlacesBudget(tmp_path / "u.json", cap=10)
    results = await asyncio.gather(*(b.reserve() for _ in range(25)))
    assert results.count(Reserve.OK) == 10 and read(tmp_path)["count"] == 10

def test_two_processes_share_cap(tmp_path):              # multiprocessing, 2 x 8 reserves, cap 10 -> count 10

async def test_count_above_cap_is_cap_reached(tmp_path): # file count 900, cap 800 (cap lowered) -> CAP_REACHED
```

- [ ] **Step 2: Run, expect FAIL**

Run: `cd agent && pytest -q tests/test_places_budget.py`
Expected: FAIL (`ModuleNotFoundError: app.services.places_budget`).

- [ ] **Step 3: Implement** `places_budget.py` per the algorithm above. No logging of the path contents beyond `places_budget status=<Reserve> used=<n>`.

- [ ] **Step 4: Run, expect PASS**

Run: `cd agent && pytest -q tests/test_places_budget.py`
Expected: 15 passed (or skipped for the root-only case).

- [ ] **Step 5: Commit**

```bash
git add agent/app/services/places_budget.py agent/tests/test_places_budget.py
git commit -m "feat(agent): persisted monthly Places counter, fail closed"
```

---

### Task 3: Places Text Search client

**Files:**
- Rewrite: `agent/app/tools/places.py`
- Modify: `agent/app/main.py:142`, `agent/app/orchestration/orchestrator.py:110-152`, `agent/app/agents/base.py:35-45` (`AgentContext.places`, drop `places_cache`)
- Create: `agent/tests/fixtures/places/text_search_hotels.json`, `text_search_restaurants.json`, `text_search_attractions.json` (20 places, mixed review counts), `text_search_edge.json` (no reviews, no summary, missing `displayName`, summary missing `flagContentUri`, review text `<script>alert(1)</script><b>x</b>`, off-host `googleMapsUri`, 900-char review)
- Test: `agent/tests/test_places_client.py`

**Before writing code:** open Google's Places API (New) SKU details page and record in the module docstring which SKU each requested field triggers (`places.rating`, `places.userRatingCount`, `places.priceLevel`, `places.reviews`, `places.reviewSummary`) and that call cost is counted at the smallest free cap of those tiers (expected: Text Search Enterprise + Atmosphere, 1,000 free per month). If any field lands in a tier with a smaller free cap than 1,000, stop and tell the user before continuing (the 800 default may need to drop).

**Interfaces:**
- Consumes: `PlacesBudget.reserve()` (Task 2), `netguard.safe_request`, `CircuitBreaker` (`app/services/politeness.py`).
- Produces:
  - `FIELD_MASK = "places.id,places.displayName,places.rating,places.userRatingCount,places.priceLevel,places.googleMapsUri,places.reviews,places.reviewSummary"`
  - `class PlaceKind(StrEnum): HOTEL = "lodging"; RESTAURANT = "restaurant"; ATTRACTION = "tourist_attraction"` (sent as `includedType`)
  - `class PlacesSkip(StrEnum): DISABLED, KEY_MISSING, CAP_REACHED, STORE_ERROR, BREAKER_OPEN, HTTP_ERROR, TIMEOUT, BAD_RESPONSE`
  - `class PlacesUnavailable(Exception): reason: PlacesSkip`
  - frozen dataclasses `GReview(text: str, author: str, author_uri: str | None, rating: int | None, when: str | None)`, `GSummary(text: str, disclosure: str, reviews_uri: str, flag_uri: str)`, `GPlace(place_id: str, name: str, rating: float | None, count: int | None, price_level: str | None, maps_uri: str | None, reviews: tuple[GReview, ...], summary: GSummary | None)`
  - `class PlacesClient: __init__(self, http: httpx.AsyncClient, settings: Settings, budget: PlacesBudget, breaker: CircuitBreaker)`; `async def text_search(self, query: str, kind: PlaceKind, *, language: str, page_size: int) -> list[GPlace]`
  - `def parse_places(body: dict) -> list[GPlace]` (pure)
  - `Services.places: PlacesClient | None` built when `settings.places_flag` is true AND a key is set; `AgentContext.places` the same object.

Order inside `text_search`: flag/key check, breaker check, `budget.reserve()` (non-OK raises with the matching skip), then POST `/v1/places:searchText` with body `{"textQuery", "includedType", "pageSize", "languageCode"}` and headers `X-Goog-Api-Key`, `X-Goog-FieldMask`; timeout `places_timeout_s`. Any non-200 or timeout: trip the breaker for `places_breaker_ttl_s`, raise. Validation in `parse_places`: drop places without `id` or `displayName.text`; rating kept only if `1 <= r <= 5`; count only if int `>= 0`; URLs kept only if https and host in `{"maps.google.com", "www.google.com", "google.com"}` with no userinfo or port; a summary is kept only when text, disclosure, reviews link and flag link are all present and valid, and text `<= 1000` chars; a review is kept only with text `<= 600` chars and an author name; at most 5 reviews parsed per place; names over 120 chars dropped, not cut. Log line: `places_call kind=<kind> status=<code|reason> kept=<n> s=<secs>`.

- [ ] **Step 1: Write the failing tests** (use `respx` or the `netguard_helpers.py` pattern the fare tests use)

```python
async def test_request_shape(client, mock):               # host, path, headers, body, no key in URL
    await client.text_search("hotels in Paris, France", PlaceKind.HOTEL, language="en", page_size=10)
    req = mock.calls.last.request
    assert req.url.host == "places.googleapis.com" and "key" not in str(req.url)
    assert req.headers["X-Goog-FieldMask"] == FIELD_MASK
    assert json.loads(req.content) == {"textQuery": "hotels in Paris, France", "includedType": "lodging", "pageSize": 10, "languageCode": "en"}

async def test_reserve_before_call(client, budget_cap_reached, mock):
    with pytest.raises(PlacesUnavailable) as e: await client.text_search(...)
    assert e.value.reason is PlacesSkip.CAP_REACHED and mock.calls.call_count == 0

async def test_store_error_no_call(...)                    # STORE_ERROR, 0 calls
@pytest.mark.parametrize("status", [400, 403, 429, 500, 503])
async def test_http_error_counts_and_trips(status, ...):  # count 1, HTTP_ERROR, next call BREAKER_OPEN with 0 new HTTP calls
async def test_timeout_counts_and_trips(...)               # TIMEOUT, count 1
async def test_bad_json_and_non_dict(...)                  # BAD_RESPONSE
async def test_redirect_not_followed(...)                  # 302 -> HTTP_ERROR
def test_parse_edge_fixture():
    p = {x.name: x for x in parse_places(load("text_search_edge.json"))}
    assert "no-name" not in str(p)                         # place without displayName dropped
    assert p["Quiet Inn"].reviews == () and p["Quiet Inn"].summary is None
    assert p["Half Summary Cafe"].summary is None          # flagContentUri missing
    assert p["Markup Bar"].reviews[0].text == "<script>alert(1)</script><b>x</b>"   # kept verbatim; escaped at render
    assert p["Off Host"].maps_uri is None
    assert all(len(r.text) <= 600 for x in p.values() for r in x.reviews)
def test_logs_have_no_query_names_or_key(caplog, ...):     # "Paris", fixture names, review text, key absent from caplog.text
async def test_disabled_and_key_missing(...)               # DISABLED / KEY_MISSING, budget untouched
```

- [ ] **Step 2: Run, expect FAIL**

Run: `cd agent && pytest -q tests/test_places_client.py`
Expected: FAIL (import errors for the new names).

- [ ] **Step 3: Implement** the client and wiring (`main.py`: `places=PlacesClient(http, settings, shared_places_budget(settings), CircuitBreaker(ttl_s=settings.places_breaker_ttl_s)) if settings.places_enabled else None`).

- [ ] **Step 4: Run, expect PASS**

Run: `cd agent && pytest -q tests/test_places_client.py tests/test_providers.py tests/test_api.py`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add agent/app/tools/places.py agent/app/main.py agent/app/orchestration/orchestrator.py agent/app/agents/base.py agent/tests/fixtures/places agent/tests/test_places_client.py
git commit -m "feat(agent): Places Text Search client behind the free-tier counter"
```

---

### Task 4: Ranking, hidden gems and the diet word (pure rules)

**Files:**
- Create: `agent/app/services/place_rank.py`
- Test: `agent/tests/test_place_rank.py`

**Interfaces:**
- Consumes: `GPlace` (Task 3), `DietTag` (`app/models/common.py:75`).
- Produces:
  - constants `MIN_REVIEWS = 20`, `MIN_RATING = 3.5`, `PRIOR_REVIEWS = 50`, `PRIOR_RATING = 4.0`, `GEM_MIN_RATING = 4.5`, `GEM_MIN_REVIEWS = 50`, `GEM_MAX_REVIEWS = 500`, `MAX_HOTELS = 5`, `MAX_RESTAURANTS = 5`, `MAX_TOP = 6`, `MAX_GEMS = 4`
  - `def score(p: GPlace) -> float` = `(n / (n + PRIOR_REVIEWS)) * rating + (PRIOR_REVIEWS / (n + PRIOR_REVIEWS)) * PRIOR_RATING`
  - `def rank(places: list[GPlace], limit: int) -> list[GPlace]` (drops count < 20 or rating < 3.5 or either missing; sorts by score desc, then count desc, then place_id)
  - `def split_attractions(places: list[GPlace]) -> tuple[list[GPlace], list[GPlace]]` (top = quality-filtered, sorted by count desc, first 6; gems = the rest with rating >= 4.5 and 50 <= count <= 500, sorted by rating desc then count desc, first 4; a place is never in both)
  - `def diet_word(tags: list[DietTag]) -> str | None` (first match in order VEGAN "vegan", VEGETARIAN "vegetarian", HALAL "halal", KOSHER "kosher", GLUTEN_FREE "gluten-free"; else None)
  - `def query(kind: PlaceKind, city: str, country: str, diet: str | None) -> str` = `"hotels in {city}, {country}"`, `"{diet} restaurants in {city}, {country}"` or `"restaurants in ..."`, `"top tourist attractions in {city}, {country}"`

- [ ] **Step 1: Write the failing tests**

```python
def test_rank_filters_and_orders():   # (4.9, 10) dropped, (3.4, 900) dropped, (4.6, 2000) before (4.9, 60)
def test_rank_missing_fields_dropped():
def test_rank_limit_and_tie_break():   # equal score -> higher count first, then place_id
def test_split_disjoint_and_caps():    # 20 fixture attractions -> len(top) == 6, len(gems) <= 4, no overlap
def test_gem_bounds():                 # (4.5, 50) in, (4.5, 501) out, (4.4, 200) out, (4.8, 49) out
def test_diet_word_priority():         # [VEGETARIAN, VEGAN] -> "vegan"; [LOW_SODIUM] -> None; [] -> None
def test_query_has_only_city_country_category():
    assert query(PlaceKind.RESTAURANT, "Berlin", "Germany", "vegan") == "vegan restaurants in Berlin, Germany"
```

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_place_rank.py` (module missing).
- [ ] **Step 3: Implement** `place_rank.py`.
- [ ] **Step 4: Run, expect PASS** — same command, 7 passed.
- [ ] **Step 5: Commit**

```bash
git add agent/app/services/place_rank.py agent/tests/test_place_rank.py
git commit -m "feat(agent): place ranking, hidden-gem rule and diet query word"
```

---

### Task 5: Models, contract 1.23, Java records, example

**Files:**
- Modify: `agent/app/models/sections.py` (near `HotelRecommendation` 1012, `CityStay` 1034, `Restaurant` 1120), `agent/app/models/result.py` (`PlanResult`)
- Modify: `contracts/openapi.yaml` (version `"1.23"`, schemas, warning codes)
- Create: `contracts/examples/plan_result_1_23.json` (copy of 1.22 plus one Paris stay with 2 Google hotels, 2 Google restaurants, a `places_to_visit` block with 2 top and 1 gem; one place with summary, one without)
- Modify: `web/src/main/java/com/travelagent/web/contract/PlanResult.java` and every test that calls the changed record constructors (`grep -rn "new HotelRecommendation(\|new Restaurant(\|new CityStay(\|new PlanResult(" web/src`)
- Test: `agent/tests/test_contract_123.py`, `web/src/test/java/com/travelagent/web/contract/ContractExamplesTest.java`

**Interfaces (all new fields `json_schema_extra=SERVER_ONLY`, all optional with empty defaults):**
- `class ReviewExcerpt(_Lenient)`: `text: str = Field(max_length=600)`, `author: Short`, `author_link: Link | None = None`, `rating: int | None = Field(None, ge=1, le=5)`, `when: Short | None = None`
- `class GoogleReviewSummary(_Lenient)`: `text: str = Field(max_length=1000)`, `disclosure: Short`, `reviews_link: Link`, `flag_link: Link`
- `class GooglePlaceFacts(_Lenient)`: `place_id: str = Field(max_length=300)`, `rating: float | None = Field(None, ge=1, le=5)`, `review_count: int | None = Field(None, ge=0)`, `price_level: PriceLevel | None = None`, `excerpts: list[ReviewExcerpt]` (cap 2), `review_summary: GoogleReviewSummary | None = None`, `maps_link: Link | None = None`
- `HotelRecommendation.google: GooglePlaceFacts | None = None`; `Restaurant.google: GooglePlaceFacts | None = None`
- `CityStay.google_hotels: list[HotelRecommendation]` (cap 5; the existing `recommendations`, cap 4, keep today's areas or AI hotels untouched)
- `class Attraction(_Lenient)`: `id: str`, `name: Short`, `google: GooglePlaceFacts`
- `class CityPlaces(_Lenient)`: `city: Short`, `top: list[Attraction]` (cap 6), `gems: list[Attraction]` (cap 4)
- `class PlacesToVisitSection(_Lenient)`: `cities: list[CityPlaces]`, `attribution: str = "Google Maps"`
- `PlanResult.places_to_visit: PlacesToVisitSection | None = None`
- Warning codes (free strings, INFO): `PLACES_CAP_REACHED`, `PLACES_STORE_ERROR`, `PLACES_KEY_MISSING`, `PLACES_UNAVAILABLE`, `PLACES_NO_CITY`
- Java: matching nested records `ReviewExcerpt`, `GoogleReviewSummary`, `GooglePlaceFacts`, `Attraction`, `CityPlaces`, `PlacesToVisitSection`; new components appended LAST in `HotelRecommendation`, `Restaurant`, `CityStay`, `PlanResult`.
- Google price strings map: `PRICE_LEVEL_INEXPENSIVE` BUDGET, `PRICE_LEVEL_MODERATE` MODERATE, `PRICE_LEVEL_EXPENSIVE` EXPENSIVE, `PRICE_LEVEL_VERY_EXPENSIVE` VERY_EXPENSIVE, anything else None.

- [ ] **Step 1: Write the failing tests**

```python
def test_openapi_version_123_and_codes():
    assert 'version: "1.23"' in SPEC
    for c in ("PLACES_CAP_REACHED", "PLACES_STORE_ERROR", "PLACES_KEY_MISSING", "PLACES_UNAVAILABLE", "PLACES_NO_CITY"):
        assert f"{c} (1.23, INFO" in SPEC

def test_example_123_parses():
    r = PlanResult.model_validate(load_example("plan_result_1_23.json"))
    assert r.contract_version == "1.23"
    h = r.hotels.city_stays[0].google_hotels[0]
    assert h.google.review_summary.disclosure == "Summarized with Gemini"
    assert r.places_to_visit.cities[0].gems

def test_example_122_still_parses_without_new_fields():   # places_to_visit is None, google_hotels == []

def test_caps():   # 3 excerpts -> 2; 7 google_hotels -> 5; 7 top -> 6; 5 gems -> 4

def test_new_fields_server_only():   # absent from the LLM JSON schemas of the hotels and dining tabs
```

Java: add `plan_result_1_23.json` to `ContractExamplesTest` and assert it binds with `placesToVisit().cities().get(0).gems()` non-empty and that `plan_result_1_22.json` binds with `placesToVisit() == null`.

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_contract_123.py`; `cd web && ./mvnw -B -q test -Dtest=ContractExamplesTest`.
- [ ] **Step 3: Implement** models, openapi, example, records; fix the test constructors with `null` / `List.of()` for the new components.
- [ ] **Step 4: Run, expect PASS** — `cd agent && pytest -q tests/test_contract_*.py tests/test_contracts.py` and `cd web && ./mvnw -B -q test`. Expected: all pass, 0 failures.
- [ ] **Step 5: Commit**

```bash
git add agent/app/models contracts web/src agent/tests/test_contract_123.py
git commit -m "feat(contract): 1.23 Google place facts, review summary and places to visit"
```

---

### Task 6: Real-places step and hotels integration

**Files:**
- Create: `agent/app/orchestration/real_places.py`
- Modify: `agent/app/orchestration/enrich.py:540` (in `Enricher.finalize`, after `await self._veg_osm(...)`, before `self._order_dining(...)`), `agent/app/orchestration/postprocess.py:376-386` (`data_sources.hotels` and `.places` become `GOOGLE_PLACES` when used)
- Test: `agent/tests/test_real_places.py`

Confirm with `grep -n "finalize(" agent/app/orchestration` that every pipeline that builds hotels and dining (hybrid, deterministic, both orchestrators) passes through `Enricher.finalize`; a path that does not gets no real places and must be named in the Task 10 handoff lines.

**Interfaces:**
- Consumes: `PlacesClient.text_search`, `PlacesUnavailable`, `place_rank.*`, the Task 5 models.
- Produces:
  - `@dataclass class CityResults: city: str; hotels: list[GPlace] | None; restaurants: list[GPlace] | None; attractions: list[GPlace] | None` (None = not asked or failed)
  - `async def fetch_real_places(client: PlacesClient | None, settings: Settings, req: PlanRequest, brief: TripBrief) -> tuple[list[CityResults], list[Warning_]]`
  - `def to_facts(p: GPlace, official: OfficialDomains, urls: list[str]) -> GooglePlaceFacts` (links via `make_link`, so they pass the agent's link policy and are recorded for provenance)
  - `def apply_hotels(sec: HotelSection, results: list[CityResults], req: PlanRequest, brief: TripBrief, official: OfficialDomains, urls: list[str]) -> int`
  - `Enricher._real_places(self, req, brief, sections, res, on_section) -> None`

Rules for `fetch_real_places`:
- Flag off (`not settings.places_flag`): return `([], [])`, no notice.
- Flag on, `settings.places_key_missing`: `([], [PLACES_KEY_MISSING])`.
- `not req.destination.cities`: `([], [PLACES_NO_CITY])`.
- Cities: `brief.city_plan` in order, de-duplicated by city, first `places_max_cities_per_plan`.
- Per city: hotels (skipped when `req.preferences.accommodation.arranged`), restaurants, attractions; `page_size` 10, 10, 20. All calls through `asyncio.gather` with a semaphore of 3; the counter serialises reservations.
- Each `PlacesUnavailable` maps to one notice per reason (deduplicated): CAP_REACHED -> `PLACES_CAP_REACHED`, STORE_ERROR -> `PLACES_STORE_ERROR`, others -> `PLACES_UNAVAILABLE`.
- Notice copy (INFO, exact):
  - `PLACES_CAP_REACHED`: "Real places from Google were not added for every city: this month's free Google allowance used by this app is spent. The plan shows the usual suggestions and search links."
  - `PLACES_STORE_ERROR`: "Real places from Google were not added: the app could not read its usage counter, so it made no Google request. The plan shows the usual suggestions and search links."
  - `PLACES_KEY_MISSING`: "Real places from Google are switched on but no Google key is set, so none were added."
  - `PLACES_UNAVAILABLE`: "Google places could not be fetched for some cities this time. The plan shows the usual suggestions and search links there."
  - `PLACES_NO_CITY`: "Real places from Google need a city; this plan names only a country, so none were added."

Hotels: for each `CityStay` whose city has a non-empty ranked list (`rank(hotels, MAX_HOTELS)`), set `google_hotels` to `HotelRecommendation(name=..., google=to_facts(...), ai_generated=False, links=[Booking.com search link built exactly as `HotelAgent.finalize` builds it], map_link=facts.maps_link)`, ids `gh1..`; set `sec.data_source = DataSource.GOOGLE_PLACES` when any city got hotels. Nothing else in the section changes.

- [ ] **Step 1: Write the failing tests** (fake `PlacesClient` returning the Task 3 fixtures; fake budget)

```python
async def test_flag_off_no_calls_no_notice():           # client None, flag False -> ([], []), fake called 0 times
async def test_key_missing_notice():
async def test_country_only_no_calls():                 # req.destination.cities == [] -> PLACES_NO_CITY, 0 calls
async def test_arranged_skips_hotels_only():            # kinds called == {RESTAURANT, ATTRACTION}
async def test_city_limit():                            # 5 stay cities, limit 3 -> 9 calls max, cities 1..3
async def test_cap_mid_plan_keeps_partial():            # budget allows 4 -> city 1 full, city 2 partial, one PLACES_CAP_REACHED
async def test_store_error_notice_once():
async def test_google_error_notice_and_fallback():      # HTTP_ERROR on hotels -> google_hotels == [], areas unchanged, PLACES_UNAVAILABLE
async def test_apply_hotels_shape():                    # 5 max, ids gh1.., Booking link host booking.com, data_source GOOGLE_PLACES
async def test_no_google_text_in_llm_prompts():         # full Enricher run with a recording fake LLM and the fixtures:
    assert not any(n in p for p in fake_llm.prompts for n in FIXTURE_NAMES + FIXTURE_REVIEW_SNIPPETS)
def test_real_places_logs_clean(caplog):                # no city name, place name, review text in caplog.text
```

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_real_places.py`.
- [ ] **Step 3: Implement** `real_places.py`, the `_real_places` method (stores the `CityResults` on `self` for Tasks 7 and 8, appends notices to `res.warnings`, calls `on_section` for HOTELS when changed) and the `postprocess` data-source lines.
- [ ] **Step 4: Run, expect PASS** — `cd agent && pytest -q tests/test_real_places.py tests/test_enrich*.py tests/snapshots` (existing snapshot tests must pass WITHOUT updating any snapshot file; `git diff --exit-code agent/tests/snapshots`).
- [ ] **Step 5: Commit**

```bash
git add agent/app/orchestration/real_places.py agent/app/orchestration/enrich.py agent/app/orchestration/postprocess.py agent/tests/test_real_places.py
git commit -m "feat(agent): real hotels from Google Places per stay city"
```

---

### Task 7: Food integration

**Files:**
- Modify: `agent/app/orchestration/real_places.py`, `agent/app/orchestration/enrich.py` (`_real_places`)
- Test: `agent/tests/test_real_places_food.py`

**Interfaces:**
- Produces: `def apply_dining(sec: DiningSection, results: list[CityResults], diet: str | None, official: OfficialDomains, urls: list[str]) -> int`

Rules: for a city with a non-empty `rank(restaurants, MAX_RESTAURANTS)`, remove that city's rows whose `source` is `AI_SUGGESTION` or `ai_generated` is true, keep every other row (OSM vegetarian rows and verified ones), and add Google rows: `source=PlaceSource.GOOGLE_PLACES`, `google=to_facts(...)`, `price_level` from the facts or UNKNOWN, `diet_tags=[]`, `diet_confidence=Confidence.LOW`, `notes` = `f"Found by a Google search for {diet} restaurants; check the menu."` when `diet` else None, `map_link=facts.maps_link`, ids continue the section's `r` numbering. Set `sec.attribution = "Contains data from Google Maps"` when any row was added. A city with no Google results keeps its AI rows and their "verify" labels. Meal placement then runs as today on the resulting rows.

- [ ] **Step 1: Write the failing tests**

```python
def test_replaces_ai_rows_for_city_only():       # Paris AI rows gone, Lyon AI rows kept, OSM veg row in Paris kept
def test_empty_results_keep_ai_rows():           # restaurants == [] or None -> section unchanged (model_dump equal)
def test_diet_note_and_confidence():              # diet "vegan" -> notes text exact, diet_confidence LOW, diet_tags []
def test_attribution_set_only_when_added():
def test_ids_unique_after_merge():
async def test_restaurant_query_uses_diet_word(): # fake client saw "vegan restaurants in Paris, France"
```

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_real_places_food.py`.
- [ ] **Step 3: Implement** `apply_dining` and call it from `_real_places` (then `on_section` for DINING).
- [ ] **Step 4: Run, expect PASS** — `cd agent && pytest -q tests/test_real_places_food.py tests/test_real_places.py tests/snapshots`; snapshots unchanged.
- [ ] **Step 5: Commit**

```bash
git add agent/app/orchestration agent/tests/test_real_places_food.py
git commit -m "feat(agent): real restaurants from Google Places replace AI ones per city"
```

---

### Task 8: Places to visit (top attractions and hidden gems)

**Files:**
- Modify: `agent/app/orchestration/real_places.py`, `agent/app/orchestration/enrich.py`, `agent/app/orchestration/postprocess.py` (put `places_to_visit` on `PlanResult`), `agent/app/models/result.py` only if `EnrichResult` needs the field
- Test: `agent/tests/test_places_to_visit.py`

**Interfaces:**
- Produces: `def build_places_to_visit(results: list[CityResults], official: OfficialDomains, urls: list[str]) -> PlacesToVisitSection | None` (None when no city has a top or gem); ids `pa1..` for top, `pg1..` for gems; `EnrichResult.places_to_visit: PlacesToVisitSection | None = None`.

- [ ] **Step 1: Write the failing tests**

```python
def test_split_into_top_and_gems():         # 20-place fixture -> 6 top, <= 4 gems, disjoint
def test_none_when_no_attractions():        # every city attractions None/[] -> None
def test_plan_result_carries_block():       # postprocess output has places_to_visit; flag off -> None
def test_itinerary_untouched():             # ItinerarySection.model_dump equal before/after (phase 2 is out of scope)
```

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_places_to_visit.py`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — `cd agent && pytest -q tests/test_places_to_visit.py tests/test_real_places*.py tests/snapshots && ruff check . && mypy app`.
- [ ] **Step 5: Commit**

```bash
git add agent/app agent/tests/test_places_to_visit.py
git commit -m "feat(agent): places to visit with hidden gems from Google Places"
```

---

### Task 9: Web, print and Markdown rendering

**Files:**
- Create: `web/src/main/resources/templates/fragments/google-place.html` (one fragment `place(facts)`: rating "4.6 / 5", "(1,234 reviews)", price hint, Maps link, summary block, excerpts block)
- Modify: `templates/plan/hotels.html` ("Real hotels from Google" list above the areas, per stay), `templates/plan/food.html` (Google rows use the fragment and no "AI-suggested, may not exist" label), `templates/plan/itinerary.html` (new "Places to visit" block after the days, "Top attractions" and "Hidden gems" per city), `templates/plan-print.html` (same content, no scripts), `web/src/main/java/com/travelagent/web/export/MarkdownExporter.java` (`hotels`, dining and a new `placesToVisit(StringBuilder, PlanResult)`), `web/.../view/DiningView.java` if it decides the AI label
- Test: `web/src/test/java/com/travelagent/web/view/GooglePlacesTemplateTest.java`, `web/src/test/java/com/travelagent/web/export/MarkdownExporterTest.java`, `web/src/test/java/com/travelagent/web/view/MarkupSafetyTest.java`

Display copy (exact): summary block = summary text, then `disclosure` text ("Summarized with Gemini"), link "Read reviews on Google Maps" to `reviews_link`, link "Report this summary" to `flag_link`. Excerpts heading "Sample of reviews"; each excerpt shows text, then "by {author}" (linked to `author_link` when present). Footer per block "Data from Google Maps". All text via `th:text` (never `th:utext`); all links through `LinkPolicy.toView` (provenance check) and rendered only when it returns a view. Markdown escapes review and summary text with the exporter's existing escaping helper and writes links as `[text](url)` only after the same link check.

- [ ] **Step 1: Write the failing tests**

```java
@Test void hotelsShowGoogleBlockWithAttribution()   // render plan_result_1_23.json: "Summarized with Gemini", "Read reviews on Google Maps",
                                                    // "Report this summary", author name, "Sample of reviews", "Data from Google Maps"
@Test void placeWithoutSummaryShowsNoSummaryBlock()
@Test void placesToVisitShowsTopAndGems()           // "Places to visit", "Hidden gems"
@Test void reviewMarkupIsEscaped()                  // excerpt "<script>alert(1)</script><b>x</b>": HTML contains "&lt;script&gt;", no "<script>alert", no "<b>x"
                                                    // same assertion for plan-print and Markdown (no raw "<script>")
@Test void offPolicyLinkNotRendered()               // reviews_link host evil.example -> no anchor, summary still not shown (all three elements required)
@Test void flagOffOutputIdentical()                 // plan_result_1_22.json rendered by web, print and Markdown equals the committed snapshots
                                                    // (UiSnapshotTest files unchanged) and contains none of the new strings
@Test void markdownHasAttribution()                 // "Summarized with Gemini", "[Read reviews on Google Maps](https://www.google.com/maps/...)"
```

- [ ] **Step 2: Run, expect FAIL** — `cd web && ./mvnw -B -q test -Dtest='GooglePlacesTemplateTest,MarkdownExporterTest,MarkupSafetyTest'`.
- [ ] **Step 3: Implement** the fragment, template blocks and exporter.
- [ ] **Step 4: Run, expect PASS** — `cd web && ./mvnw -B -q test` (full Java suite; `git diff --exit-code web/src/test/resources` shows no snapshot change). Expected: 0 failures.
- [ ] **Step 5: Commit**

```bash
git add web/src
git commit -m "feat(web): show Google places with ratings, review summary and attribution"
```

---

### Task 10: Compose volume, config example, handoff docs

**Files:**
- Modify: `docker-compose.yml` (agent service: env `PLACES_ENABLED: ${PLACES_ENABLED:-false}`, `GOOGLE_PLACES_API_KEY: ${GOOGLE_PLACES_API_KEY:-}`, `PLACES_MONTHLY_CAP: ${PLACES_MONTHLY_CAP:-800}`, `PLACES_MAX_CITIES_PER_PLAN: ${PLACES_MAX_CITIES_PER_PLAN:-3}`, `PLACES_TIMEOUT_S: ${PLACES_TIMEOUT_S:-8}`; `volumes: ["places_usage:/data/places"]`; top-level `places_usage: {}`)
- Modify: `agent/Dockerfile` (runtime stage: `RUN mkdir -p /data/places && chown 10001:10001 /data/places` before `USER 10001:10001`, so the fresh named volume is owned by the app user)
- Modify: `.env.example` (names only, empty values, one comment each: `PLACES_ENABLED=false`, `GOOGLE_PLACES_API_KEY=`, `PLACES_MONTHLY_CAP=800`, `PLACES_MAX_CITIES_PER_PLAN=3`; replace the old line-121 comment)
- Modify: `README.md` (lines 170-175: the key alone no longer enables Places), `CLAUDE.md` "Current status" (one new first bullet), `docs/STATUS.md` (first bullet)
- Test: `agent/tests/test_compose_places.py`

- [ ] **Step 1: Write the failing test**

```python
def test_compose_places_volume_and_defaults():
    c = yaml.safe_load(COMPOSE.read_text())
    a = c["services"]["agent"]
    assert "places_usage:/data/places" in a["volumes"] and "places_usage" in c["volumes"]
    assert a["read_only"] is True and a["environment"]["PLACES_ENABLED"] == "${PLACES_ENABLED:-false}"
    assert "ports" not in a

def test_env_example_has_no_key_value():
    assert re.search(r"^GOOGLE_PLACES_API_KEY=\s*(#.*)?$", ENV_EXAMPLE.read_text(), re.M)
```

- [ ] **Step 2: Run, expect FAIL** — `cd agent && pytest -q tests/test_compose_places.py`.
- [ ] **Step 3: Implement** the compose, Dockerfile and `.env.example` changes; write the handoff bullets (branch, contract 1.23 additive, flags and defaults, counter path and volume, fail-closed behaviour, the SKU tier found in Task 3, fixtures UNVERIFIED, not rebuilt and not run live unless it was, deploy agent before web, rollback `PLACES_ENABLED=false`, test counts from the final run).
- [ ] **Step 4: Run, expect PASS** — `cd agent && pytest -q tests/test_compose_places.py && ruff check . && mypy app`; then the full suites once: `cd agent && pytest -q` and `cd web && ./mvnw -B test` (use `caffeinate -i` on macOS; record the counts in the handoff lines).
- [ ] **Step 5: Commit**

```bash
git add docker-compose.yml agent/Dockerfile .env.example README.md CLAUDE.md docs/STATUS.md agent/tests/test_compose_places.py
git commit -m "chore: Places counter volume, config names and handoff notes"
```

---

### Task 11: The user's Google Cloud steps (text only, no code)

**Files:**
- Modify: `docs/STATUS.md` (a "Human task H-P1: Google Places setup" list under the first bullet), `README.md` (same list, short)

The implementer does not perform any of these steps, never asks for the key in chat and never prints it. Write this list verbatim:

1. Create a Google Cloud project for TravelAgent.
2. Attach a billing account (Google requires a card even for the free allowance).
3. Enable "Places API (New)" only.
4. Create an API key and restrict it: API restriction "Places API (New)" only; application restriction to the server's public IP.
5. In Quotas, set the Places API (New) Text Search requests per day to 30.
6. In Billing, create a budget for the project of USD 1 with email alerts at 50%, 90% and 100%.
7. Check on the SKU details page that the tier found in Task 3 is the one billed, and that the free monthly allowance is at least 1,000 calls.
8. Put the key in `.env` as `GOOGLE_PLACES_API_KEY` (never in chat, never in git), set `PLACES_ENABLED=true`, restart the agent, then the web.
9. After the first real plan, record one real Text Search response shape (no key, no traveller data) so the UNVERIFIED fixtures can be replaced.

- [ ] **Step 1: Write the list into both files.**
- [ ] **Step 2: Check** — `grep -n "H-P1" docs/STATUS.md README.md` shows both; `git diff --stat` shows only these two files.
- [ ] **Step 3: Commit**

```bash
git add docs/STATUS.md README.md
git commit -m "docs: Google Cloud setup steps for Places (human task H-P1)"
```
