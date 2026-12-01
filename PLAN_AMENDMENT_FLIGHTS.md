# PLAN amendment A2: usable on Docker CPU, flight research and comfort/value picks

**Precedence:** this amendment overrides `PLAN.md` and `PLAN_AMENDMENT_OSS.md` (A1) wherever they conflict. Everything not mentioned here stays as specified there. The hard constraints in `CLAUDE.md` and `SECURITY.md` are unchanged: HMAC web<->agent, the SSRF guard (`services/netguard.py`, `tools/web.py`), the URL provenance check (agent and web), the visa official-domain allowlist, no PII in logs, only `web` publishes `127.0.0.1:8080`, and `contracts/` as the single source of truth.

**Facts this amendment is built on (measured this session):** Docker Desktop on an Apple M2 has ~9.7 GiB RAM and no GPU. `qwen3:8b` on CPU generates ~1-3.5 tok/s (num_ctx 8192, `OLLAMA_NUM_PARALLEL=1`, think off). With `LLM_TIMEOUT_S=300` every agent call timed out and every job ended PARTIAL with deep links only. num_ctx 32768 needs 19.9 GiB and was rejected. Amadeus Self-Service is gone (`test.api.amadeus.com` does not resolve). No free flight-price API exists. The FX base is `https://api.frankfurter.dev/v1`. The user wants everything in Docker, no host Ollama, and no paid APIs.

Items that need user approval before implementation are marked **[APPROVAL]** and collected in A2.8.

---

## A2.1 Goals and non-goals

**Goals**
1. A job on Docker CPU finishes in **6 minutes or less at p50 and 15 minutes at most**, and always returns a useful plan: every section filled and every link valid.
2. Flights tab shows three picks (**Cheapest**, **Best value**, **Most comfortable**), a comparison table, links to all 7 engines and to the airlines' official sites.
3. Comfort and value are scored **deterministically** from stops, layover length, overnight layovers, red-eyes, total duration, bags and price. The weights can be set through env.
4. Free price research: SearXNG snippets, plus robots-allowed official airline pages and Wikipedia route tables. Every price carries its source URL, a timestamp and an "unverified" label.

**Non-goals**
- No scraping of OTAs or metasearch sites (Skyscanner, Kayak, Momondo, Cheapflights, Expedia, Kiwi, Google Flights). They get deep links only, never fetched.
- No headless browser, no bot-detection or CAPTCHA bypass, no browser User-Agent spoofing, no rotating proxies, no private or undocumented airline APIs.
- No booking and no claim of a bookable fare. Research prices are never "QUOTED".
- No paid API, no host-side Ollama, no GPU profile work.
- No passport data and no new PII fields.

---

## A2.2 Making the LLM usable on Docker CPU

### A2.2.1 Why the current design cannot work at the measured speed
- At 2 tok/s, `llm_max_output_tokens=6000` is 50 minutes for one worst-case call. A 500-token answer takes about 4 minutes of generation alone.
- Prompt evaluation is also slow on CPU. Estimate it at about 20-50 tok/s for 8B; the bench in T1 measures the real figure. A 3k-token prompt costs 1-2.5 minutes.
- A specialist tool loop takes about 3-5 turns, and each turn re-evaluates the growing context. Six specialists share one Ollama slot (`NUM_PARALLEL=1`), so they evict each other's KV prefix cache. That comes to about 20-30 prompt evaluations plus generation, roughly 1-2 hours per job. Every 300 s call timing out is the expected result.

**Conclusion:** at this speed the multi-turn tool loop is not viable. On CPU, the LLM must be used only for a few single-shot calls, with no tools and small outputs.

### A2.2.2 Pipeline modes (new env `PIPELINE_MODE`) **[APPROVAL]**

| Mode | Planner | Specialists | LLM calls per job | Intended for |
|---|---|---|---|---|
| `deterministic` | `fallbacks.deterministic_brief` | Deterministic builders + non-LLM tools (flight research, SearXNG official-source search for visa) | 0 | Tests and the fastest result |
| `hybrid` (**new default**) | deterministic | deterministic (same as above) | 1-2 single-shot calls, no tools: `SYNTH` (required) and `FLIGHTS_SUMMARY` (optional). Each is skipped if the deadline does not allow it. | Docker CPU |
| `agentic` | LLM | Current A1 tool loops | ~20+ | GPU or a fast remote OpenAI-compatible server (kept as is) |

In `hybrid`, a section built deterministically gets status `OK`. That is by design, not a failure. `data_source` stays honest (`WEB_SEARCH` or `DEEP_LINKS_ONLY`). `FALLBACK` is used only when a deterministic builder itself raises an error. **[APPROVAL]** (this changes the job status semantics: a CPU job can now be `SUCCEEDED`).

`LLM_ENRICH_STEPS` is an ordered list, default `SYNTH,FLIGHTS_SUMMARY`. `ITINERARY_THEMES` is allowed but off by default on CPU.

### A2.2.3 Models

| Model (Ollama tag) | Params | Q4 weights | Tool calling | Licence | Expected CPU gen speed* | Use |
|---|---|---|---|---|---|---|
| **`qwen3:4b`** (default for all three roles) | 4B | ~2.6 GB | yes | Apache-2.0 | ~3-7 tok/s | SYNTH and FLIGHTS_SUMMARY |
| `qwen3:1.7b` | 1.7B | ~1.4 GB | yes | Apache-2.0 | ~8-15 tok/s | `LLM_PROFILE=fast`, or if the bench shows 4b over budget |
| `granite3.3:2b` | 2B | ~1.5 GB | yes | Apache-2.0 | ~7-12 tok/s | Alternative if Qwen3 JSON quality is poor |
| `llama3.2:3b` | 3B | ~2.0 GB | yes | Llama Community | ~5-9 tok/s | Alternative (the user must accept the licence) |
| `qwen3:8b` | 8B | ~5.2 GB | yes | Apache-2.0 | 1-3.5 tok/s (measured) | `agentic` only on faster hardware |

\*These are extrapolated from the measured 8B rate, which scales roughly inversely with parameter count on memory-bound CPU. **T1 must measure the real rates before the defaults are frozen.** Acceptance: SYNTH p95 is 240 s or less on the user's machine. If `qwen3:4b` misses that, switch the default to `qwen3:1.7b`.

### A2.2.4 Ollama and runtime settings (CPU profile defaults)

| Setting | Value | Reason |
|---|---|---|
| `OLLAMA_CONTEXT_LENGTH` | **4096** | Prompts stay at 2,500 tokens or less. Halves the KV memory and the prompt work compared with 8192. |
| `OLLAMA_NUM_PARALLEL` | 1 | One slot, so no CPU contention. |
| `OLLAMA_FLASH_ATTENTION` | 1 | Lower KV memory. |
| `OLLAMA_KV_CACHE_TYPE` | q8_0 | Halves the KV cache. Requires flash attention. |
| `OLLAMA_MAX_LOADED_MODELS` | 1 | All roles use one model, so no reload churn. |
| `OLLAMA_KEEP_ALIVE` | 30m | Keeps the model resident between jobs. |
| `OLLAMA_MEM_LIMIT` (compose) | **6g** (now 24g) | Must fit inside 9.7 GiB alongside web (~0.7g), agent (~0.6g) and searxng (~0.3g). 4b at 4096 context with q8 KV needs about 3.5 GB. |
| Think mode | off | Send `/no_think` at the end of the system prompt (the Qwen3 soft switch) **and** `extra_body={"think": False}`. T1 verifies which one Ollama `0.9.6` honours on `/v1`. Keep `strip_think()`. |
| `AGENT_CONCURRENCY` | 1 | Matches the one slot. |
| `MAX_CONCURRENT_JOBS` | 1 (CPU profile) | A second job would double latency for both. |

### A2.2.5 Timeouts and token caps (hybrid)

| Knob | Value | Justification (4b at ~4 tok/s gen, ~60 tok/s prompt; recompute after T1) |
|---|---|---|
| `LLM_TIMEOUT_S` (per call) | 240 | SYNTH needs about 2,000/60 + 450/4 ≈ 33 + 113 ≈ 150 s, plus headroom. |
| `SYNTH_MAX_TOKENS` | 450 | Title, a summary of 120 words or less, and 3-5 highlights. |
| `FLIGHTS_SUMMARY_MAX_TOKENS` | 160 | 2-3 sentences explaining the picks. |
| `SYNTH_MAX_PROMPT_TOKENS` | 2000 | Enforced by a compact `synth_payload_compact()` that keeps only the picks, totals and warnings. Measured with a chars/3.5 heuristic and truncated. |
| `DETERMINISTIC_STAGE_TIMEOUT_S` | 90 | Covers every builder, SearXNG and flight research (A2.5, which has its own 45 s deadline). |
| `AGENT_TIMEOUT_SECONDS` | 300 | Only `agentic` uses it. |
| `JOB_TIMEOUT_SECONDS` | **900** (now 1800) | Deterministic ≤90 s + SYNTH ≤240 s + FLIGHTS_SUMMARY ≤120 s + link check ≤60 s ≈ 510 s, with the rest as headroom. |
| `MAX_TOKENS_PER_JOB` | 20000 (hybrid) | Two calls at about 2.5k tokens each, with 4x headroom. |
| `LLM_EXPECTED_GEN_TPS` / `LLM_EXPECTED_PROMPT_TPS` | 4 / 60 | These seed the deadline estimator below. |

**Deadline-aware scheduler (new `orchestration/deadline.py`).** Before each LLM step, estimate `t = prompt_tokens/prompt_tps + max_tokens/gen_tps`. Use an EWMA of the measured rates, updated from each call's `usage` and wall time. Run the step only if `t * 1.3 < remaining_job_time - 75 s`, where 75 s is reserved for the link check and assembly. A skipped step is not an error. It records the INFO warning `LLM_STEP_SKIPPED`, and the step's rule-based text stays.

### A2.2.6 Degrade ladder (a job always returns something useful)
1. **L0, always first, in about 90 s or less:** the brief, all deterministic sections, flight research and picks (A2.4/A2.5), the budget, and the rule-based overview (`deterministic_overview`, extended with the pick facts). Store it in `job.sections` **before** any LLM call, so `finalize_after_timeout` never has empty sections.
2. **L1:** SYNTH replaces the overview text if it validates. It is checked against the `SynthesisDraft` schema, then link provenance (it must contain no URLs, because none are provided), then the length caps. On failure, keep L0 and add the INFO warning `SUMMARY_RULE_BASED`.
3. **L2:** FLIGHTS_SUMMARY fills `FlightSection.picks_summary`. On failure, keep the deterministic `reason` strings.
4. If the LLM is unreachable (`APIConnectionError` on the first call), skip all LLM steps for that job immediately. Do not retry four times per step. The job ends `SUCCEEDED`, with an INFO warning saying the AI summary is unavailable.

### A2.2.7 Other specialists in hybrid mode (minimum, so that no section is empty)
- Visa: `visa_fallback`, plus up to 3 SearXNG queries restricted to `official.hints_for(dest, res)`. Results are added as `sources` and steps, using provenance-tracked URLs only. Requirement stays `UNKNOWN` unless `visa_hints.yaml` has an entry. No LLM interpretation of visa rules on CPU, by design.
- Hotels, itinerary, dining, essentials: the current fallbacks. Improving them is out of scope here.

---

## A2.3 Flight offer model

The changes are additive to the existing `FlightOption` and `FlightSection`, so existing fields keep their meaning. Bump `PlanResult.contract_version` to **`"1.1"`**. **[APPROVAL]**

### New enums (`openapi.yaml` components, `models/sections.py`, Java as `String`)
- `FlightLabel`: add `MOST_COMFORTABLE`.
- `OfferKind`: `ITINERARY` (concrete flights with times) and `ROUTE_STRATEGY` (for example "non-stop on EK", "1 stop via IST", with partial data).
- `PriceBasis`: `QUOTED` (reserved for a future real API), `OBSERVED_UNVERIFIED` (a single figure seen on a page or snippet), `ESTIMATED_RANGE` (a low/high range from several observations).
- `ExtractionMethod`: `JSON_LD`, `MICRODATA`, `SNIPPET_REGEX`, `PAGE_REGEX`.

### New schema `PriceObservation`
| Field | Type | Notes |
|---|---|---|
| `amount` | Money | Original currency, as seen. |
| `amount_converted` | Money \| null | Converted to the request currency through FxService. Null if FX is unavailable. |
| `trip_kind` | `ROUND_TRIP` \| `ONE_WAY` \| `UNKNOWN` | From context words. |
| `scope` | PriceScope | Default `PER_PERSON` (public fare pages quote per person). |
| `source` | Source | URL, title, domain, trust and `accessed_at`. Server-built. Must pass provenance. |
| `extraction` | ExtractionMethod | |
| `context` | string ≤160 | The snippet around the number. Plain text, escaped by Thymeleaf. Never logged. |
| `outlier` | boolean | Set by the sanity filter (A2.5.5). Outliers are never used for picks. |

### `FlightOption` additions
| Field | Type | Default | Notes |
|---|---|---|---|
| `kind` | OfferKind | `ROUTE_STRATEGY` | |
| `labels` | FlightLabel[] | [] | An option can hold several picks. The legacy `label` stays and is set to the first label for compatibility. |
| `carriers` | string[] (IATA 2-char) | [] | Validated with `^[A-Z0-9]{2}$`. |
| `via_iata` | string[] | [] | Connection airports. |
| `duration_is_estimated` | boolean | true | |
| `longest_layover_minutes` | int \| null | null | |
| `overnight_layover` | boolean \| null | null | |
| `red_eye` | boolean \| null | null | |
| `self_transfer` | boolean \| null | null | |
| `airport_change` | boolean \| null | null | |
| `checked_bags_included` | int \| null | null | Per person per direction. |
| `cabin_bag_included` | boolean \| null | null | |
| `price_basis` | PriceBasis | `OBSERVED_UNVERIFIED` | |
| `price_low` / `price_high` | Money \| null | null | Request currency. For `ESTIMATED_RANGE`, `price` is the median. |
| `price_observations` | PriceObservation[] | [] | At most 5 per option. |
| `price_score` / `duration_score` / `comfort_score` / `value_score` | int 0-100 \| null | null | Server-computed. |
| `comfort_confidence` | Confidence | LOW | From the known-field ratio (A2.4.4). |
| `reasons` | string[] ≤5 | [] | Deterministic: "Non-stop", "Overnight layover in DOH (9h 10m)", "Price seen on emirates.com, unverified". |
| `missing` | string[] | [] | Field names that were unknown, for example `["layover","bags"]`. |
| `violates_prefs` | string[] | [] | For example `MAX_STOPS` or `AVOID_OVERNIGHT`. |

`price_is_indicative` stays `true` always.

### `FlightSection` additions
| Field | Type | Notes |
|---|---|---|
| `picks` | `FlightPicks` {`cheapest_id`, `best_value_id`, `most_comfortable_id`: string \| null} | Null when no option qualifies. |
| `picks_summary` | string ≤600 \| null | From the LLM FLIGHTS_SUMMARY, or deterministic text. |
| `airline_links` | Link[] | Official airline homepages and baggage pages from `airlines.yaml` (builder provenance). |
| `research` | `FlightResearch` {`searches_run` int, `pages_checked` int, `observations` int, `generated_at` datetime, `note` string} | |
| `scoring` | `FlightScoring` {`version` string, `w_price`, `w_comfort`, `w_duration` number} | For transparency in the UI. |
| `route_facts` | `RouteFacts` {`distance_km` int \| null, `nonstop_estimate_minutes` int \| null, `nonstop_carriers` string[], `attribution` string \| null} | |

Raise the `options` cap from 5 to **8**.

### Where it lives
- `contracts/openapi.yaml`: new component schemas next to `FlightOption`. Update `contracts/examples/plan-result.json` with one ITINERARY-free example: three route strategies, one with `ESTIMATED_RANGE` and one with no price. Add a malicious variant to `plan-result-malicious.json` with `javascript:` in a price source URL and `<script>` in `context`.
- `agent/app/models/sections.py`: Pydantic classes. Server-controlled fields (scores, labels, picks, observations, `reasons`, `missing`, `research`, `scoring`, `route_facts`, `airline_links`) are hidden from any LLM tool schema the same way `Link` server fields are hidden (`app.llm.schema`).
- `web/src/main/java/com/travelagent/web/contract/PlanResult.java`: extend the `FlightOption` and `FlightSection` records, and add the `PriceObservation`, `FlightPicks`, `FlightResearch`, `FlightScoring` and `RouteFacts` records. Money as BigDecimal, enums as String, as in the existing style.

### Normalization rules (`services/flight_normalize.py`)
- Prices are converted to the request currency with `Decimal` and ROUND_HALF_UP (reuse `budget.q2`). Per-person to total is `× (adults + children)`. Infants are excluded and flagged in `reasons`, because lap-infant fares vary.
- Duration is minutes per direction. A round trip uses the mean of the outbound and inbound durations, or the known one if only one exists.
- Layover: `next.depart - prev.arrive` in local times, valid only when both segments share the connection airport. A different airport sets `airport_change=true`.
- Overnight layover: the layover overlaps 00:00-05:00 local at the connection airport, **and** is 4 h or longer.
- Red-eye: any segment departs between 21:00 and 03:59 local and has an air time of 4 h or more covering 01:00-05:00 in the departure timezone. Timezones come from the bundled airport data.
- Unknown is `null`, never a guess. Estimates are explicitly flagged (`duration_is_estimated`).

---

## A2.4 Deterministic comfort and value scoring (`services/flight_scoring.py`, version `fs-1`)

All constants are env-configurable (`FLIGHT_*`). The defaults are shown below.

### A2.4.1 Reference values (per job)
- `P_i`: the option's price in the request currency per paying traveler. For a range, use the median for value and `price_low` for cheapest.
- `P_min`: the minimum `P_i` over the eligible priced options.
- `D_i`: the option's duration (minutes per direction).
- `D_ref = min(min D_i, nonstop_estimate_minutes)`, where `nonstop_estimate = great_circle_km / 800 × 60 + 30`. If neither is known, `D_ref = D_i`.

### A2.4.2 Sub-scores (0-100)
- `price_score = round(100 × P_min / P_i)`. Null if there is no price.
- `duration_score = round(100 × D_ref / D_i)`, clamped to 0-100.
- `comfort_score = clamp(100 − Σ penalties + Σ bonuses, 0, 100)`.

### A2.4.3 Comfort penalties and bonuses (per direction, averaged over the directions known)

| Factor | Default | Env |
|---|---|---|
| Each stop | −12 | `FLIGHT_PEN_STOP` |
| Tight connection (< 60 min intl, < 45 min domestic) | −10 | `FLIGHT_PEN_TIGHT` |
| Long layover: per started 30 min above 180 min, cap −20 | −2.5 | `FLIGHT_PEN_LONG_LAYOVER`, `FLIGHT_LONG_LAYOVER_MIN` |
| Overnight layover | −15 | `FLIGHT_PEN_OVERNIGHT` |
| Red-eye | −8 (×2 if `avoid_overnight`) | `FLIGHT_PEN_REDEYE` |
| Departure 00:00-05:59 local | −5 | `FLIGHT_PEN_EARLY` |
| Arrival 23:00-04:59 local | −4 | `FLIGHT_PEN_LATE` |
| Excess duration: per started 10 min over `D_ref`, cap −30 | −1 | `FLIGHT_PEN_EXCESS_10MIN` |
| Self-transfer (separate tickets) | −15 | `FLIGHT_PEN_SELF_TRANSFER` |
| Airport change at connection | −20 | `FLIGHT_PEN_AIRPORT_CHANGE` |
| Requested checked bags > included (per missing bag) | −5 | `FLIGHT_PEN_BAG` |
| Preferred airline operates all segments | +5 | `FLIGHT_BONUS_PREFERRED` |

**Missing data.** An unknown factor gets half of its typical penalty: stops unknown −6, layover unknown −5, red-eye unknown −2, bags unknown (when bags were requested) −2.5. The factor is added to `missing`. This stops sparse options from winning on comfort.

**Hard preference violations** (`stops > max_stops`, or `avoid_overnight` together with an overnight layover or red-eye): the option is listed with `violates_prefs` but is **not eligible for any pick**. If every option violates, picks fall back to all options, with the warning `NO_OPTION_MATCHES_PREFS`.

### A2.4.4 Comfort confidence
Known ratio = known/total over {stops, duration (not estimated), longest layover, overnight, red-eye, bags if requested}. A ratio of 0.8 or more is HIGH, 0.5 or more is MEDIUM, anything else is LOW.

### A2.4.5 Value score
```
value_score = round( (w_p·price_score + w_c·comfort_score + w_d·duration_score) / (w_p + w_c + w_d) )
defaults: FLIGHT_W_PRICE=0.5, FLIGHT_W_COMFORT=0.3, FLIGHT_W_DURATION=0.2
```
Null if `price_score` is null. Bag fees are never invented as money. A missing bag only affects `comfort_score`, and through it `value_score`. Weights must be at least 0 and sum to more than 0, validated at startup.

### A2.4.6 The three picks (among eligible options)

| Pick | Primary | Tie-break order (a tie is within 1% for price, 1 point for scores) |
|---|---|---|
| **Cheapest** | min `P_i` (using `price_low`), excluding `outlier` | higher `comfort_score` → shorter `D_i` → better price basis (QUOTED > ESTIMATED_RANGE > OBSERVED_UNVERIFIED) → more observations → `id` |
| **Best value** | max `value_score` | lower `P_i` → higher `comfort_score` → `id` |
| **Most comfortable** | max `comfort_score`, among options with `comfort_confidence` ≥ MEDIUM (if none qualifies, all eligible options count) | shorter `D_i` → lower `P_i` → `id` |

- If no option has a price, `cheapest_id = best_value_id = null` and the UI shows "No price found, compare on the engines below". Most comfortable still works.
- One option may win several picks. `labels` lists all of them.
- The budget (`services/budget.py`) uses the **best-value** pick, else the cheapest. Its basis is `ESTIMATED` unless `price_basis == QUOTED`. **[APPROVAL]** (unverified prices feed the budget estimate).

---

## A2.5 Free price-research tool (`tools/flight_research.py`)

This is a deterministic pipeline and **not an LLM tool**. The model can never choose URLs or queries, which removes prompt-injection steering of fetches. It runs inside `FlightAgent.build_deterministic()` in `hybrid` and `deterministic` modes, and is exposed as a read-only tool `research_flight_prices` (fixed inputs from the brief) in `agentic` mode.

### A2.5.1 Static data (new, under `agent/app/data/`) **[APPROVAL]**
- `airports.csv`: a subset of OurAirports (public domain) with IATA, name, city, ISO country, lat, lon and tz. Only large and medium airports with an IATA code, roughly 4.5k rows and about 400 KB. Bundled with a pinned SHA-256 in `data/CHECKSUMS`. The timezone is filled at build time by a one-off script using `timezonefinder` (dev-only dependency), so there is no runtime dependency.
- `airlines.yaml`: for about 60 major carriers, IATA code, name, official domain(s), hub IATAs, and optionally `baggage_url`, `fares_path_hint`. It is curated, carries a "verify before adding" header like `official_domains.yaml`, and the link checker marks dead links.

### A2.5.2 Route facts (no network)
Great-circle distance, `nonstop_estimate_minutes`, and timezones for both ends.

### A2.5.3 Queries (SearXNG through the existing `WebToolkit._search` path, `FLIGHT_RESEARCH_MAX_SEARCHES=6`)
In order, stopping early when there are at least 6 non-outlier observations:
1. `"{origin_city} to {dest_city} flights {Month YYYY}"`
2. `"cheap flights {ORIG} to {DEST}"`
3. `"nonstop flights {ORIG} {DEST} airlines"`
4. `"{dest_airport_name} airlines and destinations"` with `site=en.wikipedia.org`. Also run it for the origin airport if the destination table does not list the origin.
5-6. For the top 2 carriers found in steps 3-4: `"{origin_city} {dest_city}"` with `site={airline_domain}`.
For open-jaw, step 1 is repeated for the return leg (it counts toward the cap).

Queries contain only city names, IATA codes and the month. They never contain traveler counts, ages, names or nationality.

### A2.5.4 What may be fetched (new `FetchPolicy(mode="allowlist")`) **[APPROVAL]**
- **Allowed:** official airline domains from `airlines.yaml`, and `en.wikipedia.org` (REST `/api/rest_v1/page/html/{title}`).
- **Never fetched:** OTA, metasearch or Google domains. Their numbers come only from the search-engine snippets SearXNG already returns.
- **robots.txt is respected:** fetched through `safe_request`, parsed with `urllib.robotparser`, and cached for 24 h per host. If robots.txt is disallowed or missing with an error status, skip the host.
- **Honest identification:** `User-Agent: TravelAgent/1.1 (self-hosted research bot; +robots-compliant)`, the same for all fetches, with no browser impersonation. **[APPROVAL]** (Wikipedia asks for contact info, but the privacy rules say to keep it generic. See Open questions.)
- **Bot challenge or block:** on HTTP 403/429/503, a `Retry-After`, or a body containing a challenge marker (`cf-chl`, `captcha`, `px-captcha`, `datadome`), stop for that host for 1 h (an in-memory circuit breaker). Never retry around it.
- Caps: `FLIGHT_RESEARCH_MAX_FETCHES=4` per job, 1 concurrent request per host, at least 2 s between requests to the same host, a 15 s timeout per fetch, and a **45 s overall research deadline**.
- Every fetch goes through `netguard.safe_request` with the same SSRF protections (public IP only, pinned IP, redirects re-validated, 2 MB cap, content-type allowlist). A new internal `WebToolkit.fetch_raw(url, policy)` returns the bytes and final URL. It is not exposed to any LLM.

### A2.5.5 Extraction (deterministic, no LLM)
1. **JSON-LD:** stdlib `html.parser` collects `<script type="application/ld+json">` blocks (100 KB or less each, at most 20). `json.loads` runs with a depth guard of 20. Accept `@type` in {Offer, AggregateOffer, Flight, Product} with `price`/`lowPrice` and `priceCurrency`.
2. **Microdata:** `itemprop="price"` and `priceCurrency`.
3. **Regex** over snippet text (≤300 chars) or page text (first 200 KB of `extract_text` output). The pattern is linear-time and anchored on a currency token: `(?:(?P<sym>[$€£¥₹]|AED|USD|EUR|GBP|...ISO list)\s?(?P<amt>\d{1,3}(?:[ ,.]\d{3})*(?:[.,]\d{2})?|\d{2,6}))`, plus the reverse order. `trip_kind` comes from words within 40 chars ("round trip"/"return" vs "one way"). Reject a number when it sits next to "miles", "points", "/month", "km", "%" or "tax only". The `$` symbol alone is ambiguous: resolve it from the domain's ccTLD or a SearXNG locale, else treat it as USD and add `$_assumed_usd` to `missing`.
4. **Attribution:** an observation is attached to a carrier strategy if the source domain is the carrier's or the snippet names the carrier (from `airlines.yaml`). Otherwise it goes to the "Any airline (lowest seen)" strategy.
5. **Sanity filter** (`outlier=true`, kept for transparency, never picked): converted per-person economy round-trip outside `[0.02, 1.2] USD/km × distance × 2`. Cabin multipliers are PE ×1.8, J ×4, F ×6. Also flagged: values more than 3× the median of the job's observations.

### A2.5.6 Building candidate options (at most 8)
- One NONSTOP strategy per carrier with nonstop evidence (a Wikipedia destination table or a "nonstop" snippet naming the carrier): `stops=0`, duration = `nonstop_estimate` (estimated).
- One ONE_STOP strategy per hub carrier seen in the results whose hub is neither endpoint (for example QR via DOH, TK via IST): `stops=1`, duration = estimate(origin→hub) + estimate(hub→dest) + 120 min, estimated, with layover and red-eye unknown.
- Plus "Any airline (lowest seen)" if there are unattributed observations.
- Prices: 1 observation gives `OBSERVED_UNVERIFIED`. Two or more give `ESTIMATED_RANGE` (low = min, high = p75, price = median).
- `booking_links`: the carrier's official homepage (airlines.yaml) plus a Google Flights deep link with the natural-language `q=` ("{ORIG} to {DEST} {date} nonstop {airline}"). Filtered deep links for other engines are added **only** if T7 verifies their parameter format manually; otherwise the generic engine links are used.

### A2.5.7 Confidence labelling
- Research prices never get `QUOTED` and never HIGH confidence.
- MEDIUM: JSON-LD or microdata on an official airline domain, where the page mentions both endpoints and the travel month or "from" pricing.
- LOW: everything else (snippets, page regex).
- The UI always shows "Unverified", the source domain and `accessed_at` (UTC).

### A2.5.8 Caching
- Research results are stored in `ResultCache` with the key `flight_research|fs-1|ORIG|DEST|RET_ORIG|YYYY-MM|cabin`. TTL `FLIGHT_RESEARCH_CACHE_TTL=21600` (6 h). The key carries no pax data, and per-pax totals are recomputed.
- robots.txt: 24 h. Circuit breaker: 1 h. Airport and airline data load once with `lru_cache`.

### A2.5.9 Provenance and SSRF interaction
- Every SearXNG result URL and every fetched final URL is added to the run trace (`trace.add_url`) and then merged into `job.provenance`, as today. `PriceObservation.source` is built only through `make_source()` from such a URL, so it passes `process_links`.
- Airline homepage and baggage links come from `airlines.yaml` through `make_link()` and count as builder output. They are added to the trace.
- The LLM (FLIGHTS_SUMMARY) receives only carrier codes, numbers and reason strings, **no URLs**. Any URL in its output is stripped by the provenance check. Its text output is limited to 600 chars and rendered with `th:text`.
- `trust` for airline domains: add them to a new `airlines` list in `official_domains.yaml`, classified `COMMERCIAL`. They must never become `GOVERNMENT` or `AUTHORIZED_PROVIDER`, and must never be fetchable by the Visa agent.

---

## A2.6 Web UI changes (`templates/plan/flights.html`, `PlanViewSupport`, `MarkdownExporter`)

1. **Header:** the existing params line, a data badge ("Prices seen on the web, unverified" in warning style, or "Search links only"), and a research line: "Checked {searches_run} searches and {pages_checked} pages · {generated_at UTC}".
2. **Picks row** (3 cards, `col-md-4`, stacked on mobile): pick name, price or range with a basis badge (`Unverified` / `Range from N sources` / `No price found`), comfort score as a labelled Bootstrap progress bar (number in `aria-valuenow`, text "Comfort 72/100"), value score, key facts with icons (stops, est. duration, longest layover, overnight, red-eye, bags, each showing "unknown" when null), the top 3 `reasons`, and buttons for the airline site and Google Flights. Cards whose `violates_prefs` is not empty are never shown as picks.
3. **`picks_summary` paragraph** (LLM or deterministic), labelled "Summary" with a small "AI-written" or "Rule-based" tag.
4. **Comparison table** (`table-responsive`, all options): option, carriers, via, stops, duration (with an "est." marker), longest layover, overnight, red-eye, bags, price (with badge), value, comfort, and a link. Rows are sorted server-side by `value_score` descending, with nulls last. Optional client-side sort lives in an existing static JS file (no inline JS, CSP unchanged).
5. **Price sources:** a `<details>` per option that lists observations (domain, amount as seen, converted amount, time, extraction method, and `context` via `th:text`). The source link goes through `LinkHelper` (the existing provenance and scheme checks, plus `rel="noopener noreferrer nofollow"`). Outliers are shown struck through with "ignored (outlier)".
6. **"Compare on all engines"** grid: all 7 engines from `search_links` (Google Flights, Skyscanner, Kayak, Momondo, Cheapflights, Expedia, Kiwi.com).
7. **"Check airlines directly"**: `airline_links`, labelled "Official site, check fare and bag rules".
8. **Disclaimer** (fixed text): "Prices come from public web pages and search snippets. They are not live quotes and may be outdated or wrong. Confirm on the airline or booking site."
9. **Route facts footer:** distance, estimated non-stop time, and "Route info: Wikipedia (CC BY-SA 4.0)" when it was used.
10. `MarkdownExporter`: the picks, the table, and an unverified marker on every price.

---

## A2.7 Tests to add

**Python (`agent/tests/`)**
- `test_flight_scoring.py`: exact scores for fixed fixtures (non-stop vs 1-stop vs overnight); each penalty in isolation; caps; the missing-data half-penalties; `avoid_overnight` doubling and exclusion; `max_stops` exclusion; tie-breaks for all three picks; no prices gives null cheapest and best value; all options violating gives a fallback plus a warning; env weight overrides; invalid weights rejected at startup.
- `test_flight_normalize.py`: layover and overnight detection across midnight; red-eye detection with timezones; airport change; per-person to total with infants; currency conversion with a mocked FX; FX unavailable gives a null converted amount.
- `test_flight_extract.py`: JSON-LD (Offer, AggregateOffer, nested @graph, malformed JSON, oversize block, depth bomb); microdata; snippet regex (symbols, ISO codes, thousand separators `1.234,56` and `1,234.56`, "miles" and "/month" rejection, round trip vs one way); a ReDoS check (a 200 KB adversarial string finishes in under 100 ms); outlier filter.
- `test_flight_research.py` (respx + mocked SearXNG): query sequence and early stop; cap enforcement; fetch only on allowlisted domains (an OTA URL in the results is never fetched); robots disallow is honoured; 403 or a challenge body trips the breaker; the 45 s deadline (fake clock); every observation source is in provenance; no pax data in any outgoing query; cache hit skips the network.
- `test_web.py` additions: `fetch_raw` uses the SSRF guard (private IP, redirect to 169.254.169.254, `ollama` hostname); `allowlist` policy rejects other hosts; airline domains are rejected under the visa `official` policy.
- `test_orchestrator.py` additions: `hybrid` with the LLM down gives `SUCCEEDED`, all sections OK, warning `SUMMARY_RULE_BASED`, and finishes in under 5 s with mocks; the deadline scheduler skips SYNTH when the remaining time is too small; `finalize_after_timeout` after L0 keeps the deterministic sections; `agentic` behaviour unchanged.
- `test_runtime.py`/`test_llm_client.py`: `/no_think` appended and `extra_body.think=false` sent; `max_tokens` taken from the step cap; connection error on the first call disables the remaining LLM steps.
- `test_budget.py`: best-value pick used; `ESTIMATED` basis for research prices.
- `test_contracts.py`: `plan-result.json` (1.1) and the malicious example validate against `openapi.yaml` and round-trip through the Pydantic models; LLM tool schemas exclude the server-controlled fields.
- `test_logging_redaction.py`: research logs contain domains and counts only, no `context` or query text.

**Java (`web/src/test/`)**
- `ContractExamplesTest`: deserialize the new example (all new records and fields); unknown future fields are tolerated.
- `FlightsTemplateTest` (MockMvc or Thymeleaf render): three pick cards; "No price found" when the ids are null; an `Unverified` badge on every research price; the `javascript:` source URL from the malicious example is not rendered as a link; `<script>` in `context` is escaped; table sorted by value.
- `MarkdownExporterTest`: unverified markers present.

---

## A2.8 Security review

### New risks and mitigations

| Sev | Risk | Mitigation |
|---|---|---|
| HIGH | **Fake or SEO-spam low prices** mislead users or the budget | Always "Unverified" with source and time; outlier filter; MEDIUM confidence at most, and only on official airline domains; never `QUOTED`; budget basis `ESTIMATED`; disclaimer. |
| HIGH | **ToS or legal exposure from scraping** | No OTA or metasearch fetches; robots.txt honoured; honest UA; circuit breaker on 403/429/challenges; low caps and per-host spacing; no bot-detection bypass. Wikipedia content is attributed (CC BY-SA). |
| HIGH | **SSRF via new fetch paths** (robots.txt, `fetch_raw`, Wikipedia) | All go through `netguard.safe_request` with the existing guard, IP pinning, redirect re-validation and size and type caps. The allowlist is enforced in `url_check` on every hop. URLs are never chosen by the LLM. |
| MEDIUM | **Parser DoS** (huge JSON-LD, nested JSON, regex backtracking) | 2 MB body cap; 100 KB per block, at most 20 blocks, depth ≤20; linear regexes on bounded input; `asyncio.to_thread` with the 45 s deadline. |
| MEDIUM | **Stored XSS via `context`, carrier names or titles** | All plain-text fields go through `th:text`; carrier codes are regex-validated; URLs only through `LinkHelper`; malicious contract example plus a Java test. |
| MEDIUM | **Prompt injection into FLIGHTS_SUMMARY or SYNTH** through page text | The LLM never sees fetched page text in hybrid mode, only numbers, codes and server-generated reason strings. Its output is length-capped, URLs are stripped by provenance, and it is rendered escaped. |
| MEDIUM | **Privacy leak in search queries** | Queries hold city, IATA and month only. Unit test asserts no pax counts, ages or names. Logs carry domains and counts only. |
| LOW | **Stale or wrong `airlines.yaml` or airport data** | Checksums; link checker; airline domains classified `COMMERCIAL`; a "verify before adding" header. |
| LOW | **Resource exhaustion on the CPU host** | `MAX_CONCURRENT_JOBS=1`, `OLLAMA_MEM_LIMIT=6g`, deadline scheduler, job timeout 900 s. |
| INFO | **Model supply chain** | Pin Ollama model tags (and digests where possible) in `.env`; `make pull-models` checks they exist. |

The HMAC, visa allowlist, provenance (agent and web), PII rules and port exposure are unchanged. The agent's egress gains airline domains and Wikipedia through the existing `egress` network. No new container, port or network.

### Decisions needing user approval
1. **`PIPELINE_MODE=hybrid` as the default.** On CPU, specialists stop being LLM agents and the LLM writes only the summary texts. A1's agentic flow stays available.
2. **Job status semantics.** In hybrid mode, deterministic sections are `OK` and a job without the AI summary can be `SUCCEEDED`, not `PARTIAL`.
3. **Default model `qwen3:4b`** (or `qwen3:1.7b` if the T1 bench says so), `OLLAMA_CONTEXT_LENGTH=4096`, `OLLAMA_MEM_LIMIT=6g`, `MAX_CONCURRENT_JOBS=1`, `JOB_TIMEOUT_SECONDS=900`.
4. **New outbound fetch scope.** Official airline domains and `en.wikipedia.org` (robots-compliant, allowlist-enforced). Until now `web_fetch` was used for visa sources and open fetches by the LLM.
5. **The User-Agent string**, which identifies the bot honestly without personal contact info.
6. **Showing unverified prices at all.** The alternative is showing only ranges, or only links.
7. **The budget uses unverified research prices** as `ESTIMATED`.
8. **Contract bump to 1.1** (additive fields, `FlightLabel.MOST_COMFORTABLE`, the `options` cap 5→8).
9. **Bundling OurAirports data and a curated `airlines.yaml`** in the image.
10. **Retiring the Amadeus provider:** remove the `amadeus_*` settings and tools, or keep them disabled. Recommendation: keep the code disabled and delete the dead default base URL.

---

## A2.9 Ordered task list

Each task ends with `make test-py` (and `make test-java` for Java tasks) green, plus `make lint`.

| # | Task | Files | Acceptance criteria |
|---|---|---|---|
| T1 | **Bench the CPU models** (no app code) | `Makefile` (`bench-llm` target: `docker compose exec ollama ollama run <model> --verbose` with a fixed 2k-token prompt and `/no_think`), README | Record prompt and eval tok/s for qwen3:4b, qwen3:1.7b and granite3.3:2b in README. Confirm which think-off mechanism works on `/v1`. Pick the default model so SYNTH p95 is 240 s or less. |
| T2 | CPU defaults in compose and env | `docker-compose.yml`, `.env.example`, `agent/app/config.py`, `scripts/pull-models.sh` | New vars from A2.2.4/A2.2.5 with defaults. `OLLAMA_MEM_LIMIT=6g`. Only `web` publishes a port (existing compose test still passes). |
| T3 | LLM client: no-think and per-step caps | `agent/app/llm/client.py`, `agent/app/agents/runtime.py` | `/no_think` and `extra_body` sent; `max_tokens` per call; tests in A2.7 pass. |
| T4 | `PIPELINE_MODE`, deadline scheduler, L0-first orchestration | `orchestration/orchestrator.py`, new `orchestration/deadline.py`, `orchestration/synthesizer.py` (`synth_payload_compact`), `orchestration/fallbacks.py` (richer `deterministic_overview`) | Hybrid with the LLM down returns `SUCCEEDED` with full sections. SYNTH is skipped when the deadline is short. `agentic` tests unchanged. |
| T5 | Contract 1.1: flight fields | `contracts/openapi.yaml`, `contracts/examples/plan-result.json`, `plan-result-malicious.json`, `agent/app/models/sections.py`, `agent/app/models/result.py`, `agent/app/llm/schema.py`, `web/.../contract/PlanResult.java` | Contract tests pass on both sides. Server fields are absent from LLM tool schemas. |
| T6 | Static data: airports and airlines | `agent/app/data/airports.csv`, `airlines.yaml`, `CHECKSUMS`, `official_domains.yaml` (`airlines:` list → COMMERCIAL), `scripts/build-airports.py` (dev-only), loader in `services/flight_data.py` | Checksum verified at load. Airline domains are classified COMMERCIAL and rejected by the visa fetch policy (test). |
| T7 | Deep links: verify filtered-engine params | `agent/app/tools/deeplinks.py`, `tests/test_deeplinks.py` | Google Flights `q=` natural-language builder added. Other engine filters added only with a manually verified format noted in a code comment, else omitted. |
| T8 | Normalization | new `services/flight_normalize.py`, tests | A2.3 rules; tests pass. |
| T9 | Scoring and picks | new `services/flight_scoring.py`, `config.py` (`FLIGHT_*`), tests | A2.4 formula exact; all tie-break tests pass. |
| T10 | Extraction | new `tools/flight_extract.py`, tests | A2.5.5. ReDoS test under 100 ms. |
| T11 | `fetch_raw`, allowlist policy, robots cache, breaker | `tools/web.py`, new `services/robots.py`, tests | All fetches go through `safe_request`. SSRF tests extended and passing. |
| T12 | Research pipeline | new `tools/flight_research.py`, `services/cache.py` (key), tests | A2.5.3-A2.5.9: caps, deadline, provenance, no PII in queries, cache. |
| T13 | FlightAgent deterministic build | `agents/flights.py` (`build_deterministic`, finalize sets picks, scores, labels, `airline_links`, `research`, `scoring`, `route_facts`), `prompts/flights.md` (agentic: use `research_flight_prices`, never invent prices), `tools/registry.py` | Hybrid flight section has at least 1 option or a clear "no data". All three picks or nulls are computed by the server. |
| T14 | FLIGHTS_SUMMARY enrichment step | `orchestration/synthesizer.py` or new `orchestration/enrich.py`, new prompt `prompts/flights_summary.md` | Input has no URLs; output ≤600 chars; deterministic text on failure. |
| T15 | Budget uses picks | `services/budget.py`, tests | Best value, then cheapest; `ESTIMATED` basis unless `QUOTED`. |
| T16 | Web UI flights tab | `templates/plan/flights.html`, `view/PlanViewSupport.java`, `view/LinkHelper` (if needed), `static/js/*.js` (optional sort), CSS | A2.6 items 1-9; Java template tests pass; no inline JS; mobile layout checked. |
| T17 | Markdown export | `export/MarkdownExporter.java`, test | Picks, table, unverified markers. |
| T18 | Docs | `SECURITY.md` (new rows from A2.8), `README.md` (CPU guidance, bench numbers, honest limits), `CLAUDE.md` status | Docs match the behaviour. Disclaimer text identical in the UI and README. |
| T19 | End-to-end check in Docker | none (manual) | `make up`; one job DXB→CDG gives `SUCCEEDED` in under 6 min, three picks or explicit nulls, every price badged unverified with a source, and no 4xx/5xx in the logs. |

---

## A2.10 Open questions
1. Can Docker Desktop be given more CPUs (all 8 M2 cores) and about 10-12 GiB RAM? Speed scales almost linearly with cores. The defaults above assume the current 9.7 GiB.
2. Is `qwen3:1.7b` summary quality acceptable if `qwen3:4b` misses the 240 s budget, or should SYNTH be dropped on CPU entirely (`LLM_ENRICH_STEPS=`)?
3. Wikipedia's API etiquette asks for a contact address in the User-Agent. Should a generic project URL be used, or should Wikipedia be skipped and only the "nonstop" snippets relied on?
4. Should unverified prices be shown as single figures, or always as ranges ("from X")?
5. Which ~60 carriers belong in `airlines.yaml` first? Suggestion: the top carriers on the user's typical routes (Middle East, Europe). Who verifies the domains?
6. Delete or keep the disabled Amadeus code?
7. Should the flight research cache (6 h) be shared across users of the same instance? Route-level data carries no PII, but result timing is observable.
8. Is a `PREFERRED_AIRLINE` pick still wanted as a fourth card, or is the +5 comfort bonus enough?

---

## A2.11 LLM-written hotels, itinerary and dining in hybrid mode, plus quality fixes

**Precedence:** this section overrides A2.2.2 (hybrid LLM steps), A2.2.3 (default model), A2.2.5 (rate seeds, SYNTH prompt cap), A2.2.7 (hotels, itinerary, dining stay plain fallbacks), A2.4.3 (unknown-stops penalty) and A2.4.6 (most-comfortable pool) where they conflict. Everything else in A2.1-A2.10 stands. HMAC, the SSRF guard, the visa official-domain allowlist, URL provenance (agent and web), output sanitization, the no-PII rules and `JOB_TIMEOUT_SECONDS=900` are unchanged.

**Facts from the first end-to-end Docker CPU run (Apple M2, ~9.7 GiB, no GPU, Ollama 0.9.6):**
1. The hybrid pipeline ends `SUCCEEDED` in about 3 minutes.
2. `qwen3:4b` ignores both `/no_think` and `think=false` on `/v1`. It spends its whole `max_tokens` on visible reasoning, so both SYNTH and FLIGHTS_SUMMARY were rejected as invalid.
3. A non-thinking 4B model runs at about **9 tok/s generation and 25 tok/s prompt evaluation**.
4. The hotels, itinerary and food tabs hold only search links (218-423 chars).
5. An option with unknown stops scored comfort 90 and won "most comfortable" over a known 1-stop option that scored 64. Cause: when `stops` is null, only −6 applies, and the layover and overnight penalties are skipped.
6. The budget read `UNDER` (435 of 5000 USD) because only flights and insurance had figures.
7. The hybrid visa section listed official pages for the wrong country (`bj.ambafrance.org`, `et.ambafrance.org`, a VFS Lebanon→UK page) next to the correct ones. Cause: `ambafrance.org` and `vfsglobal.com` are classified as trusted whatever country the page serves.

**User decisions already made:**
- Hybrid stays the default.
- Optional LLM generation of the itinerary, dining and hotels tabs is approved. Each tab gets one short single-shot call under the deadline scheduler and is marked "AI-written, verify".
- Use the best open-source model that runs free on Docker CPU.
- No paid APIs.

### A2.11.1 Model choice, fallback ladder and the non-thinking probe

**Ceiling.** With `OLLAMA_MEM_LIMIT=6g` and three LLM tabs plus two summaries per job, the ceiling is a **4B instruct model**. 7-8B models (~2-4 tok/s, measured for `qwen3:8b`) would take about 15 minutes for the steps below, which does not fit in 900 s.

| Rung | Ollama tag (pin a digest in `.env`) | Params / Q4 size | Licence | Thinking | Role |
|---|---|---|---|---|---|
| 1 (**default**) | `qwen3:4b-instruct-2507-q4_K_M` | 4B / ~2.5 GB | Apache-2.0 | None (instruct-only release) | All hybrid steps |
| 2 | `phi4-mini:3.8b` | 3.8B / ~2.5 GB | MIT | None | Use if rung 1 fails the probe or the JSON test |
| 3 | `llama3.2:3b` | 3B / ~2.0 GB | Llama 3.2 Community (user must accept) | None | Faster. Weaker in languages other than English |
| 4 | `granite3.3:2b` | 2B / ~1.5 GB | Apache-2.0 | Off by default | Use if rungs 1-3 miss the time budget |
| 5 | none (`LLM_ENRICH_STEPS=`) | none | none | none | Rule-based only; the job still ends `SUCCEEDED` |

`qwen3:4b` (hybrid thinking) is **removed** from the hybrid defaults. It stays usable only in `agentic` mode on faster hardware. `gemma3:4b` (Gemma terms) is an allowed manual alternative, not on the ladder. All three roles (`LLM_MODEL_PLANNER/SPECIALIST/SYNTH`) use the rung that passes. `LLM_NO_THINK` stays `true`, since it is harmless on non-thinking models. Keep `strip_think()`.

**Non-thinking probe** (new `make probe-llm MODEL=<tag>` / `scripts/probe_llm.py`, run inside the agent container against the internal Ollama URL). A candidate passes only if **all** of the following hold on 3 consecutive runs at temperature 0, using the exact production client path (`/v1/chat/completions`, same `extra_body`, same system suffix):
1. **P1 echo:** system "Reply with JSON only.", user `Return exactly {"ok": true}`, `max_tokens=64`.
   - `finish_reason == "stop"`.
   - `usage.completion_tokens <= 16`.
   - `message.content`, after `.strip()`, starts with `{`, parses with `json.loads`, and equals `{"ok": true}`.
   - The content has no `<think>`/`</think>`.
   - No non-empty `reasoning`/`reasoning_content` field in the response.
2. **P2 real step:** the fixture ITINERARY prompt from A2.11.2 (7-day trip), `max_tokens` from the formula.
   - `finish_reason == "stop"`.
   - `completion_tokens <= 0.9 × max_tokens`.
   - The output passes `validate_itinerary()` on the first attempt.
   - Wall time is 150 s or less.
3. **P3 JSON reliability:** 10 runs over the 3 tab fixtures plus SYNTH. At least 9 of 10 validate.

The probe prints tok/s (completion_tokens / (wall − prompt_tokens/25)), and README records the values for each tested tag. Seed `LLM_EXPECTED_GEN_TPS` and `LLM_EXPECTED_PROMPT_TPS` from the passing model. The defaults become **9 / 25** until a model is measured.

**Structured output.** For every hybrid step, send `response_format={"type":"json_schema","json_schema":{"name":<step>,"schema":<step schema>,"strict":true}}`. Ollama turns this into a grammar, so the output is always parseable. The probe checks that Ollama 0.9.6 honours it on `/v1`. If it does not, fall back to `{"type":"json_object"}`, then to prompt-only. The setting `LLM_JSON_MODE=schema|object|off` defaults to `schema`. Validation (below) runs whatever the mode.

**Prefix reuse.** The three tab prompts share a byte-identical system prefix (rules + `<trip_facts>`). Only the last block (the tab task + the tab's extra facts) differs. With one Ollama slot and `KEEP_ALIVE=30m`, Ollama can reuse the cached prefix, which cuts prompt evaluation for calls 2 and 3. This is an optimisation only. The time budget below does **not** assume it.

### A2.11.2 Per-tab LLM generation

**Common rules (all three tabs; new module `orchestration/tabs.py`, called from `Enricher`)**
- **Input:**
  - Built only by the server from `PlanRequest` and `TripBrief`.
  - Compact JSON, 300 tokens or less (chars/3.5).
  - Contains no URLs, no fetched page text and no search snippets.
  - Contains no free text from the user: not `interests`, `notes`, `accessibility.notes`, `dietary.notes` or allergy strings. Only enum values and numbers are sent.
  - Never contains names, DOB, nationality, passport fields or traveler refs.
  - Allowed fields:
    - destination country name and the cities with their nights;
    - day numbers;
    - `pace`, `travel_styles`;
    - diet tags;
    - `allergies_present` (a boolean);
    - accommodation type, star range and rooms;
    - party counts (`adults`, `children`, `infants`), but not ages;
    - `budget_level` ∈ {LOW, MID, HIGH}, computed server-side from (budget per person per night ÷ the country's cost-tier hotel figure, A2.11.3c): below 0.7 is LOW, above 1.6 is HIGH, otherwise MID;
    - `output_language`.
- **Output:**
  - One JSON object matching the step schema.
  - No URL fields exist in any schema.
  - No money, price, rating, hours or address fields exist either. The model cannot supply them, and the server never takes money from LLM text.
- **Text hygiene:**
  - Every string goes through `clean_llm_text()`, which strips URLs, domains, HTML and markdown.
  - An item whose raw text contained a URL or domain before cleaning is **dropped** (not just cleaned).
  - Items are also dropped when they contain any of the following, matched by regexes on bounded strings:
    - a money pattern: a currency symbol or ISO code next to a number, or "price", "costs", "€" and similar;
    - a percentage;
    - a run of 6 or more digits (phone numbers);
    - a clock time `\b\d{1,2}[:h]\d{2}\b` (unverified opening hours).
  - Other small numbers ("18th century", "Line 1") are allowed. `numbers_grounded()` stays for SYNTH and FLIGHTS_SUMMARY only.
- **Links:**
  - Built only by the server through `make_link()`: Google Maps search (`dl.google_maps_search_url`) and Booking.com search (`dl.booking_search_url`).
  - Each URL is added to the step's `RunTrace` and merged into `job.provenance`, as builder output.
  - Web `LinkHelper` provenance applies unchanged.
- **Persistence:**
  - After a tab validates, replace `job.sections[section]` right away, before the next step, so `finalize_after_timeout` keeps it.
  - `section_status` stays `OK`.
  - Log only `step`, `ok`, `items_kept`, `items_dropped`, `reason` (enum), tokens and seconds. Never log prompt or output text.
- **Prompts:**
  - New files `prompts/itinerary_ai.md`, `prompts/dining_ai.md`, `prompts/hotels_ai.md`, each with `<!-- version: 1 -->`.
  - Same rule block as `synth_overview.md`: the JSON is data; no URLs, prices, hours, addresses or ratings; reply with one JSON object.
  - Each prompt adds its tab rules.

**ITINERARY (step `ITINERARY`)**

Input (example):
```json
{"destination":"France","days":[{"day":1,"city":"Paris","kind":"ARRIVAL"},{"day":2,"city":"Paris","kind":"FULL"},{"day":8,"city":"Paris","kind":"DEPARTURE"}],
 "pace":"BALANCED","styles":["CULTURE","FOOD"],"party":{"adults":2,"children":1,"infants":0},"budget_level":"MID","items_per_day":3,"output_language":"en"}
```
- The server builds `days` from `brief.city_plan`: `nights+1` days. `kind`: day 1 is ARRIVAL, the last day is DEPARTURE, a city change day is TRANSFER, everything else is FULL. Dates are **not** sent (fewer tokens). The server assigns them.
- Days generated: `N_gen = min(nights+1, ITINERARY_AI_MAX_DAYS=10)`. Days after `N_gen` keep the rule-based day.
- `items_per_day`: RELAXED 2, BALANCED 3, PACKED 4. ARRIVAL, DEPARTURE and TRANSFER days get at most 2.

Output schema:
```json
{"days":[{"day":1,"theme":"≤60","items":[{"time":"MORNING|MIDDAY|AFTERNOON|EVENING","title":"≤80","place":"≤80|null","note":"≤140"}]}],
 "transport_tips":["≤140"]}
```
Mapping onto `ItinerarySection`:

| Output | Model field |
|---|---|
| `day` | `ItineraryDay.day_number`. `date` and `city` come from the brief, never from the model. |
| `theme` | `theme` |
| `time` | `ItineraryItem.time_of_day` |
| `title` | `title` |
| `note` | `description` |
| `place` | `place=PlaceRef(name=place, map_link=<server maps search "{place} {city}">)` |
| `transport_tips` | `local_transport_tips` (≤4) |

- Items get `id=f"d{day}i{n}"`.
- `estimated_cost`, `start_time`, `opening_hours_hint` and `booking_link` stay null.
- `local_transport_daily_estimate` comes from the cost table (A2.11.3c), never from the model.

Validation (`validate_itinerary(raw, plan) -> ItinerarySection | None`):
- Day numbers must lie in `1..N_gen`. Drop duplicates (keep the first) and out-of-range days.
- Accept only if at least **70%** of `1..N_gen` are present after item filtering, with each kept day having at least one item. Fill missing days with the rule-based day for that date.
- Trim items per day to `items_per_day`. Drop any item with an empty title after cleaning.
- Caps: theme 60, title 80, place 80, note 140, tip 140. All strings together must be 7,000 chars or less, else reject.
- `time` must be a `TimeOfDay` member, else MORNING.

Tokens: `ITINERARY_MAX_TOKENS = min(900, 60 + N_gen × (12 + items_per_day × 24))`. A 7-night balanced trip gives 732.

**DINING (step `DINING`)**

Input:
```json
{"destination":"France","cities":[{"city":"Paris","nights":7}],"diet_tags":["VEGETARIAN"],"allergies_present":false,
 "budget_level":"MID","ideas_per_city":4,"output_language":"en"}
```
Output schema:
```json
{"diet_summary":"≤300","ideas":[{"city":"Paris","title":"≤80","cuisine":"≤40","area":"≤60|null","dishes":["≤40"],"note":"≤140"}],
 "phrases":[{"language":"≤30","phrase":"≤80","translation":"≤80"}],"tips":["≤140"]}
```
- `dishes` ≤3 per idea. `phrases` ≤4, for example "I am vegetarian" in the local language. `tips` ≤4.
- The prompt requires **generic ideas, not named restaurants** ("vegetarian crêperies in the Latin Quarter", not "Chez X"), because a 4B model makes up names. With `output_language=en`, a title must contain one of the generic nouns `restaurant(s)|spots|cafés?|cafes?|bistros?|crêperies?|markets?|street food|bakeries|stalls|eateries|places`, else the idea is dropped. For other languages the prompt rule and the label apply. Named places stay behind `LLM_ALLOW_NAMED_PLACES=false` (A2.11.6).

Mapping onto `DiningSection`. Each idea becomes a `Restaurant`:

| Restaurant field | Value |
|---|---|
| `id` | `ai_r{n}` |
| `name` | `title` |
| `city` | Must match a brief city, case-insensitive, else the idea is dropped. |
| `neighborhood` | `area` |
| `cuisine` | `cuisine` |
| `diet_tags` | The request's tags (server) |
| `diet_confidence` | `LOW` |
| `price_level` | `UNKNOWN` |
| `rating`, `address`, `website` | null |
| `map_link` | Server maps search `"{diet words} {cuisine} restaurant {area} {city}"` |
| `source` | `AI_SUGGESTION` (new enum value) |
| `notes` | `"Dishes to look for: a, b, c. {note}"` |
| `ai_generated` | true |

- The rule-based "Find … restaurants in {city}" entries stay after the ideas, so search links remain.
- `diet_summary`, `phrases` and `tips` map one-to-one.
- `daily_food_cost_per_person` comes from the cost table (A2.11.3c).
- When `allergies_present`, the server appends the fixed tip "Tell staff about your allergies in writing; menus and recipes change." The allergy text never reaches the model.

Diet check (new `data/diet_terms.yaml`, EN + FR + ES + DE + IT + AR transliterations, curated, "verify before adding" header):
- Each tag has a deny-list:
  - VEGETARIAN: meat, poultry, fish and seafood words, gelatin, lard, foie gras, escargot, anchovy.
  - VEGAN: the VEGETARIAN list plus dairy, egg and honey.
  - PESCATARIAN: meat and poultry only.
  - HALAL: pork, ham, bacon, lard, alcohol, wine, beer.
  - KOSHER: pork, shellfish.
  - GLUTEN_FREE: wheat, bread, pasta, couscous, baguette, croissant, seitan.
- Match on word boundaries, case- and accent-insensitive, over `title + cuisine + dishes + note`. A match is ignored when one of `vegetarian|vegan|veggie|plant-based|meat-free|meatless|sans viande|végétarien|without|no` occurs within the 2 preceding tokens (for example "vegetarian kebab").
- A violating idea is **dropped**. If more than 50% of the ideas are dropped, or no idea is left, **reject the tab** (reason `DIET_VIOLATION`).
- Tags with no machine check (KOSHER meat and dairy mixing, DIABETIC, LOW_SODIUM, OTHER) get the fixed note "Not checked automatically; confirm with the restaurant."

Tokens: `DINING_MAX_TOKENS = min(600, 80 + cities × ideas_per_city × 55 + 120)`. One city gives 420.

**HOTELS (step `HOTELS`): where-to-stay areas, not hotels**

Input:
```json
{"destination":"France","stays":[{"city":"Paris","nights":7}],"accommodation":{"type":"HOTEL","min_stars":3,"max_stars":4,"rooms":1},
 "party":{"adults":2,"children":1,"infants":0},"budget_level":"MID","styles":["CULTURE"],"output_language":"en"}
```
Output schema:
```json
{"cities":[{"city":"Paris","areas":[{"name":"≤60","why":"≤140","good_for":"≤60"}]}]}
```
At most 3 areas per city.

Mapping: each area becomes a `HotelRecommendation`, prepended to `CityStay.recommendations` (cap 4 stays):

| HotelRecommendation field | Value |
|---|---|
| `id` | `ai_h{n}` |
| `name` | `"Stay around {name}"` |
| `neighborhood` | `name` |
| `why` | `"{why} Good for: {good_for}."` |
| `type`, `stars`, `price_per_night`, `total_price`, `rating`, `within_budget` | null |
| `amenities` | [] |
| `links` | Server Booking.com search for `"{name}, {city}, {country}"` with the stay dates, party and star range |
| `map_link` | Server maps search `"{name} {city}"` |
| `ai_generated` | true |

- A city must match a brief city.
- An area name must be unique per city and must not repeat the city name alone.
- `search_links` are unchanged.

Tokens: `HOTELS_MAX_TOKENS = min(400, 40 + cities × 3 × 45)`. One city gives 175. The estimate below uses 300.

**Time budget at the measured 25 tok/s prompt and 9 tok/s generation** (scheduler estimate `t = prompt/25 + max_tokens/9`, which runs the step if `1.3·t < remaining − 75 s`):

| Order | Step | Prompt tok | `max_tokens` | t (s) | 1.3·t (s) |
|---|---|---|---|---|---|
| 1 | ITINERARY | ~650 | 732 (7 nights) / 900 max | 107 / 126 | 139 / 164 |
| 2 | DINING | ~550 | 420 / 600 max | 69 / 89 | 90 / 116 |
| 3 | SYNTH | **≤1,200** (lower `SYNTH_MAX_PROMPT_TOKENS` 2000→1200) | 450 | 98 | 127 |
| 4 | FLIGHTS_SUMMARY | ~700 | 160 | 46 | 60 |
| 5 | HOTELS | ~450 | 300 | 51 | 66 |

- **Sum of worst-case estimates:** 126 + 89 + 98 + 46 + 51 = **410 s**.
- **Job worst case:** L0 ≤ 90 s + model cold load ~20 s + 410 s + link check ≤ 60 s + assembly ≈ **580 s**, well under the 900 s limit. A typical run is about 5-6 minutes because outputs stop before their caps.
- `MAX_TOKENS_PER_JOB=20000` still holds (about 3.7k prompt + 2.6k output tokens).

**Ordering and deadline policy**
- Default `LLM_ENRICH_STEPS=ITINERARY,DINING,SYNTH,FLIGHTS_SUMMARY,HOTELS`, ordered by user value. HOTELS comes last because its search links already work without the LLM.
- Each step goes through `DeadlineScheduler.decide()` with its own `max_tokens`. A skipped step is not an error; it gets warning `LLM_STEP_SKIPPED` (existing).
- Per-call timeout: `min(sched.budget_s(), 2 × estimate + 15, LLM_TIMEOUT_S)`. A timeout counts as a failure for that step only.
- **No new step starts after 720 s of job time** (`LLM_PHASE_CUTOFF_S=720`), whatever the estimate says.
- The first `LLMUnreachable` skips all remaining steps (existing behaviour).
- Two consecutive *invalid* outputs (not timeouts) skip the remaining tab steps for that job, with reason `MODEL_UNRELIABLE`. SYNTH and FLIGHTS_SUMMARY still run.
- After each call, `observe()` updates the generation-rate EWMA (existing).

**Labelling (contract 1.2: additive, `PlanResult.contract_version="1.2"`)**
- New enum `ContentOrigin`: `RULES`, `AI_DRAFT`, `AGENT`.
- New field `content_origin: ContentOrigin` (default `RULES`, server-only) on `HotelSection`, `ItinerarySection` and `DiningSection`. Hybrid sets `AI_DRAFT` when the step validated. Agentic tool-loop output sets `AGENT`.
- New field `ai_generated: bool` (default false, server-only) on `ItineraryItem`, `Restaurant` and `HotelRecommendation`. It covers mixed content (AI days plus rule-based filler days, AI ideas plus search entries).
- New value `PlaceSource.AI_SUGGESTION`.
- **Warnings** (exact codes; severity `MEDIUM` for AI-written so they show in the overview, `INFO` for rule-based):

| Code | Severity | Message (fixed text) |
|---|---|---|
| `ITINERARY_AI_WRITTEN` | MEDIUM | "The day-by-day plan was written by an AI model from your dates and preferences. It is not verified: check opening days, hours, prices and travel times before you go." |
| `DINING_AI_WRITTEN` | MEDIUM | "Food ideas were written by an AI model. They are not verified restaurants: check menus for your diet and tell staff about allergies." |
| `HOTELS_AI_WRITTEN` | MEDIUM | "Area suggestions were written by an AI model. They are not hotel recommendations: compare places and prices with the search links." |
| `ITINERARY_RULE_BASED` / `DINING_RULE_BASED` / `HOTELS_RULE_BASED` | INFO | "The {tab} tab shows search links only (no AI text)." Emitted when the step was enabled but skipped, failed or was rejected. |

- **UI** (`itinerary.html`, `food.html`, `hotels.html`, the views and `MarkdownExporter`):
  - When `content_origin == AI_DRAFT`, the tab header shows the badge **"AI-written, verify"** (`text-bg-warning`) and the warning message as a fixed paragraph, rendered with `th:text`.
  - Each item with `ai_generated` shows a small "AI suggestion" badge.
  - Markdown prefixes those tabs with `> AI-written, verify.` and marks each AI item with `[AI]`.
  - The tab label in the nav stays the same.

**Fallback.** Any failure (skipped, timeout, invalid JSON, rejected by validation, LLM down) keeps the current rule-based section exactly as `fallbacks.*_fallback` builds it, with `content_origin=RULES` and the `*_RULE_BASED` warning. Partial acceptance applies only inside the rules above: missing itinerary days are filled, and dropped ideas or areas are simply absent.

### A2.11.3 Quality fixes

**(a) Unknown stops in comfort scoring** (`services/flight_scoring.py`, version **`fs-2`**). New env settings:
- `FLIGHT_PEN_UNKNOWN_STOPS` 6 → **12**, the same as one known stop.
- `FLIGHT_UNKNOWN_STOPS_COMFORT_CAP=55`.

Rules:
1. `stops is None` costs −12 **and** the unknown-layover −5. `layover` and `overnight` are both added to `missing`. Unknown can never score better than a known 1-stop with the same other facts.
2. After penalties: `comfort_score = min(comfort_score, 55)` when stops are unknown. Add reason "Number of stops unknown".
3. `comfort_confidence` is forced to `LOW` when stops are unknown.
4. **Most comfortable pool**, first non-empty tier wins:
   - T1: eligible, stops known, confidence ≥ MEDIUM.
   - T2: eligible, stops known.
   - Options with unknown stops are **never** in the pool.
   - If every eligible option has unknown stops, `most_comfortable_id = null` and the INFO warning `COMFORT_NOT_DETERMINED` is added: "Not enough flight details to pick the most comfortable option." The UI card shows "Not enough data".
5. Cheapest and best value are otherwise unchanged. Best value inherits the capped comfort score.
6. The fixture from the real run (unknown-stops option vs known 1-stop at 64) must give the 1-stop as most comfortable. The unknown option's comfort is 55 or less.
7. Bump `SCORING_VERSION` to `fs-2`. If cached research objects contain scores, bump the cache key version too; otherwise rescore after the cache load.

**(b) Budget completeness** (`services/budget.py`, new `services/cost_levels.py`, new `data/cost_levels.yaml`):

`cost_levels.yaml` is curated, carries a "rough planning figures, verify before adding" header, and is added to `data/CHECKSUMS`. It holds:
- `tiers`: per tier, USD figures. `hotel_room_night_3star` is per room per night. The other three are per person per day.

| Tier | hotel_room_night_3star | food_pp_day | activities_pp_day | local_transport_pp_day |
|---|---|---|---|---|
| VH | 260 | 90 | 45 | 20 |
| H | 170 | 65 | 35 | 15 |
| M | 110 | 40 | 25 | 10 |
| L | 65 | 25 | 15 | 6 |
| VL | 40 | 15 | 10 | 4 |

- `countries`: ISO2 → tier (for example CH: VH, FR: H, AE: H, LB: M, TR: L, EG: VL). Start with the about 80 most common destinations. Missing countries have no tier.
- Multipliers:

| Factor | Multipliers |
|---|---|
| Stars (use `max_stars`, else `min_stars`, else 3) | ≤2★ ×0.6, 3★ ×1.0, 4★ ×1.6, 5★ ×2.8 |
| Accommodation type | HOSTEL ×0.35, APARTMENT ×0.9, others ×1.0 |
| Activities by pace | RELAXED ×0.7, BALANCED ×1.0, PACKED ×1.3 |
| Activities by age | child ×0.5, infant ×0 |
| Food by age | child ×0.6, infant ×0 (existing) |

Formulas (all `Decimal`, converted from USD with `FxService`, basis `ESTIMATED`, description `"Typical cost level for {country} (rough estimate, not a quote)"`):

| Category | Formula | Used when |
|---|---|---|
| ACCOMMODATION | tier hotel × star mult × type mult × rooms × nights, per city stay | That stay has no recommendation with a price. AI area entries never have one. |
| FOOD | food_pp_day × food weight × (nights+1) | `daily_food_cost_per_person` is null. Hybrid fills that field from the same table, so the tab and the budget agree. |
| ACTIVITIES | activities_pp_day × pace × age weights × (nights+1) | No itinerary item has `estimated_cost`. |
| LOCAL_TRANSPORT | local_transport_pp_day × non-infant riders × (nights+1) | `local_transport_daily_estimate` is null. Hybrid fills it from the table. |
| FLIGHTS | `max(150, 0.09 × distance_km × 2)` USD × cabin mult (A2.5.5) × paying travellers | No priced option exists, `route_facts.distance_km` is known, and `BUDGET_FLIGHT_DISTANCE_ESTIMATE=true` (default). Description: "Distance-based rough estimate; no price found". |

- **LLM text never feeds any budget number.**
- **Status rule:**
  - `required = covers ∩ {FLIGHTS, ACCOMMODATION, FOOD, ACTIVITIES, LOCAL_TRANSPORT}`.
  - `not_estimated = [c for c in required if no line exists in the target currency]`.
  - If `not_estimated` is non-empty, `status = OVER` when `total_in_scope > budget_total` (already over even when incomplete). Otherwise `status = INCOMPLETE`. **Never `UNDER` or `WITHIN` while a required category is missing.**
  - Add the `MEDIUM` warning `BUDGET_INCOMPLETE`: "Some costs could not be estimated: {categories}. The total is lower than the real cost."
  - The existing currency-mix rule (`status=None`) still applies first.
- **Contract 1.2:**
  - Add `INCOMPLETE` to `BudgetStatus`.
  - Add `BudgetSection.not_estimated: BudgetItem[]` (server-only).
  - Add `BudgetLine.estimate_kind: "SECTION"|"COST_TABLE"|"DISTANCE"` (default `SECTION`). The UI shows a "rough" badge for `COST_TABLE`/`DISTANCE`.
  - Insurance (5%) is computed after the table lines, so it reflects the fuller base.

**(c) Visa wrong-country filtering** (new pure function `services/visa_scope.py: scope_of(url, title, dest_iso2, res_iso2) -> MATCH | GENERIC | OTHER_COUNTRY`). It is applied in `hybrid.build_visa_hybrid` after `classify()`, and in `VisaAgent.finalize` for agentic sources and steps. `OTHER_COUNTRY` results are dropped. `MATCH` sorts before `GENERIC`. Only the counts `kept`/`dropped` are logged, never the countries.

Detection, in order (the first rule that applies decides):
1. **Provider patterns:**
   - `visa.vfsglobal.com/{a}/{lang}/{b}/…`: `a` must equal the residence ISO3 and `b`, if present, the destination ISO3. Otherwise OTHER_COUNTRY. If `b` is absent and `a` matches, the result is MATCH.
   - Legacy `www.vfsglobal.com/{Dest}/{Res}/…`: compare English country names (pycountry name or common_name, slug-normalised).
   - `*.tlscontact.com`: the host label carrying a 2-letter code (`fr.`, `visas-fr.`, `de.`) must be the destination ISO2, and path segment 1 (2-letter) must be the residence ISO2.
   - `*.blsinternational.com` / `bls{dest}visa.com`-style hosts: any country token per rule 3 must be in {dest, res}.
2. **Embassy subdomain patterns:**
   - `{cc}.ambafrance.org`, `ambafrance-{cc}.org`, and the same shape for other entries in `by_country` listed under a new yaml key `embassy_subdomain_domains` (start: `ambafrance.org`).
   - `cc` is the country the mission sits in, so it must equal the residence ISO2. Otherwise OTHER_COUNTRY.
   - The bare `ambafrance.org` / `www.` is GENERIC.
3. **Generic token rule:**
   - Tokens come from the host labels, the path segments split on `/-_.`, and the title, lower-cased with accents stripped.
   - Country mentions: ISO3 codes (path or host tokens only) and country names in EN and FR, plus `common_name` (for example "benin", "bénin", "ethiopia", "éthiopie", "united-kingdom", "royaume-uni", "gbr").
   - **2-letter tokens count only in provider or embassy positions** (rules 1-2), because they collide with language codes (`/fr/`, `/en/`).
   - ccTLDs: a host ending in the ccTLD of a third country is OTHER_COUNTRY, except generic-use ccTLDs (`io, co, me, tv, ai, app` are not ccTLD-bound).
   - If any mentioned country is outside {dest, res}, and the residence is not mentioned, the result is OTHER_COUNTRY. If the residence is mentioned, it is MATCH. If no country is mentioned, it is GENERIC (for example `france-visas.gouv.fr/`).
4. Keep the existing allowlist classification as a precondition. Scope filtering only removes results and never adds trust.

Expected outcome for the real run (LB→FR): keep `france-visas.gouv.fr` (GENERIC) and `visa.vfsglobal.com/lbn/…/fra` (MATCH). Drop `bj.ambafrance.org`, `et.ambafrance.org` and `visa.vfsglobal.com/lbn/en/gbr/…`. `lb.ambafrance.org` would be MATCH.

### A2.11.4 Tests to add

**Python**
- `test_probe_llm.py`: the probe criteria evaluated on canned responses. Fail cases: reasoning field present, `<think>` in content, `finish_reason=length`, too many completion tokens, non-JSON. The pass case returns the measured tok/s.
- `test_llm_client.py`: `response_format` is sent per `LLM_JSON_MODE`; `json_object` is used when the server rejects `json_schema` (mock 400), and nothing is sent after a second 400.
- `test_tabs_payload.py`: for each tab, the payload has no URL; no `notes`/`interests`/allergy strings, names, DOB, nationality or refs (seeded sentinel strings must be absent); its size is 300 tokens or less for a 14-night, 4-city trip; `budget_level` thresholds.
- `test_itinerary_ai.py`:
  - A valid output maps with server dates and cities.
  - Day 0, day N_gen+1 and duplicate days are dropped.
  - 60% of days present → rejected. 75% present → accepted, with missing days filled from the rule-based content.
  - Items over the pace cap are trimmed.
  - An item with a URL, price, percentage, phone number or `10:30` is dropped.
  - Over 7,000 chars → rejected.
  - Map links are in the trace and provenance.
  - `estimated_cost` is always null.
  - `local_transport_daily_estimate` comes from the table.
- `test_dining_ai.py`:
  - VEGETARIAN ideas with "duck confit" or "poulet" are dropped; "vegetarian kebab" is kept.
  - VEGAN drops "cheese crêpe".
  - HALAL drops "wine bar".
  - More than 50% violations → tab rejected, with `DINING_RULE_BASED`.
  - A named-restaurant title without a generic noun is dropped (en).
  - Unknown city → dropped.
  - `source=AI_SUGGESTION`, `ai_generated=true`, diet_tags from the request.
  - The allergy tip is appended when `allergies_present`, and allergy text never reaches the prompt.
- `test_hotels_ai.py`: areas map to recommendations with no prices; the Booking and maps links are server-built with the stay dates; at most 3 areas; the budget still uses the table for that stay.
- `test_enrich_order.py` (fake clock + fake LLM):
  - Default order holds.
  - Each step is skipped when `1.3·t ≥ remaining − 75`.
  - Nothing starts after 720 s.
  - Two invalid tab outputs → remaining tabs skipped with `MODEL_UNRELIABLE`, but SYNTH still runs.
  - LLM down → all skipped and `SUCCEEDED`.
  - Each validated tab is written to `job.sections` before the next step; `finalize_after_timeout` mid-phase keeps it.
  - Total fake time for worst-case caps at 25/9 tok/s is ≤ 900 s.
- `test_flight_scoring.py` additions:
  - Unknown stops give penalty −17 and the cap of 55.
  - Confidence is LOW.
  - The real-run fixture picks the known 1-stop.
  - All options unknown → `most_comfortable_id=None` plus `COMFORT_NOT_DETERMINED`.
  - Version `fs-2`.
- `test_budget.py` additions:
  - Table lines for FR/H with 2 adults + 1 child, 7 nights, 4★, 1 room (exact Decimal values, mocked FX).
  - The real run (5000 USD, flights only priced) no longer reads `UNDER`.
  - Unknown country → `INCOMPLETE` with `not_estimated` and `BUDGET_INCOMPLETE`.
  - Already over with missing categories → `OVER`.
  - Distance flight estimate when there are no prices.
  - LLM-written sections never add money.
  - `estimate_kind` is set.
- `test_visa_scope.py`:
  - The real-run URLs give the expected keep/drop result.
  - VFS ISO3 path rules.
  - TLS host and path rules.
  - The `/fr/` language segment is not treated as France.
  - ccTLD rule, with generic ccTLDs exempt.
  - French titles ("Bénin", "Royaume-Uni").
  - Logs carry counts only.
- `test_contracts.py`: the 1.2 example (AI_DRAFT tabs, `ai_generated`, `AI_SUGGESTION`, `INCOMPLETE`, `not_estimated`, `estimate_kind`) validates against `openapi.yaml` and round-trips. The new server-only fields are absent from LLM tool schemas.

**Java**
- `ContractExamplesTest`: deserialize 1.2; unknown fields tolerated.
- `ItineraryTemplateTest`, `FoodTemplateTest`, `HotelsTemplateTest`:
  - The "AI-written, verify" badge and fixed paragraph appear only for `AI_DRAFT`.
  - Per-item "AI suggestion" badges.
  - `<script>` in a title is escaped.
  - Links only through `LinkHelper`.
- `BudgetTemplateTest`: `INCOMPLETE` badge, a list of categories not estimated, a "rough" badge for `COST_TABLE`.
- `MarkdownExporterTest`: `> AI-written, verify.` and `[AI]` markers.

### A2.11.5 Ordered task list

Each task ends with `make test-py` (and `make test-java` for Java tasks) green and `make lint` clean. Contract changes (T25) move `contracts/`, the Pydantic models and the Java records together, as `CLAUDE.md` requires.

| # | Task | Files | Acceptance criteria |
|---|---|---|---|
| T20 | Probe and model ladder | `scripts/probe_llm.py`, `Makefile` (`probe-llm`), `.env.example` (model tags with digests, `LLM_JSON_MODE`, tps seeds 9/25), `scripts/pull-models.sh`, README | Rung 1 (or the first passing rung) passes P1-P3 on the user's machine. README records tok/s and the probe result per tag. `qwen3:4b` is no longer the hybrid default. |
| T21 | Structured output in the client | `llm/client.py`, `agents/runtime.py` (`complete_text(..., json_schema=)`) | Schema mode, then object mode, then off. Tests pass. |
| T22 | Scoring fix `fs-2` | `services/flight_scoring.py`, `config.py`, `services/cache.py` (if scores are cached) | A2.11.3a rules. The real-run fixture picks the 1-stop. |
| T23 | Visa scope filter | new `services/visa_scope.py`, `orchestration/hybrid.py`, `agents/visa.py`, `data/official_domains.yaml` (`embassy_subdomain_domains`) | The real-run URLs filter as specified. No new trust is granted. |
| T24 | Cost tables and budget completeness | new `data/cost_levels.yaml` (+CHECKSUMS), new `services/cost_levels.py`, `services/budget.py`, `orchestration/fallbacks.py` (fill food and transport estimates) | The real run no longer reads UNDER. `INCOMPLETE` status and warning. Exact Decimal tests. |
| T25 | Contract 1.2 | `contracts/openapi.yaml`, `contracts/examples/plan-result.json` (+ malicious variant: `<script>` in an AI itinerary title, `javascript:` in a map link), `models/common.py`, `models/sections.py`, `models/result.py`, `llm/schema.py`, `web/.../contract/PlanResult.java` | Both contract test suites pass. Server-only fields are hidden from tool schemas. |
| T26 | Tab generation | new `orchestration/tabs.py` (payloads, schemas, validators, mappers), `orchestration/enrich.py` (new steps, order, phase cutoff, `MODEL_UNRELIABLE`, warnings), `orchestration/orchestrator.py` (write sections after each step), `config.py` (`ITINERARY_AI_MAX_DAYS`, `LLM_PHASE_CUTOFF_S`, `LLM_ALLOW_NAMED_PLACES`, per-tab caps, `SYNTH_MAX_PROMPT_TOKENS=1200`), new `data/diet_terms.yaml`, new prompts `itinerary_ai.md`, `dining_ai.md`, `hotels_ai.md` | All the A2.11.4 Python tab tests pass. With the LLM down, the output is identical to today plus `*_RULE_BASED` warnings. |
| T27 | Web UI labelling | `templates/plan/itinerary.html`, `food.html`, `hotels.html`, `budget.html`, the matching view classes, `export/MarkdownExporter.java`, CSS | Java template tests pass. No inline JS. Mobile layout checked. |
| T28 | Docs | `README.md` (model ladder, probe, honest limits of AI tabs), `SECURITY.md` (rows below), `CLAUDE.md` status | Docs match the behaviour. |
| T29 | End-to-end in Docker | none (manual) | `make up`; an LB→FR, 2+1 travellers, VEGETARIAN, 7-night job gives the following: `SUCCEEDED` in ≤ 10 min; SYNTH and FLIGHTS_SUMMARY valid; an itinerary with 8 dated days; at least 3 vegetarian food ideas, none violating; area suggestions; all three tabs badged "AI-written, verify"; budget not UNDER, or `INCOMPLETE` with reasons; visa sources free of other-country pages; no prompt or output text in the logs. |

**Security notes for `SECURITY.md`:**
- **MEDIUM:** made-up places or restaurants. Mitigations: no names for dining and hotels by default, the "AI-written, verify" label, and no prices taken from the LLM.
- **MEDIUM:** diet-unsafe suggestions. Mitigations: the deny-list check, rejecting the tab at more than 50% violations, a fixed allergy tip, and allergy text never sent to the model.
- **LOW:** prompt injection. There is no free text from the user, no fetched page text and no search snippets in the prompts, and output is cleaned and rendered with `th:text`.
- **LOW:** the cost table can be stale. It is labelled "rough" and covered by `CHECKSUMS`.

### A2.11.6 Decisions needing user approval (architecture or security only)
1. **Contract bump to 1.2:** `ContentOrigin`, `content_origin`, `ai_generated`, `PlaceSource.AI_SUGGESTION`, `BudgetStatus.INCOMPLETE`, `not_estimated` and `estimate_kind`, all additive.
2. **Default model change** to `qwen3:4b-instruct-2507-q4_K_M` with the ladder above. If a tag is missing from the Ollama library, importing a GGUF from Hugging Face is a new model supply-chain source. It needs a pinned SHA-256 and explicit approval per file.
3. **Grammar-constrained JSON** (`response_format` json_schema) through Ollama: a new client behaviour on the existing internal channel. No new egress.
4. **Named places stay off** (`LLM_ALLOW_NAMED_PLACES=false`). Dining gives generic ideas and hotels give areas. Turning it on would show unverified, possibly invented business names.
5. **Accessibility flags are not sent to the model** (health-related data). The cost is itineraries that ignore step-free needs. The alternative is sending only booleans, never `accessibility.notes`.
6. **Deterministic cost table and distance-based flight estimate in the budget:** new curated data, shown as "rough". Status is `INCOMPLETE` instead of `UNDER` when categories are missing.
