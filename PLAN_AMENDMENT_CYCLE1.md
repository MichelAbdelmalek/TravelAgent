# PLAN amendment A7: cycle 1 fixes and the lean plan

**Precedence:** overrides `PLAN.md` and A1 to A6 where they conflict. The input is `CYCLE_REVIEW_1.md` (cited as R1..R10). Hard rules from `CLAUDE.md` / `SECURITY.md` and the A6.D decisions stay as they are: HMAC, SSRF guard (`services/netguard.py`, `tools/web.py`), official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, no PII in logs or queries, no passport numbers, secrets from env only, only `web` published on 127.0.0.1, `contracts/` is the single source of truth. Fetch sources are limited to official government pages, airline official sites, OSM Nominatim/Overpass, restaurants' own sites, and press found by search. No Wikipedia, no Wikivoyage, review sites never fetched, no bot-detection bypass. Open questions are marked **[ASK]** and collected in A7.12.

## A7.D User decisions (2026-12-02)

- Scope: R1 to R5 (R4 parts a and b only; 4c dated events is deferred), plus R6, R7 (the phrase fix only; OSM-first candidates are deferred), R8 and R10. R9 is deferred.
- Budget: **the whole lean plan now.** When the budget does not fit, show (a) the plan as written with an honest "does not fit, here is why" (correct sign, uncapped share of budget, realistic minimum) and (b) a rebuilt **lean variant** of the whole trip that fits as closely as it can. The lean variant is mostly deterministic, may add at most 1 optional LLM call, never changes the user's dates (a shorter trip is a labelled suggestion only), and has its own budget table.
- Contract 1.4 → **1.5**, additive only, server-only where the model must not write the field.

## A7.0 Code facts this plan relies on (checked 2026-12-02)

1. `BudgetCalculator.compute` (`services/budget.py`) picks the tier with `cl.tier_for(...)`, which returns MID when no stars are set. `tabs.budget_level()` computes LOW/MID/HIGH separately (R1).
2. **Budget runs before enrichment.** `orchestrator._run_deterministic_first` calls `_budget()` on the L0 (rule-based) sections and then `Enricher.run(...)`, which replaces ITINERARY, DINING and HOTELS with the AI tabs. The shown itinerary and the budget's activity line can disagree. The lean variant must trim the itinerary the user actually sees, so the budget is refreshed after the tab steps (T11).
3. SYNTH receives `budget.status/total_in_scope/difference` (`synthesizer.py:154,280`), and the default step order runs SYNTH before HOTELS.
4. Progress bars take their width from `data-pct` through `static/js/plan.js`, which clamps the value to 0..100. That keeps the CSP intact, so no inline style is needed.
5. `/healthz` exists and is unauthenticated (`api/routes.py:91`). The passport-index CSV is not shipped: its approval is still pending (A6.0-1).
6. `OsmState` (pacer + breaker) in `tools/place_verify.py` is shared and reusable for the R4 Overpass query.

## A7.1 R1: one budget tier and a hostel bed rate

- New pure module `services/budget_tier.py`. It holds `budget_level(req, brief, usd_per_unit, hotel_night_usd)` (moved out of `tabs.py`; `tabs.budget_level` becomes a thin re-export) and `resolve_tier(req, brief, usd_per_unit) -> (Tier, TierReason)`.
  - Precedence: stars given → `tier_for` (reason STARS). Otherwise hostel-only types → BUDGET (reason HOSTEL_ONLY). Otherwise `budget_level` LOW/MID/HIGH → BUDGET/MID/HIGH (reason BUDGET_LEVEL). With no FX → MID (reason DEFAULT).
  - `BudgetCalculator.compute` gets `usd_per_unit` from `self.fx.rate(target, "USD")` and uses `resolve_tier`. `Enricher` uses the same function, so a single code path decides the tier for both.
- `data/cost_levels.yaml` gets new additive keys per country, each optional, sourced and rounded, with CHECKSUMS regenerated:
  - `hostel_bed_night: {budget: N}`: one dorm bed.
  - `food_pp_day_cheap: {budget: N}`: supermarket, bakery and street food.
  - `peak_months: [4, 7, 8]`: the season flag for the flight floor.
  - `CostRates` gains `hostel_bed_night | None`, `food_pp_day_cheap | None` and `peak_months: tuple[int, ...]`.
  - A missing key means the existing values are used. Nothing is invented.
- Accommodation at BUDGET tier with 1 to 2 adults and no children, or with hostel-only types: per stop `min(beds × hostel_bed_night, rooms × hotel_room_night.budget)`. The line description states the unit: "dorm bed, 7 nights × 1 bed (rough planning figure)". `BudgetLine.tier` and `unit_note` are set.
- AC (`test_budget_tier.py`, extend `test_budget.py`):
  - The R1 brief (1 adult, USD 500, NL, 7 nights) gets tier BUDGET with reason BUDGET_LEVEL, and the accommodation line uses the bed rate.
  - `min_stars=4` gives HIGH.
  - A parametrised test asserts `tabs.budget_level` and `resolve_tier` agree on every LOW/MID/HIGH case.
  - With the table missing, the behaviour matches today.

## A7.2 The lean plan (core of this cycle)

**Trigger.** Built when `LEAN_PLAN_ENABLED=true` and the in-scope status is OVER (`LEAN_PLAN_TRIGGER=OVER`; `OVER_OR_WITHIN` also builds it when the ratio is above 0.9). It is never built for INCOMPLETE without OVER, or for mixed currency.

**One calculator, two profiles.** `BudgetCalculator.compute(..., profile=CostProfile.AS_PLANNED | LEAN, itinerary_override=None, flight_override=None)` reuses the existing `add()`, FX, scope and status logic, so the lean table is computed exactly like the main one. LEAN differs per line:

| Line | LEAN rule (deterministic) |
|---|---|
| Flights | `pick_cheapest_option(flights)`: the cheapest option by the shared `flight_figure` (A7.3f). If only ROUTE_MINIMUM evidence exists: `max(route p75, distance estimate × season)` with season = `LEAN_PEAK_FACTOR` (default 1.15) when the travel month is in `peak_months`, else 1.0. Description: "Cheapest option found (OPTION_ID), {stops/carrier or 'carrier not stated'}". |
| Accommodation | Always the A7.1 bed/budget-room rule at BUDGET tier. A hotel recommendation is used only when it is `type ∈ {HOSTEL, GUEST_HOUSE}` and priced lower than the table. |
| Food | `food_pp_day_cheap` if present, else `food_pp_day.budget`, × food weight × days. The dining section's own daily figure is ignored, because it reflects the planned level. |
| Activities | The sum of `estimated_cost` over the **trimmed** itinerary items × payers. Kept items with no cost count at `activities_pp_day.budget` each. With no itinerary: `activities_pp_day.budget × LEAN_ACTIVITY_FACTOR` (0.5). |
| Local transport | `local_transport_pp_day.budget`. Each day-trip day adds the optional `day_trip_transport_pp` table key; when that key is missing, the line says "day-trip transport not included". |
| Visa, insurance, connectivity | Same rules as the plan, so they stay out of the total when they are out of scope. Insurance is 5% of the lean base. |

**Itinerary trim** (new pure `services/lean_plan.py: trim_itinerary(itinerary, interest_tags, settings)`). The input is the final itinerary section, AI or rule-based. Dates, day count and cities never change.
1. Classify each item: FREE (`estimated_cost.amount == 0`), PAID (> 0), or UNPRICED (None, counted as paid for the cap).
2. Per day keep every FREE item, up to `items_per_day` for the pace. Then keep at most `LEAN_MAX_PAID_PER_DAY` (default 1) PAID/UNPRICED items, ranked by interest-tag match (A7.5), then `verification.status == VERIFIED`, then lower cost, then original order.
3. Geography: an item with `day_trip=true` (A7.5) makes its day a day-trip day. That day keeps only the items within `LEAN_CLUSTER_KM` (default 10) of the day-trip place, plus FREE items without coordinates. A trip has at most `LEAN_MAX_DAYTRIP_DAYS` (default 2) day-trip days, chosen by interest match. ARRIVAL and DEPARTURE days drop day trips.
4. A day left empty gets one generic item, "Free time: walk and explore {city} (no paid entries)". It has no place name and is labelled rule-based. No place is ever invented.
5. Output: `LeanDay{day_number, date, city, kind, items: [LeanItem{source_item_id, title, time_of_day, place_name, estimated_cost, day_trip, distance_km}] ≤ 5, dropped_item_ids}`. Items keep their source verification labels, because the web resolves them by `source_item_id`.

**Shorter-trip suggestion** (only when the lean variant is still OVER):
- `per_night = bed + food + local transport + mean kept activities per day`, all at lean rates.
- `cut = ceil(gap / per_night)`. It is offered only if `nights - cut ≥ max(LEAN_MIN_NIGHTS (2), ceil(nights / 2))`.
- Output: `ShorterTrip{nights_cut, new_nights, suggested_end_date = end - cut, total_in_scope, fits}`, with the fixed note "A suggestion only: your dates are unchanged. The flight price for a different return date was not checked."

**Honest statements** (server-built strings; the Java side only renders them):
- `fit_explanation` (on the main section): "Your budget of {B} covers {P}% of this plan as written ({T}). The biggest costs are {cat1} ({x}%) and {cat2} ({y}%)." The share is uncapped.
- `minimum_estimate` (R1) **equals the lean `total_in_scope`**, so the page shows one realistic-minimum number. `minimum_note`: "Realistic minimum for these dates, at the cheapest sensible level (rough planning figures)."
- `true_minimum_statement`: set when the lean variant is still OVER. "Even the lean version costs about {L} ({p}% of your budget). For these dates plan on at least {L}, or {shorter-trip sentence | raise the budget}."
- `trade_offs` (≤ 8, codes plus text plus an optional saving vs the plan):
  - HOSTEL_BED: "Dorm bed instead of a hotel room (saves about {x})."
  - CHEAPEST_FLIGHT: "Cheapest flight option instead of {best value}: {stops/longer}."
  - ACTIVITIES_DROPPED: "{n} paid activities dropped: {titles ≤ 3}…"
  - CHEAP_FOOD: "Supermarkets, bakeries and street food."
  - DAY_TRIPS_LIMITED, NO_CHANGE_DATES, TRANSPORT_EXCLUDED.

**Optional LLM text** (≤ 1 call). New Enricher step `LEAN_TEXT`, appended **last** to the default `LLM_ENRICH_STEPS`. It runs only if a lean plan exists and `DeadlineScheduler.decide(prompt, LEAN_TEXT_MAX_TOKENS=90)` says run.
- Prompt: `agents/prompts/lean_text.md`. The payload holds the formatted totals, shares, trade-off codes, city and country names, and nothing else (no names, no free text).
- Output: one paragraph of ≤ 400 chars.
- Validator: every number in the text must appear in the payload's formatted numbers, no URLs, no markup, `clean_llm_text`. Any failure drops the text.
- The deterministic `fit_explanation` / `true_minimum_statement` always render. `intro_text` is additional and marked `ai_generated=true`.

**Overview.** The deterministic highlights gain one line, "Lean version: about {L} ({fits | still over by X})".

## A7.3 R2: flight price evidence

All of this lives in `tools/flight_research.py` unless noted.
- (a) `_page_supports()` requires the travel month name (English plus the `month_names` already used) **with** the year, or an explicit ISO/numeric date in the trip month. Without one the observation gets `PriceObservation.date_evidence=ROUTE_MINIMUM` (new enum `DateEvidence{DATED, ROUTE_MINIMUM}`, server-only). The bare `"from"` test is removed.
- (b) `_text_mentions_route()` gets a direction check. Reject when the destination city or IATA code comes before the origin in an "X to Y" / "X–Y" / "X → Y" pattern in the title or snippet, unless the observation is round-trip and both directions appear.
- (c) Reject `(?i)next month|this week|this weekend|tomorrow|today only` when the trip month is more than 45 days away.
- (d) `_price_stats` uses DATED observations only. With none, it uses ROUTE_MINIMUM for `price_low` only and sets `FlightOption.price_basis=ESTIMATED_RANGE`. The budget figure becomes `max(route p75, distance estimate × season)` (A7.2 rule), and the line description says so.
- (e) New `FlightOption.price_max_seen` holds the largest non-outlier DATED amount. The UI label for `price_high` becomes "typical upper (75th pct)".
- (f) New server-only `FlightOption.price_figure: Money` is set once in `flight_research`, and `services/budget.flight_figure()` returns it first. `agents/flights.py _deterministic_summary`, `orchestration/fallbacks.py` highlights and the budget all read `flight_figure()`.
- `airlines.yaml` HV is handled in A7.9.
- AC (`test_flight_research.py`, new hand-written fixtures modelled on R2 evidence):
  - "$138 Flights from Amsterdam (AMS) to Cairo (CAI)" is rejected for CAI→AMS.
  - "return fares start from £210 next month" is rejected (trip more than 45 days away).
  - "$100 … Skyscanner" with no date becomes ROUTE_MINIMUM.
  - Only ROUTE_MINIMUM evidence → the budget line is at least the distance floor.
  - Overview text, card and budget line show the same figure.
  - Hypothesis property: `price_max_seen ≥` every non-outlier DATED amount.
  - Update the existing tests that encoded the old `"from"` behaviour; list them in the PR.

## A7.4 R3: budget and visa rendering bugs

- Python `services/budget.py`: the OVER branch's `diff = (cf[0]-kf[0]) * scale` becomes `flight_delta`. The section gains a server-computed `share_of_budget_pct` (uncapped integer, HALF_UP).
- Python `services/visa_checklist.py:771`: `typical_days_min = days`, `typical_days_max = days_extended or days`.
- Java:
  - `budget.html`: "Over budget by" prints `fmt.moneyAbs(b.difference())`.
  - The percentage label uses `b.shareOfBudgetPct()`, falling back to the new `Fmt.percentUncapped`. The bar keeps the capped `fmt.percent`.
  - `visa.html:202` guards null min/max ("up to 45 days" / "15 to 45 days").
- AC:
  - `BudgetTemplateTest`: OVER renders "Over budget by USD 1,754.14" and "451%".
  - `VisaTemplateTest`: "15 to 45 days".
  - Python: best value ≠ cheapest and OVER keeps `difference == budget_total - total_in_scope`.
- The `visa_lead` change is covered in A7.7.

## A7.5 R4 (a, b): interests to tags, nearby day trips, no repeats

- New `data/interest_tags.yaml` (CHECKSUMS) holds a closed vocabulary. Each tag has `keywords` (lowercase, multi-language lists) and `osm` selectors, for example `flowers_gardens: {keywords: [tulip, tulips, flowers, garden, bulb, tulipe, tulpen], osm: ["leisure=garden", "tourism=attraction][\"attraction\"=\"garden\""]}`, plus `nature`, `beaches`, `hiking`, `museums`, `history`, `markets`, `nightlife`, `food`.
- New pure `services/interest_tags.py: map_interests(texts, styles) -> list[tag]`. It does case- and diacritic-folded whole-word matching. The raw text never leaves this function.
- New `tools/nearby_candidates.py`. Per stay city: one Overpass query `nwr[<selector>]["name"](around:R,lat,lon);out tags center 40;` with `R = NEARBY_RADIUS_KM`.
  - lat/lon come from the city's Nominatim result through the place_verify cache. The query uses the shared `OsmState` pacer and breaker, the existing JSON fetch path, and `FetchPolicy` allowlist of the configured OSM hosts only.
  - Rank by tag completeness (`website`, `opening_hours`, `wikidata` presence only; the wikidata id is never fetched), then by distance. Keep ≤ `NEARBY_MAX_CANDIDATES` (8) with `distance_km`.
  - Cache per (city, tags) for `PLACE_VERIFY_CACHE_TTL`. Runs before the ITINERARY step inside `NEARBY_DEADLINE_S` (15) and only if `sched.budget_s() > MIN_PLACE_BUDGET_S`. Log `nearby outcome=<enum> n=<count> ms=<n>` with no names.
- `tabs.itinerary_plan`/`payload` and `itinerary_chunk_payload`:
  - Send `interest_tags` and `nearby_candidates: [{n, name, kind, distance_km}]`.
  - Send `earlier_places` (names used on earlier chunks).
  - Prompts `itinerary_ai.md` and `itinerary_chunk_ai.md`: "a sight in the listed city **or** one of nearby_candidates (a day trip; use its exact name)".
- `parse_itinerary_days`:
  - An item whose place matches a candidate by exact or normalised name gets `day_trip=true`, `distance_km` and `verification=VERIFIED` (OSM, by construction).
  - Repeats of the same normalised place on FULL days are dropped. One FULL day may repeat an ARRIVAL or DEPARTURE place.
  - The L0 rule-based itinerary puts the top candidate on the first FULL day when tags match, so deterministic mode benefits too.
- New server-only `ItineraryItem.day_trip: bool = false`, `distance_km: int | None`, and `ItinerarySection.interest_tags: [string] ≤ 8`.
- AC (`test_interest_tags.py`, `test_nearby_candidates.py`, extend `test_tabs_itinerary.py`, `test_tabs_payload.py`):
  - styles NATURE + interest "tulips" → `flowers_gardens`, `nature`.
  - A fixture Overpass JSON gives ≥ 1 item outside the city with `day_trip=true`.
  - No duplicate place on FULL days.
  - Every FULL day has ≥ 2 items at BALANCED pace (rule-based fill).
  - The raw interest string never appears in any LLM payload or outgoing URL (extend `test_logging_redaction.py`).
  - Overpass 429 or breaker open → no candidates, and the job behaves as today.

## A7.6 R5: channel and form from the fetched official page

- New pure `services/channel_extract.py: extract(text, url, residence_iso2) -> ChannelHit | None`.
  - Inputs: text already fetched from GOVERNMENT, in-scope pages (by `_live_research` / `entry_research`). No new fetch.
  - Provider patterns are compiled from `visa_centres.yaml` provider families: VFS Global, TLScontact, BLS International.
  - The residence country name (pycountry plus aliases) must appear within ±300 chars of the provider mention.
  - The application-form URL is taken from `href`s on the same page whose host is in `official.by_country[dest]` (or EU official) and whose anchor or path matches `(?i)form|apply|application|aanvraag|formulaire`.
  - A verbatim quote of ≤ 240 chars is kept. Two different providers → `channel=UNKNOWN`, with both as candidates.
- `hybrid.py`: a hit sets `VisaApplication.channel`, the new `channel_origin=OFFICIAL_PAGE`, `channel_quote`, `channel_checked_on`, and `application_form_link`, with confidence MEDIUM and `channel_confirmed` still False. `_centre_search` drops the `site:` searches for the other provider families. Provider sites are never fetched. A curated entry always wins.
- AC (`test_channel_extract.py`, a hand-written fixture paraphrasing the Egypt page):
  - The fixture gives VFS_GLOBAL with origin OFFICIAL_PAGE, a quote that is a substring of the text, and a form link on `mfaservices.nl`.
  - No TLS or BLS steps appear.
  - Two providers give UNKNOWN with 2 candidates.
  - A provider named next to another country gives no hit.

## A7.7 R6: destination-correct visa facts, funds, insurance, one timeline

- (a) Loader rule in `services/visa_checklist.py`: for core rule-set items (`schengen.*`), drop any source whose host is a country-specific official domain (`official.by_country`) of a country ≠ destination. If no source is left, cite the EC/EUR-Lex source in the item. Data task: move the "(France: …)" wording from `schengen.form` into `fr.form`, and replace the `france-visas.gouv.fr` / `lb.diplomatie.gouv.fr` citations on core items and in `visa_guidance.yaml`.
- (b) New generic fact schema `funds_daily` in `visa_kb.yaml`: `{amount, currency, per: PERSON_DAY, source, last_checked}` per destination. It is read into the new server-only `FundsCheck.daily_rule` and compared with `user budget / persons / days`. When absent, the existing fallback text stays. Curating the values is a data task (official sources only).
- (c) Draft facts (`insurance_min`) render with the amber "Draft, awaiting review" badge instead of being hidden (`VisaView`).
- (d) New `services/visa_deadlines.py: compute(start, decision_days, extended_days, today, settings)`:
  - `submit_by = start - (extended or decision) - 7`
  - `book_by = submit_by - VISA_APPOINTMENT_LEAD_DAYS` (21)
  - `insurance_by = book_by`
  - Both `visa_checklist` (replacing `APPOINTMENT_MARGIN_DAYS=60`) and `postprocess.visa_lead` read it. The "latest legal date" line stays separate and is labelled.
- AC:
  - NL trip: no `france-visas` or `lb.diplomatie` URL anywhere unless the destination is FR.
  - Exactly one appointment item in the timeline, and insurance ≤ appointment.
  - R6 brief: submit_by 2027-02-19 and book_by 2027-01-29.
  - insurance_min is visible with the Draft badge.
  - Funds rule renders when the data is present, and the fallback text when it is absent.

## A7.8 R7 phrase fix and R8 label hygiene

- R7:
  - Remove the "I am vegetarian" example from `agents/prompts/dining_ai.md:13`.
  - In `tabs.validate_dining`: drop a phrase when `normalise(phrase) == normalise(translation)` or when it names a diet not in the user's tags. Send no diet phrases when the diet list is empty.
- R8:
  - (1) `enrich.py`: replace the global `_place_unavailable` with per-section flags. The notice reads "Places for {food ideas | the day plan | stays} could not be checked…" and is added only when **none** of that section's places were checked.
  - (2) The `visa.html:293` copy is conditional on `any source was read live` (Java).
  - (3) Replace "route strategy" with "carrier not stated" (`agents/flights.py:387`, `fallbacks.py:378`).
  - (4) `visa_explain.py`: replace any sent doc id (`[a-z]+\.[a-z_]+`) in the summary with its document name, or reject the text.
  - (5) a/an by first letter (`visa_checklist.py:1061`).
  - (6) Java `PlanViewSupport`: group warnings by tab and de-duplicate them by code.
- AC:
  - Snapshot of an EG→NL fixture plan: no "route strategy", and no doc-id pattern in AI text.
  - No OSM-unavailable notice when any itinerary place was checked.
  - Each code appears once per tab.
  - No "vegetarian" phrase with an empty diet list.

## A7.9 R10: carriers and entry-table health

- Data: audit `airlines.yaml` and add the missing major carriers with official domains, each verified on the carrier's own site: HV Transavia (transavia.com), U2, FR, W6, PC, J9, G9 and similar. Keep TO (Transavia France). Regenerate CHECKSUMS.
- `/healthz` returns `{"status": "ok", "entry_table": "ok" | "missing"}`. A startup log `entry_table_missing` is emitted at WARNING once. `make up` prints a warning (Makefile `up` target greps `/healthz` after start). It does **not** fail, because the dataset is not approved (A7.12-1).
- AC:
  - A fixture snippet "Transavia" maps to HV with transavia.com.
  - The `/healthz` test covers both states.

## A7.10 Contract 1.5 (additive; `contracts/openapi.yaml` `info.version: "1.5"`, `PlanResult.contract_version` default "1.5", new `contracts/examples/plan_result_1_5.json` with an OVER budget plus a lean plan)

All new fields are server-only (`json_schema_extra=SERVER_ONLY`) and never appear in LLM tool schemas.
- Enums: `CostTier{BUDGET, MID, HIGH}`, `TierReason{STARS, HOSTEL_ONLY, BUDGET_LEVEL, DEFAULT}`, `DateEvidence{DATED, ROUTE_MINIMUM}`, `ChannelOrigin{CURATED, OFFICIAL_PAGE, SEARCH}`, `LeanTradeOffCode{HOSTEL_BED, CHEAPEST_FLIGHT, ACTIVITIES_DROPPED, CHEAP_FOOD, DAY_TRIPS_LIMITED, NO_CHANGE_DATES, TRANSPORT_EXCLUDED}`.
- `BudgetLine` += `tier: CostTier|null`, `unit_note: Short|null`.
- `BudgetSection` += `cost_tier`, `tier_reason`, `share_of_budget_pct: int|null` (≥ 0, uncapped), `fit_explanation: Txt|null`, `minimum_estimate: Money|null`, `minimum_note: Short|null`, `lean_plan: LeanPlan|null`.
- `LeanPlan` fields:
  - `status`, `fits: bool`, `lines: [BudgetLine]`, `total_estimated`, `total_in_scope`, `difference` (signed, budget − total), `share_of_budget_pct`
  - `flight_option_id|null`
  - `trade_offs: [{code, text ≤ 200, saving: Money|null}] ≤ 8`
  - `days: [LeanDay] ≤ 30`
  - `shorter_trip: {nights_cut, new_nights, suggested_end_date, total_in_scope, fits, note}|null`
  - `true_minimum_statement: Txt|null`, `intro_text: Txt|null`, `intro_ai_generated: bool`, `notes: [Short] ≤ 4`
- Other sections:
  - `PriceObservation` += `date_evidence`.
  - `FlightOption` += `price_max_seen`, `price_figure`.
  - `ItineraryItem` += `day_trip`, `distance_km`.
  - `ItinerarySection` += `interest_tags`.
  - `VisaApplication` += `channel_origin`, `channel_quote ≤ 240`, `channel_checked_on`.
  - `FundsCheck` += `daily_rule: {amount: Money, per, source: Source, last_checked}|null`.
- Pydantic: `models/common.py`, `models/sections.py`, `models/result.py`. Java: nested records in `web/.../contract/PlanResult.java`, with enums as `String` and everything nullable. Old 1.4 and 1.3 examples must still parse.

## A7.11 Config (in `config.py` as a bounded Field; mirrored in `docker-compose.yml` `agent.environment` as `${VAR:-default}` and in `.env.example` with a comment)

| Variable | Default | Bounds |
|---|---|---|
| `LEAN_PLAN_ENABLED` | true | |
| `LEAN_PLAN_TRIGGER` | OVER | OVER \| OVER_OR_WITHIN |
| `LEAN_MAX_PAID_PER_DAY` | 1 | 0-3 |
| `LEAN_MAX_DAYTRIP_DAYS` | 2 | 0-5 |
| `LEAN_CLUSTER_KM` | 10 | 2-50 |
| `LEAN_MIN_NIGHTS` | 2 | 1-7 |
| `LEAN_ACTIVITY_FACTOR` | 0.5 | 0-1 |
| `LEAN_PEAK_FACTOR` | 1.15 | 1.0-1.6 |
| `LEAN_TEXT_MAX_TOKENS` | 90 | 40-160 |
| `NEARBY_CANDIDATES_ENABLED` | true | |
| `NEARBY_RADIUS_KM` | 40 | 5-80 |
| `NEARBY_MAX_CANDIDATES` | 8 | 0-12 |
| `NEARBY_DEADLINE_S` | 15 | 3-40 |
| `VISA_APPOINTMENT_LEAD_DAYS` | 21 | 0-90 |
| `FLIGHT_STALE_PHRASE_DAYS` | 45 | 7-120 |

`LLM_ENRICH_STEPS` default gains `,LEAN_TEXT` at the end, and the compose and .env defaults change with it. `NEARBY_*` is effective only when `PLACE_VERIFY_ENABLED=true` (the same OSM approval). Startup validation reuses the place_verify host checks.

## A7.12 Decisions still needing the user **[ASK]**

1. **Entry-type dataset.** Shipping the passport-index CSV still needs licence approval (A6.0-1). Until then R10 only reports `entry_table: missing`. Approve shipping it, or keep it as is?
2. **Table values.** `hostel_bed_night`, `food_pp_day_cheap`, `peak_months` and `day_trip_transport_pp` need curated, sourced numbers per country. They are rough planning figures, but too-low values under-warn. Who curates them, and is "one source plus a `last_checked` per country row" enough?
3. **Step order.** Should SYNTH move after HOTELS in the default `LLM_ENRICH_STEPS`? That makes the AI overview see final budget numbers. T11 includes a safety check, so this is optional.
4. **Lean trigger.** OVER only (default), or also WITHIN above 90% of the budget?
5. **Hostel names.** The lean plan names no specific hostel (deferred R7 OSM candidates). Is it acceptable that the lean stays line reads "dorm bed, from the cost table" plus the existing hostel search deep links?

## A7.13 Ordered tasks

**P** means the task can run in parallel within its wave; **S** means serialized. Maven work (`./mvnw` / `make test-java`) is always serialized, one Java task at a time. Every Python task ends with `pytest -q` for its files plus `ruff` and `mypy` on the files it touched. Tests are offline, with hand-written fixtures only (never copied pages).

**Wave 0 (S)**
- **T1 Contract 1.5** (A7.10). Files: `contracts/openapi.yaml`, `contracts/examples/plan_result_1_5.json`, `agent/app/models/{common,sections,result}.py`, `web/.../contract/PlanResult.java`.
  - AC: new `test_contract_15.py` (the example validates, 1.4 and 1.3 parse, the server-only fields are absent from LLM tool schemas); `ContractExamplesTest` gets a 1.5 case. Run `make test-py` and `make test-java`.

**Wave 1 (P, Python, after T1; disjoint files)**
- **T2 Data** (one agent, because it owns `data/CHECKSUMS`; it needs web access for sourcing). Files: `cost_levels.yaml` (new keys, A7.1/A7.2), `interest_tags.yaml` (new), `airlines.yaml` (A7.9), `visa_kb.yaml` + `visa_guidance.yaml` (A7.7 a/b sources, `funds_daily`, the `fr.form` wording), then regenerate CHECKSUMS.
  - AC: `test_cost_levels.py`, `test_visa_kb_data.py` and `test_flight_data.py` are green, and every new row has a source and `last_checked`. No Wikipedia, Wikivoyage or review-site sources. Official pages only for visa data.
- **T3 Config** (A7.11): `config.py`, `docker-compose.yml`, `.env.example`.
  - AC: `test_research_config.py` is extended with bounds and the default step list includes LEAN_TEXT, and a compose/env parity test passes.
- **T4 Budget core** (A7.1, A7.4 Python part): new `services/budget_tier.py`, `services/cost_levels.py` (`CostRates` fields), `services/budget.py` (tier, bed rate, `flight_delta`, `share_of_budget_pct`, `fit_explanation`, `flight_figure` reads `price_figure` first), and the `tabs.budget_level` re-export only.
  - AC: A7.1 and A7.4 tests.
- **T5 Flight evidence** (A7.3 a-f, but not `budget.py`): `tools/flight_research.py`, `agents/flights.py`, the `orchestration/fallbacks.py` highlight figure plus "carrier not stated".
  - AC: A7.3 tests.
- **T6 Channel extraction** (A7.6): new `services/channel_extract.py`, `orchestration/hybrid.py`, `services/visa_centres.py`.
  - AC: A7.6 tests, and `test_hybrid_centre`/`test_visa_centres` stay green.
- **T7 Visa facts and deadlines** (A7.7 a, c-data, d; A7.4 `typical_days`; A7.8-5 a/an): `services/visa_checklist.py`, new `services/visa_deadlines.py`, `orchestration/postprocess.py`.
  - AC: A7.7 tests, `test_visa_checklist.py` extended.
- **T8 Entry-table health** (A7.9): `api/routes.py`, `services/passport_index.py`, `main.py` startup log, `Makefile`.
  - AC: `/healthz` tests.

**Wave 2 (P, after the Wave 1 tasks they depend on)**
- **T9 Itinerary grounding** (A7.5; needs T2, T3): new `services/interest_tags.py`, new `tools/nearby_candidates.py`, `orchestration/tabs.py` (payloads, `parse_itinerary_days`, the L0 fill), `agents/prompts/itinerary_ai.md`, `itinerary_chunk_ai.md`, plus the Enricher call before ITINERARY.
  - AC: A7.5 tests and the PII test.
- **T10 Lean planner** (A7.2 without wiring; needs T4, T5): new `services/lean_plan.py` (trim, shorter trip, statements, trade-offs) and `services/budget.py` (`CostProfile.LEAN`, `itinerary_override`, `pick_cheapest_option`).
  - AC: new `test_lean_plan.py`:
    - R1 fixture (1 adult, USD 500, NL, 7 nights, dated flight p75 ≈ USD 420): lean status OVER, `minimum_estimate == lean.total_in_scope` and within USD 750 to 1,100 with the T2 test table, a bed-rate accommodation line, and a `true_minimum_statement` present. `shorter_trip` is None or labelled, and the dates are unchanged.
    - A within-budget brief gives no lean plan.
    - Trim keeps FREE items, caps PAID at 1 per day, keeps no day-trip items on ARRIVAL/DEPARTURE days, drops city items from day-trip days, and never introduces a place name absent from the input.
    - Deterministic: the same input gives byte-identical JSON.
    - Missing table keys fall back without invented numbers.
    - Mixed currency gives no lean plan.

**Wave 3 (S, Python, shared orchestration files, in this order)**
- **T11 Hygiene and phrases** (A7.8 1, 3-4; R7): `orchestration/enrich.py` per-section flags, `visa_explain.py`, `tabs.validate_dining`, `agents/prompts/dining_ai.md`.
  - AC: the A7.8 Python tests.
- **T12 Wiring** (after T9, T10, T11): `orchestration/orchestrator.py` and `orchestration/enrich.py`:
  - (a) The Enricher gets a `refresh_budget` callback that recomputes AS_PLANNED and LEAN (no network beyond the cached FX) after each validated ITINERARY, DINING or HOTELS publish.
  - (b) `_visa_budget_info` and `assemble` use the final budget.
  - (c) New step `LEAN_TEXT` plus `agents/prompts/lean_text.md` plus its validator, gated by the scheduler and added to `KNOWN_STEPS`.
  - (d) SYNTH consistency: if the final status or the rounded `total_in_scope` differs from the values SYNTH saw, and the AI overview contains a money figure not in the final budget, fall back to the rule-based overview (existing `OVERVIEW_RULE_BASED`).
  - (e) Add the lean line to the deterministic highlights.
  - AC: extend `test_orchestrator_hybrid.py` and `test_enrich_tabs.py`:
    - With the LLM off, the lean plan is present and equals the T10 output.
    - With the LLM on and the scheduler saying no, there is no `intro_text` and the lean plan is still present.
    - The budget activity line matches the published AI itinerary.
    - LEAN_TEXT with a number not in the payload is dropped.
    - Total LLM calls rise by at most 1.

**Wave 4 (S, Java, one at a time, `make test-java` after each)**
- **J1 Budget tab and exports.** Files: `templates/plan/budget.html`, new `templates/fragments/lean-plan.html`, `view/Fmt.java` (`moneyAbs`, `percentUncapped`), `view/PlanViewSupport.java` (lean helpers), `static/css/plan-travel.css`, `static/css/print.css`, `templates/plan-print.html`, `export/MarkdownExporter.java`.
  - When `leanPlan != null`, show two Bootstrap columns (`col-lg-6`, stacked on mobile): **"As planned"** (fit_explanation, signed "over by" as an absolute amount, uncapped %, its table) and **"Lean version"** (total, status badge, %, its table, trade-off list with savings, `true_minimum_statement`, the shorter-trip callout with the fixed note, and the lean day list in `<details>`). Then "Realistic minimum for these dates: {minimum_estimate}" once, `intro_text` with the AI label, and tier and unit notes on the lines.
  - CSP: no inline script or style, bars only via `data-pct`, `<details>` instead of JS toggles, all text through `th:text`.
  - `print.css`: the columns stack at full width, `break-inside: avoid` on tables and trade-off lists, `<details>` forced open (`details > *` shown via the print template rendering the content unwrapped), no `position: fixed`.
  - Markdown: under `## Budget`, add `### As planned` / `### Lean version` tables, then trade-offs, then the minimum.
  - PDF uses the same fragment through `plan-print.html`. The `PdfExporter` resolver is unchanged.
  - AC:
    - `BudgetTemplateTest`: R3 strings, both columns present, no lean block when `leanPlan` is null.
    - `MarkdownExporterTest`: lean tables present.
    - `PdfExporterSsrfTest` stays green.
    - `MarkupSafetyTest` / `SecurityHeadersTest`: no `style=` or inline `<script>`.
    - `UiSnapshotTest` updated.
- **J2 Flights, visa and notices.**
  - `plan/flights.html` and `FlightView.java`: "typical upper (75th pct)", "max seen", and a ROUTE_MINIMUM badge reading "Any-date teaser price".
  - `plan/visa.html` and `VisaView.java`: null-safe processing days, the `OFFICIAL_PAGE` channel line "Named on the official page (checked {date}), verify" with the quote, `daily_rule` in the funds check, the draft insurance_min badge, the conditional live-read copy, and one appointment row.
  - `PlanViewSupport`: notices grouped and de-duplicated.
  - `MarkdownExporter`: the same wording.
  - AC: `FlightsTemplateTest`, `VisaTemplateTest`, `VisaViewTest` and the notice dedupe test.

**Wave 5 (S)**
- **T13 Docs and verification.** Update `README.md` "Current status", the `CLAUDE.md` status line and `SECURITY.md` (Overpass `around` query, LEAN_TEXT validator). Then run `make lint`, `make test-py`, `make test-java`, `make up`, and one manual EG→NL plan with the R1 brief.
  - AC: the budget tab shows both columns, signed and uncapped figures, the minimum, at least 1 day trip in the itinerary, the VFS channel named from the official page, a single timeline, and no "route strategy".
  - Job p50 is no worse than the A6 baseline + 45 s, and LLM calls are no more than baseline + 1.
  - A visual mobile check of the budget tab at 375 px.

## A7.14 Risks

- **Low table values under-warn.** Mitigations: the "rough planning figures" label on every lean line, the `unit_note`, and the fact that minimum = lean total is never shown as a quote. T2 curation is the main dependency.
- **Lean trim quality depends on item costs.** Unpriced items are costed at the budget activity rate, and dropped items are listed, so nothing disappears silently.
- **Budget refresh changes numbers mid-job.** Partial results published before the refresh carry the L0 budget. The final result is authoritative, and T12-d guards the AI overview.
- **Fewer flight observations** means more "no dated price" cases. The distance floor plus season factor is conservative, and honest absence beats a misleading teaser.
- **Overpass latency and politeness.** The shared pacer and breaker, per-city cache, the 15 s deadline and a single query per city. The feature is disabled with `NEARBY_CANDIDATES_ENABLED=false`.
- **Channel mis-extraction** on pages that list several countries is limited by the ±300-char residence window and the two-provider → UNKNOWN rule. `channel_confirmed` stays False.
- **Earlier visa deadlines** may alarm short-lead users. The "latest legal date" line stays separate, and it is said plainly when `book_by` is in the past.
- **Contract drift.** T1 is first and alone, and later tasks may not add contract fields without amending A7.10 and T1's tests.
