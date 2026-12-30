# PLAN amendment A9: cycle 3 fixes (Beirut to Berlin/Munich review, after A8)

**Precedence:** overrides `PLAN.md` and A1 to A8 where they conflict. The input is `CYCLE_REVIEW_3.md` (cited as R1..R10, its ranked enhancements). The hard rules from `CLAUDE.md` / `SECURITY.md` stay as they are: HMAC between web and agent, the SSRF guard (`services/netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, no PII in logs or queries (place name, city, ISO2, IATA code and month only), no passport numbers, secrets from env only, only `web` published on 127.0.0.1, and `contracts/` as the single source of truth. Fetch sources stay limited to official government pages, airline official sites, OSM Nominatim/Overpass (the two configured hosts only) and restaurants'/hotels' own sites. No Wikipedia, no Wikivoyage, review sites never fetched, VFS/TLS/BLS and rail operators link-only, and no bot-detection bypass (a 403/429 is never retried with other headers).

**User decisions that bind this plan (2026-12-02):**
- **D1 Overpass.** Retry once on 502/504 with polite backoff. A SHORT breaker for 502/504, the long one stays for 429. Only `overpass-api.de`: no new hosts, no URL list, no self-hosting. The "found only elsewhere" check runs whenever Nominatim ran, even when Overpass is down. SSRF guard, allowlist, pacing, JSON-only and size caps unchanged.
- **D2 Restaurants.** A restaurant that serves vegetarian dishes is fine (OSM `diet:vegetarian=yes|only`, also `diet:vegan`, and website/menu evidence). The OSM list ranks `only` first but includes `yes`. Unverified AI names stay **kept and flagged** (A6 decision stands); verified names go first.
- **D3 Matcher and wrong city.** Fix the name matcher (`name:en`, alternative names, `place=square`/monuments, diacritics). Add a deterministic wrong-city guard: hotels, restaurants and itinerary places that match only in another stay city are moved or dropped, with a notice.
- **D4 Hotels.** Respect the price level (MID never yields 5-star names), a stars check from OSM where available, area suggestions by default, and a per-section place-check time budget.
- **D5 Budget.** Warn when the margin is smaller than an unpriced between-cities leg. Never mark transfers "free" in the lean list. Deutschlandticket (EUR 66.80 from Jan 2027, verified below) or a distance-based rail rate as a labelled planning figure, never invented.
- **D6 Visa text and flights text.** Role-bound dates (the booking key says what the date means) and a validator that rejects AI text claiming "non-stop" or a "price" without evidence.
- **D7 Day trips.** Apply the distance filter and ranking before truncating Overpass results.
- **D8 Human-only data tasks** stay listed as outstanding (A9.12). No new data without a verified source.

**Do now:** Waves 0 to 5 (A9.1 to A9.11). **Later:** A9.L (not part of this cycle's acceptance).

## A9.0 Code facts this plan relies on (checked 2026-12-02 against `main`)

1. `tools/place_verify.py`: `BREAKER_STATUSES = {429, 502, 503, 504}`, `BREAKER_TTL_S = 900`. `_get_json()` trips the breaker on the first such status **or on any response carrying `Retry-After`**, with no retry. The breaker (`politeness.CircuitBreaker`) is process-wide (`shared_osm_state()`) but **keyed by host**: an Overpass trip does not block Nominatim. `CircuitBreaker.trip(host, reason)` has one TTL per breaker instance.
2. `enrich.Enricher.run` calls `_find_nearby` first (Overpass), then the tabs; `_veg_osm` and every bulk place check use the same Overpass host, so one 502 in `_find_nearby` makes every later Overpass call raise `_Down("breaker open")` for 900 s.
3. `PlaceVerifier._verify_city`: the only path to NOT_FOUND and to `_elsewhere()` is `elif ran_all and not overpass_down:` (line 517). With Overpass down, a name Nominatim did not match becomes UNCHECKED even though Nominatim ran.
4. `_elsewhere()` runs only for `kind in ("hotel", "restaurant")`, one name-only Nominatim query (limit 3), and returns a bool. It never says **which** city the name was found in.
5. `place_verify._nominatim()` sends `q`, `format=jsonv2`, `limit`, optional `extratags=1`. No `namedetails`, no `accept-language`. `extratags=1` already returns `stars` when tagged.
6. `services/place_match.match()` compares the AI name with `OsmCandidate.name` only. Overpass candidates already carry every tag (`name:en`, `alt_name`, …) in `c.tags`, but they are never read. `build_overpass_query()` matches `["name"~"^(…)$",i]` only. `fold()` strips diacritics but does not map `ü`↔`ue` or `ß`↔`ss`. `type_consistent("attraction")` has no `place=square`, `highway=pedestrian`, `barrier=city_gate` or `boundary=protected_area`; `"area"` has no `square`.
7. `name_similarity("Hotel Adlon", "Hotel Adlon Kempinski Berlin")` returns **0.9** (subset rule, `hotel` is generic, 2 tokens), so it would match (see A9.0b).
8. `enrich._verify_places` shares one `place_verify_deadline_s` (40 s) and one `place_verify_max_places` (30) across ITINERARY, DINING and HOTELS (`_place_spent`, `_places_used`). HOTELS runs last. `nominatim_calls` is per `PlaceVerifier` instance (one per section).
9. `tools/nearby_candidates.build_query` ends with `out tags center 40;` and `rank_candidates` filters `min_km` afterwards. Overpass returns elements in id order, so the 40 can all be in-city.
10. `tools/veg_restaurants.build_query` ends with `out tags center 60;` over a 4 km radius **before** `rank_candidates` ranks `only` > `yes`. The ranking already includes `yes` and ranks `only` first (D2 is met in the ranker), but in a dense city the 60 returned elements may contain no `only` place at all. Same defect class as fact 9 (not in the review).
11. `orchestration/places.py`: `drop_elsewhere_hotels` / `drop_elsewhere_restaurants` drop on `elsewhere`. Nothing moves an item to another stay city. `itinerary_queries` sends each place with its own day's city only.
12. `tabs.hotels_plan` and `tabs.dining_plan` both take `named=settings.llm_allow_named_places` (default true). `validate_hotels`/`_hotel_rec` never look at `budget_level` or stars.
13. `services/lean_plan._lean_item` sets cost 0 for every NEUTRAL item (`if kind in (NEUTRAL, FREE) and (cost is None or kind == NEUTRAL)`), overwriting a priced transfer. `fragments/lean-plan.html` renders amount 0 as "free". **The 0 also has a job:** `budget._compute` (lean ACTIVITIES loop) charges one activity-day rate for any lean item with `estimated_cost is None and source_item_id`, and adds any item with cost > 0 as an activity. A plain "keep the real cost" fix would charge transfers and meals as activities and double-count the INTERCITY line.
14. `services/budget.intercity_missing_warning` emits LOW `BUDGET_INTERCITY_MISSING` and never compares the gap with the margin. `cost_levels.yaml` `intercity_rail_per_km` has NL only (`mid: 0.18`, `high: 0.33`). `transfers.intercity_legs` uses airport coordinates.
15. `country_facts.yaml` has no `transit_pass`, `emergency_numbers` or `border_note` rows and no `plug_types` rows. `EssentialsSection.emergency_numbers: list[EmergencyNumber]` already exists in the contract.
16. `orchestration/visa_explain.explain_facts` sends `"dates": {t.kind.value.lower(): date}` → keys `earliest`, `book_appointment`, `latest`, `travel`. `validate()` checks `numbers_grounded` only. The BOOK_APPOINTMENT date is `max(book_by, today)` (a recommended deadline, `visa_checklist.py:806`).
17. `synthesizer.validate_flights_summary` checks length and `numbers_grounded` only. `overview_consistent` (A8.2d) holds the non-stop / FLOOR-price rules but is applied to the overview only.
18. `flight_research._process_results`: when `_NONSTOP_RE` matches, both endpoints of a leg are in the text and `0 < len(named) <= 2`, **all** named carriers go into `run.nonstop`. No negation check. A carrier whose hub is an endpoint (ME: BEY) and that is not in `run.nonstop` gets **no option at all** (`hub in (origin, dest)` → skipped).
19. `web/.../view/FlightView.java:328`: `sourceLine = "Seen on " + first.domain()` from the first observation, also when the headline figure is a FLOOR.
20. Contract is 1.6 (`contracts/openapi.yaml`, `PlanResult.contract_version = "1.6"`). `Warning_.code` is a free string (new codes need no enum change). `VerifyStatus = {VERIFIED, NOT_FOUND, UNCHECKED}`.
21. `_PLACE_CACHE` is an in-memory `ResultCache`; the agent container is `read_only: true` with a tmpfs `/tmp`.
22. `tests/test_place_verify.py` has `FakeWeb` (canned Overpass/Nominatim/search/page responses) and an injectable `Clock`. `tests/test_plan_snapshot_cycle2.py` stubs `PlaceVerifier.verify`, `find_nearby` and `find_veg_restaurants` at the enrich level.

**Verified source (architect, 2026-12-02):** `https://www.bahn.de/angebot/regio/deutschland-ticket` states the Deutschlandticket costs EUR 63 per month now, **EUR 66.80 per month from 1 January 2027**, and is not valid on DB Fernverkehr trains (IC, EC, ICE). The T3 owner re-opens the page and records it (A9.9).

## A9.0b Review claims rejected or corrected

| Claim (R#) | Verdict | Why / what A9 does instead |
|---|---|---|
| R1c ordered Overpass URL list, `overpass.private.coffee` fallback | **Rejected (D1)** | Only `overpass-api.de`. `PLACE_VERIFY_OVERPASS_URL` stays a single URL; its validator is unchanged. |
| R1d self-hosted Overpass compose profile | **Rejected (D1)** | No self-hosting this cycle. The policy risk of the main instance is recorded in A9.14. |
| R1b "breaker opens on a second 502/504" | **Accepted, made precise** | 503 and any `Retry-After` on a non-502/504 response keep the long breaker (900 s) with no retry; 502/504 get one retry, then a 120 s breaker (A9.1). |
| R1 "the breaker is process-wide" | **Correct but incomplete** | It is keyed by host (fact 1). Nominatim stayed usable; only the code path (fact 3) blocked NOT_FOUND. |
| R2 "Hotel Adlon vs Hotel Adlon Kempinski Berlin probably scores below 0.85" | **Wrong** | It scores 0.9 (fact 7). The Adlon problem is the price level (A9.5), not the matcher. |
| R3a "one bulk query per other stay" for the cross-city check | **Changed** | The existing name-only Nominatim query (fact 4) already returns hits anywhere; A9.3 tests those hits against the other stays' bboxes (no extra bulk query, same cap). |
| R4a "named hotels only from a server-built OSM list (L1)" | **Deferred** | Area mode by default now (D4); the OSM hotel list stays A8.L1. |
| R4/R5 "show AI restaurant/hotel names only when VERIFIED" (R5a [ASK]) | **Rejected (D2)** | Kept and flagged; verified names are ordered first (A9.6). |
| R5b persist the OSM cache on disk | **Deferred to A9.L1** | The agent root fs is read-only (fact 21); it needs a named volume and a review. Not needed for D1. |
| R7a DE rail rate from DB fares | **Human data task** | No per-km DB fare table was verified. Not invented; listed in A9.12 (H5). D5's margin guard covers the risk now. |
| R7c "cap local transport at pass × months" | **Accepted with a guard** | Only when every traveller is ADULT or SENIOR (pass rules for children/teens were not verified). |
| R7d city coordinates for leg distance | **Deferred to A9.L2** | Needs the Nominatim city cache plumbed into the pure budget path. The guard (A9.7) uses the airport distance, which is the lower figure, and is labelled "about". |
| R9 "a non-nonstop carrier with no evidence gets `stops=None`" | **Corrected** | Such a carrier (hub at an endpoint) gets no option at all today (fact 18). After A9.10 ME simply disappears unless it has price evidence; no new option type. |
| R10b `emergency_numbers` and `border_note` rows in code | **Code support only (D8)** | The loader and rendering are added; the rows (112, EES) are human data tasks (H3, H4). Nothing is shipped without a verified source. |
| R6c events, R3c `landmarks.yaml` | **Later** | A8.L3 / A9.L3. |

Every other claim in R1 to R10 was confirmed in the code (facts 1 to 22).

## A9.1 R1: Overpass reliability (D1)

Files: `services/politeness.py` (one optional parameter), `tools/place_verify.py`, `config.py` (T2).

- **Breaker TTL per trip.** `CircuitBreaker.trip(host, reason, ttl_s: float | None = None)`: `ttl_s` overrides `self.ttl_s` for this trip only. Callers that pass nothing behave as today (flight research unchanged).
- **`PlaceVerifier._get_json(url, host, pacer, timeout, *, time_left: float)`** (callers pass the remaining deadline):
  - Loop over at most 2 attempts. Each attempt: breaker open → `_Down("breaker open")`; then the request through `pacer.slot(host)` exactly as today (same headers, same `fetch_raw` policy, `max_bytes=512_000`, JSON content types).
  - `BlockedURL` (SSRF refusal or transport failure) → `_Down` as today, no retry.
  - Status 429 or 503, or `Retry-After` present with a status that is not 502/504 → `breaker.trip(host, "status_<n>")` with the long TTL (`BREAKER_TTL_S = 900`), `_Down("throttled")`. Never retried.
  - Status 502 or 504:
    - Retry only when `host == self.ovp_host` and this is attempt 1. `wait = max(settings.osm_retry_backoff_s, retry_after)` where `retry_after` is the header parsed as an integer number of seconds (0 to 3600; an HTTP-date or junk is ignored).
    - Retry only if `retry_after <= settings.osm_retry_after_max_s` and `wait + 2 < time_left`. Sleep with `self._sleep(wait)` (new attribute: the injected `sleep`, else `asyncio.sleep`), then loop (the pacer still enforces its 2 s spacing).
    - Otherwise, or when the retry also returns 502/504: `breaker.trip(host, "status_<n>", ttl_s=settings.osm_breaker_transient_s)` (120 s), `_Down("gateway")`.
    - Nominatim 502/504: no retry, short breaker.
  - Other status ≥ 400 → `_Down(f"http_{n}")`, no breaker (unchanged).
  - New counters on the verifier: `self.retries`, `self.overpass_down` (set True whenever an Overpass call ends in `_Down`). The `place_verify` log line adds `retries=%d overpass_down=%d` (counts only).
- **Decouple the elsewhere check (fact 3).** In `_verify_city`, replace `elif ran_all and not overpass_down:` with `elif ran_all:`. A miss whose Nominatim lookup ran becomes NOT_FOUND (with the A9.3 elsewhere/other-city result) whatever the state of Overpass. Names not looked up because the Nominatim cap was reached stay UNCHECKED. Update the comment ("Overpass is a bulk shortcut only") to match.
- `nearby_candidates.find_nearby` and `veg_restaurants.find_veg_restaurants` pass `time_left=deadline - clock()` through `verifier.overpass_query(query, time_left)` (its signature already has `time_left`; forward it to `_get_json`).
- **One user-facing line when OSM was busy.** `NearbyResult.outcome`, `VegResult.outcome` and every `PlaceVerifier.overpass_down` are collected by the Enricher (A9.11). When any is DOWN: one INFO warning `OSM_BUSY`: "The map service was busy, so {parts} could not be fully checked this time." `parts` = the affected subset of "day trips", "the vegetarian list", "place checks", joined with commas and "and". The per-section `PLACE_VERIFY_UNAVAILABLE_*` warnings stay.
- Nothing else changes: no new host, no header change, no parallel requests, same pacer, same allowlist, same SSRF path.
- Tests (`tests/test_place_verify.py`, extend `FakeWeb` with a per-host status queue, e.g. `statuses={"overpass-api.de": [502, 200]}`; fake clock):
  - `test_overpass_502_retried_once_then_ok`: first 502, then 200 → result returned; `retries == 1`; `breaker.is_open("overpass-api.de") is False`; the fake clock advanced ≥ 8 s.
  - `test_overpass_502_twice_short_breaker`: 502, 502 → `_Down`; breaker open; after advancing the clock 121 s it is closed; at 119 s it is open.
  - `test_overpass_429_not_retried_long_breaker`: exactly 1 request; open at 899 s.
  - `test_overpass_503_not_retried`.
  - `test_retry_after_too_long_no_retry`: 504 with `Retry-After: 120` → 1 request, short breaker.
  - `test_retry_respects_deadline`: `time_left = 5` → no retry.
  - `test_nominatim_502_not_retried`.
  - `test_elsewhere_runs_when_overpass_down`: Overpass 502/502, Nominatim up, a hotel query "Hotel Sacher" for Berlin whose city lookup misses and whose name-only hits are in Vienna → status NOT_FOUND, `elsewhere is True` (was UNCHECKED).
  - `test_missed_names_not_found_not_unchecked_when_overpass_down`.
  - `test_breaker_trip_ttl_override` (`tests/test_politeness.py` new or existing politeness test file).
  - `tests/test_web.py` and the netguard tests stay green unchanged.
- AC: with one transient 502 the vegetarian list, the nearby candidates and the bulk check all run. With Overpass hard down, missed names are NOT_FOUND and Sacher-like names are dropped.

## A9.2 R2: name matcher (D3)

Files: `services/place_match.py`, `tools/place_verify.py` (`_nominatim` only), `orchestration/places.py` (district marking).

- (a) **Nominatim parameters.** `_nominatim` always adds `namedetails=1` and `accept-language=en` (static values, never traveller data). `candidates_from_nominatim` copies `namedetails` keys `name`, `name:en`, `int_name`, `alt_name`, `old_name`, `official_name`, `short_name` into `tags` with `setdefault` (values `str`, stripped).
- (b) **Name variants.** New `place_match.NAME_KEYS = ("name", "name:en", "int_name", "alt_name", "old_name", "official_name", "short_name")` and `name_variants(c: OsmCandidate) -> list[str]`: `c.name`, then each key's value, `alt_name`/`old_name` split on `;`, each through `sanitize_name`, de-duplicated by `fold`, at most 8.
- (c) **Umlaut transliteration.** New `translit(text) -> str`: before `fold`, map `ä→ae, ö→oe, ü→ue, Ä→Ae, Ö→Oe, Ü→Ue, ß→ss`, then `fold`. `name_similarity(a, b)` returns `max(current score, current score computed on translit(a), translit(b))`. `fold()` itself is unchanged (cache keys and other callers keep their behaviour).
- (d) **`match()`** uses `max(name_similarity(name, v) for v in name_variants(c))`. Threshold `SIMILARITY_MIN = 0.85`, bbox/3 km rule and type check unchanged.
- (e) **Types.** `type_consistent("attraction")` also accepts `place == "square"`, `highway == "pedestrian"`, `barrier == "city_gate"`, `boundary == "protected_area"`, `historic` any value (already), `tourism == "attraction"` (already). `"area"` also accepts `place == "square"`. `"any"` follows.
- (f) **Overpass bulk query.** `build_overpass_query(names, bbox)` returns a union over three keys:
  `[out:json][timeout:20];(nwr["name"~"^(A)$",i](bb);nwr["name:en"~"^(B)$",i](bb);nwr["alt_name"~"^(B)$",i](bb););out tags center 50;`
  - `B` = the escaped names as today. `A` = the same names with diacritic-insensitive groups built by new `overpass_diacritic_regex(name)`: each base letter `a e i o u c n y` becomes an alternation group, e.g. `a` → `(a|à|á|â|ã|ä|å)`, `u` → `(u|ù|ú|û|ü)`, `c` → `(c|ç)`, `n` → `(n|ñ)`; the digraphs `ae`/`oe`/`ue` → `(ae|ä)`/`(oe|ö)`/`(ue|ü)`; `ss` and `ß` → `(ss|ß)`. **Alternation, never bracket classes** (multi-byte UTF-8 inside `[…]` is unsafe in Overpass regex). The `,i` flag stays.
  - `OVERPASS_MAX_NAMES` becomes 12. The builder splits a chunk in half until `len(quote(query, safe=""))` ≤ 6,000 characters; `_verify_city` iterates the returned list of queries (`build_overpass_queries(...) -> list[str]`; keep `build_overpass_query` as a thin wrapper returning the first for old tests).
- (g) **Generic district names.** New `place_match.GENERIC_AREA_NAMES = {"old town", "old city", "city centre", "city center", "town centre", "centre", "center", "downtown", "historic centre", "historic center", "altstadt", "innenstadt"}` (folded). New `places.mark_districts(sec: ItinerarySection | HotelSection) -> int`: an AI item whose `place.name` (itinerary) or area name (hotels in area mode) folds to one of these gets `verification = PlaceVerification(status=VerifyStatus.DISTRICT, checked_on=today)` and is **not** sent to the place check (`itinerary_queries` / `hotel_queries` skip items whose verification is already DISTRICT). Java shows a neutral "District, explore on foot" badge instead of "may not exist" (J2).
- Tests (`tests/test_place_match.py`, `tests/test_place_verify.py`; hand-written Nominatim JSON with `namedetails`, never copied pages):
  - `test_match_name_en_brandenburg_gate`: candidate `name="Brandenburger Tor"`, `tags={"name:en": "Brandenburg Gate", "barrier": "city_gate", "tourism": "attraction"}` inside the Berlin bbox → matched for "Brandenburg Gate".
  - `test_match_nymphenburg_palace_name_en`: `"Schloss Nymphenburg"` with `name:en="Nymphenburg Palace"`.
  - `test_marienplatz_square_type_ok`: Nominatim item `category=place, type=square` → VERIFIED for kind `any`.
  - `test_translit_muenchen`: `name_similarity("Cafe Muenchner Freiheit", "Café Münchner Freiheit") >= 0.85`.
  - `test_alt_name_split`: `alt_name="Museumsinsel;Museum Island"` matches "Museum Island".
  - `test_berlin_food_market_still_not_found`: no candidate ≥ 0.85 → NOT_FOUND.
  - `test_overpass_query_union_keys`: the query contains `nwr["name"~`, `nwr["name:en"~`, `nwr["alt_name"~` and `(u|ù|ú|û|ü)` for a name with `u`; no `[` inside the value regex.
  - `test_overpass_query_length_split`: 12 long names → every query ≤ 6,000 encoded chars.
  - `test_nominatim_params_static`: the URL has `namedetails=1` and `accept-language=en`, and no other new parameter.
  - `test_old_town_is_district_not_queried`.
  - `test_similarity_threshold_unchanged` (0.85).
- AC: for the snapshot fixtures, Brandenburg Gate, Marienplatz and Nymphenburg Palace are VERIFIED; "Old Town" is DISTRICT; at most 2 of the review's 8 unchecked names stay unchecked.

## A9.3 R3: wrong-city guard (D3)

Files: `tools/place_verify.py` (`_elsewhere`, `verify`, `PlaceResult`), `orchestration/places.py`, `orchestration/tabs.py` (new `relocate_wrong_city`, chunk payload, theme check), `agents/prompts/itinerary_chunk_ai.md` (and `itinerary_ai.md`), `orchestration/enrich.py` (wiring in A9.11).

- **Verifier.**
  - `PlaceVerifier.verify(queries, other_cities: list[tuple[str, str]] | None = None)`: `other_cities` = the trip's stay cities `(city, ISO2)` from `brief.city_plan` (de-duplicated). For a query of city X, the "other stays" are the entries whose folded city ≠ fold(X).
  - `PlaceResult.other_city: str | None = None` (internal dataclass field, not contract).
  - `_elsewhere(q, bbox, center, time_left, others)` returns `tuple[bool, str | None, pm.OsmCandidate | None]` = (elsewhere, other_city, hit):
    - Kinds: `hotel`, `restaurant`, `attraction`, `any`, `area` (was hotel and restaurant only). Same flag `place_verify_elsewhere_check`, same cap `place_verify_max_nominatim`, same `time_left > 1` rule.
    - One name-only Nominatim query, **limit 5** (was 3), with the A9.2 parameters. `named` = hits with best variant similarity ≥ 0.85 and `type_consistent(q.kind, tags)`.
    - No named hit → `(False, None, None)`. Any named hit inside the own bbox or ≤ 3 km of the own centre → `(False, None, None)`.
    - Otherwise, for each other stay in trip order: resolve its `CityGeo` with `self._city(...)` (cached; does not count against the per-name cap) and take the first named hit inside its bbox or ≤ 3 km from its centre → `(True, other_city, hit)`.
    - Otherwise `(True, None, None)` (found only outside the trip; the A8.5 drop rule).
  - In `_verify_city`, the NOT_FOUND branch stores `elsewhere`, and when `other_city` is set it stores `results[q.key] = self._verified(q_other, hit)` with `q_other = PlaceQuery(q.key, q.name, other_city, other_country, q.kind)`, `elsewhere=True` and `other_city=other_city`. The item thus carries an honest VERIFIED for its **new** city.
  - Log adds `other_city_hits=%d` (count only).
- **Apply (pure, `places.py`).** All functions return counts, never names.
  - `relocate_hotels(sec, results) -> tuple[int, int]` (moved, dropped): a recommendation with `other_city` moves to that stay's `recommendations` if that stay exists and has < 4 entries and no entry with the same folded name; otherwise dropped. `elsewhere` without `other_city` → dropped (existing rule, replaces `drop_elsewhere_hotels`, keep the old name as an alias).
  - `relocate_restaurants(sec, results) -> tuple[int, int]`: `other_city` → `rest.city = other_city` (kept, re-ordered by A9.6); `elsewhere` without `other_city` → dropped (replaces `drop_elsewhere_restaurants`).
  - `tabs.relocate_wrong_city(section, infos, results, official, urls) -> tuple[int, int]` for the itinerary:
    - Build the list of `(day, item, other_city)` from `results` **before** mutating (results are keyed `i:{day}:{idx}`).
    - Target days = `infos` of `other_city` with kind `FULL` whose day has < `MAX_DAY_ITEMS` items and no item with the same `norm_place`. Pick the one with the fewest non-filler place items (ties: the earliest day). Insert the item before that day's filler items. No target → drop.
    - A source FULL day left with no non-filler place item gets the `rule_day(info, …)` items (the existing rule fill).
    - Items on ARRIVAL/DEPARTURE/TRANSFER days may be moved away but are never moved onto those days.
  - `apply_itinerary` runs first (so the verification travels with the item).
- **Notice.** When moved + dropped > 0 across the three sections: one INFO warning `PLACES_WRONG_CITY`: "{m} suggestion(s) belonged to another city of your trip and were moved there; {d} were removed." (counts only; omit a zero clause).
- **Prompt hint (cheap, reduces how often the guard fires).** `itinerary_chunk_payload` adds `"other_stays": [cities of the trip not in this chunk's days]` (city names only). Prompt rule: "Never use a place that is in one of other_stays; every place must be in the city of its day."
- **Theme check (R3, A8.7f was prompt-only).** In `parse_itinerary_days`, when neither `nature` nor `flowers_gardens` is in `plan.interest_tags` and the theme matches `(?i)\b(garden|gardens|flower|flowers|park|parks)\b`, the theme becomes `None` (the template then shows no theme; `ensure_day_trip` may still set "Day trip"). Count in `out.dropped_themes` (log only).
- Tests (`tests/test_place_verify.py`, `tests/test_enrich_places.py`, `tests/test_tabs_itinerary.py`):
  - `test_neues_museum_munich_day_moved_to_berlin`: Day 7 (Munich, FULL) "Neues Museum", Munich lookup misses, name-only hits in Berlin (bbox) and Nuremberg → `other_city == "Berlin"`; after relocation the item is on a Berlin FULL day with VERIFIED, and no Munich day contains it.
  - `test_wrong_city_dropped_when_no_room`: every Berlin FULL day is full → dropped, Munich day rule-filled.
  - `test_same_name_both_cities_not_moved`: a hit inside Munich and one in Berlin → `elsewhere is False`.
  - `test_hotel_sacher_dropped_overpass_up_and_down`: parametrised Overpass 200/502 → dropped both times.
  - `test_restaurant_moved_to_other_stay`: a Berlin-only restaurant suggested for Munich → `city == "Berlin"`.
  - `test_area_wrong_city_dropped` ("Schwabing" for a Berlin stay with hits in Munich).
  - `test_elsewhere_cap_shared`: the name-only queries count against `place_verify_max_nominatim`.
  - `test_chunk_payload_other_stays`.
  - `test_garden_theme_removed_without_tag` / `test_garden_theme_kept_with_flowers_gardens`.
  - `test_no_names_in_logs` (extend `test_logging_redaction.py` with "Neues Museum", "Hotel Sacher").
- AC: no itinerary, hotel or restaurant item stays in a stay city where it does not exist while it exists in another stay city of the trip.

## A9.4 R4c: per-section place-check budget (D4)

Files: `orchestration/enrich.py` (`_verify_places`), `config.py` (T2).

- New settings `place_verify_itinerary_s` (20), `place_verify_dining_s` (10), `place_verify_hotels_s` (10).
- In `_verify_places`: `total_left = place_verify_deadline_s − self._place_spent`; `allowance = min(section_s[step], total_left, self.sched.budget_s() − MIN_PLACE_BUDGET_S)`. Skip when `allowance < 3` (was `left < 5`). Unused time of an earlier section stays in `total_left`, so later sections may use up to their own cap.
- Place-count share: `section_max = min(max_places − self._places_used, {ITINERARY: ceil(0.6 × max_places), DINING: ceil(0.2 × max_places), HOTELS: ceil(0.2 × max_places)}[step])` → 18 / 6 / 6 at the default 30.
- `eff = s.model_copy(update={"place_verify_deadline_s": allowance, "place_verify_max_places": section_max})` (the verifier and its validators are unchanged).
- Tests (`tests/test_enrich_places.py`): `test_hotels_get_time_after_long_itinerary` (fake clock: itinerary uses 35 s of 40 → hotels still get min(10, 5) = 5 s and run; with 39 s used → skipped with `allowance < 3`), `test_section_place_count_share`, `test_itinerary_capped_at_20s`.
- AC: the HOTELS place check runs in the snapshot even after a full itinerary check.

## A9.5 R4: hotels at the right price level (D4)

Files: `config.py` (T2), `orchestration/tabs.py` (`hotels_plan`), `orchestration/places.py` (new `drop_overtier_hotels`), `agents/prompts` hotels rule strings in `tabs.py` (`_HOTELS_RULE_NAMED`).

- **Area mode by default.** New `hotels_named: bool = False` (`HOTELS_NAMED`). `hotels_plan(...).named = settings.llm_allow_named_places and settings.hotels_named`. Dining keeps `llm_allow_named_places`. The existing area schema, `_hotel_rec` area branch ("Stay around {area}", Booking.com search with dates and stars) and `ensure_hotel_coverage` are reused unchanged.
- **Stars check (named mode).** `places.drop_overtier_hotels(sec, results, level: str, min_stars, max_stars) -> int`, called after `apply_hotels`:
  - Parse `results[key].tags.get("stars")` from VERIFIED OSM hits: leading integer 1 to 7 (`"4S"` → 4, `"5"` → 5); anything else → unknown, keep.
  - `max_stars` set → drop when stars > `max_stars`. Else `min_stars` set → no tier drop. Else `MID` → drop when stars ≥ 5; `LOW` → drop when stars ≥ 4; `HIGH` → keep.
  - Log `hotels_tier_dropped n=%d`. `ensure_hotel_coverage` runs afterwards, so a stay never ends up empty.
  - Unverified or website-verified names have no stars and are kept and flagged (A6 rule).
- **Prompt (named mode only).** `_HOTELS_RULE_NAMED` adds: "Match budget_level: for MID name mid-range hotels (no luxury or 5-star landmark hotels); for LOW name hostels, budget chains or guest houses."
- Tests (`tests/test_tabs_hotels.py`, `tests/test_enrich_places.py`):
  - `test_hotels_area_mode_default`: default settings → `plan.named is False`, schema key `areas`, every recommendation title starts "Stay around".
  - `test_hotels_named_needs_both_flags`.
  - `test_stars_5_dropped_at_mid` (OSM fixture `stars=5` for "Hotel Adlon Kempinski Berlin").
  - `test_stars_4_dropped_at_low`, `test_stars_kept_at_high`, `test_stars_kept_with_min_stars`, `test_max_stars_respected`, `test_stars_unparsable_kept`.
  - `test_coverage_after_tier_drop` (Munich empties → coverage note).
- AC: the snapshot shows two areas per city with search links and no hotel names; in the named-mode variant no `stars ≥ 5` hotel appears at MID.

## A9.6 R5: vegetarian dining (D2)

Files: `tools/veg_restaurants.py` (query), `orchestration/tabs.py` (new `order_restaurants`), `orchestration/tabs.py` `_DINING_RULE_NAMED` and `agents/prompts/dining_ai.md`, `orchestration/enrich.py` (call in A9.11).

- **Query: rank before truncation (fact 10).** `build_query(tags, lat, lon, radius_km)` emits two sets:
  `[out:json][timeout:20];(nwr[amenity~A][T1="only"]["name"](around);…per tag…)->.o;(nwr[amenity~A][T1="yes"]["name"](around);…)->.y;(.y; - .o;)->.y;.o out tags center 30;.y out tags center 30;`
  where `T1…` are `wanted_tags(diets)` (VEGETARIAN → `diet:vegetarian` and `diet:vegan`; VEGAN only → `diet:vegan`). `OVERPASS_LIMIT` becomes the per-set constant `OVERPASS_LIMIT_PER_SET = 30`. `rank_candidates` is unchanged (`only` > `yes`, then website, then distance) and still includes `yes`. Cache key gets a `v2` token.
- **Order in the tab.** `tabs.order_restaurants(dining, diets) -> None`, stable sort by:
  1. OSM rows with level `only` (`id` starts `osm_r`, `diet_evidence` contains `=only`);
  2. other OSM rows (`yes`);
  3. AI names VERIFIED **with** diet evidence (OSM `diet:*` tag or website/menu mention: `verification.diet_evidence` non-empty, or `rest.menu` with a vegetarian/vegan hit from MENU_READ);
  4. AI names VERIFIED without diet evidence;
  5. AI names NOT_FOUND or UNCHECKED (kept, flagged, unchanged label);
  6. search rows (`fallbacks.is_search_row`) last.
- **Prompt.** `_DINING_RULE_NAMED` and `dining_ai.md` add: "A restaurant does not have to be fully vegetarian: a place with good vegetarian dishes counts. Name the dishes to order." No change to the over-restriction or generic-name checks.
- Unverified AI names: **kept and flagged** (D2). No new drop rule.
- Tests (`tests/test_veg_restaurants.py`, `tests/test_tabs_dining.py`):
  - `test_query_has_only_and_yes_sets`: the string contains `->.o`, `->.y`, `(.y; - .o;)`, `.o out tags center 30` and `.y out tags center 30`.
  - `test_yes_included_only_first` (fixture: 3 `yes`, 1 `only` → the `only` row first, the 3 `yes` rows present).
  - `test_vegan_diet_only_vegan_tag`.
  - `test_order_restaurants_verified_first` (all six groups in the right order; search rows last).
  - `test_unverified_ai_name_kept_flagged`.
- AC: with Overpass up, ≥ 3 Berlin and ≥ 3 Munich OSM rows (fixture), `only` first; an unverified AI name is shown after every verified one with its flag.

## A9.7 R6: day trips, distance before truncation (D7)

Files: `tools/nearby_candidates.py`, `config.py` (T2).

- `build_query(selectors, lat, lon, radius_km, min_km, require_wikidata=True)`:
  `[out:json][timeout:20];(nwr<sel>["name"]<W>(around:R,lat,lon);…)->.all;(nwr<sel>["name"]<W>(around:M,lat,lon);…)->.near;(.all; - .near;);out tags center 80;`
  with `R = radius_km × 1000`, `M = min_km × 1000`, `<W> = ["wikidata"]` when `require_wikidata` (an existence filter only; the id is never fetched).
- `OVERPASS_LIMIT = 80` (the ring set is all eligible). `rank_candidates` keeps its `min_km` filter (defence in depth), ranks by completeness then distance, then cuts to `nearby_max_candidates`. Full ranking cannot be done inside Overpass QL; the ring and the notability filter make the truncated set eligible, which is what D7 needs.
- `find_nearby` passes `settings.nearby_min_km` and `settings.nearby_require_wikidata`; the cache key adds `w1`/`w0` and a `v2` token.
- Tests (`tests/test_nearby_candidates.py`):
  - `test_query_ring_difference`: contains `->.all`, `->.near`, `(.all; - .near;)`, `around:40000`, `around:12000`, `["wikidata"]`, `out tags center 80`.
  - `test_query_without_wikidata_flag`.
  - `test_sanssouci_survives_60_city_museums`: fixture of 60 in-city museums (< 12 km) plus "Park Sanssouci" at 27 km returned by the fake → Sanssouci is candidate 1.
  - `test_min_km_still_filtered_client_side`.
- AC: in the snapshot, ≥ 1 Berlin day trip ≥ 12 km (Potsdam fixture).

## A9.8 R7: intercity margin, transit pass and lean "free" (D5)

Files: `services/lean_plan.py`, `services/budget.py`, `services/cost_levels.py` (one helper), `services/country_facts.py` (T3), `orchestration/fallbacks.py` (highlight), `orchestration/synthesizer.py` (payload flag).

- **(a) Lean neutral items (fact 13).**
  - `_lean_item`: a NEUTRAL item keeps its own `estimated_cost` (None stays None) and gets `neutral=True`. A NEUTRAL item that is a transfer (`item_kind == TRANSFER`, or title matches `(?i)\b(transfer|airport|train|travel to)\b`) with no cost gets `not_priced=True`. FREE items keep today's behaviour (cost 0 when None).
  - `budget._compute` lean ACTIVITIES loop: `if it.neutral: continue` before both the "cost > 0" and the "cost None" branches (never charged as an activity; the INTERCITY line prices legs once).
  - Java (J2): "free" only when `!neutral && amount == 0`; "not priced" badge when `notPriced`.
- **(b) Margin guard.**
  - New `cost_levels.max_rail_rate_usd_per_km() -> Decimal | None`: the highest `high` value in `intercity_rail_per_km` (else highest `mid`, else highest `budget`); None when the table has no rate. Today: NL high 0.33. It is a **warning threshold, never shown as a price**.
  - In `_compute` (AS_PLANNED only), after the status: `unpriced = [legs with no operator row, no rate or no distance]` (same tests as `intercity_missing_warning`). If `status in (WITHIN, UNDER)`, `LOCAL_TRANSPORT in req.budget.covers` and `unpriced`:
    - `margin = budget_total − total_in_scope` (budget currency).
    - If `max_rail_rate` is known and every unpriced leg has a distance: `threshold = Σ km × rate` (USD) converted with `usd_unit` (skip the guard when `usd_unit` is None and the currency is not USD). `at_risk = margin < threshold`.
    - Else `at_risk = share_of_budget_pct >= 90`.
    - Set `section.intercity_at_risk = at_risk` (new server-only field, T1).
  - `compute_with_warnings`: when `intercity_at_risk`: MEDIUM `BUDGET_INTERCITY_MAY_NOT_FIT`, "Within budget before travel between cities ({A}–{B}, about {km} km): the {margin} left may not cover a flexible fare. Check fares on {operator name, else 'the operator site'}." (no fare figure), **instead of** the LOW `BUDGET_INTERCITY_MISSING`. Otherwise unchanged.
  - `fallbacks.deterministic_highlights`: "Budget status: WITHIN before travel between cities (estimate)" when `budget.intercity_at_risk`. `synth_payload_compact` budget block adds `"intercity_at_risk": true` when set; the overview prompt adds "If intercity_at_risk is true, say the budget fits only before travel between cities."
- **(c) Transit pass (verified row, T3).**
  - `country_facts.transit_pass(iso2, on: date) -> TransitPassRow | None` picks the price whose `valid_from ≤ on` (else `previous_price`).
  - In `_compute`, after the LOCAL_TRANSPORT lines and before BETWEEN CITIES: if every stop's country has the same pass row, every traveller is ADULT or SENIOR, and the summed non-INTERCITY LOCAL_TRANSPORT lines (USD) exceed `pass price (USD via FX) × months_touched × riders`: replace those lines with one line "Local transport: {name}, {k} calendar month(s) × {riders} (local and regional transport; not ICE/IC/EC)" with `unit_note="monthly pass, per adult (price as published by the operator)"`. `months_touched` = distinct calendar months from the first to the last trip day. Applies to AS_PLANNED and LEAN. No FX → no cap.
  - The essentials section gets `transit_pass` (T1 model) from the row, with the source as a `Source` (A9.11).
- Tests (`tests/test_lean_plan.py`, `tests/test_budget.py`, `tests/test_country_facts.py`):
  - `test_lean_transfer_not_free`: TRANSFER item with cost None → `neutral=True`, `not_priced=True`, `estimated_cost is None`.
  - `test_lean_priced_transfer_keeps_cost`.
  - `test_lean_neutral_not_charged_as_activity`: a lean day with only a transfer and a meal → no ACTIVITIES charge from them.
  - `test_margin_guard_fires_lb_de`: this brief's numbers (margin USD 86, 578 km, test table high 0.33) → `intercity_at_risk is True`, MEDIUM warning, no LOW warning, status still WITHIN.
  - `test_margin_guard_quiet_with_large_margin`.
  - `test_margin_guard_no_rate_uses_share` (empty table; share 97 → at risk; share 80 → not).
  - `test_margin_guard_needs_local_transport_in_scope`.
  - `test_highlight_before_intercity`.
  - `test_transit_pass_caps_local_transport`: DE, 9 days in June 2027, 1 adult, EUR→USD 1.0856 → one local-transport line of USD 72.52 (66.80 × 1.0856), not 99.
  - `test_transit_pass_not_applied_with_child`.
  - `test_transit_pass_price_by_date` (a trip in Dec 2026 uses 63.00).
  - `test_transit_pass_two_months` (30 Jun to 2 Jul → 2 months).
- AC: this brief shows WITHIN "before travel between cities" with the MEDIUM warning; the lean list never shows "free" on a transfer; local transport ≤ USD 75 with the pass row.

## A9.9 Data (T3): Deutschlandticket row and loader support for human rows (D5, D8)

Files: `data/country_facts.yaml`, `data/CHECKSUMS`, `services/country_facts.py`.

- **Ship one row** (verified by the architect; the T3 owner re-opens the page on the day of the change and records the date it was actually read):
  ```yaml
  DE:
    transit_pass:
      name: Deutschlandticket
      price: {amount: "66.80", currency: EUR}
      valid_from: "2027-01-01"
      previous_price: {amount: "63.00", currency: EUR}
      period: CALENDAR_MONTH
      coverage: "Local and regional public transport in Germany; not valid on IC, EC or ICE trains."
      source: https://www.bahn.de/angebot/regio/deutschland-ticket
      last_checked: "2026-12-02"
  ```
  - Add a `subscription_note` only if the page itself states how the subscription is cancelled; otherwise leave it out.
  - The provenance header gets one line for this row.
- **Loader support, no rows shipped:** optional `emergency_numbers: [{service, number, source, last_checked}]` and `border_note: {text ≤ 200, source, last_checked}` per ISO2 (or under a `SCHENGEN` group key resolved for Schengen members). The loader rejects a row without `source` (https, official host per `official_domains.yaml`) and `last_checked`. These rows are H3 and H4 (A9.12).
- Validation: `price.amount` matches `^\d{1,4}\.\d{2}$`; `currency` is ISO 4217; `source` host is `bahn.de` or another host the curator lists; `last_checked` ISO date.
- Regenerate CHECKSUMS (fail closed). **Not** touched: `visa_requirements.yaml`, `cost_levels.yaml` `intercity_rail_per_km` (no DE rate: H5), `plug_types` (H2), `diet_terms.yaml` phrases (H6).
- Tests (`tests/test_country_facts.py`): `test_transit_pass_de_row`, `test_transit_pass_row_needs_source`, `test_emergency_rows_optional_and_validated`, `test_country_facts_checksum_fail_closed` (existing, still green).

## A9.10 R8, R9: AI text claims and nonstop evidence (D6)

Files: `orchestration/visa_explain.py`, `agents/prompts/visa_explain.md`, `orchestration/synthesizer.py`, `agents/prompts/flights_summary.md`, `tools/flight_research.py`.

- **(a) Role-bound visa dates.** `explain_facts` sends
  `"dates": {"earliest_application_date": …, "recommended_book_appointment_by": …, "latest_application_date": …, "travel_start_date": …}` (keys present only when the timeline has them) plus `"book_by_passed": bool`. Prompt: "recommended_book_appointment_by is the date by which you should book, a recommendation; it is NOT the date bookings open. earliest_application_date is the first day you can apply. Write dates as YYYY-MM-DD."
- **(b) Date role validator** in `visa_explain.validate` (new reason `DATE_ROLE`):
  - Reject any written-month date (`(?i)\b\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}\b` or `(?i)\b(jan|…|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}\b`).
  - For each ISO date in the text: find its role(s) in the facts. If the date has exactly one role, look at the up-to-8 tokens before it in the same sentence:
    - `recommended_book_appointment_by`: reject on `from|after|opens?|opening|bookable|available|earliest|starting|start`.
    - `earliest_application_date`: reject on `by|before|deadline|latest|until|no later`.
    - `latest_application_date`: reject on `from|after|opens?|earliest|starting`.
    - `travel_start_date`: no check.
  - A date with two roles (same day) is not checked. Rejection keeps the rule-based text and the existing `VISA_EXPLAIN_RULE_BASED` warning.
- **(c) Shared claims check.** New `synthesizer.claims_consistent(text, picks: list[dict]) -> bool` holding the two A8.2d rules: non-stop/direct only when some pick has `outbound_stops == 0 and return_stops == 0`; a price/fare word (`price|prices|fare|fares|costs?`) only when no pick has `figure_basis == "FLOOR"` or the text contains "estimate". `overview_consistent` calls it with `facts["flights"]["picks"]`; `validate_flights_summary` calls it with `json.loads(facts_json)["picks"]` values and returns None on False (the rule-based summary is used, `FLIGHTS_SUMMARY_RULE_BASED` INFO as today). `flights_summary.md` adds the same two rules in words.
- **(d) Nonstop evidence (R9).** In `_process_results`, inside the nonstop branch:
  - Reject when `(?i)\bno\s+(direct|non[\s-]?stop)\b|\bnot\s+(direct|non[\s-]?stop)\b` matches the text.
  - Credit `{host_carrier}` when the result host is a carrier's own domain (`_carrier_for_host`), **or** the single named carrier when `len(named) == 1`. Two named carriers on an aggregator host credit nobody.
  - Return-leg evidence follows the same rule.
- **(e) Card wording (J1).** When `figureBasis == FLOOR`, `sourceLine` = "Distance-based floor; teaser prices seen on {up to 3 distinct domains}" (or no line when there are none).
- Tests (`tests/test_visa_explain.py`, `tests/test_synthesizer.py`, `tests/test_flight_research_a8.py`):
  - `test_visa_dates_role_keys`: payload keys exactly the four names above; no `book_appointment` key.
  - `test_bookable_from_book_date_rejected`: "The visa appointment is bookable from 2027-04-02, with the earliest date being 2026-12-14." → `DATE_ROLE`.
  - `test_book_by_date_accepted`: "Book your appointment by 2027-04-02; you can apply from 2026-12-14." → OK.
  - `test_written_month_date_rejected`.
  - `test_flights_summary_nonstop_rejected_open_jaw` (`return_stops=None`).
  - `test_flights_summary_floor_price_rejected` ("an unverified price of $559.94").
  - `test_flights_summary_floor_estimate_ok` ("an estimate of about $560" grounded → accepted when the number is grounded).
  - `test_overview_uses_shared_check` (A8 tests still green).
  - `test_aggregator_two_carriers_no_nonstop`: "Nonstop flights Beirut to Berlin: Eurowings, Middle East Airlines" from an aggregator host → ME and EW not in `run.nonstop`.
  - `test_carrier_domain_nonstop_credited`: eurowings.com result → EW credited.
  - `test_single_carrier_snippet_credited`.
  - `test_negation_no_credit`: "There are no nonstop flights from Beirut to Berlin" → nobody.
- AC: the snapshot has no "bookable from" sentence, no "non-stop route" or "price of" flight summary, and no ME option marked non-stop.

## A9.11 Wiring (T12) in `orchestration/enrich.py`

- `_verify_places`: per-section allowance (A9.4); `mark_districts` before building queries (A9.2g); `other_cities` from `brief.city_plan` (A9.3); itinerary: `apply_itinerary` then `tabs.relocate_wrong_city`; dining: `relocate_restaurants`; hotels: `relocate_hotels`, `apply_hotels`, `drop_overtier_hotels`, then `ensure_hotel_coverage` (existing call order kept otherwise). Accumulate `self._moved`, `self._dropped_wrong_city` and `self._osm_down_parts`.
- `_find_nearby` / `_veg_osm`: record DOWN outcomes into `self._osm_down_parts` ("day trips", "the vegetarian list"); any verifier with `overpass_down` adds "place checks".
- After `_veg_osm` and `_dining_deep` (and at the end of `run`, before `_place_meals`): `tabs.order_restaurants(dining, self._diets)` and re-publish the dining section through `on_section` only when the order changed.
- Essentials: when `country_facts.transit_pass(dest, trip start)` exists, set `EssentialsSection.transit_pass` (server-built; the AI cannot set it) and add its source URL to the provenance set. When H3/H4 rows exist, set `emergency_numbers` and append the border note to `other_entry_requirements` with its source.
- Final warnings: `OSM_BUSY` (A9.1), `PLACES_WRONG_CITY` (A9.3). Both INFO, at most one each.
- The budget refresh already recomputes; `intercity_at_risk` follows automatically.

## A9.C Contract 1.7 (additive; T1)

`contracts/openapi.yaml` `info.version: "1.7"`, `PlanResult.contract_version` default "1.7", new `contracts/examples/plan_result_1_7.json` (this brief: a DISTRICT item, a lean TRANSFER item with `neutral: true, not_priced: true`, `intercity_at_risk: true`, a `transit_pass`). All new fields are server-only (`json_schema_extra=SERVER_ONLY`) and absent from every LLM tool schema.

- Enum: `VerifyStatus` += `DISTRICT` (a generic district name such as "Old Town": not checked, not "may not exist").
- `LeanItem` += `neutral: bool = false`, `not_priced: bool = false`.
- `BudgetSection` += `intercity_at_risk: bool = false`.
- New `TransitPass {name: Short, price: Money, period: Short ("CALENDAR_MONTH"), coverage: Txt, source: Source, last_checked: date}`; `EssentialsSection` += `transit_pass: TransitPass | null`.
- Pydantic: `models/sections.py`, `models/result.py`. Java: `contract/PlanResult.java` (enum values as String, booleans as nullable `Boolean`). The 1.6, 1.5, 1.4 and 1.3 examples must still parse. `PlanRequest` is unchanged.

## A9.CFG Config (T2)

In `config.py` as a bounded Field; mirrored in `docker-compose.yml` `agent.environment` as `${VAR:-default}` and in `.env.example` with a one-line comment.

| Variable | Default | Bounds / rule |
|---|---|---|
| `OSM_BREAKER_TRANSIENT_S` | 120 | 30-600 (must be < 900) |
| `OSM_RETRY_BACKOFF_S` | 8 | 5-30 |
| `OSM_RETRY_AFTER_MAX_S` | 30 | 10-60 (must be ≥ `OSM_RETRY_BACKOFF_S`) |
| `PLACE_VERIFY_ITINERARY_S` | 20 | 5-60 |
| `PLACE_VERIFY_DINING_S` | 10 | 3-40 |
| `PLACE_VERIFY_HOTELS_S` | 10 | 3-40 |
| `HOTELS_NAMED` | false | (effective only with `LLM_ALLOW_NAMED_PLACES=true`) |
| `NEARBY_REQUIRE_WIKIDATA` | true | |

Unchanged: `PLACE_VERIFY_OVERPASS_URL` (single URL, same validator), `PLACE_VERIFY_DEADLINE_S` (40), `PLACE_VERIFY_MAX_NOMINATIM` (12), `LLM_ENRICH_STEPS`.
Tests (`tests/test_research_config.py`): bounds, the two cross-field rules, compose/env parity.

## A9.12 Outstanding data tasks (HUMAN MAINTAINER ONLY; not done by engineers or agents)

Each needs a named person, an opened official source, `last_checked` and `checked_by: maintainer:<initials>`, regenerated CHECKSUMS and `make check-visa-kb` where relevant. Until done, the app keeps its honest fallbacks.

- **H1** `visa_requirements.yaml` `req.lb.schengen`: confirm Lebanon is listed in Annex I of Regulation (EU) 2018/1806 (consolidated, EUR-Lex). Until then the LB→DE visa tab shows "Draft, verify" and LOW confidence (correct).
- **H2** `country_facts.yaml` `plug_types` (IEC World Plugs or a national standards body page). Until then: "Check whether you need a plug adapter".
- **H3** `emergency_numbers` (EU 112 from the official EU page; national numbers such as DE 110 from an official national page).
- **H4** Schengen `border_note` (EES biometric registration at first entry, from the official EU EES page, with its start date as stated there).
- **H5** `cost_levels.yaml` `intercity_rail_per_km` DE (from DB's own published fares for a named route ÷ its rail km, with `# src`). Until then the leg is unpriced and A9.8b warns.
- **H6** Review of the German diet phrase rows in `diet_terms.yaml` (and demonyms/aliases in `country_facts.yaml`, today "reviewed by AI, not by a person").

## A9.13 Ordered tasks

**P** = parallel within the wave, **S** = serialized. Maven work is serialized, one Java task at a time. Every Python task ends with `pytest -q` on its test files plus `ruff` and `mypy` on the files it touched. Tests are offline with hand-written fixtures only.

**Wave 0 (S)**
- **T1 Contract 1.7** (A9.C). Files: `contracts/openapi.yaml`, `contracts/examples/plan_result_1_7.json`, `agent/app/models/{sections,result}.py`, `web/.../contract/PlanResult.java`.
  - AC: new `tests/test_contract_17.py` (example validates; 1.6/1.5/1.4/1.3 parse; new fields absent from the LLM tool schemas; `VerifyStatus.DISTRICT` round-trips). `ContractExamplesTest` gets a 1.7 case. `make test-py` and `make test-java`.

**Wave 1 (P, after T1; disjoint files)**
- **T2 Config** (A9.CFG): `config.py`, `docker-compose.yml`, `.env.example`.
- **T3 Data** (A9.9): `data/country_facts.yaml`, `data/CHECKSUMS`, `services/country_facts.py`. Needs web access to re-open the bahn.de page.
- **T4 OSM politeness** (A9.1): `services/politeness.py`, `tools/place_verify.py` (`_get_json`, `overpass_query`, the `_verify_city` branch, counters), `tools/nearby_candidates.py` and `tools/veg_restaurants.py` (forward `time_left` only). Needs T2.
- **T5 Visa and flight text** (A9.10 a-c): `orchestration/visa_explain.py`, `agents/prompts/visa_explain.md`, `orchestration/synthesizer.py` (`claims_consistent`), `agents/prompts/flights_summary.md`.
- **T6 Nonstop evidence** (A9.10 d): `tools/flight_research.py`.
- **T7 Lean neutral** (A9.8a): `services/lean_plan.py`, the lean ACTIVITIES loop in `services/budget.py`.

**Wave 2 (after the named Wave 1 tasks)**
- **T8 Matcher** (A9.2; after T4, same file): `services/place_match.py`, `tools/place_verify.py` (`_nominatim`, query list loop), `orchestration/places.py` (`mark_districts`, query skips).
- **T9 Overpass list queries** (A9.6 query, A9.7; after T4): `tools/veg_restaurants.py`, `tools/nearby_candidates.py`.
- **T10 Budget guard and pass** (A9.8 b, c; after T3, T7): `services/budget.py`, `services/cost_levels.py`, `orchestration/fallbacks.py` (highlight line only), `orchestration/synthesizer.py` (payload flag only; rebase on T5).

**Wave 3 (S, Python, in this order)**
- **T11 Wrong city, hotels, dining order** (A9.3, A9.5, A9.6 order and prompt; after T8): `tools/place_verify.py` (`_elsewhere`, `verify`, `PlaceResult`), `orchestration/places.py`, `orchestration/tabs.py` (`relocate_wrong_city`, chunk payload, theme check, `hotels_plan`, `_HOTELS_RULE_NAMED`, `_DINING_RULE_NAMED`, `order_restaurants`), prompts `itinerary_chunk_ai.md`, `itinerary_ai.md`, `dining_ai.md`.
- **T12 Wiring** (A9.4, A9.11): `orchestration/enrich.py`.
- **T13 Snapshot** (A9.SNAP).

**Wave 4 (S, Java, one at a time, `make test-java` after each)**
- **J1 Flights.** `FlightView.java` (`sourceLine` for FLOOR, A9.10e), `MarkdownExporter` same wording. AC: `FlightsTemplateTest` (FLOOR card has no "Seen on {domain}" line directly under the figure; has "Distance-based floor; teaser prices seen on").
- **J2 Places, lean, budget, essentials.**
  - `AiLabels.isDistrict(v)`; `fragments/ai-label.html` `place(v)` renders a neutral badge "District, explore on foot" for DISTRICT; the `item(flag)` callers in `plan/itinerary.html`, `plan/hotels.html` and `fragments/lean-plan.html` pass `aiGenerated && !isDistrict(v)`.
  - `fragments/lean-plan.html`: "free" only when `!neutral and amount == 0`; badge "not priced" when `notPriced`.
  - `plan/budget.html`: when `intercityAtRisk`, a note "Within budget before travel between cities; see the warning." next to the status.
  - `plan/essentials.html`: a "Transit pass" card: name, the price that applies to the trip dates (the server already picked it), period, coverage, and the source link with `last_checked`.
  - `MarkdownExporter` and `plan-print.html` follow.
  - AC: `ItineraryDiningHotelsTemplateTest`, `BudgetTemplateTest`, `EssentialsTemplateTest` (or the existing essentials test), `MarkdownExporterTest`, `MarkupSafetyTest` (no `style=`, no inline script), `UiSnapshotTest` updated.

**Wave 5 (S)**
- **T14 Docs and verification.** Update `README.md` "Current status", the `CLAUDE.md` status line (contract 1.7, A9, `HOTELS_NAMED=false` default, Overpass retry and short breaker, H1 to H6 pending) and `SECURITY.md` (Overpass retry policy: one retry on 502/504 only, never on 429/503; name-only Nominatim query now also for itinerary places and areas, still capped and paced; `namedetails`/`accept-language` static parameters). Then run `make lint`, `make test-py`, `make test-java`, `make up`, one manual LB→DE plan with this brief, and the EG→NL R1 brief as a regression.
  - AC (LB→DE): no Sacher, no Adlon/Bayerischer Hof; areas per city; no Berlin place on a Munich day; Brandenburg Gate and Marienplatz "Found on OpenStreetMap" (when OSM is up) or an `OSM_BUSY` line (when not); OSM vegetarian rows with `only` first; a day trip; WITHIN "before travel between cities" with the MEDIUM warning; lean transfer "not priced"; no "bookable from"; no "non-stop route"/"price of" in the flight summary; local transport capped by the Deutschlandticket.
  - AC (EG→NL): still BUDGET/OVER with the lean plan; NL intercity unchanged.
  - Job p50 no worse than the A8 baseline + 10 s; LLM calls equal to baseline.
  - Visual mobile check at 375 px of the itinerary, dining, budget and essentials tabs (open since A7).
- **H1 to H6 (human, any time, independent).**

## A9.SNAP End-to-end snapshot test (T13)

New `tests/test_plan_snapshot_cycle3.py`, built like `test_plan_snapshot_cycle2.py` (same request builder for this brief, LLM stubbed with fixture outputs, `FxService`/SearXNG via `httpx.MockTransport`), but **the OSM layer is not stubbed at the enrich level**: the services' `WebToolkit.fetch_raw` and `search_results` are monkeypatched with a router built on `tests/test_place_verify.FakeWeb` (extended with per-host status queues) and the fake `Clock`, so the real `PlaceVerifier`, `find_nearby` and `find_veg_restaurants` run. Fixtures (hand-written JSON, never copied pages):
- Overpass: the **first** request answers 502, every later one 200 (nearby ring with Sanssouci at 27 km among 60 in-city museums; veg sets with Berlin and Munich `only`/`yes` places; bulk name sets).
- Nominatim: city boxes for Berlin, Munich, Vienna, Nuremberg; namedetails for Brandenburger Tor, Marienplatz (`place/square`), Schloss Nymphenburg; name-only "Neues Museum" hits in Berlin and Nuremberg; "Hotel Sacher" hits in Vienna.
- LLM fixtures: itinerary with "Visit Neues Museum" on Day 7 (Munich), "Old Town", a "Food & Gardens" theme; dining with "Kellerhof Vegetarian Restaurant" (no OSM, no site); visa explain "bookable from 2027-04-02 …"; flights summary "an unverified price of $559.94 … a non-stop route"; hotels in area mode.
- Flight research fixture: an aggregator snippet naming Eurowings and Middle East Airlines nonstop, a eurowings.com result.

Assertions:
- breaker for `overpass-api.de` not open at the end; the OSM vegetarian rows and ≥ 1 `day_trip` item ≥ 12 km are present; no `OSM_BUSY` warning.
- Brandenburg Gate, Marienplatz and Nymphenburg Palace VERIFIED; "Old Town" DISTRICT; ≤ 2 AI itinerary places UNCHECKED.
- No Munich day contains "Neues Museum"; it is on a Berlin day with VERIFIED, and `PLACES_WRONG_CITY` is present.
- Hotels: no recommendation name without "Stay around" (area mode); every stay has ≥ 1 entry; "Sacher" nowhere in the hotels section.
- Dining: OSM `only` rows first; "Kellerhof Vegetarian Restaurant" present, after every VERIFIED row, with NOT_FOUND or UNCHECKED verification (kept and flagged).
- Visa explanation is the rule-based text (no "bookable from").
- Flights summary contains neither "non-stop" nor "price of"; ME not in any option with `stops == 0`.
- Budget WITHIN, `intercity_at_risk is True`, warning `BUDGET_INTERCITY_MAY_NOT_FIT` (no `BUDGET_INTERCITY_MISSING`), highlight contains "before travel between cities"; one local-transport line labelled Deutschlandticket ≤ USD 75.
- Lean: the transfer item has `not_priced` and no lean item with `neutral` has amount 0.
- No `\b[RO]\d{1,2}\b` in user-facing strings (reuse the cycle-2 walker); `assert_pct_semantics` (reuse).
- Second variant (`HOTELS_NAMED=true` + OSM `stars=5` Adlon fixture): no stars ≥ 5 hotel at MID.
- Third variant (Overpass 502 on every request): `OSM_BUSY` present naming day trips, the vegetarian list and place checks; Sacher still dropped; missed names NOT_FOUND, not UNCHECKED.
- Logs: none of the fixture place or city names in captured logs (extend `test_logging_redaction.py`).

## A9.L Later (not in this cycle's acceptance)

- **L1** Persistent OSM cache (VEG_OSM, NEARBY, city boxes; OSM data only) on a named volume with the 30-day TTL; needs a compose change for the read-only agent and a security review.
- **L2** Leg distance from the Nominatim city boxes (fallback airports), plumbed into the pure budget path.
- **L3** Curated `landmarks.yaml` (aliases → city, OSM id, `last_checked`) as an offline backstop; A8.L3 `events.yaml` (Fête de la Musique, Pergamonmuseum reopening) with official sources.
- **L4** A8.L1 OSM-first hotels list (tier-filtered by `stars`, hostels for LOW), then named hotels only from that list.
- **L5** Cosmetic leftovers from the review: "1 traveler(s)", "1 adult(s)", "Vfs global (VFS Global)", the duplicate VFS source and the duplicate "entry-type table missing" info line.

## A9.14 Risks

- **Main Overpass instance policy.** The OSM wiki discourages app use of `overpass-api.de`; D1 keeps it as the only host. Load stays low (one retry per failure, 2 s pacing, cache), but availability remains outside our control; `OSM_BUSY` makes failures visible. Revisit if failures recur.
- **More Nominatim load.** Elsewhere queries now also run for itinerary places and areas and when Overpass is down. Still capped by `PLACE_VERIFY_MAX_NOMINATIM` per section, paced at 1/s, per-name only, never used to build lists.
- **False matches via `alt_name`/`name:en`.** Bbox, 3 km and type checks and the 0.85 threshold stay; the wrong-city move needs "outside own, inside another stay".
- **Heavier Overpass queries** (key union, diacritic groups, ring difference). Chunk size reduced, URL ≤ 6,000 chars, `timeout:20` unchanged.
- **Fewer named hotels.** Intended (D4); areas with filtered search links are honest for a 4B model.
- **Margin threshold uses the highest per-km rate in the table** (today NL 1st class). It may warn when a saver fare would fit; the text says "may", and no figure is shown.
- **Pass rules not modelled** (children, subscription cancellation). The cap applies to adult-only parties; the coverage text comes from the operator page.
- **Contract drift.** T1 first and alone; later tasks may not add fields without amending A9.C and T1's tests.

## A9.15 Decisions only the user can make **[ASK]**

1. **H1 to H6 owners.** Who does each human data task, and is "one official source plus `last_checked` per row" still enough?
2. **Berlin–Munich leg with the Deutschlandticket.** Regional trains are covered by the pass (the operator page says only IC/EC/ICE are excluded), so the leg could be shown as "covered by the pass on regional trains (slower, several changes)" instead of "unpriced". This plan does **not** do that (journey time and practicality were not verified). Do you want it?
3. **Margin threshold.** Use the highest per-km rate in the table (cautious, warns more, recommended) or the highest `mid` rate (warns less)?
