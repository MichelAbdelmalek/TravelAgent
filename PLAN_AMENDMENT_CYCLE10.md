# PLAN_AMENDMENT_CYCLE10 (A16): more specific flight data (prices, stops, airlines, airports)

Status: plan only (2026-12-06). Nothing implemented. Overrides `PLAN.md`, `PLAN_AMENDMENT_FLIGHTS.md` (A2.5) and earlier
amendments where they conflict.
User request: "for planes I want more specific data with prices and stops and more data."
**User decision A16.ASK 1 (taken):** no flight-data API, no new account or key. We keep reading public pages and SearXNG
snippets. Every figure carries its source, a timestamp and an "unverified" label.

**Contract:** additive, server-only bump **1.11 -> 1.12** (see T2). Deploy the **agent before the web**. The production
web mapper is lenient, so an old web ignores the new fields. The strict test mapper needs the Java records in the same change.
**Fetch scope:** no new host in T1 to T12. Fetches stay on `airlines.yaml` domains through `PoliteFetcher` (breaker,
fail-closed robots, spacing, `WebToolkit.fetch_raw` SSRF guard, allowlist checked on every hop). The `NEVER_FETCH`
OTA/metasearch/Google list stays as it is, and those sites stay snippet-only. Airport-operator hosts come only after A16.ASK 2 (T13).
No Wikipedia/Wikivoyage, no passport numbers, no PII in queries or logs (IATA, city, month only), 4B model default (no LLM in this path).

## 1. What the code does today (verified 2026-12-06 on `main`, 7659a43)

| Area | Finding | Where |
|---|---|---|
| Query plan | Fixed order: (1) `"{o.city} to {d.city} flights {Month YYYY}"`, (1b) return leg if open-jaw, (2) `"cheap flights CAI to CHQ"`, (3) `"nonstop flights CAI CHQ airlines"`, (4-5) `site:{airline domain} "{o.city} {d.city}"` **only for carriers already named in snippets** (`_top_carriers`). `FLIGHT_RESEARCH_MAX_SEARCHES`=6, `MAX_FETCHES`=4, deadline 45 s, 8 results per query. | `tools/flight_research.py:1081-1094`, `config.py:152-160` |
| **Why `searches=3`** | Cairo to Chania snippets named no airline, so `carriers_seen` was empty, `_top_carriers` returned `[]` and steps 4-5 never ran. 3 of the 6 searches were used. | `_top_carriers`, `_process_results` |
| **Why `pages=0`** | Only `airlines.yaml` domains can be fetched (`build_flight_allowlist`). `_first_allowlisted` picks a result URL only if it is on an airline domain. Steps 1-3 return OTA pages (expedia, skyscanner), so nothing was fetchable. The airline `site:` searches that would return fetchable pages were skipped (row above). | `_first_allowlisted`, `build_flight_allowlist` |
| **Why one option** | Options are built per carrier. Every observation had `carrier=None`, so there was one "unattributed" option with `stops=None` and `duration=None`. | `_build_options` |
| **Wrong attribution of USD 254.25** | Four teasers (all `ROUTE_MINIMUM`): title `$132` (trip kind UNKNOWN), snippet `$132` one-way (doubled to 264), `$251` round trip, `$99` (UNKNOWN). The p75 of [99, 132, 251, 264] is **254.25**. `figure_basis=OBSERVED` because the distance floor (906 km x 0.09 x 2 = USD 163) is lower. The card says "Seen on www.expedia.com", but **254.25 was never seen anywhere**: it is a computed quantile that mixes UNKNOWN-kind amounts with round-trip equivalents. | `_price_stats`, `_figure`, `FlightView.row` sourceLine |
| Title/snippet duplicates | `_process_results` extracts the snippet and the title separately. The dedupe key includes `trip_kind`, so the title's `$132` (UNKNOWN) and the snippet's `$132` (ONE_WAY) from the same URL count as 2 observations. | `_add_observations` key |
| Per-observation facts | `PriceObservation` holds only amount, converted amount, trip kind, scope, source, method, context (160 chars), outlier and date evidence. There is no airline, stops, duration, times, bags or dates. **`scope` defaults to PER_PERSON and the UI prints "Per person" even when the source does not say so.** The UI never shows the trip kind. | `models/sections.py:636`, `FlightView.Obs`, `flights.html:169` |
| Extraction | Regex reads the currency and number, the trip kind within ±40 chars, and rejects miles/points/"taxes only". JSON-LD reads Offer/AggregateOffer prices and only the route of Flight nodes. Snippets are cut at 300 chars and titles at 200 (`web.py` truncate). | `tools/flight_extract.py` |
| Stops are inferred | `stops=0` is set when any snippet says "nonstop/direct" next to a carrier (OTA SEO titles included). `stops=1 via HUB` is set for any carrier named in a snippet, from the static `HUBS` map. Duration is the great-circle estimate. These are **assumptions shown as option facts**. They feed comfort and value. | `_process_results:594-603`, `_build_options:955-991` |
| Route facts | `RouteFacts.nonstop_carriers` is **never filled by research**: `research_flights` returns the static `fd.route_facts()`. So the agentic tool always reports `nonstop_carriers: []`. | `research_flights:1114`, `agents/flights.py:162` |
| Observation cap | `MAX_OBS_PER_OPTION`=10, but the `FlightOption._cap_observations` validator silently keeps 5. The UI "(n observations)" count is therefore at most 5. | `models/sections.py:736-739` |
| FX | `FxService.rate` returns `FxRate(rate, as_of, source="ECB via Frankfurter")`. `_rate` keeps only the number, so the rate, its date and its source are lost. | `services/fx.py`, `flight_research._rate` |
| Scoring honesty | With `stops=None`, comfort is still a number (capped at 55, shown as "Comfort 55/100"). Value uses a neutral 50 when duration is unknown. The HUB-assumed stops and the estimated duration count as known. | `services/flight_scoring.py:243-347, 448` |
| Failures | `FetchOutcome` kinds are counted in `run.stats`, but the note collapses them into "Some sites were skipped". When SearXNG is down (`all_failed`), only caching changes: **no note says the search failed**. | `research_flights:1100-1126` |
| Deep links | Section links are dated (`fallbacks.flight_links`, Google/engines, open-jaw aware). The per-option Google link uses `?q=` with **the month only** and no dates. | `flight_research._links` |
| Multi-airport | `nearest_airports: {Rethymno: [CHQ, HER]}`. Research runs for CHQ only. HER appears only as the tip "Also compare flights to Heraklion". No HER price, no comparison. Open-jaw research runs only when the last city's airport differs. | `agents/flights.py:112-129, 365` |
| Leftover | `FlightView.routeFromWikipedia` and the "Route info: Wikipedia" span still exist (dead, since Wikipedia is not used). | `FlightView.java:40,175`, `flights.html:209-212` |
| Logs | `flight research done searches=%d pages=%d observations=%d options=%d deadline_hit=%s`: counts only, no reasons. | `research_flights:1120` |

Assumptions in the request that are wrong or partial: "pages=0 because pages fail" is wrong: no fetch was attempted
(nothing allowlisted). "Stops not stated" is right for this run, but on other routes stops are shown from assumptions,
not stated data. The search budget was not exhausted: half of it went unused.

## 2. Design

### 2.1 Getting more evidence (goal 1)
- **Carrier targets that do not depend on snippets.** When `_top_carriers` returns fewer than 2, add the carriers whose home hub
  is in the origin or destination country. The hub comes from `HUBS` plus `airports.csv` country. Add `A3: ATH` (ATH is
  in airports.csv), and keep a separate `SEARCH_ONLY_HOME` set so that adding A3 creates **no** assumed one-stop option.
  These carriers are search targets only, never a fact. For CAI to CHQ this gives `site:egyptair.com` and `site:aegeanair.com`.
  Their result pages are allowlisted, so they are fetched if robots allows.
- **Better generic queries.** Replace query 2 with `"{o.city} to {d.city} one way round trip flight stops duration"`
  (the "cheap flights" query returned the same OTA teasers as query 1). Keep query 3.
- **Budget:** `FLIGHT_RESEARCH_MAX_SEARCHES` default 6 -> 8 (field limit stays le=10). Read 15 results per query instead of 8
  (`search_results(max_results=15)`, under `SEARCH_RESULTS_SERVER_MAX`=30, same SearXNG request). Deadline stays 45 s.
  Early stop counts **DATED** non-outlier observations only (teasers no longer stop the search).
- Title/snippet merge: for the same URL and amount, keep one observation and take the stated trip kind.
- Never fetched stays as it is: OTA/metasearch/Google, plus any host not on the allowlist.

### 2.2 Facts per observation (goal 2): new pure function `flight_extract.extract_details(text, price_span)`
Bounded, linear regexes run over a window. The window is the whole snippet when the snippet holds **exactly one** price,
otherwise ±80 chars around the price. Page text uses ±120 chars. Two prices in one window: facts that cannot be tied to one
price are dropped. Every field is null unless it is stated, and the UI shows "Not stated".
| Field | Accepted wording (examples) | Rules |
|---|---|---|
| `carriers` | airline names from `airlines.yaml` (`carriers_named`) | at most 2; a name inside a longer name is ignored (existing rule) |
| `stops`, `via_iata` | "non-stop", "direct" (not negated); "1 stop", "one stop", "2 stops"; "1 stop in/via/at X" | X must resolve to a known IATA (code in parentheses, or exact city/short name in airports.csv), else via is null |
| `duration_minutes` | "3h 15m", "3 h 15 min", "3 hours 15 minutes", "3h" | 20..2880 min, otherwise dropped |
| `depart_time`, `arrive_time`, `arrive_next_day` | "08:35 - 11:50", "8:35 am – 11:50 am", "+1" | both times needed; 12/24 h |
| `bags` | `CHECKED_INCLUDED` ("checked bag included", "23 kg included"), `CABIN_ONLY` ("carry-on only", "personal item only"), `NOT_INCLUDED` ("bags not included") | nearest phrase wins |
| `trip_kind` | existing | now shown in the UI |
| `scope` + `scope_stated` | "per person", "pp", "per adult/passenger" -> PER_PERSON stated; "total", "for 2 travellers" -> TOTAL stated | unstated stays PER_PERSON with `scope_stated=false`, shown as "per person (assumed, not stated)". TOTAL with a stated N is divided by N. With no N it is not used for the range. |
| `travel_dates_text` | an explicit date or range inside the trip month, e.g. "Oct 20 - Nov 5" | short sanitized text; DATED logic unchanged |
| `fx` | from `FxRate` | `rate`, `as_of`, `source` kept on the converted amount |
JSON-LD `Flight` nodes also give `departureTime`, `arrivalTime`, `provider.iataCode`/`name` and `flightNumber` when present.
The LLM is never asked to fill these fields.

### 2.3 Route information, not fares (goal 3)
New `RouteInfoItem{kind, carrier, airport_iata, via_iata, source, accessed_at, origin_kind}`, `kind` in
`NONSTOP_STATED`, `SERVES_AIRPORT`, `CONNECTION_STATED`. `origin_kind` is `OFFICIAL_PAGE` (an airline page we fetched) or
`SEARCH_SNIPPET` (snippet text on an airline's own domain). Facts that appear only in OTA snippets stay "mentioned in search
results" and never become route info. Built only when the text names both endpoints (NONSTOP) or the destination city/airport
on that airline's page (SERVES). Fill `RouteFacts.nonstop_carriers` from `NONSTOP_STATED` items. Fixed label: "Route
information from <domain>, seen <time>. Not a fare or a schedule; check the airline timetable." Airport-operator pages need A16.ASK 2.

### 2.4 Options and stops basis (goals 4, scoring)
`FlightOption.stops_basis` in `STATED` (in a price observation or route info), `ASSUMED_HUB`, `UNKNOWN`. HUB-based one-stop
options stay as "Typical routing via DOH (assumed, not seen in a fare)". **They feed neither comfort nor value.** Scoring
`fs-3`: comfort is `None` when `stops_basis != STATED` (the 55 cap goes away), value is `None` when comfort or price is None,
and the duration score is used only when `duration_is_estimated=false`. Most-comfortable and best-value picks are then often
empty, with the existing warning texts. Option facts are aggregated from observations only when all stated values agree
(otherwise "varies: 0-1 stops").

### 2.5 Price figure honesty
- UNKNOWN trip-kind amounts are left out of the quantiles when any known-kind amount exists. When all are UNKNOWN, they are used,
  but the basis says "trip type not stated".
- The card no longer says "Seen on X" under a computed figure. New fixed wording: "Typical (75th percentile) of N prices seen
  on expedia.com, skyscanner.com; per person, round-trip equivalent". "Seen on X, <time>" is used only when the figure equals a single observation.
- New `FlightOption.price_median`, `observation_count` (true count before the 5-cap) and `cap 10` (raise the validator to 10).
  `price_low`/`price_high`/`price_max_seen` keep their meaning, and budget figures are unchanged except for the UNKNOWN rule above.

### 2.6 Nearby airports (goal 5)
When the first stay city has `nearest_airports` with 2 or more codes and no airport of its own, run **one** route-and-month query
(snippets, plus a fetch only if allowlisted) for each further airport (at most 1 more), from the same search budget and deadline.
Its observations build options with `arrival_iata=HER`. New `FlightSection.airport_comparison` rows `{iata, name, rank_in_list,
low, median, observation_count, nonstop_stated, source_domains}`. No distance is shown unless known: Rethymno has no
coordinates in data. The open-jaw return leg keeps its current logic. Cache key per airport pair (existing key function).

### 2.7 Failure behaviour (goal 6)
`FlightResearch.skipped: list[{domain, reason}]` (cap 8). Reasons: `ROBOTS_DISALLOW`, `CRAWL_DELAY_TOO_LONG`,
`BREAKER_OPEN`, `CHALLENGE`, `HTTP_ERROR`, `TIMEOUT`, `DEADLINE`, `SEARCH_UNAVAILABLE`, `NO_RESULTS`, `NOT_ALLOWLISTED`
(counted only, never fetched). Also `FlightResearch.cached` and `degraded`. The note always names the reason ("Flight search
service unavailable"; "aegeanair.com: robots.txt does not allow automated reading"). The per-option Google link is replaced in
`_finish` by the dated `dl.google_flights_url` for that option's airports. The airline link stays the official home page
(no invented booking URL formats). The log line gets `skipped=<reason counts> cached=<bool>` (domains and counts only).

## 3. Contract 1.12 (all additive, server-only, `json_schema_extra=SERVER_ONLY`)
`PriceObservation`: `carriers`, `stops`, `via_iata`, `duration_minutes`, `depart_time`, `arrive_time`, `arrive_next_day`,
`bags` (enum `BagsStated`), `scope_stated`, `travel_dates_text`, `fx` (`FxRate`).
`FlightOption`: `stops_basis` (enum `StopsBasis`), `price_median`, `observation_count`, `arrival_iata`, `departure_iata`.
`FlightResearch`: `skipped` (`ResearchSkip`), `cached`, `degraded`. `FlightSection`: `route_info` (cap 12), `airport_comparison` (cap 4).
Files: `contracts/openapi.yaml` (version 1.12), `contracts/examples/plan_result_1_12.json`, `agent/app/models/sections.py`,
`web/src/main/java/com/travelagent/web/contract/PlanResult.java` (records, `String` for enums).

## 4. Tasks (ordered)
| # | Task | Files | Tests (new unless noted) | Acceptance |
|---|---|---|---|---|
| T1 | Contract 1.12 fields and enums | `contracts/openapi.yaml`, example, `models/sections.py`, `PlanResult.java` | `test_contract_c10.py::test_new_fields_server_only`, `::test_example_1_12_validates`; Java `ContractExamplesTest` (extend) | Old 1.11 example still parses; strict mapper passes |
| T2 | Observation cap 5 -> 10, `observation_count` | `models/sections.py`, `flight_research._build_option` | `test_flight_research_c10.py::test_observation_count_before_cap` | count = real non-outlier count |
| T3 | Title/snippet merge; UNKNOWN kind out of quantiles; honest source line | `flight_research._process_results`, `_add_observations`, `_price_stats`; `FlightView.java` | `::test_title_and_snippet_same_amount_merge`, `::test_unknown_kind_excluded_when_known_exists`, `::test_cai_chq_fixture_no_254_25`; Java `FlightsTemplateTest::computedFigureNotSeenOn` | CAI to CHQ fixture (plan6 snippets) gives no "Seen on" line under a quantile |
| T4 | `extract_details` + JSON-LD Flight fields | `tools/flight_extract.py` | `test_flight_extract_c10.py::test_nonstop_and_negation`, `::test_one_stop_via_known_iata_only`, `::test_duration_bounds`, `::test_times_and_next_day`, `::test_bags_phrases`, `::test_scope_stated_and_total_divided`, `::test_two_prices_drop_shared_facts`, `::test_jsonld_flight_times`, `::test_linear_time_on_10k_hostile_input` | Nothing inferred: absent wording means null for each field |
| T5 | Wire details and FX rate/source/as_of into observations | `flight_research._add_observations`, `_rate` | `::test_fx_source_kept`, `::test_details_attached_per_price` | converted amounts show rate and source |
| T6 | Home-carrier targets, new query 2, 15 results, DATED early stop, max 8 searches | `flight_research.py`, `config.py`, `.env.example`, `docker-compose.yml` | `test_flight_research.py::test_query_sequence_and_cap` (update), `::test_home_carriers_when_none_named`, `::test_home_carrier_creates_no_assumed_option`, `::test_teasers_do_not_stop_search`, `::test_queries_contain_only_city_iata_month_no_pii` (existing, must pass) | CAI to CHQ mock: site searches on egyptair.com/aegeanair.com run; OTA URLs never fetched (existing test passes) |
| T7 | Route info items and `nonstop_carriers` | `flight_research.py` (`_route_info_from_page/_snippet`) | `::test_route_info_only_from_airline_hosts`, `::test_ota_snippet_never_route_info`, `::test_nonstop_carriers_filled` | Labelled as route info, never a price |
| T8 | `stops_basis`, scoring fs-3 | `flight_research._build_options`, `services/flight_scoring.py` | `test_flight_scoring_fs3.py::test_no_comfort_when_stops_not_stated`, `::test_no_value_without_comfort`, `::test_assumed_hub_not_scored`, `::test_estimated_duration_not_scored`; update `test_flight_scoring_fs2.py` | No number appears where data is missing |
| T9 | Nearby-airport research and `airport_comparison` | `agents/flights.py` (`build_deterministic`), `flight_research.py` | `test_flights_agent_hybrid.py::test_rethymno_compares_chq_and_her`, `::test_alt_airport_shares_budget_and_deadline` | One extra query only; HER row shows "No price found" if none |
| T10 | Failure reasons, `cached`, `degraded`, search-down note, dated per-option link, log line | `flight_research.py`, `agents/flights.py` | `::test_search_unavailable_note`, `::test_skipped_reasons_listed`, `::test_cached_flag`, `::test_option_google_link_has_dates`, `::test_log_line_no_pii` | Every degraded run states a reason and keeps a dated deep link |
| T11 | Flights tab and print: "Prices seen" summary table (route, airline, stops, duration, low/median/high, n, basis, sources, seen/cached), observation table (amount, converted with rate/source/date, trip kind, per-person stated/assumed, airline, stops, via, duration, times, bags, dates, source link, seen), route-info list, airport comparison, skipped reasons, fixed price-basis text; remove the Wikipedia leftover | `templates/plan/flights.html`, `FlightView.java` | `FlightsTemplateTest::observationTableShowsNotStated`, `::priceBasisExplained`, `::routeInfoLabelledNotFare`, `::airportComparisonRows`, `::skippedReasonsShown`; `MarkupSafetyTest` (extend with hostile context) | `plan-print.html` reuses the fragment; no raw HTML |
| T12 | Markdown export of the same tables | `export/MarkdownExporter.java` | `MarkdownExporterTest::flightsObservationTable`, `::flightsAirportComparison`, `::pipesEscapedInContext` | Table cells escaped |
| T13 | (only after A16.ASK 2) `route_sources.yaml` for airport-operator hosts, pinned in `CHECKSUMS`. The loader keeps only rows with `checked_by: person`, `robots_checked`, `terms_checked`, `last_checked` and adds them to the flight allowlist for route info only (no price extraction) | `data/route_sources.yaml`, `data/CHECKSUMS`, `services/flight_data.py`, `flight_research.py` | `test_flight_data.py::test_route_sources_drafts_ignored`, `::test_route_source_never_in_never_fetch` | Ships empty until H-F1 is done |
| T14 | Docs: README "Current status", `docs/STATUS.md`, `CLAUDE.md` handoff line, contract note | docs | none | Counts updated after the test run |

Wording strings (fixed): "Not stated"; "per person (assumed, not stated)"; "Typical routing via X (assumed, not seen in a fare)";
"Route information, not a fare"; "Price basis: per person, round-trip equivalent (one-way prices doubled, marked x2); any-date
teasers are not dated fares; amounts converted at <rate> (<source>, <date>)"; "Cached result from <time>".

## 5. Decisions only the user can make (A16.ASK)
1. *(Taken)* No API, no account, no key.
2. **New fetch hosts for route information:** official airport-operator sites for destination airports in `nearest_airports`
   (first CHQ and HER), for route info only. Each host needs H-F1 before it is added. Default if not approved: airline domains only.
3. **Search budget:** max searches 6 -> 8 and 15 results read per query (same requests). Deadline stays 45 s. Approve, or keep 6.
4. **Scoring fs-3:** no comfort or value score unless stops are stated. Many plans will show no "most comfortable" or "best value" pick. Approve.
5. **Price figure change:** leaving UNKNOWN-kind amounts out can change the budget flight figure (the CAI to CHQ figure would move from 254.25 to 260.75, the p75 of [251, 264]). Approve.

## 6. Human data tasks (never filled by the agent without a verified source)
- **H-F1** For each proposed airport host: confirm the operator's official domain (from the airport/operator or the national CAA),
  read `robots.txt` for `TravelAgentBot` and `*` on the destination/airlines page paths, read the terms of use for clauses on
  automated access, and check that the page is server-rendered HTML. Record `checked_by: person`, the date and the URLs read.
- **H-F2** Confirm `A3 -> ATH` and every `SEARCH_ONLY_HOME` entry (official carrier page).
- **H-F3** For the airline domains used on the test routes (egyptair.com, aegeanair.com), note the robots verdict once by hand,
  so a `ROBOTS_DISALLOW` in the run is expected, not a bug.
- **H-F4** After a rebuild, run CAI to Rethymno manually and compare with Google Flights by hand. Every stated stop and airline must appear in its source text.

## 7. Commands
`make test-py AGENT_TEST_IMAGE=travelagent-agent:test-c10` · `make lint AGENT_TEST_IMAGE=travelagent-agent:test-c10` ·
`make check-visa-kb` · `make test-java` (Java changes in T1, T3, T11, T12). Deploy the agent before the web. A rebuild and the
manual run are a separate user decision.

## 8. Security notes
No new outbound host until A16.ASK 2. All new regexes are bounded and run on capped input, with a hostile-input timing test (T4).
New text fields are sanitized (`sanitize_context`) and capped. The web escapes them (Thymeleaf `th:text`) and the Markdown export escapes pipes.
Route info and observation URLs go through `make_source` and URL provenance. Logs carry counts and reason codes only.
The `NEVER_FETCH` list, robots fail-closed, the breaker and the per-host spacing are unchanged. No bot-detection bypass and no browser impersonation.
