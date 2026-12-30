# PLAN amendment A14: cycle 8 (Crete review fixes)

**Precedence:** this overrides `PLAN.md` and A1 to A13 Part 1 where they conflict. Input: `CYCLE_REVIEW_7.md` (cited as R7.1 to R7.10, its ranked items) and `PLAN_AMENDMENT_CYCLE7.md` (A13). Base: `main` at `d3f51f3` (A13 Part 1 merged, `ORCHESTRATOR=classic` default). A13 Part 2 (ask only what is missing) is **not** planned here.

**Scope (lead's brief, 2026-12-04):** six items only. A14.1 visa for a mixed-nationality party, A14.2 budget tier, A14.3 airport for a stay city without one, A14.4 budget figures in the AI overview, A14.5 two new request fields, A14.6 interest-driven rule days (only the small, safe part). Everything else is in A14.L.

**Hard rules (unchanged):** HMAC between web and agent; SSRF guard (`services/netguard.py`, `tools/web.py`); the official-domain allowlist for visa fetches; URL provenance and output sanitisation in web; no PII in logs (names, DOB, nationality); no passport numbers; secrets from env only; only `web` is published, on 127.0.0.1; `contracts/` is the single source of truth.

**Model:** the default stays `qwen3:4b-instruct-2507-q4_K_M`, `LLM_TASK_MODELS` unchanged. No prompt asks for more output.

**Fetch sources:** no new host is fetched by new code. One **allowlist row** (`official_domains.yaml` `by_country.GR`) is needed for the human task H10 and is gated on a person (A14.1, A14.ASK 2).

**Contract:** **1.9** (see A14.5.4 for why a bump is needed and what it covers). A13 Part 2's planned "1.9" becomes **1.10**; update A13.P2.5 text when Part 2 starts. `PlanRequest.contract_version` stays `"1.0"`.

**Deploy order:** **agent before web** (`extra="forbid"` on `_Req`). This is the opposite of A13.P2.8 and must be written into README and SECURITY.md.

**Spend:** daily cap 25 USD across sessions (user rule). Implementers check `get_usage` before and after each wave and do not start sub-agents near the cap.

---

## A14.0 Review findings checked against the code (what holds, what is wrong)

| Review claim | Verdict | Evidence on `main` |
|---|---|---|
| R7.1: no `req.eg.schengen`, no US row, no `centre.eg.gr`, no GR portal in `visa_hints` | **Holds** | `visa_requirements.yaml` has only `req.lb.*`; `visa_centres.yaml` has `centre.eg.nl`, no GR; `visa_hints.yaml` countries list has no GR (GR is in `schengen_members`). |
| R7.1: a VISA_FREE row removes Traveller B from checklist and timeline | **Holds** | `visa_checklist.py:638` `needs_visa` keeps only `CONSULAR_VISA`/`UNKNOWN` kinds; `_timeline` and `_fees` take `needs_visa`. Data alone fixes B's checklist and timeline. |
| R7.1: the "Ask the … embassy in …" fix is agent text, "no contract change" | **Wrong place** | The text is built in **web**: `VisaView.unknownEmbassy()` (`view/VisaView.java:391`) and `MarkdownExporter.java:236-238`. No contract change is right, but it is a **Java** change. |
| R7.1: `centre.eg.gr` from the mfa.gr page, "no new host" | **Incomplete** | `official_domains.yaml` `by_country` has **no GR row** and `mfa.gr` is not in `government_global`. `make check-visa-kb` requires every source URL on an official domain, so the row fails without adding `GR: [mfa.gr]`. That widens the visa-fetch allowlist: a security-relevant data change a person must verify (A14.ASK 2). |
| R7.1: ETIAS note row | **Needs code** | No code path can show a tip to a VISA_FREE traveller: `_tips` (`visa_checklist.py:936`) returns `[]` unless someone needs a visa, and no trigger in `_tip_applies` targets VISA_FREE travellers. |
| R7.1 (new risk, not in the review) | **Fail-open draft** | All existing draft rows are VISA_REQUIRED (fail-safe). A **VISA_FREE draft** is classified VISA_FREE with `verify_cap` (`visa_requirements.py:239-251, 378-393`), so a wrong draft would drop a traveller from the visa checklist. See A14.1.3 and A14.ASK 1. |
| R7.2: `mid_daily_ground_usd` always adds the hotel share | **Holds** | `budget_tier.py:64-77`. GR MID: 110×1/2 + 45 + 22 + 8 = 130; ground 3,400/2/16 = 106.25; ratio 0.82 → BUDGET. Without the share: 75, ratio 1.42 → MID. |
| R7.2: apply the same rule in A13 `gap_facts.mid_ground_usd_pppn` | **Moot now** | `gap_facts` does not exist on `main` (Part 2 not started). The only callers are `_derive` and `tests/test_budget_tier.py:98`. Part 2 must call the fixed function (A14.L). |
| R7.3: exact-name airport match, no CHQ | **Holds, plus** | `airports.csv` has HER, no CHQ. Two matchers disagree: `flights._airport_for_city` uses `casefold()` (no diacritic folding), `flight_data.city_airport` uses `_fold`. |
| R7.3: "CAI to" with an empty destination | **Holds, cause is web** | Agent sets `search_params.destination_iata=None` (`fallbacks.flight_search_params`); the template `plan/flights.html:13-15` prints "CAI to" with nothing after it. The fallback Google link uses the city name, not an empty value. |
| R7.3: use the nearest-airport map for distances too | **Do not** | `city_coords` feeds `services/transfers.py:41-42` (distances between stay cities). Mapping Rethymno to CHQ coordinates would put it about 34 km off. Keep `city_coords` exact. |
| R7.4: SYNTH gets `total_in_scope`, `budget_total`, `difference` | **Holds, two places** | `synthesizer.py:302-307` (`synth_payload_compact`, hybrid) **and** `synthesizer.py:456-462` (`synth_payload`, agentic). `numbers_grounded` (`:92`) only checks that a number occurs in the facts. |
| R7.5: "show the host-invitation variant text that already exists" | **No variant exists** | `visa_kb.yaml` `schengen.accommodation.detail` names both a hotel reservation and a host's invitation in one sentence. Use the existing `RequiredDocument.prepare_tips` field for one fixed line instead. |
| R7.5: insurance becomes "5% of the in-scope items only" | **Wrong** | `budget.py:656-660` takes 5% of the target-currency lines of FLIGHTS, ACCOMMODATION, FOOD, ACTIVITIES, LOCAL_TRANSPORT **whatever their scope**. With `arranged` only the accommodation amount leaves the base; a flight estimate (possible after A14.3) stays in it. |
| R7.5: put the fields into A13's 1.9 bump | **Changed** | Part 2 is a separate, later task. Cycle 8 takes 1.9 (A14.5.4). |
| R7.6: rotate queries such as "coffee Rethymno" from `interest_tags.yaml` | **Partly wrong** | No tag has `coffee`/`cafe` keywords; `live music` maps to `nightlife`. Changing the pinned tag file shifts other plans; A14.6 uses a fixed query per **existing** tag in code and defers new keywords. |
| R7.6: day 1 shows "Morning" | **Holds** | `ItineraryItem.time_of_day` defaults to MORNING (`sections.py:784`); `rule_day` sets none on the first item. |
| R7 numbers: food 25, activities 10, transport 4 at BUDGET for GR | **Holds** | `cost_levels.yaml:106-111`. |

---

## A14.1 Mixed-nationality party: data rows, ETIAS tip trigger, embassy wording

1. **Data (drafts, A14.H):** `req.eg.schengen` (VISA_REQUIRED, Schengen C, Annex I) and `req.us.schengen` (VISA_FREE, 90/180, Annex II), both `last_checked: null`, `confidence: LOW`, a `note` that starts "DRAFT, reviewed by AI, not by a person", source `https://eur-lex.europa.eu/eli/reg/2018/1806/oj` with the annex ref. Same shape as `req.lb.schengen`. The page then shows "Draft, verify". No row is marked checked by anyone but a person.
2. **ETIAS tip (code + human text):** new trigger `schengen_visa_free` in `_tip_applies`: refs of travellers whose class is `VISA_FREE_ENTRY` when the destination is a Schengen member. `_tips` runs tips with this trigger even when nobody needs a visa (the early return keeps applying to all other triggers). The tip row itself (H9b) is human data in `visa_guidance.yaml` `tips`, sourced to `travel-europe.europa.eu` (already allowlisted), and its text must say "check before travel"; **never** "not needed". Code ships with a test fixture only; no tip text is written by the implementer.
3. **Fail-open guard for permissive drafts:** a draft or stale row whose type is VISA_FREE, ETA_REQUIRED or EVISA keeps `verify_cap` (already true) **and** the traveller's entry row shows the existing draft header. Add `test_permissive_draft_is_labelled_verify`. No change to which travellers are in `needs_visa`: the user decides in A14.ASK 1 whether `req.us.schengen` ships as a draft now.
4. **Embassy wording (Java):** in `VisaView.unknownEmbassy()` and `MarkdownExporter`, when none of the traveller's nationalities equals `residenceCountry`, append " (if you live elsewhere, ask in your country of residence)". Fixed text, no contract change.
5. **GR channel (H10, gated):** `centre.eg.gr` and a `visa_hints.countries.GR.official_portal` row land only after a person confirms both the page and the domain (`by_country.GR`). Until then the VFS one-pager stays an unconfirmed candidate, as today.

## A14.2 Budget tier without a hotel share when the stay is not paid from the budget

In `mid_daily_ground_usd`, add `r.hotel_room_night * rooms / n` only when `BudgetItem.ACCOMMODATION in req.budget.covers` **and** `not req.preferences.accommodation.arranged` (the second condition lands with T5; until then the first alone). Update the module docstring line 8-10 ("hotel share, when accommodation is in scope"). No other caller changes.

## A14.3 Stay city without an airport

1. **Data:** add `CHQ,Chania International Airport,Chania,GR,<lat>,<lon>,Europe/Athens` to `airports.csv`, coordinates copied from OurAirports (the file's documented source, `PLAN_AMENDMENT_FLIGHTS.md:244`); regenerate CHECKSUMS. Add `nearest_airports: {Rethymno: [CHQ, HER]}` under `GR` in `country_facts.yaml` (order by great-circle distance computed from the airports' own coordinates; record the two distances in a comment).
2. **Loader:** `CountryFacts.nearest_airports: dict[str, tuple[str, ...]]`; validate each code against `^[A-Z]{3}$`, at most 3 per city, every code present in `airports.csv` and in the same country; any violation raises `CountryFactsError` (fail closed, as for plugs). City keys are compared folded.
3. **One resolver:** `flight_data.airport_for_stay(city, country) -> Airport | None`: exact folded match first (today's `city_airport`), else the first code of `nearest_airports`. `flights._airport_for_city` becomes a thin wrapper over it (fixes the casefold/fold mismatch). `budget_tier.flight_usd_for_tier` uses it when `brief.arrival_airport_iata` is unset. `city_coords`, `transfers.py` and `open_jaw_suggestion` stay exact (A14.0).
4. **Fail loud:** when the resolver returns None for the first stay city, the flight section gets one INFO warning `FLIGHT_NO_AIRPORT`: "No airport is known for {city}; flights were not searched. Compare fares on the search links." (city is a stay city, not PII). `flights_summary_payload` and the deterministic overview then carry that fixed text, not the model's guess. The web template prints "to {first stay city}" when `destinationIata` is null (T8).
5. When a second airport exists in the map, the flight tips add "Also compare flights to {HER name}" (fixed text, deep links only).

## A14.4 No budget amounts in the AI overview

1. In both `synth_payload_compact` and `synth_payload`, `out["budget"]` keeps `status` and `intercity_at_risk` only. `total_in_scope`, `budget_total` and `difference` are removed.
2. `synth_overview.md`: add "Never state budget or cost amounts; say only within, close to or over budget." Bump its prompt version where the prompt hash is pinned (bench or cache key).
3. Any money figure the model still writes fails `numbers_grounded` (UNGROUNDED_NUMBER) unless it occurs elsewhere in the facts. Additionally, `_figures_in_budget` (`enrich.py:1671`) is replaced by a strict check: **any** figure equal to a budget amount in an AI overview rejects it and the rule-based overview is used (`ai_fallback reason=` log line, existing code path).
4. The deterministic highlight keeps "Estimated in-scope cost: X against a budget of Y" (`fallbacks.py:436`).

## A14.5 New optional request fields `preferences.accommodation.arranged` and `dates.skip_dates`

### A14.5.1 Schema
- `AccommodationPrefs.arranged: bool = False`. No address, no host name, no free text.
- `Dates.skip_dates: list[date] = []`, `max_length=10`. Validator: allowed only when `mode == EXACT`; unique; each date strictly after `start_date` and strictly before `end_date` (the first and last days are travel days). Sorted on input.
- `TripBrief.skip_dates: list[date]` marked `SERVER_ONLY` (absent from the planner tool schema), set server-side next to `party` at `planner.py:135` and `fallbacks.py:124`.

### A14.5.2 `arranged = true` behaviour (agent)
- **Hotels:** `fallbacks.hotels_fallback` and `HotelAgent.finalize` return one `CityStay` per stop with no recommendations, no search links and `coverage_note` "You told us your stay is arranged. No stays were searched." The enrich `HOTELS` step and hotel place checks are skipped (counted as skipped, not failed; no `MODEL_UNRELIABLE` impact).
- **Budget:** one ACCOMMODATION line, amount 0, description "Accommodation: arranged by you", `unit_note` "arranged", `estimate_kind` COST_TABLE; ACCOMMODATION is then not in `not_estimated` and does not trigger INCOMPLETE. The insurance base gets 0 from it. Lean plan accommodation saving is 0.
- **Tier:** no hotel share (A14.2).
- **Visa:** for travellers who get `schengen.accommodation` (or a national accommodation item), add the fixed `prepare_tips` line "You told us your stay is arranged: ask the consulate which proof of hosting it accepts (for example an invitation from your host)." No country-specific form name.

### A14.5.3 `skip_dates` behaviour (agent)
- `day_infos` sets `kind = "SKIP"` for a skip date that would be `FULL`. A skip date on a `TRANSFER` day stays `TRANSFER` and gets a fixed INFO warning "{date} is a travel day between cities; the transfer was kept." (date only).
- A SKIP day gets exactly one item: id `fb{day}s`, `item_kind=FREE_TIME`, title "Already planned by you", no place, no link, no cost.
- SKIP days are excluded from: itinerary LLM chunks and `n_gen` (`tabs.itinerary_plan`, `itinerary_chunks`), seasonal placement (`services/seasonal.py`), nearby day trips (`add_nearby_to_rule_itinerary`), lean-plan trimming, `_rule_fill`, wrong-city relocation.
- Budget: the ACTIVITIES table line uses days per stop minus that stop's skip days (`budget.py` `table_category`, `days_by_stop`). FOOD and LOCAL_TRANSPORT keep all days.
- Logging: skip dates are logged as a **count** only.

### A14.5.4 Contract version decision
- **A bump is needed:** the PlanRequest schema changes and a new web payload is rejected by an old agent (`extra="forbid"`).
- `contracts/openapi.yaml` `info.version: "1.9"`; `PlanResult.contract_version` default `"1.9"` (document version, as in every earlier cycle; the result schema itself gains nothing: `coverage_note`, `unit_note`, `FREE_TIME` and `prepare_tips` already exist); `Capabilities.contract_version` stays as today.
- `PlanRequest.contract_version` stays enum `["1.0"]`: the two fields are optional with defaults, so a 1.0 payload without them is unchanged.
- New examples: `contracts/examples/plan_request_1_9.json` (both fields set) and `plan_result_1_9.json` (copy of 1.8 with the version, one arranged `coverage_note`, one SKIP-day item). `plan-request.json` and `test-vectors/hmac.json` are **not** edited.
- Web serialises `arranged` only when true and `skip_dates` only when non-empty (`Boolean`/`List` null otherwise; `default-property-inclusion: non_null` exists in `application.yml`, but the agent client uses `AgentJson` without it, so null must be set explicitly or `@JsonInclude(NON_NULL)` added on the two record components). A new web with an old agent then still works for every request that does not use the fields.

## A14.6 Interest-driven rule days (small, safe part only)

- **In:** (a) arrival and departure blocks: the first item of an ARRIVAL day gets `time_of_day=AFTERNOON` and title "After arrival: things to do in {city}"; a DEPARTURE day's first item gets MORNING and "Before you leave: things to do in {city}". (b) On FULL days, `rule_day(info, official, urls, tags=())` replaces the second generic line with one search link per matched **existing** tag, rotated by day number, from a fixed map in `fallbacks.py`: hiking "hiking trails near {city}", museums "museums in {city}", history "historic sites in {city}", nightlife "live music in {city}", food "local food in {city}", markets "markets in {city}", nature "nature near {city}", beaches "beaches near {city}", flowers_gardens "gardens in {city}". Google Maps search links via `make_link` only; ids keep the `fb` prefix so `tabs.py:659` still treats them as rule lines. Tags are passed only where whole rule days are built (`itinerary_fallback`, `tabs.py:574/675/720/752`, `enrich.py:1307`); `_rule_fill` keeps the default (no tags).
- **Stop rule:** if existing tests other than rule-day title assertions in `test_wrong_city_a9.py`, `test_lean_plan.py` and the cycle snapshots fail, drop (b), keep (a), and move (b) to A14.L.
- **Deferred:** buffer days every 7th day (interacts with seasonal anchors and lean trimming), new `coffee` keywords (pinned data), per-day rhythm.

---

## A14.T Ordered task list

Branch `cycle8-crete` from `main`. One commit per task. Test image tag: `AGENT_TEST_IMAGE=travelagent-agent:test-c8`. Quick local loop: `cd agent && pytest -q tests/<file>`.

**T1 Budget tier (A14.2)**
- Files: `agent/app/services/budget_tier.py`.
- Tests: `agent/tests/test_budget_tier_c8.py`: `test_tier_ignores_hotel_when_not_covered` (EG→GR Rethymno, 2 adults, 20 Oct to 5 Nov 2027, USD 3,400 TOTAL, covers FOOD/ACTIVITIES/LOCAL_TRANSPORT → `(MID, BUDGET_LEVEL)`; `mid_daily_ground_usd == 75`); `test_tier_keeps_hotel_when_covered` (same with ACCOMMODATION in covers → BUDGET, 130); budget section of the first case gives food 1,530, activities 748, transport 272 at pace factor 1.0.
- Acceptance: all existing `test_budget_tier.py`, EG→NL and LB→DE snapshot tests unchanged.

**T2 SYNTH without budget amounts (A14.4)**
- Files: `agent/app/orchestration/synthesizer.py`, `agent/app/orchestration/enrich.py` (`_figures_in_budget` → strict), `agent/app/agents/prompts/synth_overview.md`.
- Tests: `agent/tests/test_synth_budget_c8.py`: `test_overview_budget_has_no_amounts` (both payload builders: no key `total_in_scope|budget_total|difference` under `budget`); `test_invented_budget_figure_rejected` (reply "total estimated costs at $3400" → `overview_check` returns `UNGROUNDED_NUMBER`, rule-based overview used); `test_deterministic_highlight_keeps_figures`.
- Acceptance: cycle 4 to 6 snapshot tests pass on both orchestrators; update only assertions that read budget keys from the SYNTH payload.

**T3 Airport resolver (A14.3)**
- Files: `agent/app/data/airports.csv`, `agent/app/data/country_facts.yaml`, `agent/app/data/CHECKSUMS`, `agent/app/services/country_facts.py`, `agent/app/services/flight_data.py`, `agent/app/agents/flights.py`, `agent/app/services/budget_tier.py`, `agent/app/orchestration/fallbacks.py` (warning, overview text).
- Tests: `agent/tests/test_airport_resolver_c8.py`: Rethymno → `arrival_airport_iata == "CHQ"`, deep links contain `CAI` and `CHQ`, tip mentions Heraklion; an unknown village → `FLIGHT_NO_AIRPORT` INFO warning, `destination_iata is None` and **no link with an empty destination segment**; `test_nearest_airports_loader_rejects_unknown_code`; `test_city_coords_stays_exact` (Rethymno → None); `test_diacritic_city_matches` (resolver folds).
- Acceptance: `make check-visa-kb` (CHECKSUMS) passes; no change to `transfers.py` outputs.

**T4 Visa: draft rows, ETIAS trigger, permissive-draft label (A14.1.1 to A14.1.3)**
- Files: `agent/app/data/visa_requirements.yaml` (EG row now; US row per A14.ASK 1), `agent/app/data/CHECKSUMS`, `agent/app/services/visa_checklist.py` (`_tip_applies`, `_tips`).
- Tests: `agent/tests/test_visa_mixed_party_c8.py` with a KB fixture that has `req.us.schengen`: EG+US → GR gives Traveller B `VISA_FREE` with the draft header, no consular checklist for B, **no timeline row naming B**, Traveller A `VISA_REQUIRED` with "Draft, verify"; `test_schengen_visa_free_tip_trigger` (fixture tip reaches B only, also when nobody needs a visa); `test_permissive_draft_is_labelled_verify`; `test_no_etias_text_says_not_needed` (scan bundled data for "not needed" near "ETIAS").
- Acceptance: `make check-visa-kb` passes with the new rows.

**T5 Contract 1.9 (A14.5.1, A14.5.4), together in one commit**
- Files: `contracts/openapi.yaml` (`AccommodationPrefs.arranged`, `Dates.skip_dates` with `maxItems: 10`, `format: date`; `info.version`; PlanResult `contract_version` description "1.9 adds the optional request fields arranged and skip_dates; the result schema is unchanged"), `contracts/examples/plan_request_1_9.json`, `contracts/examples/plan_result_1_9.json`, `agent/app/models/request.py`, `agent/app/models/result.py` (default "1.9"), `agent/app/models/brief.py` (`skip_dates`, SERVER_ONLY), `agent/app/orchestration/planner.py`, `agent/app/orchestration/fallbacks.py:124`, `web/src/main/java/com/travelagent/web/contract/PlanRequest.java` (`Boolean arranged`, `List<String> skipDates`), `web/.../contract/PlanResult.java` only if a version constant lives there.
- Tests: `agent/tests/test_contract_19.py` (1.9 request example validates; 1.0 request example still validates; `skip_dates` rejected in FLEXIBLE mode, outside the trip, on the first or last day, duplicated, or more than 10; `arranged` rejects non-bool; older result examples parse; `TripBrief.skip_dates` absent from the planner tool schema); update `test_contract_18.py` default-version assertion to "1.9"; `ContractExamplesTest` checks `plan_request_1_9.json` and `plan_result_1_9.json` with the strict mapper.
- Run **both** suites at the end of T5.

**T6 `arranged` behaviour (A14.5.2)**
- Files: `agent/app/orchestration/fallbacks.py` (`hotels_fallback`), `agent/app/agents/hotels.py` (`finalize`), `agent/app/orchestration/enrich.py` (skip HOTELS step and hotel place checks), `agent/app/services/budget.py` (line, insurance, INCOMPLETE), `agent/app/services/lean_plan.py` if it reads accommodation lines, `agent/app/services/budget_tier.py` (second condition), `agent/app/services/visa_checklist.py` (`prepare_tips`).
- Tests: `agent/tests/test_arranged_c8.py`: no hotel recommendations or links, fixed `coverage_note`; ACCOMMODATION line 0 with `unit_note == "arranged"`, not INCOMPLETE; insurance = 5% of base without accommodation; tier MID for the Crete request even with ACCOMMODATION in covers; the visa accommodation item has the fixed tip; no LLM call for HOTELS (call-sequence assert). Classic and graph give the same result (add two scenarios to `test_plan_snapshot_parity_a13.py`).

**T7 `skip_dates` behaviour (A14.5.3)**
- Files: `agent/app/services/day_plan.py`, `agent/app/orchestration/fallbacks.py` (`rule_day` SKIP item), `agent/app/orchestration/tabs.py` (plan, chunks, nearby, `_rule_fill`, relocation), `agent/app/orchestration/enrich.py` (`_itinerary_chunked`), `agent/app/services/seasonal.py`, `agent/app/services/lean_plan.py`, `agent/app/services/budget.py` (activity days), `agent/app/logging_setup.py` only if the allowlist of log extras needs `skip_count`.
- Tests: `agent/tests/test_skip_dates_c8.py`: Crete request with skip 2027-10-20/24/29 gives exactly those 3 days with one "Already planned by you" item each, 14 LLM-eligible days and no SKIP day in any chunk prompt; activities 22×2×14 = 616 at MID, food and transport unchanged (in scope 1,530 + 616 + 272 = 2,418, 71%); a skip date on a TRANSFER day keeps the transfer and adds the INFO warning; seasonal items never land on a SKIP day; `test_logging_redaction` extended: no date string from `skip_dates` in any log record, only the count. Two parity scenarios as in T6.

**T8 Web (wizard, mapper, wording, null destination)**
- Files: `web/.../form/TripForm.java` (optional `arranged` checkbox, up to 10 `skipDates` with Bean Validation and the same within-trip rule), `web/.../mapping/TripFormMapper.java` (null when unset), `web/src/main/resources/templates/wizard.html` (Dates step: "Days you already planned (optional)"; Preferences step accommodation block: "My stay is already arranged"), `web/.../view/VisaView.java`, `web/.../export/MarkdownExporter.java`, `web/src/main/resources/templates/plan/flights.html` and `plan.html` (null `destinationIata` guard), the wizard's existing JS only for add/remove of date inputs (CSP: no inline script).
- Tests: `TripFormMapperTest` (fields absent from JSON when unset; present when set); `PlanWizardControllerTest` (skip date outside the trip → field error; CSRF unchanged); `VisaViewTest` (US national, residence EG, unknown entry → text contains "if you live elsewhere"; EG national, residence EG → it does not); flights fragment render test (null destination → no " to " followed by an empty code).

**T9 Rule days (A14.6, optional; apply the stop rule)**
- Files: `agent/app/orchestration/fallbacks.py` (`rule_day`), `agent/app/orchestration/tabs.py`, `agent/app/orchestration/enrich.py:1307`.
- Tests: `agent/tests/test_rule_day_c8.py`: Crete request with interests "local food and coffee, hiking, live music, history" gives at least 4 distinct item titles over days 2 to 16, no MORNING item on day 1, day 1 first item "After arrival: …", all new links are Google Maps search links that pass `make_link`; a request without interests gives today's FULL-day titles.

**T10 Snapshot, docs, verification**
- `agent/tests/test_plan_snapshot_cycle8.py`: the Crete brief (2 adults, EG + US nationalities, residence EG, `arranged=true`, the 3 skip dates, covers FOOD/ACTIVITIES/LOCAL_TRANSPORT) on **both** orchestrators: Traveller B VISA_FREE (Draft) if A14.ASK 1 says ship, else UNKNOWN with the new wording; tier MID; in scope 2,418; flights CAI→CHQ; no hotel rows; 3 "Already planned by you" days; no budget figure in an AI overview.
- Docs: README "Current status", `docs/STATUS.md`, `SECURITY.md` (two new request fields, bounded, no PII; agent-before-web deploy order; the GR allowlist row only after H10), `CLAUDE.md` status line, A13 note "Part 2 contract is now 1.10; `gap_facts` must reuse `mid_daily_ground_usd`".
- Commands (all must pass; paste the summary lines into the commit message):
  - `make test-py AGENT_TEST_IMAGE=travelagent-agent:test-c8`
  - `make lint AGENT_TEST_IMAGE=travelagent-agent:test-c8`
  - `make check-visa-kb AGENT_TEST_IMAGE=travelagent-agent:test-c8`
  - `make test-java`
  - `make audit-py` (deps unchanged; confirms the hash lock still holds)
- Rebuild and a manual Crete run (`make up`, agent first) only if the user allows a rebuild.

Waves: T1, T2, T3, T4 are independent (any order). T5 before T6, T7, T8. T9 after T7. T10 last.

---

## A14.H Human data tasks (a person opens the official page; `last_checked`, `checked_by`, CHECKSUMS)

| Id | Row | Source to open | Until done |
|---|---|---|---|
| H0 | confirm `req.eg.schengen` (Annex I) | EUR-Lex Reg. (EU) 2018/1806 Annex I | shipped as draft, "Draft, verify" |
| H9 | confirm `req.us.schengen` (Annex II, 90/180) | same, Annex II | per A14.ASK 1 |
| H9b | ETIAS tip text in `visa_guidance.yaml` (`trigger: schengen_visa_free`), "check before travel" | `travel-europe.europa.eu` ETIAS pages | no tip shown |
| H10 | `centre.eg.gr` + `by_country.GR` domain(s) + `visa_hints.countries.GR` portal | Greek embassy in Cairo page on mfa.gr | VFS page stays an unconfirmed candidate |
| H1 to H8, H11, H12 | unchanged from earlier cycles and R7.7/R7.10 | | not in cycle 8 |

No AI-drafted row is ever marked as checked by a person, and no row's status is raised above LOW without one.

## A14.L Later (not in cycle 8)
- A13 Part 2 (contract 1.10), including `STAY_ARRANGED` and `BUDGET_SCOPE` (needs T1; `gap_facts` must call `mid_daily_ground_usd`).
- `dietary.applies_to`, arrival/departure times, transport mode, per-traveller residence or budget (R7 §4).
- Buffer days, `coffee` keywords, per-day rhythm (A14.6).
- GR seasonal, KTEL, day-trip fare and funds rows (H11, H12; R7.7).
- R7.9 AI itinerary failure on 17 days: read one `ai_fallback reason=` log first; no validator change before that.
- "Per person per day" label divides by nights: say "per night" (cosmetic, R7 §3).

## A14.R Risks
- **Permissive draft (A14.1.3):** a wrong VISA_FREE draft hides the visa checklist from a traveller. Mitigation: LOW confidence, draft header, A14.ASK 1.
- **Allowlist widening (H10):** a wrong GR domain lets visa fetches trust a non-government host. Only a person adds it; `test_official_domains` style check that each `by_country` host is a government or embassy host.
- **Deploy order:** a new web against an old agent fails only for requests that use the new fields (T8 null serialisation); document agent first.
- **Airport choice:** CHQ is nearer to Rethymno, but the traveller may fly into HER; the tip names both.
- **SKIP kind:** every `kind == "FULL"` consumer now sees a fourth value; T7 lists them (21 occurrences in `tabs.py`, `fallbacks.py`, `lean_plan.py`, `seasonal.py`, `sections.py`). Parity scenarios guard classic vs graph.
- **Security review:** no critical or high issue found. New inputs are a boolean and a bounded date list, validated in web and agent, never logged as values, never sent to the LLM (only the count of eligible days changes).

## A14.ASK Decisions only the user can make
1. **Ship `req.us.schengen` as a draft now** (Traveller B becomes VISA_FREE with "Draft, verify" and leaves the checklist and timeline) **or keep it fixture-only until a person confirms H9** (B stays UNKNOWN, with the new wording). Recommendation: ship as draft; the Annex II status of US nationals is stable, and the draft header stays visible.
2. **Add `GR: [mfa.gr]` to `official_domains.by_country`** when H10 is done (a person verifies the domain).
3. **Contract number:** cycle 8 takes 1.9 and Part 2 moves to 1.10 (this plan), or hold the fields until Part 2's bump (delays item 5).
4. **Rebuild and rerun the Crete brief** after T10.
