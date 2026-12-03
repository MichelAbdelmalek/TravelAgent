# PLAN amendment A10: cycle 4 fixes (Cairo to Amsterdam and Beirut to Berlin/Munich review, after A9)

**Precedence:** this overrides `PLAN.md` and A1 to A9 where they conflict. The input is `CYCLE_REVIEW_4.md`, cited as R1..R10 (its ranked enhancements).

**Hard rules from `CLAUDE.md` / `SECURITY.md` (unchanged):**
- the HMAC between web and agent;
- the SSRF guard (`services/netguard.py`, `tools/web.py`);
- the official-domain allowlist for visa fetches;
- URL provenance and output sanitisation in web;
- no PII in logs or queries: only country and city names, ISO2 codes, IATA codes, diet words, interest words and the month;
- no passport numbers;
- secrets from env only;
- only `web` is published, on 127.0.0.1;
- `contracts/` is the single source of truth.

**Fetch sources (unchanged):**
- Fetched: official government pages on the allowlist, OSM Nominatim/Overpass (the two configured hosts only) and restaurants' own sites.
- Link-only: review sites, VFS/TLS/BLS, rail operators and the organiser sites in the new seasonal file.
- No Wikipedia, no Wikivoyage.
- No bot-detection bypass. A 403, 429 or challenge is never retried with other headers.
- **No new network host** anywhere in A10.

**Scope binding for this cycle (from the lead's brief, 2026-12-02):**
- **S1 Do now, first:** R1, R2 and R3 (Waves 0 to 3).
- **S2 Do now, second:**
  - R4, vegetarian-friendly restaurants. They come from web-search results on the restaurants' own sites and are each confirmed by one Nominatim lookup by name. A restaurant need not be fully vegetarian. Unverified AI names stay **kept and flagged** (A9 D2).
  - R5, limited to a small curated seasonal file. It holds **only** events and anchors whose dates the architect verified on 2026-12-02 by fetching an official page (A10.0c), plus a computed base-city hint.
- **S3 Cheap fixes from R6 to R10, only these four:**
  - savings-tip arithmetic (R7b);
  - `ind.nl` / `mfaservices.nl` labelled "Not an official site" (R8);
  - "beer gardens" interest parsing (R9, the tag part only);
  - flight floor sanity (R6a/b, the label and the low end only).
- **Not in scope without user approval:** see A10.15 [ASK].
- **Human-only data tasks** stay listed as outstanding (A10.12).

**Do now:** Waves 0 to 5 (A10.1 to A10.11). **Later:** A10.L (not part of this cycle's acceptance).

---

## A10.0 Code facts this plan relies on (checked 2026-12-02 against `main`)

### Visa and entry research

1. The contract is **1.7** (`contracts/openapi.yaml` `info.version`, `PlanResult.contract_version = "1.7"`). A10 makes it **1.8**.
2. `services/link_policy.OfficialDomains.by_country` is a `dict[str, frozenset[str]]`, so the YAML order is lost. `portals` holds the `official_portal` URL of each `visa_hints.yaml` country (NL: `https://www.netherlandsworldwide.nl/`, DE: `https://www.auswaertiges-amt.de/en/visa-service`).
3. `tools/entry_research.search_queries()` (lines 96-105) uses `sorted(official.by_country[dest])[:2]` plus the EC host.
   - For NL that is `['ind.nl', 'mfaservices.nl', 'home-affairs.ec.europa.eu']`, so **netherlandsworldwide.nl is never searched** (R1a confirmed).
   - For DE the same rule gives `['auswaertiges-amt.de', 'digital.diplo.de', EC]`.
   - The `res_country` argument of `_Run.search()` is unused.
4. **Not in the review:** `orchestration/hybrid.visa_search_sites()` (lines 72-84) has the **same defect**. It takes the first item of `sorted(by_country[dest])` that is in the hints, which for NL is `ind.nl`.
   - So `_official_search()` never queries netherlandsworldwide.nl either.
   - A channel fetch that reads "the top `_official_search` result" (R1b-ii) would therefore never see the apply-egypt page unless this is fixed too.
5. `hybrid.channel_hit_from_research()` (lines 206-233) reads only `researched.pages`. Those exist only when entry research ran, which happens only for UNKNOWN pairs (`unknown_pairs`) (R1b confirmed).
6. On a cache hit, `entry_research.research_entries()` restores only the `ResearchedEntry`. `result.pages` stays empty, so the channel is lost on a warm cache (R1c confirmed). The cache key is `entry|er-1|NAT>DEST`, that is, it is keyed by nationality, while the channel depends on the **residence**.
7. `hybrid.known_channel()` (lines 236-243) returns a family only for the CURATED and OFFICIAL_PAGE origins.
   - `visa_centres.resolve_centre()` returns origin SEARCH with exactly one family only when every candidate of that family has `scope_of(...) is MATCH`.
   - `_vfs()` returns MATCH for `/egy/en/` **even without** a destination segment, so MATCH alone does not prove the destination (R1d needs a stricter check).
   - `fallbacks.visa_fallback(channel=...)` already filters the TLS/BLS search steps when `channel` is set (`_queries_for_channel`). So a non-None `known_channel` is enough to remove them.
8. The only entry-research log line is `entry_research outcome=%s pairs=%d ms=%d` (R1e confirmed). `EntryResearchInfo` has `nationality`, `destination` and `outcome`, and no reason.
9. The fetch outcome kinds of `PoliteFetcher.fetch` (`tools/flight_research.py:276-304`) are `ok`, `deadline`, `breaker_open`, `robots_disallow`, `error`, `challenge` and `http_error`. `VisaFetcher` subclasses it. A challenge or 403 trips the breaker and is never retried.
10. `channel_extract.ChannelHit` is a frozen **dataclass** (`channel`, `providers`, `quote`, `form_url`, `source_url`, `candidates`). `ResultCache` stores only pydantic `BaseModel` values.
11. `data/visa_centres.yaml` has `centre.lb.fr`, `centre.lb.de` and `centre.lb.nl`, and **no `centre.eg.nl`**. CHECKSUMS pins `visa_centres.yaml`.

### Itinerary and the enrich loop

12. `fallbacks.itinerary_fallback()` (lines 292-302) builds one day per `brief.city_plan` entry, so a one-city trip gets one day (R2 confirmed).
    - `tabs.ensure_day_trip()` (line 649) and `tabs.add_nearby_to_rule_itinerary()` (line 572) expand the section to one rule day per date **only when nearby candidates exist**. With Overpass down there are none, so B1 kept one day.
    - `tabs.py` imports `fallbacks` (line 52), so `fallbacks` cannot import `tabs` at module level. `services/day_plan.day_infos()` has no such cycle.
13. `enrich.Enricher.run` (lines 307-316) counts every `OUTCOME_INVALID` towards `UNRELIABLE_AFTER = 2`. That includes semantic rejections:
    - `visa_explain` reasons `TOO_SHORT`, `DOC_ID`, `PROMISE_WORDING`, `UNGROUNDED_NUMBER`, `DATE_ROLE` and `NEW_REQUIREMENT`;
    - tab reasons `R_DIET`, `R_TOO_FEW_DAYS` and `R_NO_ITEMS`;
    - `parse_overview_json` returning None;
    - `validate_flights_summary` returning None;
    - `lean_text.validate` returning None.
    
    The parse-class reasons are `R_INVALID_JSON`, `R_SHAPE`, `R_TOO_LONG` (tabs) and `NOT_JSON` (visa_explain) (R2b confirmed).
14. The `ItinerarySection.interest_tags` field is set only on an assembled AI itinerary (`tabs.py:578`). B1's `interest_tags: []` is a consequence of the fallback, not a mapping bug ("tulip fields, Keukenhof, flower markets" maps to `flowers_gardens` and `markets`).

### Place checks

15. `PlaceVerifier.verify()` groups the queries by city in insertion order, truncates them to `place_verify_max_places`, and runs each city **sequentially** under one deadline. `places.itinerary_queries()` emits the queries in day order, so the later days and the second city always lose (R3b confirmed, and the second-city effect is not in the review).
16. `_get_json`: on a 502/504 from Overpass it retries once if `wait + 2 < time_left`, otherwise it trips the breaker for `osm_breaker_transient_s` (120 s). Nothing remembers repeated trips (R3a confirmed).
17. `_elsewhere()` runs for `any`/`attraction`/`area` too. For itinerary items its `elsewhere` flag has **no effect** without another stay city: only `relocate_*` use it, and only through `other_city`. Each such call costs one Nominatim request out of the 12 (R3c confirmed, and stronger than the review).
18. `_PLACE_CACHE` caches city boxes only (`PLACE_VERIFY_CITY`). There is no per-name cache (R3d confirmed).

### Dining

19. `tools/veg_restaurants.find_veg_restaurants` is Overpass-only. `_filter_site_results` / `AGGREGATORS` (`place_verify.py:58-62, 215-229`) already define what counts as an own website. `tabs._restaurant_group` orders the rows: `osm_r` with `=only` → 0, `osm_r` → 1, VERIFIED with diet evidence → 2, VERIFIED → 3, other → 4, search rows → 5. `Enricher._veg_osm` runs once, only for VEGETARIAN/VEGAN diets (R4 root cause confirmed).

### Seasonal data and itinerary items

20. `ItemKind = {SIGHT, TRANSFER, LOGISTICS, MEAL, FREE_TIME}`, with no EVENT. `NearbyCandidate` is an internal model (not contract). `_candidate_day_trip_item` always says "Found on OpenStreetMap near …". `ensure_day_trip` needs a stay of at least `nearby_daytrip_min_nights` (3) nights.

### Budget, flights and the web labels

21. `budget.savings_tips_for()` (lines 157-165) prices "shorten by one night" with `cl.hotel_cost()` (a room), even when `_compute` priced a dorm bed (`lean_ctx["bed_used"]`, line 475). The call site is at line 668 (R7b confirmed).
22. `flight_research._figure()` returns `max(teaser p75, distance estimate × season)` with basis FLOOR when the estimate wins. `_price_stats` already has the teaser minimum (`st.low`). `budget.py:408` writes "(distance-based floor; no dated fare found)". `FlightView.java:305/330` writes "Estimate (distance-based floor)" and "Distance-based floor; teaser prices seen on" (R6 confirmed).
23. `web/src/main/resources/application.yml` `app.links.government` lacks `ind.nl` and `mfaservices.nl`. `LinkPolicy.java` also accepts a gov pattern (`.gov`, `gov.xx`, `go.xx`, …). No parity test exists (R8 confirmed).
24. `interest_tags.yaml:14` lists `garden, gardens` under `flowers_gardens`. `match_text` matches whole words, so "beer gardens" yields `flowers_gardens`. `food` already has `beer`. The loader has no exclusion mechanism. The file is pinned in CHECKSUMS (R9 confirmed).

### Tests

25. `tests/test_entry_research.FakeWeb.search_results` ignores `site` (R1 test gap confirmed). `tests/test_plan_snapshot_cycle3.py` provides the router/OSM fixture pattern and `walk_strings` / `assert_pct_semantics`. Java tests read `../contracts` with `assumeTrue` (`ContractExamplesTest`), so a Java test may read `../agent/app/data/official_domains.yaml` the same way.

## A10.0b Review claims rejected or corrected

| Claim (R#) | Verdict | Why / what A10 does instead |
|---|---|---|
| R1a "only `search_queries` searches the wrong sites" | **Incomplete** | `visa_search_sites` has the same alphabetical bug (fact 4). A10.1 adds one shared role-ordered helper used by both. |
| R1a second query `"{dname} visa apply {residence}"` in entry research | **Rejected** | Entry research is about the *nationality* rule, and its 3 searches are used up by the sites. The residence-scoped query already exists in `_official_search` ("{dname} visa application {rname}"), which feeds the channel lookup (A10.2). |
| R1b-ii "one fetch of the top `_official_search` result, scope ≠ OTHER_COUNTRY" | **Accepted, tightened** | Order: MATCH-scope pages first, then GENERIC. Host on `by_country[dest]` only (never a provider), at most one fetch, plus one cache. |
| R1c "cache the ChannelHit next to the ResearchedEntry, same TTL" | **Changed** | The channel depends on the residence, the entry rule on the nationality (fact 6). A separate namespace `VISA_CHANNEL`, keyed `RES>DEST`, filled from **either** source (research pages or the single fetch). It stores the original check date. |
| R1d "accept SEARCH when one family and the URL is scoped" | **Accepted, made precise** | VFS and TLS only, with an explicit residence **and** destination path segment (fact 7). BLS has no structured path, so it is excluded. The label stays "likely, not confirmed". |
| R1f `centre.eg.nl` | **Accepted, verified** | The architect fetched the apply-egypt page on 2026-12-02 (A10.0c). |
| R2 "one day per city" | **Correct, with a nuance** | `ensure_day_trip` / `add_nearby_to_rule_itinerary` used to hide the defect whenever Overpass answered (fact 12). B1's empty `interest_tags` follows from the fallback (fact 14). |
| R3c "skip `_elsewhere` while Overpass is down unless ≥ 2 stay cities" | **Changed** | Skip it for itinerary kinds whenever the trip has one stay city, **whatever the Overpass state**: the flag is unused there (fact 17). |
| R3 (not in review) second stay city starved | **Added** | Per-city time shares in `verify()` (fact 15). |
| R4 step 4 "optionally MENU_READ" | **Deferred (A10.L2)** | Keeps this cycle's LLM call count unchanged. |
| R5a "Bloemencorso Sat 17 Apr 2027" | **Not verifiable** | The organiser's official page states "CORSO 2027 - 14 t/m 18 APRIL" and that the parade "takes place every year on a Saturday". It does not state the parade day. The row records the **festival window** only. The 17 April date (from third-party sites) is **not** used. |
| R5a "Keukenhof adult price from EUR 21" | **Not verifiable** | No price is on keukenhof.nl/en/ (fetched). The ticket URLs tried returned 404, and no workaround was tried. The row has no `price_from`. |
| R5a Keukenhof 18 Mar to 9 May 2027, Pergamon 4 Jun 2027, Fête de la Musique 21 Jun 2027 | **Verified** | A10.0c. |
| R5c "base hint from a shared curated `suggested_base`" | **Changed** | `suggested_base` may only name a town that the row's official page names (Bloemencorso: route "van Noordwijk naar Haarlem"). The hint fires only when the **computed** Nominatim distances show the base is closer (A10.8c). |
| R6c "stops not stated" option for hub-endpoint carriers | **Out of scope (A10.L4)** | Not one of the four cheap fixes. |
| R7a / R7c lean rows and "minimum workable trip" | **Out of scope (A10.L5)** | Only the tip arithmetic (R7b) is in scope. |
| R8 note rewording "not curated yet" | **Accepted (cheap, same task)** | `visa_checklist.py:1096/1199`, only when the requirement is UNKNOWN. |
| R9 repeat guard, title/place check, restaurant count | **Out of scope (A10.L6)** | Only the "beer gardens" tag fix is in scope. |

Every other claim in R1 to R10 that A10 relies on was confirmed in the code (facts 1 to 25).

## A10.0c Sources verified by the architect (fetched 2026-12-02)

Each row below was read on the official page itself. The implementer copies these values verbatim. The T3 owner re-opens each URL on the day of the change and sets `last_checked` to the date actually read. A row whose value no longer matches is **left out**, never edited from memory. Pages that refuse automated access (403, CAPTCHA) are skipped, and no workaround is tried.

| Row | URL | What the page states (paraphrase; short quote) |
|---|---|---|
| `centre.eg.nl` | `https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt` | "To apply for a Schengen visa in Egypt go to the VFS Global application centre in Cairo." Form link host `consular.mfaservices.nl` (`/schengen-visa/short-stay`). Appointment link `https://visa.vfsglobal.com/egy/en/nld`. It says not to book through an intermediary and that VFS service costs are always payable. |
| Keukenhof (ANCHOR) | `https://keukenhof.nl/en/` | "Keukenhof is open from Thursday 18 March through Sunday 9 May 2027", 8:00 to 19:00. No price on the page. |
| Bloemencorso Bollenstreek (EVENT, festival window) | `https://bloemencorso-bollenstreek.nl/en/` | "CORSO 2027 - April 14–18". The parade runs every year on a Saturday, from Noordwijk to Haarlem (route described for 2026). **The 2027 parade day is not stated.** |
| Pergamonmuseum reopening (ANCHOR, open from) | `https://www.smb.museum/en/whats-new/detail/the-pergamonmuseum-returns-opening-on-june-4th-2027/` | "On 4 June 2027, the renovated North Wing and central building will reopen to the public." Published 04.05.2026. |
| Fête de la Musique Berlin (EVENT) | `https://www.berlin.de/en/events/2102143-2842498-fete-de-la-musique.en.html` | 21 June 2027, 2 p.m. to 10 p.m., admission free. |

Skipped because they were not verifiable on an official page: the Bloemencorso parade day (17 Apr), the Keukenhof price and Tollwood (unofficial listings only, per R5a).

---

## A10.1 R1a: role-ordered official sites (entry research and visa search)

Files: `services/link_policy.py` (new helper), `tools/entry_research.py`, `orchestration/hybrid.py` (`visa_search_sites` only).

- **New** `link_policy.official_sites_by_role(dest: str, official: OfficialDomains) -> list[str]`:
  1. `portal_host = host_of(official.portals.get(dest.upper(), ""))`.
  2. First: the `by_country[dest]` domain `d` with `host_matches(portal_host, d)`, if any.
  3. Then the remaining `by_country[dest]` domains in `sorted()` order.
  4. No duplicates, and no hosts outside `by_country[dest]`. A missing portal means plain sorted order (as today).
  - NL → `['netherlandsworldwide.nl', 'ind.nl', 'mfaservices.nl']`. DE → `['auswaertiges-amt.de', 'digital.diplo.de', 'diplo.de']` (the same first two as today, so LB→DE is unchanged).
- `search_queries(nat, dest, official)`: `sites = official_sites_by_role(dest, official)[:2]`, then EC as today. The query string is unchanged (`"{dname} visa {nname} citizens"`).
- `visa_search_sites(req, official)`: the government site is `official_sites_by_role(dest, official)[0]` when it is in the hints. The provider sites are unchanged.
- **Reason and logs (R1e).**
  - `_Run.pair()` returns `tuple[EntryResearchOutcome, EntryResearchReason | None]`:
    - `NO_RESULTS` when `search()` kept no page;
    - `FETCH_FAILED` when pages were kept but no fetch returned text;
    - `LLM_FAILED` when the LLM fallback was called at least once and gave nothing valid;
    - `NO_MATCH` otherwise when NOT_FOUND;
    - `None` when FOUND_OFFICIAL from a fetch.
    - A cache hit sets `CACHED`. TIMEOUT and SKIPPED have no reason.
  - `_Run` counts `kept` (pages kept by `search`) and `fetch_outcomes: dict[str, int]` (the kinds from fact 9).
  - The log line becomes: `entry_research outcome=%s reasons=%s pairs=%d searches=%d kept=%d fetched=%d fetch_outcomes=%s ms=%d`. `fetch_outcomes` looks like `ok:1,robots_disallow:1`. ISO2 codes, enums and counts only.
  - `EntryResearchInfo.reason` is set from the pair result (contract, T1).
- Tests (`tests/test_entry_research.py`; add `SiteFakeWeb`, a FakeWeb whose `search_results` answers **only** for the `site` given in a `{site: [results]}` map):
  - `test_sites_by_role_nl`: equals `['netherlandsworldwide.nl', 'ind.nl', 'mfaservices.nl']`.
  - `test_sites_by_role_de_unchanged`: the first two are `['auswaertiges-amt.de', 'digital.diplo.de']`.
  - `test_search_queries_eg_nl_first_site`: `search_queries("EG","NL", official)[0][1] == "netherlandsworldwide.nl"`, and `len == 3` with EC last.
  - `test_visa_search_sites_nl_portal_first`: `visa_search_sites(req_eg_nl, official)[0] == "netherlandsworldwide.nl"`.
  - `test_found_only_on_portal_site`: `SiteFakeWeb` returns the hand-written apply-egypt fixture only for `site="netherlandsworldwide.nl"` → outcome FOUND_OFFICIAL with entry `VISA_REQUIRED`.
  - `test_reason_no_results` / `test_reason_fetch_failed` (robots disallow) / `test_reason_no_match` / `test_reason_cached` (second run with the same cache).
  - `test_entry_research_log_counts_only` (caplog: no country names, only the ISO2 codes and enums above).

## A10.2 R1b-d, f: the visa channel from an official page, with its own single fetch and cache

Files: `orchestration/hybrid.py`, `services/channel_extract.py` (one optional field), `services/visa_centres.py` (helper only), `config.py` (T2), `data/visa_centres.yaml` + `data/CHECKSUMS` (T3).

- **`ChannelHit` gets `checked_on: date | None = None`** (internal dataclass field). Existing constructors are unchanged.
- **New cache model** in `hybrid.py`: `class CachedChannel(BaseModel)` with fields `channel`, `providers: list[str]`, `quote: str` (≤ 240), `form_url: str | None`, `source_url: str` and `checked_on: date`. It has `to_hit()` / `from_hit(hit, day)` helpers. Namespace `VISA_CHANNEL`, key `chan|cv-1|{RES}>{DEST}`, TTL `visa_channel_cache_ttl`.
  - Only hits with `channel in PROVIDER_NAMES` are cached. UNKNOWN (two providers) and None are not cached.
- **New** `async def official_channel_lookup(web, req, official, kb, found, researched, settings, cache, today) -> ChannelHit | None`. It never raises (catch-all → `logger.info("visa channel lookup unavailable reason=%s", type(exc).__name__)` → None).
  1. If `kb.centre(res, dest)` exists with a channel other than UNKNOWN → return None (a curated row wins; there is no fetch).
  2. Cache hit → `to_hit()` with the stored `checked_on`.
  3. `hit = channel_hit_from_research(researched, req, official)`. If it is not None: cache it when it is a provider family, then return it (it carries `checked_on = today`).
  4. If `not settings.visa_channel_fetch_enabled` → None.
  5. Candidates from `found` (the `_official_search` results, already scope-filtered):
     - keep `(url, title)` with `classify(url) is Trust.GOVERNMENT`, `provider_family(url) is None`, and a host matching a domain of `official.by_country[dest]` (`host_matches`);
     - drop any URL already in `researched.pages`;
     - sort with `scope_of(url, title, dest, res) is Scope.MATCH` first, then GENERIC, keeping the original order within each group.
     - Take **only the first** candidate.
  6. Fetch it once with `VisaFetcher(web, FetchPolicy(mode="allowlist", extra_domains=frozenset({host})), shared_visa_state(), timeout_s=settings.visa_channel_fetch_timeout_s)`, `max_bytes=entry_research.MAX_PAGE_BYTES`. Use the same `_decode` / `extract_text` / `channel_extract.extract_links` path as `entry_research._Run.page_text`.
     - Any outcome other than `ok` → log `visa_channel_fetch outcome=<kind>` and return None. A 403, challenge or robots refusal is final: no retry.
  7. `hit = channel_extract.extract(text, final_url, res, links=links, dest_iso2=dest, official=official)`.
     - `classify(final_url)` must still be GOVERNMENT (redirect check). Otherwise None.
     - A provider-family hit is cached and returned with `checked_on = today`.
  8. Log `visa_channel source=<CACHE|RESEARCH|FETCH|NONE> fetched=<0|1> outcome=<kind|none> channel=<family|none>` (enums only).
- **Wiring.** In `build_visa_hybrid_with_warnings`, replace `hit = channel_hit_from_research(researched, req, official)` with `hit = await official_channel_lookup(...)`, passing the `cache` argument the function already receives. The rest is unchanged (`_drop_other_families`, `c0` resolution, `build_kb_section(channel_hit=hit)`).
- **Date.** `_apply_official_page(..., day)` uses `hit.checked_on or day` for `channel_checked_on`.
- **Likely channel filters steps (R1d).**
  - New `visa_centres.scoped_to_pair(url, res, dest) -> bool`:
    - VFS: host `visa.vfsglobal.com`, `segs[0] == iso3(res)`, and `iso3(dest)` is in `segs[1:3]`;
    - TLS: some path segment matches `_TLS_PAIR` with `(res, dest)` in lowercase;
    - anything else → False.
    - It reuses `_iso3_to_iso2` / `_TLS_PAIR` from `visa_scope.py` (import them, do not copy).
  - `known_channel(centre, hit)` additionally returns `centre.channel` when all of these hold:
    - `centre.origin == "SEARCH"`;
    - `centre.channel in PROVIDER_NAMES`;
    - `centre.provider_urls` is not empty;
    - every URL in `centre.provider_urls` passes `scoped_to_pair`.
  - The card wording ("Likely channel (not confirmed)") and `channel_confirmed=False` are unchanged. `centre_steps` stays CURATED-only (the existing condition at hybrid.py:401).
- **Data (T3, agent curation from A10.0c):** add `centre.eg.nl` to `visa_centres.yaml` with the same shape as `centre.lb.nl`:
  - `residence: EG`, `destination: NL`, `channel: VFS_GLOBAL`;
  - `provider_urls: [https://visa.vfsglobal.com/egy/en/nld]`;
  - `form_url: https://consular.mfaservices.nl/schengen-visa/short-stay?lang=en`;
  - `note`: "The Dutch government page for Egypt says Schengen visa applications are made at the VFS Global application centre in Cairo, with the appointment booked online at VFS. Do not use an intermediary." (≤ 240 chars);
  - `sources: [{url: <apply-egypt URL>, ref: "Apply for a Schengen visa in Egypt"}]`;
  - `last_checked: <date the T3 owner re-read it>`, `checked_by: agent_curation`, `confidence: MEDIUM`, `status_default: REQUIRED`;
  - plus one header comment line for this row.
  - Run `make check-visa-kb` and regenerate CHECKSUMS.
  - Check that `form_url` passes the loader's existing official-host check (`mfaservices.nl` is in `by_country.NL`). If the loader rejects a `form_url` with a query string, drop `?lang=en`.
- Tests (`tests/test_hybrid_centre.py`, `tests/test_visa_research_wiring.py`; hand-written page fixtures only):
  - `test_channel_from_portal_page_end_to_end`: KB without `centre.eg.nl`, `SiteFakeWeb` honouring `site`, the apply-egypt fixture page served by the fake `fetch_raw` → `application.channel_origin == OFFICIAL_PAGE`, `channel == VFS_GLOBAL`, `channel_quote` is a substring of the fixture text, and `application_form_link.url` has host `consular.mfaservices.nl`.
  - `test_channel_warm_cache_kept`: the same `ResultCache`, second run → the same channel and quote, `channel_checked_on` equal to the first run's date, and **zero** page fetches on the second run.
  - `test_channel_single_fetch_when_requirement_curated`: a KB with a curated EG→NL requirement row (test-only KB, entry research not run) → exactly **one** fetch, of the netherlandsworldwide URL, and `channel_origin == OFFICIAL_PAGE`.
  - `test_channel_fetch_never_provider_or_foreign_host`: the `found` list contains only VFS and `ind.nl`/foreign-gov pages out of scope → no fetch of any `vfsglobal.com` URL.
  - `test_channel_fetch_403_not_retried`: the fixture answers 403 → one request, None, no second attempt, breaker open for that host.
  - `test_channel_robots_disallow_no_fetch`.
  - `test_curated_centre_skips_lookup`: with `centre.eg.nl` → no channel fetch, origin CURATED.
  - `test_search_only_vfs_scoped_drops_tls_bls`: centre SEARCH from `https://visa.vfsglobal.com/egy/en/nld` → `known_channel == "VFS_GLOBAL"`, no step text or link contains `tlscontact` or `blsinternational`, and the label stays unconfirmed.
  - `test_search_only_vfs_unscoped_keeps_families`: `/egy/en/` without a destination segment → `known_channel is None`.
  - `test_centre_eg_nl_row_loads` (`tests/test_visa_centres.py`): channel VFS_GLOBAL, a form on mfaservices.nl, `last_checked` set; the checksum test stays green.
  - `test_logging_redaction` extended: the channel log lines carry no country names.

## A10.3 R2: one rule day per calendar day, and content rejections do not stop later steps

Files: `orchestration/fallbacks.py`, `orchestration/tabs.py` (move `rule_day`), `orchestration/enrich.py` (run loop and `_itinerary_chunked`; **this task owns those two functions**), `orchestration/synthesizer.py` (one helper).

- **(a) Fallback per day.**
  - Move `rule_day(info, official, urls)` and `_maps_link` from `tabs.py` into `fallbacks.py` unchanged. `tabs.py` keeps `rule_day = fallbacks.rule_day` and `_maps_link = fallbacks._maps_link` (re-export, so existing imports and tests keep working).
  - `itinerary_fallback(req, brief, official)` returns `ItinerarySection(days=[rule_day(i, official, []) for i in day_infos(brief)])`, importing `from app.services.day_plan import day_infos`.
  - Item ids stay `fb{day}` / `fb{day}b`. ARRIVAL, TRANSFER and DEPARTURE days get one item; FULL days get two (existing `rule_day` behaviour).
- **(b) Outcome classes.**
  - New `OUTCOME_REJECTED = "rejected"` and `PARSE_REASONS = frozenset({tabs.R_INVALID_JSON, tabs.R_SHAPE, tabs.R_TOO_LONG, "NOT_JSON"})`.
  - In the run loop: `OUTCOME_REJECTED` neither increments nor resets `invalid_streak`. Only `OUTCOME_INVALID` increments it.
  - Per step:
    - `_tab`: `return OUTCOME_INVALID if result.reason in PARSE_REASONS else OUTCOME_REJECTED`.
    - `_itinerary_chunked`, `reasons` branch: `OUTCOME_INVALID` only if `all(r in PARSE_REASONS for r in reasons)`, else `OUTCOME_REJECTED`.
    - `_visa_explain`: `OUTCOME_INVALID if verdict.reason in PARSE_REASONS else OUTCOME_REJECTED`.
    - `_synth` and `_lean_text`: when validation fails, `OUTCOME_INVALID if synthesizer.json_unparseable(text) else OUTCOME_REJECTED`, where the new `json_unparseable(text) -> bool` is `extract_json(text) is None`.
    - `_flights_summary` (plain text): `OUTCOME_INVALID` if `not text.strip()`, else `OUTCOME_REJECTED`.
  - Rule-based text stays on every failure (unchanged). `res.tab_reasons[step]` is still set.
- **(c)** `logger.warning("model_unreliable", extra={"event": "model_unreliable", "step": step, "reason": last_reason})`, where `last_reason` is the enum of the second INVALID.
- Tests (`tests/test_enrich_tabs.py`, `tests/test_enrich_itinerary_chunks.py`, `tests/test_orchestrator_hybrid.py`):
  - `test_itinerary_fallback_one_day_per_date`: the B1 brief (AMS, 2027-04-12 to 2027-04-19) → 8 days, numbered 1..8 with consecutive dates. Day 1 ARRIVAL and day 8 DEPARTURE have 1 item; days 2-7 have ≥ 2 items each; every `city == "Amsterdam"`.
  - `test_itinerary_fallback_two_cities`: Berlin/Munich → 9 days, with the transfer day's city per `day_infos`.
  - `test_llm_off_b1_has_8_days` (orchestrator, deterministic mode).
  - `test_visa_reject_then_diet_reject_dining_runs`: a fake LLM returns valid JSON that `visa_explain.validate` rejects (`UNGROUNDED_NUMBER`), then an itinerary rejected for `R_TOO_FEW_DAYS` → DINING runs (`STEP_DINING in res.steps_run`) and `res.model_unreliable is False`.
  - `test_two_invalid_json_unreliable`: two `R_INVALID_JSON` in a row → `model_unreliable is True` (as today); caplog has `reason`.
  - `test_reject_does_not_reset_streak`: INVALID, REJECTED, INVALID → unreliable.
  - `test_rule_day_reexport`: `tabs.rule_day is fallbacks.rule_day`.

## A10.4 R3: place checks during an Overpass outage

Files: `tools/place_verify.py`, `orchestration/places.py` (`itinerary_queries`), `config.py` (T2).

- **(a) Outage memo** (process-wide, counts only).
  - `OsmState` gets `transient_trips: dict[str, deque[float]]`.
  - In `_get_json`, where the transient breaker is tripped (`ttl_s=st.osm_breaker_transient_s`):
    1. append `clock()` to `transient_trips[host]`;
    2. drop entries older than `osm_outage_window_s`;
    3. if `len >= osm_outage_trips`, trip with `ttl_s=st.osm_outage_memo_s` instead, clear the deque, and log `osm_outage_memo host=%s ttl=%d` (host only).
  - The clock is the breaker's clock (injectable).
  - **Retry gate:** retry only if `2 * wait <= time_left` (was `wait + 2 < time_left`). Everything else in A9.1 is unchanged.
- **(b) Fair order.**
  - `places.itinerary_queries` sorts its output by `(index of the item among the day's eligible items, day_number)`. Every day gets its first place before any day gets its second. Keys are unchanged (`i:{day}:{idx}`).
  - `verify()` keeps city groups in first-appearance order. Each group gets a sub-deadline: `city_deadline = min(deadline, clock() + (deadline - clock()) * len(group) / remaining_queries)`, where `remaining_queries` counts the queries of this and every later group. A group that finishes early leaves its time to the next groups.
  - `_verify_city(city, country, group, results, city_deadline)`. All inner `deadline` uses become `city_deadline`.
- **(c)** In `_verify_city`'s NOT_FOUND branch, call `_elsewhere` only when `q.kind in ("hotel", "restaurant")` **or** `others` is non-empty. Otherwise store NOT_FOUND with `elsewhere=False`. No request is made.
- **(d) Verified-hit cache.**
  - Namespace `PLACE_VERIFY_HIT`, TTL `place_verify_hit_cache_ttl`, registered in `__init__` next to the city namespace.
  - Model `_CachedHit(BaseModel)`: `name`, `lat`, `lon`, `url`, `tags: dict[str, str]` (the `OsmCandidate` fields) and `checked_on: date`.
  - Key: `hit|v1|{fold(name)}|{fold(city)}|{country}|{kind}`.
  - Before the Overpass step, the queries with a cache hit are resolved with `_verified(q, candidate)` and `checked_on` set to the stored date, then removed from `group`.
  - Every new `_verified` result found **in the query's own city** is stored. Moved (`other_city`) results are not stored.
  - OSM data only, never traveller data. It is in memory (the container is read-only).
- Tests (`tests/test_place_verify.py`, `tests/test_politeness_a9.py`; fake clock, `FakeWeb` per-host status queues):
  - `test_outage_memo_after_two_transient_trips`: Overpass 502 always. Two `_get_json` sequences 5 min apart → the second trip is opened for 900 s (open at 899 s, closed at 901 s). The next section makes **0** Overpass requests and the fake sleep is never called.
  - `test_outage_window_expires`: trips 31 min apart → a short breaker both times.
  - `test_retry_skipped_when_allowance_small`: `time_left = 15`, backoff 8 → no retry, no sleep.
  - `test_round_robin_queries`: 3 days × 3 AI places → the key order is `i:1:0, i:2:0, i:3:0, i:1:1, …`.
  - `test_b2_every_full_day_checked`: the B2 itinerary fixture (Berlin days 1-4, Munich 5-9, 3 places a day), Overpass 502 always, Nominatim 1 s per call (fake clock), allowance 20 s, cap 12 → every FULL day has ≥ 1 item with status ≠ UNCHECKED, and at least one Munich day is checked.
  - `test_single_city_no_elsewhere_for_itinerary`: one-city trip, a miss → NOT_FOUND, `nominatim_calls` == 1 for that name (no name-only query).
  - `test_hotel_elsewhere_still_runs_single_city` (the Sacher-like fixture is unchanged).
  - `test_verified_hit_cache_reused`: second verify with the same cache → 0 Nominatim requests for that name; `checked_on` equal to the first date.
  - `test_hit_cache_not_written_for_moved_result`.

## A10.5 R4: vegetarian-friendly restaurants from web search, confirmed by one map lookup

Files: new `tools/veg_candidates.py`, `tools/place_verify.py` (one public method), `orchestration/tabs.py` (`_restaurant_group` only), `config.py` (T2). Wiring is in A10.11.

- **Public lookup.** New method `PlaceVerifier.lookup_named(name: str, city: str, country: str, kind: str, time_left: float) -> PlaceResult | None`:
  - sanitize the name and city;
  - check the hit cache (A10.4d);
  - `geo = await self._city(...)`;
  - if `nominatim_calls < cap`: one `_nominatim(f"{name},{city}", 3, True, time_left)` call, then `pm.match(kind, name, candidates, bbox, center)`;
  - a match → `_verified(...)` (cached); otherwise None.
  - `_Down` → None. It never calls `_elsewhere` and never fetches a site.
- **`veg_candidates.py` (deterministic, no LLM):**
  - `queries_for(city, diets) -> list[str]`:
    - VEGETARIAN → `["vegetarian restaurant {city}", "vegan restaurant {city}"]`;
    - VEGAN only → `["vegan restaurant {city}"]`;
    - truncated to `veg_web_max_queries_per_city`.
    - City and diet words only.
  - `name_from_title(title) -> str | None`:
    - take the part before the first of ` | `, ` – `, ` — `, ` - `, ` · `, `: `, then strip it;
    - 2 to 60 characters;
    - reject when `veg_restaurants._BAD_NAME` matches, or when it matches `(?i)\b(best|top\s*\d+|\d+\s+best|guide|list|near me|restaurants in|where to eat)\b`.
  - `candidates_from_results(results, city, official) -> list[WebVegCandidate]`. `WebVegCandidate` is a frozen dataclass: `name`, `url`, `evidence_word`.
    - Keep a result only when all of these hold:
      - the URL is `https://` and normalised;
      - `is_never_fetch(url) is False`;
      - `classify(url) not in (COMMERCIAL, GOVERNMENT, AUTHORIZED_PROVIDER)`;
      - the host is not in `AGGREGATORS ∪ official.commercial`;
      - `name_from_title` gives a name;
      - `not tabs.is_generic_name(name, city)`;
      - `fold(name) != fold(city)`;
      - the folded title + snippet contains one of `vegetarian, vegetarisch, vegetarien, vegetariano, vegan, vegane, veganes, plant based, plant-based`. That word becomes `evidence_word`.
    - De-duplicate by `fold(name)`, keeping the first.
  - `async def find_web_veg(verifier, web, stays: list[tuple[str, str]], diets, settings, official, time_budget_s, today) -> WebVegResult`. `WebVegResult` holds `by_city: dict[str, list[tuple[WebVegCandidate, PlaceResult]]]` and counts.
    - Per distinct stay city: the queries via `web.search_results(q, max_results=8)`, then at most `veg_web_max_per_city` candidates, each through `verifier.lookup_named(name, city, country, "restaurant", left)`.
    - Keep only the results with status VERIFIED.
    - Stop when `time_budget_s` is spent.
    - Log `veg_web cities=%d searches=%d candidates=%d lookups=%d verified=%d` (counts only).
  - `to_web_restaurants(city, pairs, diets, official, urls, today, start) -> list[Restaurant]`:
    - `id=f"web_r{i}"`, `ai_generated=False`, `source=PlaceSource.WEB_SEARCH`;
    - `website = make_link(c.url, "Website", LinkKind.RESTAURANT, official)`;
    - a map link as in `veg_restaurants.to_restaurants`;
    - `verification` = the VERIFIED `PlaceVerification` from the lookup, with `diet_evidence` = its OSM `diet:*` lines **plus** `f"Own website mentions '{c.evidence_word}' (search result, {today.isoformat()})"`;
    - `diet_confidence = MEDIUM` if an OSM `diet:vegetarian|diet:vegan` tag is present, else `LOW`;
    - `notes = "Found on its own website for {vegetarian|vegan} food and on OpenStreetMap ({date}). Not necessarily fully vegetarian: check the menu and opening times, and tell staff about allergies."`
- **Order.** `_restaurant_group`: `web_r` rows follow the same rule as `osm_r` rows (`=only` in `diet_evidence` → 0, else 1). AI names stay at 2 to 4, kept and flagged (A9 D2 unchanged).
- **Skip rule (wiring).** A web candidate whose `(city, fold(name))` equals an existing restaurant (OSM row or AI name) is not added. The existing row stays and the place check handles it.
- Politeness: SearXNG only for the search (no new host). Nominatim is per-name, paced at 1/s, capped by the verifier's `place_verify_max_nominatim` (set per call, A10.11), and never used to build lists. **No website is fetched** in this cycle.
- Tests (`tests/test_veg_candidates.py`, new; hand-written fixtures):
  - `test_kopps_verified_row`: results `[{"title": "Kopps | Vegan Restaurant Berlin", "url": "https://kopps-berlin.de/", "snippet": "vegan fine dining"}, {"title": "THE 10 BEST Vegetarian Restaurants in Berlin - Tripadvisor", "url": "https://www.tripadvisor.com/..."}]` plus a Nominatim fixture `Kopps`, `amenity=restaurant`, `extratags.diet:vegan=only` inside the Berlin bbox → exactly one row: `name == "Kopps"`, `id == "web_r1"`, VERIFIED, and `diet_evidence` contains `diet:vegan=only` and "Own website mentions 'vegan'".
  - `test_aggregator_and_listicle_skipped` (tripadvisor, "Top 10 …", timeout.com).
  - `test_no_nominatim_hit_not_shown`.
  - `test_outside_city_bbox_not_shown` (a Hamburg hit for a Berlin stay).
  - `test_generic_name_skipped` ("Vegan Restaurant Berlin").
  - `test_no_diet_word_skipped`.
  - `test_queries_city_and_diet_only`: the query strings equal exactly `["vegetarian restaurant Berlin", "vegan restaurant Berlin"]`.
  - `test_web_rows_before_ai_names` (`tests/test_tabs_dining.py`): a web row with `=only` first; an unverified AI name after every verified row, still present and flagged.
  - `test_nominatim_cap_respected`.
  - `test_logging_redaction` extended ("Kopps" never in the logs).

## A10.6 R5: the curated seasonal file (data and loader)

Files: new `data/seasonal_highlights.yaml`, new `services/seasonal.py` (loader and pure matching), `data/CHECKSUMS` (T3).

- **Schema (version 1).** Each row:
  - `id` (`^[a-z0-9_.]+$`), `country` (ISO2), `city` (the stay-city name it belongs to, English), `kind` (`EVENT` | `ANCHOR`), `name` (≤ 80);
  - `geocode` (a Nominatim query string: place name and country only, ≤ 80), `match_names` (folded names used to detect an existing itinerary item, ≤ 4);
  - `tags` (closed `interest_tags.yaml` vocabulary only; the loader checks this);
  - `date_from` (ISO), `date_to` (ISO or null = "open from"), `time_text` (≤ 40, optional), `free` (bool, optional; only when the page says so);
  - `note` (≤ 160, a paraphrase of the page), `official_url` (https), `suggested_base` (optional; must be a town named on that same page), `last_checked` (ISO), `checked_by: agent_curation`.
- **Loader** `seasonal.load() -> list[SeasonalRow]`:
  - CHECKSUMS pin, fail closed (same pattern as `interest_tags._verify`): a mismatch or a missing pin gives `[]` and logs `seasonal_highlights unavailable reason=checksum`.
  - A row is rejected (and the whole file then **fails closed**) when it has no `official_url` or `last_checked`, when `date_to < date_from`, when it has an unknown tag, a non-https URL, a URL host that is a review/commercial host (`classify` COMMERCIAL or `is_never_fetch`), or a `kind` outside the two values.
  - The URLs are **never fetched** by the app. They are shown as links only (`make_link`, kind `OFFICIAL` is not used: they keep the server classification, so no "Official" badge unless the host is government).
- **Rows to ship** (exact values from A10.0c, `last_checked` = the date the T3 owner re-read them):
  - `nl.keukenhof`: NL, city `Amsterdam`, ANCHOR, "Keukenhof", geocode "Keukenhof, Lisse, Netherlands", tags `[flowers_gardens]`, 2027-03-18 to 2027-05-09, time_text "8:00 to 19:00", note "Spring flower park; open daily in these dates as stated by Keukenhof." The URL is keukenhof.nl/en. No `suggested_base`, no price.
  - `nl.bloemencorso_bollenstreek`: NL, city `Amsterdam`, EVENT, "Bloemencorso Bollenstreek (flower parade festival)", geocode "Noordwijk, Netherlands", tags `[flowers_gardens]`, 2027-04-14 to 2027-04-18, note "Flower parade festival days as stated by the organiser; the 2027 parade day is not stated yet. The parade runs from Noordwijk to Haarlem." `suggested_base: Haarlem`, URL bloemencorso-bollenstreek.nl/en/.
  - `de.pergamonmuseum_reopening`: DE, city `Berlin`, ANCHOR, "Pergamonmuseum (reopened North Wing and central building)", geocode "Pergamonmuseum, Berlin, Germany", match_names `[pergamonmuseum, pergamon museum]`, tags `[museums, history]`, date_from 2027-06-04, date_to null, note "Reopens on 4 June 2027 as stated by the Staatliche Museen zu Berlin." URL: the smb.museum page.
  - `de.fete_de_la_musique_berlin`: DE, city `Berlin`, EVENT, "Fête de la Musique", geocode "Berlin, Germany", tags `[nightlife]`, 2027-06-21 to 2027-06-21, time_text "14:00 to 22:00", free true, note "Free open-air music across the city as stated by berlin.de." URL: the berlin.de page.
- **Pure matching** `seasonal.matches(rows, infos: list[DayInfo], stays, tags: list[str]) -> list[SeasonalMatch]` (no network). `SeasonalMatch` holds `row` and `days`, the DayInfos in the row's date window.
  - A row matches when its `country` equals a stay country, the trip has a day in `[date_from, date_to or +inf]`, and one of these holds:
    - (i) the row is an EVENT whose `city` folds equal to the city of a day in the window (an event in your city on your dates: no tag needed); or
    - (ii) `tags ∩ trip interest tags` is not empty (ANCHOR, or an EVENT outside the day's city).
  - `days` = the window days whose city folds to a stay city of that country.

## A10.7 R5: insertion into the itinerary (pure) and the base hint

Files: `services/seasonal.py` (pure placement), `orchestration/tabs.py` (`_candidate_day_trip_item` text by source), `tools/nearby_candidates.py` (`NearbyCandidate.source: str = "osm"`, internal), wiring in A10.11.

- **(a) In-city items.** For a match that is an EVENT, or an ANCHOR whose geocoded point is within `nearby_min_km` of the stay city centre (geocoding in A10.11):
  - skip when any item in the itinerary has a `place.name` whose fold contains one of `match_names` (or `fold(name)`);
  - target day = the FULL days of `days` in the same city. For an EVENT, a day in its window. For an open-ended ANCHOR, any FULL day of that city.
  - Choose the day with the fewest non-filler place items (ties: the earliest). No FULL day → no insertion.
  - The item:
    - `id=f"d{day}ev"`, `title=row.name`;
    - `time_of_day=EVENING` if `time_text` starts at ≥ 17:00, `AFTERNOON` if ≥ 12:00, else `MORNING`;
    - `item_kind=ItemKind.EVENT` for EVENT and `SIGHT` for ANCHOR, `ai_generated=False`;
    - `place=PlaceRef(name=row.name, map_link=maps link)`;
    - `description` = f"{dates text}{', ' + time_text if any}{', free entry' if free}. {note} (checked {last_checked})". The dates text is "14 to 18 April 2027", "21 June 2027", or "from 4 June 2027" for an open-ended row;
    - `event_source = make_source(row.official_url, "Organiser's page", official)` (new field, T1);
    - `estimated_cost = Money(0, ...)` only when `free` is true, otherwise None.
  - The filler items of that day are removed first if the day has `MAX_DAY_ITEMS` items.
- **(b) Day trip.** For a matched ANCHOR outside `nearby_min_km` and within `nearby_radius_km` of the stay city centre, with a tag overlap:
  - build `NearbyCandidate(n=0, name=row.name, kind="seasonal", distance_km=…, lat, lon, osm_url=<the OSM URL of the Nominatim hit>, completeness=99, source="seasonal")`;
  - **prepend** it to `self._nearby.by_city[city.casefold()]`.
  - The existing `ensure_day_trip` places it (only on a FULL day, only for stays of at least `nearby_daytrip_min_nights`).
  - `_candidate_day_trip_item` writes for `source == "seasonal"`: description "Open {dates text} as stated on its official site (checked {last_checked}). Found on OpenStreetMap near {city}. Check transport before you go." The item also gets `event_source`.
  - The window check: an ANCHOR candidate is added only if at least one FULL day of that stay is inside its window.
- **(c) Base hint** (advice only; the user's city is never changed).
  - Condition: there are ≥ 2 matched rows in the same country with geocoded points, and at least one has a `suggested_base` B.
  - Geocode B (one Nominatim call; city box cached).
  - Let `d_stay` = the mean distance from the stay city centre to the matched points, and `d_base` = the mean distance from B. Fire only when `d_base + 5 <= d_stay`.
  - Add one INFO warning `SEASONAL_BASE_HINT`: "For {comma list of matched row names} in your dates, {B} is closer (about {round(d_base)} km on average) than {stay city} (about {round(d_stay)} km). This is a suggestion only; your plan keeps {stay city}."
  - Distances are rounded; no other figure is shown.
- Tests (`tests/test_seasonal.py`, new):
  - `test_loader_ok_and_checksum_fail_closed`;
  - `test_row_without_official_url_fails_load`, `test_row_without_last_checked_fails_load`, `test_unknown_tag_fails_load`, `test_review_host_fails_load`;
  - `test_shipped_rows_dates` (the four rows; Keukenhof 2027-03-18..2027-05-09, Bloemencorso 2027-04-14..2027-04-18, Pergamon from 2027-06-04 with `date_to` None, Fête 2027-06-21);
  - `test_b1_bloemencorso_inserted_in_window`: the B1 brief → one EVENT item on a FULL Amsterdam day between 2027-04-14 and 2027-04-18. Its description contains "14 to 18 April 2027" and "parade day is not stated", and `event_source.url` is the organiser URL;
  - `test_b1_keukenhof_day_trip`: a fake Nominatim point for Keukenhof about 30 km from Amsterdam → a day-trip item "Day trip: Keukenhof" on a FULL day, with `day_trip=True`;
  - `test_b1_base_hint_haarlem`: points for Keukenhof, Noordwijk and Haarlem (fixtures) → one `SEASONAL_BASE_HINT` naming Haarlem;
  - `test_b2_fete_not_inserted_on_munich_day`: B2's order (21 June is a Munich day) → no "Fête de la Musique" item;
  - `test_b2_fete_inserted_when_berlin_that_day`: the same trip with reversed cities → an EVENT on day 21 June, AFTERNOON, cost 0;
  - `test_b2_pergamon_on_berlin_full_day` (tags museums): one SIGHT item on a Berlin FULL day with "from 4 June 2027";
  - `test_no_duplicate_when_ai_item_exists` (an AI item "Keukenhof Gardens" → no extra item);
  - `test_no_insertion_outside_window` (a June NL trip → no Keukenhof).

## A10.8 R6: flight floor sanity (label and low end)

Files: `tools/flight_research.py` (`_figure`, `_build_option`), `services/budget.py` (lean flight line), `services/flight_figure.py` (helper).

- **(a) Label.** `budget.py:408` becomes " (distance estimate; no dated fare found)". Java: J1. `FigureBasis.FLOOR` keeps its name (no enum change).
- **(b) Low end.**
  - In `_build_option`, when `fig` has basis FLOOR:
    1. take `rt = [values of non-outlier ROUTE_MINIMUM observations with obs.trip_kind == ROUND_TRIP]`, normalised per person as in `_normalised`, in the figure's currency;
    2. if `rt` is not empty, `low = _q2(median(rt) × season_factor(run))`;
    3. set `figure_low = Money(low, cur)` only when `low < fig.amount`.
  - New server-only field `FlightOption.figure_low: Money | null` (T1).
  - New `flight_figure.lean_flight_figure(opt) -> tuple[Decimal, str, bool] | None`. It returns `(figure_low, ccy, True)` when `figure_low` is set and `figure_basis == FLOOR`, else `(*flight_figure(opt), False)`.
  - In `_compute`, **LEAN only**: use `lean_flight_figure(opt)`. When the third value is True, the line description adds " (lowest round-trip teaser seen × season factor; not a dated fare)".
  - AS_PLANNED is unchanged (the conservative estimate).
- Tests (`tests/test_flight_research_a8.py`, `tests/test_budget_a9.py`):
  - `test_floor_low_end_b1`: teasers USD 297 (ROUND_TRIP), April peak factor 1.15, distance 3,287 km → `figure == 680.41` FLOOR and `figure_low == 341.55`;
  - `test_no_round_trip_teaser_no_low_end` (only ONE_WAY/UNKNOWN teasers → `figure_low is None`);
  - `test_observed_basis_no_low_end`;
  - `test_lean_uses_low_end`: lean flight line 341.55 with the label; the as-planned line stays 680.41;
  - `test_budget_desc_distance_estimate` (no "floor" word in the budget line).

## A10.9 R7b, R8, R9: the remaining cheap fixes

### (a) R7b savings tip

Files: `services/budget.py`.

- `savings_tips_for(..., bed_used: bool = False)`. In the "shorten by one night" tip, the accommodation part is `last.hostel_bed_night × riders` when `bed_used and last.hostel_bed_night is not None`, else `cl.hotel_cost(last, rooms, 1)`.
- The call at line 668 passes `bed_used=bool(lean_ctx["bed_used"])`.
- Tests (`tests/test_budget_a9.py`):
  - `test_shorten_tip_uses_dorm_rate_b1`: NL BUDGET with dorm 55, food 35, activities 15, transport 7, 1 rider → "saves roughly 112 USD".
  - `test_shorten_tip_room_rate_when_no_bed` (unchanged behaviour).

### (b) R8 web labels and parity

Files: `web/src/main/resources/application.yml`, `web/.../security/LinkPolicy.java` (only if its default list mirrors the YAML), new `web/src/test/java/com/travelagent/web/security/OfficialDomainsParityTest.java`, `agent/app/services/visa_checklist.py`.

- Add `ind.nl` and `mfaservices.nl` (and any other host the parity test reports) to `app.links.government`.
- `OfficialDomainsParityTest`:
  - read `../agent/app/data/official_domains.yaml` with SnakeYAML (`assumeTrue(Files.isRegularFile(...))`);
  - for every host in `government_global` and `by_country`, assert that `LinkPolicy` classifies `https://{host}/` as GOVERNMENT (through the public classification method the existing `LinkPolicyTest` uses);
  - the message lists all failing hosts.
  - It must fail before the YAML change and pass after.
- `visa_checklist.py:1096/1199`: when every traveller's requirement is UNKNOWN, the note reads "Entry rule not confirmed: these items apply only if a visa is required. Verify them on the official portal." The curated-missing wording stays for the other cases.
- Test `test_unknown_requirement_note_wording` (`tests/test_visa_checklist.py`).

### (c) R9 "beer gardens"

Files: `data/interest_tags.yaml`, `services/interest_tags.py`, `data/CHECKSUMS` (T3).

- New optional top-level key `exclude_phrases: {beer garden: food, beer gardens: food, biergarten: food, biergaerten: food}`. It maps each folded, lowercase phrase to the tag it implies instead.
- `match_text`:
  1. records the tags implied by every excluded phrase that occurs (whole-word, on the folded text);
  2. replaces those phrases with a space;
  3. matches the remaining text as today;
  4. returns the union.
  
  So "beer gardens" yields `food` and never `flowers_gardens`. `food.keywords` is unchanged.
- The loader validates `exclude_phrases` as a mapping of ≤ 20 entries. Each key matches `^[a-z ]{3,40}$`, and each value is a tag in the vocabulary; anything else fails closed. Bump `version: 2`.
- Tests (`tests/test_interest_tags.py`):
  - `test_beer_gardens_not_flowers`: `map_interests(["museums, history, beer gardens"], ["CULTURE"])` has no `flowers_gardens`, and contains `museums`, `history` and `food`.
  - `test_gardens_still_flowers` ("botanical gardens" → `flowers_gardens`).
  - `test_tulip_fields_flowers` ("tulip fields, Keukenhof, flower markets" → `flowers_gardens`, `markets`).
  - The checksum test stays green after regeneration.

## A10.10 Logging and redaction (cross-cutting)

- New log lines carry only ISO2 codes, enums, counts, hosts and milliseconds: `entry_research`, `visa_channel`, `visa_channel_fetch`, `osm_outage_memo`, `veg_web`, `seasonal_insert n_event=%d n_anchor=%d n_daytrip=%d base_hint=%d` and `model_unreliable reason`.
- `tests/test_logging_redaction.py` is extended with "Egypt", "Cairo", "Kopps", "Keukenhof" and "Haarlem", asserting that none appears in the captured logs of the A10.SNAP runs.

## A10.11 Wiring (T12) in `orchestration/enrich.py`

- `_verify_places`: no change beyond A10.4 (the queries already come round-robin from `places.itinerary_queries`).
- **Seasonal** (new `Enricher._seasonal(req, brief, sections, res, on_section)`):
  - It is called **after** `_find_nearby` and **before** the step loop, so its day-trip candidates feed `ensure_day_trip` and the rule itinerary. It runs once, does not depend on the LLM, and is skipped when `not settings.seasonal_highlights_enabled`, when the itinerary is not wanted, or when `sched.budget_s() <= MIN_PLACE_BUDGET_S`.
  - `rows = seasonal.load()`, then `matches(...)` with `tabs.interest_tags_for(req)`.
  - Geocode every matched row (and the base) through **one** `PlaceVerifier` with `eff.place_verify_max_nominatim = settings.seasonal_max_lookups`, using `verifier.city_geo(row.geocode_name, row.country, left)`. Pass the `geocode` text as the "city" argument: it is curated text, not traveller data. The point is the bbox centre, and the OSM URL is built from the Nominatim result.
  - Keep the matches in `self._seasonal_matches`. The day-trip candidates go into `self._nearby.by_city` (A10.7b). The base hint goes into `self._extra_warnings`.
- **In-city insertion** (A10.7a) runs in `_finalize_itinerary` **before** `ensure_day_trip` and `insert_transfers`, so it applies to the AI and rule-based itineraries alike. It counts in `changed`.
- **Vegetarian web rows:** in `_veg_osm`, after the OSM rows, when `settings.veg_web_enabled` and `wanted_tags(diets)` is not empty, and when there is still time (`sched.budget_s() - MIN_PLACE_BUDGET_S > 5`):
  - make a new verifier with `eff.place_verify_max_nominatim = min(settings.place_verify_max_nominatim, settings.veg_web_max_per_city × number of distinct stay cities)`;
  - call `find_web_veg(..., time_budget_s=min(settings.veg_web_deadline_s, sched.budget_s() - MIN_PLACE_BUDGET_S))`;
  - skip candidates already present (A10.5 skip rule);
  - prepend the rows after the OSM rows;
  - `_order_dining` re-sorts them, and they are re-published once.
  - Note that this runs **whether or not Overpass is up** (Nominatim and SearXNG only). Keep the existing `_veg_done` single-run guard. The web part may run even when the Overpass part returned DOWN.
- **Visa:** `build_visa_hybrid_with_warnings` gets the job's `ResultCache` (it already receives `cache`). Check that the orchestrator passes the shared cache, which it does for entry research, and register `VISA_CHANNEL` on it.

## A10.C Contract 1.8 (additive; T1)

- `contracts/openapi.yaml`: `info.version: "1.8"`, and the `PlanResult.contract_version` default becomes "1.8".
- New `contracts/examples/plan_result_1_8.json` (the EG→NL brief). It contains:
  - an `entry_research` row with `reason: "NO_MATCH"`;
  - an `application` with `channel_origin: OFFICIAL_PAGE`;
  - an itinerary EVENT item with `event_source`;
  - a flight option with `figure_low`.
- All new fields are server-only (`json_schema_extra=SERVER_ONLY`) and absent from every LLM tool schema.

| Change | Pydantic | Java (`contract/PlanResult.java`) |
|---|---|---|
| Enum `EntryResearchReason = {NO_RESULTS, FETCH_FAILED, NO_MATCH, LLM_FAILED, CACHED}` | `models/sections.py` | String |
| `EntryResearchInfo` += `reason: EntryResearchReason \| null` | `models/sections.py` | nullable String |
| `ItemKind` += `EVENT` | `models/sections.py` | String (already) |
| `ItineraryItem` += `event_source: Source \| null` | `models/sections.py` | `Source` record, nullable |
| `FlightOption` += `figure_low: Money \| null` | `models/sections.py` | `Money`, nullable |

- The 1.7, 1.6, 1.5 and 1.4 examples must still parse. `PlanRequest` is unchanged. No field is removed or renamed.

## A10.CFG Config (T2)

Each variable goes into `config.py` as a bounded `Field`, is mirrored in `docker-compose.yml` `agent.environment` as `${VAR:-default}`, and is added to `.env.example` with a one-line comment.

| Variable | Default | Bounds / rule |
|---|---|---|
| `VISA_CHANNEL_FETCH_ENABLED` | true | |
| `VISA_CHANNEL_FETCH_TIMEOUT_S` | 12 | 3-20 |
| `VISA_CHANNEL_CACHE_TTL` | 604800 | 0-2592000 (0 = no cache) |
| `OSM_OUTAGE_TRIPS` | 2 | 2-5 |
| `OSM_OUTAGE_WINDOW_S` | 1800 | 600-3600 |
| `OSM_OUTAGE_MEMO_S` | 900 | 300-1800, must be > `OSM_BREAKER_TRANSIENT_S` |
| `PLACE_VERIFY_HIT_CACHE_TTL` | 2592000 | 0-2592000 |
| `VEG_WEB_ENABLED` | true | effective only with `PLACE_VERIFY_ENABLED=true` |
| `VEG_WEB_MAX_QUERIES_PER_CITY` | 2 | 1-2 |
| `VEG_WEB_MAX_PER_CITY` | 6 | 0-8 |
| `VEG_WEB_DEADLINE_S` | 15 | 5-30 |
| `SEASONAL_HIGHLIGHTS_ENABLED` | true | |
| `SEASONAL_MAX_LOOKUPS` | 4 | 0-8 |

- **Unchanged:** `PLACE_VERIFY_OVERPASS_URL` (one URL), `PLACE_VERIFY_MAX_NOMINATIM` (12), `PLACE_VERIFY_DEADLINE_S` (40), the A9 per-section seconds, `ENTRY_RESEARCH_*` and `LLM_ENRICH_STEPS`.
- Tests (`tests/test_research_config.py`): the bounds, the cross-field rule for `OSM_OUTAGE_MEMO_S` and compose/env parity.

## A10.12 Outstanding data tasks (HUMAN MAINTAINER ONLY; not done by engineers or agents)

Each needs:
- a named person and an opened official source;
- `last_checked` and `checked_by: maintainer:<initials>`;
- regenerated CHECKSUMS, and `make check-visa-kb` where relevant.

Until they are done, the app keeps its honest fallbacks.

- **H0 (new)** `visa_requirements.yaml` `req.eg.schengen`: confirm Egypt is listed in Annex I of Regulation (EU) 2018/1806 (consolidated, EUR-Lex). Until then EG→NL depends on the live research of A10.1 on every run (cache 7 days).
- **H1** `req.lb.schengen` (as A9.12).
- **H2** `country_facts.yaml` `plug_types`.
- **H3** `emergency_numbers` (EU 112; national numbers).
- **H4** Schengen `border_note` (EES).
- **H5** `cost_levels.yaml` `intercity_rail_per_km` DE.
- **H6** Review of the diet phrase rows and the country-facts aliases.
- **H7 (new)** Each cycle, re-read every `seasonal_highlights.yaml` row on its official page.
  - Add the Bloemencorso **parade day** only when the organiser's own page states it.
  - Add a Keukenhof `price_from` only when the official ticket page states the 2027 price.
  - Extend the file only with rows verified the same way.

## A10.13 Ordered tasks

**P** = parallel within the wave. **S** = serialized. Maven work is serialized, one Java task at a time.

Every Python task ends with `pytest -q` on its test files, plus `ruff` and `mypy` on the files it touched. Tests are offline, with hand-written fixtures only (paraphrased text, **never copied pages**).

**Wave 0 (S)**
- **T1 Contract 1.8** (A10.C). Files: `contracts/openapi.yaml`, `contracts/examples/plan_result_1_8.json`, `agent/app/models/sections.py` (and `result.py` for the version), `web/.../contract/PlanResult.java`.
  - AC: new `tests/test_contract_18.py`:
    - the example validates;
    - the 1.7/1.6/1.5/1.4 examples parse;
    - the new fields are absent from the LLM tool schemas;
    - `ItemKind.EVENT` and `EntryResearchReason` round-trip.
  - `ContractExamplesTest` gets a 1.8 case. Run `make test-py` and `make test-java`.

**Wave 1 (P, after T1; disjoint files)**
- **T2 Config** (A10.CFG): `config.py`, `docker-compose.yml`, `.env.example`.
- **T3 Data** (A10.2 data, A10.6 rows, A10.9c): `data/visa_centres.yaml`, new `data/seasonal_highlights.yaml`, `data/interest_tags.yaml`, `services/interest_tags.py` (`exclude_phrases`), `data/CHECKSUMS` (**the only task that writes CHECKSUMS**).
  - It needs web access to re-open the five A10.0c URLs, and it records the dates actually read.
  - A row whose page no longer states the value is dropped.
  - Never bypass a 403 or CAPTCHA.
- **T4 Entry research and site order** (A10.1): `services/link_policy.py`, `tools/entry_research.py`, `orchestration/hybrid.py` (`visa_search_sites` only).
- **T5 Itinerary fallback and outcome classes** (A10.3): `orchestration/fallbacks.py`, `orchestration/tabs.py` (move/re-export only), `orchestration/enrich.py` (**the run loop, `_tab`, `_itinerary_chunked`, `_visa_explain`, `_synth`, `_lean_text` and `_flights_summary` return values only**), `orchestration/synthesizer.py` (`json_unparseable`).
- **T6 OSM outage and fair order** (A10.4): `tools/place_verify.py`, `orchestration/places.py` (`itinerary_queries`). Needs T2.
- **T7 Budget tip and flight low end** (A10.8, A10.9a): `tools/flight_research.py`, `services/flight_figure.py`, `services/budget.py`.

**Wave 2 (after the named Wave 1 tasks)**
- **T8 Channel lookup** (A10.2 code; after T2, T4): `orchestration/hybrid.py`, `services/channel_extract.py`, `services/visa_centres.py` (`scoped_to_pair`).
- **T9 Veg web candidates** (A10.5; after T6, which touches the same file): `tools/place_verify.py` (`lookup_named`), new `tools/veg_candidates.py`, `orchestration/tabs.py` (`_restaurant_group`).
- **T10 Seasonal module** (A10.6 loader and matching, A10.7 pure placement; after T3): new `services/seasonal.py`, `tools/nearby_candidates.py` (the `source` field), `orchestration/tabs.py` (`_candidate_day_trip_item` text; rebase on T9).
- **T11 Visa note wording** (A10.9b, Python part): `services/visa_checklist.py`.

**Wave 3 (S, Python, in this order)**
- **T12 Wiring** (A10.11; after T5, T8, T9, T10): `orchestration/enrich.py`, plus the orchestrator cache pass-through if needed.
- **T13 Snapshot** (A10.SNAP).

**Wave 4 (S, Java, one at a time, `make test-java` after each)**
- **J1 Flights.** `FlightView.java`:
  - when `figureBasis == FLOOR`, `basis = "Estimate (distance-based)"`;
  - `sourceLine` = "Distance estimate; teaser prices seen on {domains}";
  - when `figureLow` is set, the figure line reads "USD {round(low)} to {round(figure)}" with a sub-line "Low end: lowest round-trip teaser seen × season factor; not a dated fare."
  - `MarkdownExporter` uses the same wording.
  - AC: `FlightsTemplateTest` (no "floor" word, the range shown, and no range without `figureLow`).
- **J2 Links, events, visa.**
  - `application.yml` hosts and `OfficialDomainsParityTest` (A10.9b).
  - `plan/itinerary.html`: an item with `itemKind == 'EVENT'` gets a neutral badge "Event" and an "Organiser's page" link from `eventSource` (through the existing safe-link fragment). It never gets the AI "may not exist" label.
  - `plan/visa.html`: when an `entryResearch` row has a `reason`, show one muted line "Automatic check: {reason in words}". The words are: NO_RESULTS "no official page found", FETCH_FAILED "official page could not be read", NO_MATCH "page did not state the rule", LLM_FAILED "page could not be interpreted", CACHED "from a recent check".
  - `MarkdownExporter` and `plan-print.html` follow.
  - AC: `ItineraryDiningHotelsTemplateTest`, `VisaTemplateTest`, `MarkupSafetyTest` (no `style=`, no inline script), `UiSnapshotTest` and `LinkPolicyTest` updated.

**Wave 5 (S)**
- **T14 Docs and verification.**
  - Update `README.md` "Current status" and the `CLAUDE.md` status line: contract 1.8, A10, the per-day fallback, the channel lookup (one official fetch, cache 7 days), the outage memo, the web vegetarian rows, the seasonal file (4 rows) and H0 to H7 pending.
  - Update `SECURITY.md`:
    - one extra government-page fetch per plan at most, on the same allowlist;
    - SearXNG queries "vegetarian/vegan restaurant {city}" (city and diet words only);
    - per-name Nominatim lookups for those candidates and the seasonal geocodes, capped and paced;
    - organiser URLs are link-only;
    - no new host.
  - Then run `make lint`, `make test-py`, `make test-java`, `make up`, and the two review briefs by hand.
  - **AC (EG→NL, 12 to 19 Apr 2027):**
    - the visa tab shows the VFS Global channel. With `centre.eg.nl`: curated, MEDIUM. With the row removed in a local test: "Named on the official page (checked {date})";
    - no TLS or BLS step;
    - 8 itinerary days, each FULL day with ≥ 2 items;
    - a Bloemencorso EVENT item inside 14 to 18 April, and a Keukenhof day trip or item;
    - the `SEASONAL_BASE_HINT` naming Haarlem (when Nominatim answers);
    - the shorten-tip near USD 112;
    - the flights card "USD 342 to 680" if the teaser is observed;
    - the funds source (ind.nl) labelled official.
  - **AC (LB→DE):**
    - no `flowers_gardens` tag and no garden themes from "beer gardens";
    - ≥ 1 checked place on every FULL day, or the honest UNCHECKED label with `OSM_BUSY`;
    - ≥ 1 web vegetarian row per city when SearXNG returns own-site results;
    - no Fête de la Musique on a Munich day;
    - the Pergamonmuseum row on a Berlin day;
    - the A9 acceptance still holds.
  - Job p50 is no worse than the A9 baseline + 10 s, and the LLM calls equal the baseline (more steps may now run after content rejections, bounded by the scheduler).
  - Visual mobile check at 375 px of the itinerary (EVENT badge), dining, flights and visa tabs (open since A7).
- **H0 to H7 (human, any time, independent).**

## A10.SNAP End-to-end snapshot test (T13)

New `tests/test_plan_snapshot_cycle4.py`, built like `test_plan_snapshot_cycle3.py`:
- the same `httpx.MockTransport` for SearXNG and FX;
- an LLM stub with fixture outputs;
- `WebToolkit.fetch_raw` routed per host (OSM hosts, `www.netherlandsworldwide.nl` with `robots.txt` allowing all);
- a fake clock for the pacers and the breaker;
- reuse of `walk_strings` and `assert_pct_semantics`.

The SearXNG router **honours `site=`** (it answers the netherlandsworldwide fixture only for `site:netherlandsworldwide.nl`). Fixtures are hand-written, never copied pages.

**Variant A, EG→NL (the B1 brief)**
- The KB fixture has **no** `centre.eg.nl` and no EG requirement, so the research and the channel lookup are exercised.
- The netherlandsworldwide page fixture is a short paraphrase. It contains a sentence naming the VFS Global application centre in Cairo for Egypt, a link to `https://consular.mfaservices.nl/schengen-visa/short-stay`, and a sentence that Egyptian nationals need a Schengen visa for short stays.
- Overpass answers 502 on **every** request. Nominatim has city boxes for Amsterdam, Haarlem and Noordwijk, and a point for "Keukenhof, Lisse" about 30 km away.
- LLM: the itinerary returns invalid JSON twice; VISA_EXPLAIN returns valid JSON with an ungrounded number; DINING and HOTELS return valid outputs.
- Flight teasers: one round-trip "$297" observation and the distance estimate.

Assertions:
- `entry_research[0].outcome == FOUND_OFFICIAL`;
- `application.channel_origin == OFFICIAL_PAGE` with a substring quote and the form host `consular.mfaservices.nl`;
- no step text or link contains `tlscontact` or `blsinternational`;
- `per_traveler[0].requirement == VISA_REQUIRED` (researched, MEDIUM).
- Itinerary: 8 days; days 2-7 FULL with ≥ 2 items; an EVENT item dated 14-18 Apr whose description contains "parade day is not stated"; a day-trip item "Day trip: Keukenhof"; one `SEASONAL_BASE_HINT` naming Haarlem.
- `MODEL_UNRELIABLE` is **not** in the warnings after the visa rejection; DINING and HOTELS are in `res.ai_tabs`.
- The savings tips contain "saves roughly 112 USD". Flights: `figure_low.amount == Decimal("341.55")` and the lean flight line 341.55.
- `OSM_BUSY` is present. After the first two transient trips, no Overpass request is made in later sections (count on the router).
- Second run with the same caches: the channel is kept, with zero fetches of the netherlandsworldwide page.

**Variant B, LB→DE (the B2 brief)**
- Interests "museums, history, beer gardens", VEGETARIAN. Overpass 502 always.
- SearXNG "vegetarian restaurant Berlin" returns a Kopps own-site result and a Tripadvisor listicle. Nominatim has Kopps with `diet:vegan=only`, and the B2 itinerary place names for Berlin and Munich.
- The LLM itinerary contains "Biergarten Vegetarier" in dining and 3 places a day.

Assertions:
- `flowers_gardens` is not in the itinerary `interest_tags`.
- Every FULL day has ≥ 1 AI place with verification ≠ UNCHECKED.
- Dining: the first row is `web_r1` "Kopps" VERIFIED with `diet:vegan=only`; "Biergarten Vegetarier" is present after every VERIFIED row, flagged.
- No "Fête de la Musique" item; a Pergamonmuseum item on a Berlin FULL day with `event_source`.
- The A9 snapshot assertions that do not depend on Overpass still hold (WITHIN "before travel between cities", Deutschlandticket line).

**Both variants**
- No `\b[RO]\d{1,2}\b` in user-facing strings, and `assert_pct_semantics` holds.
- The logs contain none of: Egypt, Cairo, Kopps, Keukenhof, Haarlem, or the fixture place names.

## A10.L Later (not in this cycle's acceptance)

- **L1** `tourism_boards` events search (R5d): needs [ASK] 2.
- **L2** MENU_READ on the web vegetarian rows' own sites (R4 step 4).
- **L3** Persistent OSM cache on a named volume (A9.L1).
- **L4** The "stops not stated" option for hub-endpoint carriers (R6c, EgyptAir CAI–AMS).
- **L5** Lean rows from free/district items and seasonal prices, plus the "Minimum workable trip" line (R7a, R7c).
- **L6** Itinerary hygiene: the repeat guard on every day kind, the title/place agreement, and dropping the overview restaurant count (R9 rest).
- **L7** Cosmetic leftovers ("1 adult(s)", "Vfs global") from A9.L5.

## A10.14 Risks

- **One extra official fetch per plan.** It is bounded to one, on the destination's allowlisted government domains, with robots fail-closed, the shared breaker and a 7-day cache. A page that lists several residences is handled by the existing ±300-char rule and the two-provider → UNKNOWN rule.
- **The SEARCH-origin channel now filters steps.** This applies only to a VFS/TLS URL that names both residence and destination in its path. The label stays "likely, not confirmed".
- **More LLM steps after content rejections.** They are bounded by the scheduler's phase cutoff. Two parse failures still stop the tabs.
- **SearXNG engine variance.** Some cities get no web vegetarian rows. Nominatim is the gate, so a wrong title parse cannot create a row.
- **Curated seasonal rows go stale.** Each row has its source URL and check date, H7 re-reads them each cycle, and there are four rows only.
- **Teaser-based low end.** Teasers are any-date and can be stale. The low end appears only as a range end and in the lean plan, always labelled.
- **Contract drift.** T1 runs first and alone. Later tasks may not add fields without amending A10.C and T1's tests.

## A10.15 Decisions only the user can make **[ASK]**

1. **H0 to H7 owners.** Who does each human data task? Above all, who does `req.eg.schengen` (H0), which would make EG→NL independent of the live research?
2. **Tourism-board events search (R5d).** Allow one SearXNG query per city, `"{city} events {Month YYYY}"`, `site:`-restricted to a new `tourism_boards` list (e.g. iamsterdam.com, visitberlin.de, munich.travel)? It would be link-only and never fetched, but it widens what the app presents as an events source. Not done without approval.
3. **New hosts / self-hosted Overpass.** Overpass answers 502 from this machine every time, so every Overpass feature is effectively off. Options: (a) keep D1 (A10 reduces the damage), (b) approve one additional public Overpass instance, or (c) approve a self-hosted Overpass compose profile (a large download and a security review). Not done without approval.
4. **Seasonal file growth.** Keep it at the four verified rows, or ask the curator to add rows for other seeded destinations under the same "official page, fetched, dated" rule?
5. **Bloemencorso parade day.** The organiser does not yet state the 2027 parade day. Is showing the festival window (14 to 18 April) with "parade day not stated yet" acceptable, or should the row be held back until the day is published?
