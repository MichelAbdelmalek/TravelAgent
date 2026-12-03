# PLAN amendment A8: cycle 2 fixes (Beirut to Berlin/Munich review)

**Precedence:** overrides `PLAN.md` and A1 to A7 where they conflict. The input is `CYCLE_REVIEW_2.md` (cited as E1..E10, its ranked enhancements). The hard rules from `CLAUDE.md` / `SECURITY.md` stay as they are: HMAC between web and agent, the SSRF guard (`services/netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, no PII in logs or queries (city, country, IATA code and month only), no passport numbers, secrets from env only, only `web` published on 127.0.0.1, and `contracts/` as the single source of truth. Fetch sources stay limited to official government pages, airline official sites, OSM Nominatim/Overpass and restaurants' own sites. No Wikipedia, no Wikivoyage, review sites never fetched, VFS/TLS/BLS link-only, and no bot-detection bypass (a 403 is reported, never retried with other headers). Open questions are marked **[ASK]** and collected in A8.13.

**Do now:** Waves 0 to 5 (A8.1 to A8.10). **Later:** A8.L (clearly separated, not part of this cycle's acceptance).

## A8.0 Code facts this plan relies on (checked 2026-12-02 against `main`)

1. `services/budget_tier._derive()` divides the **whole** budget by travellers and nights and compares it with **one** MID room-night (`budget_level_value`, cut-offs 0.7 / 1.6). For this brief: 2,500 / 8 = 312.5 vs DE `hotel_room_night.mid` 135, ratio 2.31, HIGH. `resolve_tier` maps it to `Tier.HIGH` (reason BUDGET_LEVEL). `enrich.py:423` calls `tabs.budget_level(req, brief, usd_per_unit)`, a separate entry point that ignores stars, and sends the result to the ITINERARY, DINING and HOTELS prompts.
2. `services/budget.py:178` always says "instead of your current level". `budget.py:368/370` put `opt.id` into the flight line ("Flights: option R1", "Cheapest option found (R1)").
3. `tools/flight_research.py`: `_endpoint_re()` accepts only `City`, `City (XXX)` or the IATA code. `_SEP` has no German, French or Dutch separator. Nonstop evidence (`_process_results`) needs `_NONSTOP_RE`, 1 to 2 carriers named, and **either** city (origin OR destination), which is weak evidence. `_figure()` returns `max(teaser p75, distance floor)` and does not record which of the two won. For an open-jaw trip, the direction check only knows O and D.
4. `web/.../view/FlightView.java` (around lines 258 to 279) headlines `priceLow` as "from …" and never reads `priceFigure`.
5. `models/sections.py:598` defaults `FlightOption.label` to `ALTERNATIVE_DATES`.
6. `orchestration/hybrid.py._drop_other_families()` filters only on an official-page `ChannelHit`, never on a curated centre. When the checklist engine has no template steps, `hybrid.py:364-368` uses `fallbacks.visa_fallback` steps, which come from `dl.visa_search_queries()` and cover all provider families. `services/visa_scope._tls()` returns GENERIC for `visas-de.tlscontact.com` with no residence path, so the result is kept.
7. `data/visa_requirements.yaml` `req.lb.schengen` has `last_checked: null` and the note "SEED, to confirm". `synthesizer.synth_payload_compact()` hard-codes `"note": "Entry rule not confirmed; …"`. `FactRef.draft` exists, but `VisaView.entryRow()` ignores it and prints "Curated from the official source".
8. `services/link_checker.check()` returns a bool. Every network error comes back from `netguard.safe_request` as `BlockedURL("request failed: …")`. `link_policy.is_never_fetch()` covers review platforms only, not `providers`. `fragments/link.html:10` renders every FAILED link as "Link did not respond when checked". `centre.lb.de.provider_urls` is `https://www.vfsglobal.com/germany/lebanon`.
9. Hotels: AI hotel names **are** already place-checked (`places.hotel_queries` / `apply_hotels`), and OSM matches are bounded to the stay city's bbox (`pm.match(..., bbox, center)`). The hole is the **website fallback** in `place_verify` (`_find_site` / `_site_check`): it marks a name VERIFIED when its own site mentions the name, without checking the city. A Vienna hotel's site passes for a Berlin stay. NOT_FOUND names are kept (A6 rule). `validate_hotels` matches cities by exact casefold only and drops the entry otherwise, and it raises no notice for an uncovered stay. `max_tokens = min(hotels_max_tokens_cap=400, 40 + n × 135)`.
10. Dining: `tabs.diet_violation()` only rejects forbidden groups. Phrases are LLM-written. `data/diet_terms.yaml` is **not** in `CHECKSUMS`.
11. Itinerary: `parse_itinerary_days` checks FULL-day repeats only against `used.full`, so an ARRIVAL/TRANSFER place can be a FULL day's only anchor. `tools/nearby_candidates.MIN_DISTANCE_KM = 5.0` is a hard-coded constant. TRANSFER is a day kind in `services/day_plan.py`, but nothing builds a transfer item.
12. Lean: `lean_plan._is_free()` treats `estimated_cost is None` as paid, so logistics and meals count as "paid activities". `lean_text.validate()` checks only that numbers are grounded, not what they refer to. `LEAN_TEXT` is the last default step (`config.py:56`, compose, `.env.example`).
13. Overview: `fallbacks.py:343` "A {n}-night trip"; `fallbacks.py:357` title "Trip to {country}"; the synth payload has no origin; `out["restaurant_count"] = len(dining.restaurants)` counts SEARCH rows; `fallbacks.py:409` always adds "Plug adapter for the destination"; `Power.adapter_needed_from_residence` (`sections.py:986`) is never set by the server. `visa_checklist.py:1154` already picks a/an through `_article`, but it prints the country name ("a Lebanon passport").
14. `BudgetItem` is part of `PlanRequest.budget.covers`, so a new BudgetItem value would change the request contract. A8 adds no BudgetItem value (see A8.8).

## A8.0b Review claims rejected or corrected

| Claim (E#) | Verdict | Why / what A8 does instead |
|---|---|---|
| E1a "keep the 0.7 and 1.6 cut-offs" on the new ratio | **Rejected** | Once the ratio compares like with like (ground budget vs MID ground cost), 1.0 is where MID fits. A MID floor of 0.7 would still pick MID when MID does not fit, which brings back a false OVER. A8.1 uses one config cut-off `BUDGET_TIER_MID_MIN_RATIO` (default 1.0), and HIGH is never derived from the budget. This is the closed form of E1b ("highest tier that fits, capped at MID"). |
| E2b separators "à, a, naar, إلى" | **Partly rejected** | A bare "a" is too ambiguous. It is accepted only inside "de X a Y" (Spanish/Italian/Portuguese). The others are accepted. |
| E2d `return_stops_known: bool` | **Changed** | `return_stops: int \| null` (null = not checked) carries the same fact and more. |
| E5 "Names are not checked for existence in the stay city" | **Wrong as stated** | Hotel names are place-checked, and OSM matches are bbox-bounded (fact 9). The real holes are the city-blind website fallback and the "kept when NOT_FOUND" rule. A8.5 fixes those. |
| E5 "`max_tokens = min(400, …)`" | **Minor correction** | 400 is the configurable `hotels_max_tokens_cap`, not a literal. |
| E7 "nearby candidates have no minimum distance" | **Partly wrong** | There is a 5 km constant. A8.7 makes it config (`NEARBY_MIN_KM`, default 12). |
| E7 "Munich place verification probably hit the deadline" | **Unconfirmed** | No code change is based on a guess. A8.7 adds a per-chunk outcome count to the existing log (no names) so the next run can confirm it. |
| E10 "`visa_checklist.py` uses the article 'a'" | **Already fixed** in A7.8-5 | The defect is the country name instead of the demonym. A8.10 fixes that. |
| E9b "remove LEAN_TEXT" | **Accepted, with a user flag** | A7.D allowed (did not require) 1 optional call. Removing it from the default is reversible through config. See [ASK] 2. |

Every other claim was confirmed in the code (facts 1 to 14).

## A8.1 E1: budget tier from the ground budget, one shared function, honest wording

Files: `services/budget_tier.py`, new `services/flight_figure.py`, `services/budget.py`, `orchestration/tabs.py` (re-export only), `orchestration/enrich.py` (the call site).

- **Move without behaviour change** (this avoids a circular import, since `budget.py` imports `budget_tier`):
  - New pure `services/flight_figure.py` holds `flight_figure`, `pick_flight_option`, `pick_cheapest_option`, `only_route_minimum`, and the constants `FLIGHT_MIN_USD`, `FLIGHT_USD_PER_KM`, `CABIN_MULTIPLIERS`, plus a new `distance_floor_usd(dist_km, cabin, payers) -> Decimal`.
  - `budget.py` and `tools/flight_research.py` import from it, and `budget.py` re-exports the old names so existing tests keep working.
- **New derivation** in `budget_tier.py`:
  - `flight_usd_for_tier(req, brief, flights: FlightSection | None, usd_per_unit) -> float | None`:
    - Returns None unless `BudgetItem.FLIGHTS in req.budget.covers`.
    - Otherwise takes `pick_flight_option(flights)` → `flight_figure` × payers (`n` if `price_scope == PER_PERSON`). It converts with `usd_per_unit` only when the figure currency is the budget currency; USD figures are used as they are.
    - Otherwise it falls back to `distance_floor_usd(route distance, cabin, payers)` from `brief.origin_iata` / `brief.arrival_airport_iata`.
    - It returns None when neither is available.
  - `mid_daily_ground_usd(req, brief) -> float | None`: a nights-weighted mean over `brief.city_plan` stops of `hotel_room_night.mid × rooms / n + food_pp_day.mid + activities_pp_day.mid + local_transport_pp_day.mid`, from `cl.lookup(stop.country, Tier.MID)`. Stops without a table are skipped. It returns None if no stop has one.
  - `_derive(req, brief, usd_per_unit, flights)`:
    - `ground = (budget_total_usd − (flight_usd or 0)) / n / nights`, where `budget_total_usd` = amount × (n if PER_PERSON) × `usd_per_unit`.
    - `ratio = ground / mid_daily`.
    - LOW if `ratio < settings.budget_tier_mid_min_ratio`, else MID. **HIGH is never returned by `_derive`.**
    - When `usd_per_unit` or `mid_daily` is missing, it returns ("MID", derived=False). A negative ground value is LOW.
  - `resolve_tier(req, brief, usd_per_unit, flights=None)`, in precedence order:
    1. HOSTEL_ONLY → BUDGET.
    2. Stars → `tier_for` (STARS). This is the only way to reach HIGH.
    3. `_derive` → BUDGET/MID (BUDGET_LEVEL).
    4. Otherwise MID (DEFAULT).
  - **The one shared function for the LLM:** `budget_level(req, brief, usd_per_unit, flights=None) -> "LOW"|"MID"|"HIGH"` = `{BUDGET: LOW, MID: MID, HIGH: HIGH}[resolve_tier(...)[0]]`, so stars now reach the model too. Delete `budget_level_value`, or keep it only as a private helper; `tabs.py` re-exports `budget_level` only.
- Call sites:
  - `BudgetCalculator.compute` passes `flights` to `resolve_tier`. LEAN still forces BUDGET.
  - `enrich.py:423` becomes `tabs.budget_level(req, brief, usd_per_unit, flights=sections.get(Section.FLIGHTS))`.
- `TierReason` docstring: BUDGET_LEVEL = "derived from the ground budget per person-night after flights". No enum change.
- **Saving tip wording** (`budget.py` `savings_tips`): it takes `tier_reason`.
  - With STARS: "instead of your chosen star level".
  - With BUDGET_LEVEL or DEFAULT: "Choosing {label} stays instead of the {mid-range|upper} level used for this estimate could save about …".
  - "your current level" never appears.
- **"x% of the planned total"**: that sentence came only from the LLM lean text, which A8.9 removes. The deterministic statements already say "covers P% of this plan" / "P% of your budget". New test: any rendered `N%` next to "planned total" or "of the plan" must equal `round(lean_total / plan_total × 100)`; any `N%` next to "budget" must equal `share_of_budget_pct` (helper `assert_pct_semantics` in the T13 snapshot test).
- Tests (`tests/test_budget_tier.py`, update the A7.1 ratio tests and list them in the PR; `tests/test_budget.py`):
  - `test_ground_budget_lb_de_is_mid`: 1 adult, USD 2,500 in scope with FLIGHTS, DE 8 nights, flight figure USD 559.94 → tier MID, reason BUDGET_LEVEL, and `budget_level(...) == "MID"`.
  - `test_ground_budget_lb_de_within`: the same brief through `compute` with the test cost table → status WITHIN, total in USD 2,350 to 2,560 (8×135 + 9×50 + 9×25 + 9×11 + 559.94 ≈ 2,414 plus the A8.8 intercity line).
  - `test_eg_nl_still_budget_over`: the A7 R1 brief (USD 500, NL, 7 nights) → BUDGET and OVER.
  - `test_stars_5_gives_high` and `test_min_stars_4_gives_high`.
  - `test_never_high_without_stars`: Hypothesis over budget 0 to 100,000 → the tier is never HIGH when `min_stars`/`max_stars` are None.
  - `test_flights_not_in_scope_not_subtracted`.
  - `test_level_agrees_with_tier`: parametrised `budget_level` vs `resolve_tier` (replaces the A7 agreement test).
  - `test_saving_tip_wording`: BUDGET_LEVEL → no "current level".
- AC:
  - For this brief, the hotels and dining payloads carry `budget_level: "MID"` (`test_tabs_payload.py`).
  - The budget tab shows WITHIN.
  - No "Over budget".

## A8.2 E2: one flight figure, direction, open-jaw honesty, nonstop evidence

Files: `tools/flight_research.py`, `services/flight_data.py` (an airport-name accessor), `agents/flights.py`, `orchestration/synthesizer.py` (flights payload), `models` (via T1), and Java `FlightView.java` + `plan/flights.html` (J1).

- (a) **Figure basis.** `_figure()` returns `(Money, FigureBasis)`:
  - QUOTED when `price_basis == QUOTED`.
  - FLOOR when teaser-only and `floor ≥ teaser p75`.
  - OBSERVED otherwise.
  - It sets the new server-only `FlightOption.figure_basis`. `services/budget.py` appends to the flight line: FLOOR "(distance-based floor; no dated fare found)", OBSERVED "(unverified prices seen online)".
- (b) **Endpoints.**
  - `_endpoint_re(city, iata, airport_name)` also accepts the airports.csv `name` with generic words stripped. A new `flight_data.airport_short_name(iata)` removes the closed list `(?i)\b(international|airport|aeroport|aéroport|flughafen|airport of)\b` and IATA punctuation, so "Berlin Brandenburg Airport" becomes "Berlin Brandenburg" and "Beirut-Rafic Hariri International Airport" becomes "Beirut-Rafic Hariri".
  - The regex is `(?:{airport_short}|{city}(?:\s+[A-Z][\w-]+){0,2}(?:\s*\([A-Za-z]{3}\))?|\b{iata}\b)`, allowing up to 2 capitalised words after the city, for example "Berlin Brandenburg".
  - The `_SEP` closed list adds `\bnach\b|\bnaar\b|\bvers\b|\bà\b|إلى` (إلى).
  - New patterns, each requiring both endpoints:
    - `\bvon\s+{X}\s+nach\s+{Y}`
    - `\bfrom\s+{X}\s+to\s+{Y}`
    - `\bde\s+{X}\s+(?:a|à)\s+{Y}`
    - `\bvan\s+{X}\s+naar\s+{Y}`
  - A bare "a" outside "de X a Y" is not a separator.
- (c) **Open-jaw direction.** When `req.return_origin_iata` (R) is set:
  - `_directions` evaluates O→D, D→O, R→O and O→R.
  - Accept an observation only for O→D (outbound) or R→O (return).
  - Reject D→O and O→R (`stats["wrong_leg_skipped"]`).
  - The round-trip exception in `_direction_ok` does not apply to open-jaw.
  - `_text_mentions_route` accepts (O and D) or (R and O).
- (d) **Stops honesty.**
  - Nonstop evidence now needs `_NONSTOP_RE` **and** both endpoints of one leg in the same title+snippet (the endpoint regexes above, either order), with 1 to 2 carriers named. Outbound evidence goes into `run.nonstop`. Return-leg evidence (R and O) goes into the new `run.nonstop_return`.
  - New server-only `FlightOption.return_stops: int | null`:
    - ROUND_TRIP: equal to `stops`.
    - OPEN_JAW: 0 if the carrier is in `run.nonstop_return`, else null (not checked).
  - `synthesizer.flights_summary_payload` sends `figure_basis`, `outbound_stops` and `return_stops`.
  - New synth validator rule (`synthesizer.validate_overview`): reject the AI overview (fall back to the rule-based one, existing `OVERVIEW_RULE_BASED`) when it matches `(?i)non[\s-]?stop|direct flight` and no pick has `stops == 0 and return_stops == 0`. It also rejects "price"/"fare" wording next to the figure when `figure_basis == FLOOR`, unless the text contains "estimate".
  - The rule-based highlight reads: "Outbound non-stop (seen in search results, unverified); return not checked".
- (e) **Label default.** `FlightLabel.OTHER` (additive). The `FlightOption.label` default becomes OTHER. `_build_option` sets `label = labels[0] if labels else OTHER`. Java renders OTHER as "Other carrier". ALTERNATIVE_DATES is emitted only by Amadeus-style offers with a different date.
- (f) **No ids in text.** See A8.10.
- Tests (`tests/test_flight_research.py`, hand-written fixtures modelled on this run, never copied pages):
  - `test_reject_airport_name_reverse`: title "Flights from Berlin Brandenburg to Beirut From as little as €104.99" is rejected for BEY→BER.
  - `test_reject_german_von_nach_reverse`: "Flüge von Berlin Brandenburg nach Beirut ab 104,99 €" is rejected.
  - `test_accept_forward_german`: "von Beirut nach Berlin" is kept.
  - `test_open_jaw_accepts_return_leg`: "Munich to Beirut" is kept for BEY→BER / MUC→BEY.
  - `test_open_jaw_rejects_d_to_o`: "Berlin to Beirut" is rejected even when labelled round trip.
  - `test_bare_a_not_separator`: "Berlin a Beirut" without "de" does not count as reverse.
  - `test_nonstop_needs_both_endpoints`: "MEA nonstop flights from Beirut" plus no Berlin mention → ME not in `run.nonstop`.
  - `test_return_stops_open_jaw_unknown`: no MUC–BEY nonstop evidence → `return_stops is None`.
  - `test_figure_basis_floor`: teaser-only with floor > p75 → FLOOR, and the figure equals the floor.
  - `test_label_default_other`.
  - `tests/test_synthesizer.py::test_overview_nonstop_rejected_open_jaw`.
  - `test_budget.py::test_flight_line_floor_wording`.
- AC: for this brief's fixture, the card headline, overview highlight and budget line show the same figure with "distance-based floor". "non-stop" appears only as "Outbound non-stop … return not checked". No "Alternative dates".

## A8.3 E3: a known channel wins everywhere; no hard-coded "not confirmed"

Files: `orchestration/hybrid.py`, `services/visa_centres.py`, `services/visa_scope.py` (unchanged logic, new helper only), `orchestration/fallbacks.py` (`visa_fallback` gains `channel=`), `orchestration/synthesizer.py`, `data/visa_centres.yaml` (T2), Java `VisaView.java` (J2).

- (a) New `hybrid.known_channel(centre: CentreResolution, hit) -> str | None`:
  - Returns `centre.channel` when `centre.origin == "CURATED"` and the channel is in `PROVIDER_NAMES`.
  - Else returns `hit.channel` when `centre.origin == "OFFICIAL_PAGE"`.
  - Else None.
  - `_drop_other_families(found, channel: str | None)` takes the channel string instead of the hit. It is called **after** `resolve_centre` as well (a second pass on `found` and on `centre.candidates` / `centre.official_pages`), so a curated VFS entry drops TLS/BLS results and sources.
  - This lives in hybrid and `_centre_search` (line 517). Agentic mode uses the same `build_visa_section` core.
- (b) **Steps from the centre.** New `visa_centres.centre_steps(entry_or_resolution, official, links) -> list[VisaStep]`, used when `known_channel` is set and `out.steps` is empty, instead of `base.steps`:
  1. "Fill in the application form": `form_url` (APPLICATION_FORM), only if present.
  2. "Book an appointment with {provider}": `provider_urls[0]` (APPOINTMENT). When the curated `walk_in` exists: "or walk in ({walk_in.text}, as stated by the embassy on {last_checked})".
  3. "Prepare the documents in the checklist below" (no link).
  4. "Pay the visa fee as stated by the embassy": the first curated source URL (OFFICIAL).

  `visa_fallback(..., channel=None)`: when a channel is given, `dl.visa_search_queries` output is filtered to that provider's family (the existing `provider_family` on the `site:` part), so a search step never names another family.
- (c) Provider-family **sources** (`VisaSection.sources`, step links, `centre.candidates`) whose `provider_family(url)` is a different family from the known channel are dropped. With channel None (LB→FR UNKNOWN), all families are kept.
- (d) **DATA task, not code. A human maintainer must do it** (see A8.12 H1). The engineer must **not** edit `req.lb.schengen`, set `last_checked`, or raise its confidence.
- (e) **Synth visa note.** Replace the literal with `_visa_note(visa) -> str`:
  - If every `per_traveler[].fact` has `draft == False`, `stale == False` and confidence ≥ MEDIUM: "Entry rule from the curated official source, checked {max last_checked}."
  - Else: "Entry rule not confirmed; point the traveller to the official portal."
  - When `application.channel_origin == CURATED`, append: "Apply through {provider_name} (named by the embassy)."
  - When it is OFFICIAL_PAGE, append: "{provider_name} is named on the official page (unconfirmed)."
  - The overview rule-based highlight uses the same function.
- Data (T2), `visa_centres.yaml` `centre.lb.de`:
  - `provider_urls: [https://visa.vfsglobal.com/lbn/en/deu]`, with a comment: final redirect target of the old URL, observed 2026-12-02.
  - New optional `walk_in: {text: "<hours as on the embassy page>", source: <beirut.diplo.de URL>}`, only if the engineer can read it on `beirut.diplo.de` today. Otherwise omit it; never copy the review.
  - Loader: `walk_in.text` ≤ 120 chars, `source` host must be official for DE.
  - Regenerate CHECKSUMS.
- Tests (`tests/test_hybrid_centre.py`, `tests/test_visa_centres.py`, `tests/test_synthesizer.py`):
  - `test_curated_vfs_drops_tls_bls`: LB→DE with `found` containing visas-de.tlscontact.com and blsinternational.com → no such URL anywhere in `section.model_dump_json()`.
  - `test_curated_steps_name_vfs_and_videx`: the steps contain "VFS Global" and `videx.diplo.de`, with no `site:tlscontact`.
  - `test_official_page_channel_filters`: EG→NL with an OFFICIAL_PAGE VFS hit applies the same filtering.
  - `test_unknown_channel_keeps_all`: LB→FR UNKNOWN keeps all families.
  - `test_visa_note_draft`: a draft fact gives "not confirmed".
  - `test_visa_note_reviewed`: a non-draft MEDIUM fact gives no "not confirmed".
  - `test_walk_in_optional`.
- AC: LB→DE has no tlscontact or blsinternational URL in the visa section, and the steps name VFS and videx. The overview shows "not confirmed" **until H1 is done**, then no longer.

## A8.4 E4: link check distinguishes blocked, broken and unreachable

Files: `services/netguard.py` (one subclass, no guard change), `services/link_checker.py`, `services/link_policy.py`, Java `LinkPolicy.java`, `LinkView.java`, `fragments/link.html` (J2).

- `netguard`: add `class RequestFailed(BlockedURL)` and raise it (instead of the bare `BlockedURL`) only in the existing `except (httpx.HTTPError, TimeoutError)` branch. Every SSRF refusal still raises `BlockedURL`. No policy change.
- `LinkCheck` += `BROKEN`, `BLOCKED`, `UNREACHABLE` (additive). `FAILED` stays in the enum for old payloads; the server no longer emits it.
- `LinkChecker.check(url) -> LinkCheck`:
  - Status < 400 → OK.
  - 404/410 → BROKEN.
  - 401/403/429/451/503, or a challenge (response header `cf-mitigated: challenge` or a `server` header containing "cloudflare"/"akamai" with status ≥ 400) → BLOCKED.
  - Any other status ≥ 400 → BROKEN.
  - `RequestFailed` → UNREACHABLE.
  - `BlockedURL` (SSRF refusal) → NOT_CHECKED (we never contacted it).
  - HEAD then GET as today. The GET result wins when HEAD is 405/501.
  - No retry with other headers.
- `verify_result`: `link.verified = status == OK` (kept for compatibility), `link.check_status = status`.
- `link_policy.is_link_check_excluded(url)` = `is_never_fetch(url)` **or** the host matches `official.providers` **or** `official.airlines` **or** the new `rail_operators` domains (A8.8). Excluded links stay NOT_CHECKED and are never contacted.
- Java:
  - `LinkView` gets `checkLabel` (null, or one of the strings below).
  - `LinkPolicy`:
    - UNREACHABLE or FAILED (legacy) → "Link did not respond when checked".
    - BROKEN → "Page not found when checked".
    - BLOCKED → "Site does not allow automatic checks; open it yourself", hidden when `trust == AUTHORIZED_PROVIDER`.
  - `link.html` renders `lv.checkLabel()` in the secondary badge (the tooltip text changes per state).
- Tests:
  - `tests/test_link_checker.py`: `test_403_blocked`, `test_challenge_header_blocked`, `test_404_broken`, `test_timeout_unreachable`, `test_ssrf_refused_not_checked`.
  - `test_provider_hosts_not_contacted`: a respx/mock transport asserts zero requests to `vfsglobal.com` and `visa.vfsglobal.com`.
  - `test_airline_hosts_not_contacted`.
  - Java `LinkPolicyTest`: one case per state, plus BLOCKED on vfsglobal shows no badge.
- AC: no "did not respond" on a VFS link. A mocked 403 on a government page shows the BLOCKED text.

## A8.5 E5: hotel grounding per city

Files: `orchestration/tabs.py` (`hotels_plan`, `validate_hotels`, schema), `agents/prompts/hotels_ai.md` (or the current hotels prompt file), `tools/place_verify.py`, `orchestration/places.py`, `orchestration/enrich.py`, `data/country_facts.yaml` (T2, `city_aliases`).

- Level: fixed by A8.1 (MID, so no Adlon-class picks are requested).
- **Per-city matching.**
  - The hotels schema adds a required integer `stay` (1-based index into the `stays` list shown in the prompt). The prompt says "copy `stay` and `city` exactly from the list".
  - `validate_hotels` resolves the stay in this order:
    1. A valid `stay` index.
    2. `pm.fold(city)` equal to `pm.fold(stay.city)`.
    3. `country_facts.yaml` `city_aliases` (for example DE `München: Munich`, `Köln: Cologne`, `Nürnberg: Nuremberg`).
    4. A prefix match "Munich, Germany".
  - Unresolved entries are counted in `dropped` and logged as `hotels_city_unmatched n=<count>` (no names).
- **Token budget.** `max_tokens = min(hotels_max_tokens_cap, 40 + n × HOTELS_TOKENS_PER_CITY)` (new config, default 150).
- **Uncovered stay** (no AI recommendation after validation and place filtering):
  - Server-built rule-based entries `HotelRecommendation(type=None, name="City centre", neighborhood="City centre", ai_generated=False)` and `name="Near the main railway station"`, each with a Google Maps search link `"{label} {city}"` (existing `_maps_link` pattern, URL added to `urls`).
  - New server-only `CityStay.coverage_note`: "No AI suggestions for {city} this time. Use the areas and search links below."
  - A per-city INFO warning `HOTELS_CITY_UNCOVERED`, de-duplicated by J-side grouping.
  - When the whole tab is rejected, every stay gets this treatment, so a city is never silently empty.
- **Wrong-city names.**
  - `place_verify` website fallback: `_site_check` also returns `city_on_page: bool` (the folded stay city or any alias appears in the fetched text).
  - VERIFIED via the site needs `city_on_page`. Otherwise:
    - New config `PLACE_VERIFY_ELSEWHERE_CHECK` (default true), for kind `hotel` and `restaurant` only, within `place_verify_max_nominatim`.
    - One Nominatim query with the name only (`q=<name>`, limit 3, no city).
    - If every hit is outside the stay city's bbox: `PlaceResult.elsewhere = True` (internal dataclass field, not contract).
  - `places.apply_hotels` **drops** recommendations with `elsewhere=True` and counts them (`hotels_elsewhere_dropped n=`). NOT_FOUND without `elsewhere` keeps the A6 rule (kept, "may not exist").
  - Queries carry the place name only.
- Tests (`tests/test_tabs_hotels.py`, `tests/test_place_verify.py`, `tests/test_enrich_places.py`):
  - `test_munchen_maps_to_munich`.
  - `test_stay_index_wins`.
  - `test_uncovered_stay_gets_areas_and_note`: Munich missing → 2 rule-based entries plus `coverage_note` plus 1 warning.
  - `test_site_without_city_not_verified`.
  - `test_elsewhere_hotel_dropped`: fixture Nominatim hits in Vienna (AT) for a Berlin stay → dropped.
  - `test_elsewhere_check_respects_cap`.
  - `test_no_names_in_logs` (extend `test_logging_redaction.py`).
- AC: every stay has ≥ 1 entry or a coverage note. A Vienna-located name is never shown for Berlin.

## A8.6 E6: vegetarian dining wording and no generic invented names

Files: `data/diet_terms.yaml` (T2, then added to CHECKSUMS), `orchestration/tabs.py` (`validate_dining`, `phrase_ok`, new helpers), `agents/prompts/dining_ai.md`.

- `diet_terms.yaml` new keys, hand-curated, with a `# src:` or `# curated:` note:
  - `over_restriction: {VEGETARIAN: ["dairy-free", "dairy free", "no animal products", "free of animal products", "without dairy", "vegan only", "vegan-only", "plant-based only", "no eggs"]}`. Applies when VEGETARIAN is set **and** neither VEGAN nor LACTOSE_FREE is set. Matching is multi-token on the folded text, and `without … dairy` uses a ≤ 3-token gap.
  - `phrases: {<lang>: {VEGETARIAN: [[phrase, translation], …], VEGAN: […]}}` for at least de, fr, es, it, nl, pt, ar, tr. For example de VEGETARIAN: `["Ich esse kein Fleisch und keinen Fisch.", "I do not eat meat or fish."]`, `["Ist da Fleisch oder Speck drin?", "Is there meat or bacon in it?"]`. Each row is checked by a human or against an official language resource; mark rows `# curated: <who>, <date>`.
  - `generic_name_words: [bistro, cafe, café, restaurant, kitchen, garden, green, eco, veggie, vegetarian, vegan, organic, house, corner, place, bar, grill, deli, the, at, und, and, alte, alter, old, …]` plus city-demonym adjectives (berliner, münchner, wiener, parisien, …).
- `validate_dining`:
  - Drop an idea, tip or summary sentence that hits `over_restriction`.
  - Drop an AI restaurant whose name tokens are **all** in `generic_name_words ∪ {folded stay city, its districts from the prompt}` (for example "Vegetarian Bistro at Mitte", "Green Garden Bistro", "Bistro Alte Münchner", "EcoBistro Bavaria"; split CamelCase first).
  - The LLM `phrases` field is **ignored**. Phrases come from `diet_terms.yaml` for the destination language(s) (`country_facts.yaml` `languages`, first one) and the user's diet tags. Nothing is shown when there is no row.
  - Remove the phrases array from the dining schema and prompt (fewer tokens).
- Tests (`tests/test_tabs_dining.py`):
  - `test_vegetarian_no_dairy_wording`: none of the review's strings survive.
  - `test_vegan_keeps_dairy_free`.
  - `test_generic_names_dropped` (the 4 names).
  - `test_real_names_kept` ("Kopps", "Tian", "Prinz Myshkin" are kept; fixture text only).
  - `test_phrase_from_table_de`.
  - `test_no_phrase_without_row`.
  - `test_diet_terms_in_checksums`.
- AC: a vegetarian brief has no "dairy" or "animal products" wording, and the DE phrase comes from the table. OSM-first candidates are A8.L2.

## A8.7 E7: itinerary repeats, real day trips, transfer days

Files: `orchestration/tabs.py` (`parse_itinerary_days`, `_rule_fill`, new `ensure_day_trip`), `tools/nearby_candidates.py`, `orchestration/enrich.py`, `services/transfers.py` (A8.8), `config.py`.

- (a) **Edge repeats.** In `parse_itinerary_days`, an item on a FULL day whose key is in `used.edge` is marked `edge_repeat`. After the day's loop, if `info.kind == "FULL"` and the day has no item that is a place item and not an `edge_repeat`, all `edge_repeat` items are dropped (`out.dropped += k`), and `_rule_fill` fills the day. A FULL day may keep an edge repeat only alongside ≥ 1 other non-filler place.
- (b) **True day trips.** `MIN_DISTANCE_KM` becomes `settings.nearby_min_km` (default 12, bounds 5 to 40), used in `rank_candidates`.
- (c) **Guarantee one day trip when it makes sense.** New `tabs.ensure_day_trip(section, infos, nearby, settings, official, urls) -> int`, called in enrich after the itinerary is final (AI or rule-based):
  - For each stay city with nights ≥ `NEARBY_DAYTRIP_MIN_NIGHTS` (default 3) and ≥ 1 candidate, and no `day_trip` item on that city's days:
    - Pick the FULL day of that city with the fewest non-filler place items (ties: the later day).
    - Replace its rule-fill/search items, or append within the cap, with the top candidate.
    - Use the builder extracted from `add_nearby_to_rule_itinerary` (`_candidate_day_trip_item`).
  - Never on ARRIVAL, DEPARTURE or TRANSFER days. The day's `theme` is set to "Day trip" only if it was null.
- (d) **Transfer day.** On TRANSFER days, AI items matching `(?i)\b(transfer|travel to|train to|journey to|arriv(e|al) in)\b` are dropped. The server inserts the A8.8 transfer item first (`item_kind=TRANSFER`).
- (e) **Diagnostics.** The itinerary chunk log adds `places_checked=<n> places_unchecked=<n> chunk=<i>` (counts only).
- (f) **Themes.** The prompt `itinerary_chunk_ai.md` / `itinerary_ai.md` adds: "Choose themes from the traveller's interest tags; do not use a garden or nature theme unless `nature` or `flowers_gardens` is in the tags."
- Tests (`tests/test_tabs_itinerary.py`, `tests/test_nearby_candidates.py`):
  - `test_full_day_sole_edge_repeat_dropped` (Day 1 Brandenburg Gate, Day 4 only Brandenburg Gate plus filler → dropped and rule-filled).
  - `test_edge_repeat_kept_with_other_place`.
  - `test_min_km_config` (an 8 km candidate is excluded at 12).
  - `test_ensure_day_trip_added_berlin` (fixture: Potsdam Sanssouci 27 km → one FULL Berlin day has `day_trip=True`, `distance_km ≥ 12`).
  - `test_no_day_trip_on_edge_days`.
  - `test_transfer_day_ai_transfer_replaced`.
- AC: for this brief, no FULL day's only anchor repeats Day 1, and ≥ 1 `day_trip` item is ≥ 12 km away. Dated events are A8.L3.

## A8.8 E8: multi-city transfer, described and costed

Files: new pure `services/transfers.py`, `services/budget.py`, `orchestration/tabs.py` / `enrich.py` (insertion), `orchestration/fallbacks.py` (rule itinerary), `data/official_domains.yaml` + `data/cost_levels.yaml` (T2), `config.py`.

- `transfers.intercity_legs(brief) -> list[Leg]` with `Leg(from_city, to_city, from_country, to_country, date, distance_km: int | None)`, one per consecutive pair in `brief.city_plan` with different cities. `date` = the next stop's `check_in`.
  - Coordinates come from airports.csv: `stop.airport_iata`, else the first airport with the same folded city and country. A new `flight_data.city_coords(city, country, iata)` returns None when unknown.
  - `distance_km = round(great_circle × RAIL_DETOUR_FACTOR)` (default 1.25, bounds 1.0 to 1.6).
- Mode:
  - **Rail** when both countries have a `rail_operators` row and `distance_km ≤ RAIL_MAX_KM` (default 900, bounds 300 to 1500).
  - Otherwise **"compare train, bus and flights"** with one Google search link `"{from} to {to}"` (city names only).
- `official_domains.yaml` new `rail_operators: {DE: {name: "Deutsche Bahn", domain: bahn.de, url: "https://www.bahn.de/"}, …}`:
  - Link-only. Never fetched, and excluded from link checks (A8.4).
  - The `url` is a fixed home or search page set by the curator. A query template with `{from}`/`{to}` is allowed only if the curator verified it by hand.
  - **No dates in the URL**, consistent with the month-only rule; the item text carries the date.
  - The web `LinkPolicy` treats the domain as COMMERCIAL (no "Official" badge).
- `transfers.transfer_item(leg, rate_usd_per_km, official, urls) -> ItineraryItem`:
  - `title="Train {from} to {to} (about {km} km)"`.
  - `description="Rough planning figure; check times and fares on {operator}."`.
  - `item_kind=TRANSFER`, `estimated_cost=Money(USD, round(km × rate))` per person, or None when there is no rate.
  - `links`/`booking_link` = rail link (LinkKind.TICKETS), `ai_generated=False`, `distance_km=km`.
- **Budget line.** In `compute`, after LOCAL_TRANSPORT, add one line per leg:
  - `category=LOCAL_TRANSPORT` (no new BudgetItem; fact 14), new server-only `BudgetLine.line_kind=INTERCITY`.
  - Description "Between cities: train {from}–{to}, about {km} km (rough planning figure)".
  - Amount = `km × intercity_rail_per_km[tier] × riders` in USD. LEAN uses tier BUDGET.
  - When the rate is missing for the country: no line, plus a LOW warning `BUDGET_INTERCITY_MISSING` "Travel between cities is not included." It does not set INCOMPLETE.
- `cost_levels.yaml` new optional `intercity_rail_per_km: {budget: N, mid: N, high: N}` (USD per km per adult). Sourced from the operator's published fares (for example a saver and a flexible fare for a named long-distance route ÷ its rail km). Rounded to 2 decimals, with a `# src:` comment, CHECKSUMS. Missing countries are left out; nothing is invented.
- **Open-jaw suggestion (labelled, never applied).**
  - When `len(city_plan) ≥ 2`, the trip is ROUND_TRIP, and the last stop's airport differs from the arrival airport, set the new server-only `FlightSection.open_jaw_suggestion`: "Suggestion: an open-jaw ticket (into {first airport city}, home from {last airport city}) avoids going back to {first city}. Not priced or checked."
  - No pricing, no change to the options.
- Tests (`tests/test_transfers.py` new, `tests/test_budget.py`):
  - `test_berlin_munich_leg` (km in 550 to 650).
  - `test_rail_item_links_bahn` (host bahn.de, no date in URL).
  - `test_no_rail_operator_search_link`.
  - `test_intercity_budget_line` (test table rate 0.10 → USD 50 to 70, `line_kind=INTERCITY`, in_scope follows LOCAL_TRANSPORT).
  - `test_missing_rate_warning_not_incomplete`.
  - `test_open_jaw_suggestion_only_round_trip`.
  - `test_link_check_skips_rail`.
- AC: this brief shows a Day-5 transfer item linking bahn.de and a "Between cities" line. The transit pass is A8.L5.

## A8.9 E9: lean plan quality and the AI lean text

Files: `services/lean_plan.py`, `tools/place_verify.py` (`osm_class`; owned by T8, T11 only reads it), `orchestration/lean_text.py`, `config.py`, `docker-compose.yml`, `.env.example`, `orchestration/enrich.py`.

- (a) **Classification.** New `lean_plan.classify(item) -> NEUTRAL | FREE | PAID | UNKNOWN`:
  - NEUTRAL: `item_kind in {TRANSFER, LOGISTICS, MEAL}`, or the title matches `(?i)\b(check[- ]?in|check[- ]?out|transfer|arrival|arrive|departure|depart|airport|breakfast|lunch|dinner|meal)\b`. Neutral items are always kept, never dropped and never counted.
  - FREE: `estimated_cost.amount == 0`, or `verification.osm_class` in `settings.lean_free_osm_classes` (default `leisure=park,leisure=garden,historic=memorial,historic=monument,tourism=viewpoint,place=square,highway=pedestrian`).
  - PAID: cost > 0.
  - UNKNOWN: anything else. It is kept up to the pace cap, labelled `LeanItem.cost_unknown=True`, and costed at `activities_pp_day.budget` as today.
  - The PAID cap (`LEAN_MAX_PAID_PER_DAY`) applies to PAID only.
  - The ACTIVITIES_DROPPED trade-off counts dropped PAID items only. The text says "{n} paid activities dropped: …; {k} kept with cost unknown".
  - `place_verify._verified` sets the new server-only `PlaceVerification.osm_class` (the first of `leisure|historic|tourism|amenity|place|highway` present, as `key=value`, ≤ 40 chars).
- (b) **Deterministic lean text.**
  - `LEAN_TEXT` is removed from the default `LLM_ENRICH_STEPS` (config, compose, `.env.example`; T3).
  - New `lean_plan.intro_template(lean, section) -> str`:
    - "A lower-cost version of the same dates: about {L} ({p}% of your budget), {fits|still over by X}. Main changes: {trade-off codes as short phrases, ≤ 3}. Your dates are unchanged."
    - `p = share_of_budget_pct`.
    - When the main plan is WITHIN (trigger OVER_OR_WITHIN above 90%), it opens with "Your plan fits the budget with little margin; here is a lower-cost version."
  - It sets `intro_text`, with `intro_ai_generated=False`.
  - If a user re-enables `LEAN_TEXT`, `lean_text.validate` adds:
    - (i) Reject `(?i)\b(shorter|fewer (days|nights)|cut .{0,20}night|reduce .{0,20}(days|nights|trip)|change .{0,20}dates)\b` unless `shorter_trip` is in the payload.
    - (ii) Every `N%` must equal `share_of_budget_pct` and have "budget" within 6 tokens after it.
    - (iii) Reject "planned total" / "of the plan" next to a percentage.
- (c) **No ids.** Lean flight description: "Cheapest option found: {_flight_desc_tail(opt)}". See A8.10 for the global check.
- Tests (`tests/test_lean_plan.py`, `tests/test_lean_text.py`):
  - `test_logistics_and_meals_neutral` ("Check into Hotel", "Gendarmenmarkt Dinner" are kept and not counted).
  - `test_park_free_by_osm_class`.
  - `test_unknown_cost_kept_labelled`.
  - `test_dropped_count_paid_only`.
  - `test_intro_template_text`.
  - `test_within_close_wording` (no "does not fit").
  - `test_lean_text_not_default`.
  - `test_lean_text_rejects_shorter_when_dates_unchanged`.
  - `test_lean_text_rejects_planned_total_pct`.
  - Determinism (byte-identical JSON) stays.

## A8.10 E10 + leftovers: wording, ids, labels, adapter

Files: `orchestration/fallbacks.py`, `orchestration/synthesizer.py`, `services/visa_checklist.py`, `services/budget.py`, new `services/country_facts.py`, `data/country_facts.yaml` (T2), Java `VisaView.java`, `plan/overview.html` (J2/J3).

- **Title** (server-built, always):
  - `fallbacks.trip_title(req, brief) = "{origin city} to {cities joined ' and '} · {d MMM}–{d MMM yyyy}"`, for example "Beirut to Berlin and Munich · 14–22 Jun 2027".
  - Origin city = `req.origin.city`, else airports.csv city of `brief.origin_iata`.
  - `orchestrator` sets `overview.title = trip_title(...)` and the AI title is ignored.
  - The synth payload adds `"origin": {"city", "country"}` (city and country name only), and the prompt says "the traveller starts in origin; origin is not a stay".
- **Articles.** `fallbacks.py:343` uses a shared `text_util.a_an(word)` (move `_article` from `visa_checklist`; "an" before a vowel letter or a leading 8/11/18). The output is "an 8-night trip".
- **Demonym.** `country_facts.yaml` `demonym` (for example LB "Lebanese"). `visa_checklist.py:1154`: "Holders of a {demonym} passport" (`a_an(demonym)`), else "Holders of a passport from {country}".
- **Restaurant count.** `synth_payload_compact` counts only `r.kind != SEARCH`, or the existing marker for search rows (`restaurant_count = len([r for r in dining.restaurants if not _is_search_row(r)])`, matching the Java `DiningView` rule). The rule-based highlight reads "{n} restaurant ideas".
- **Entry card.** `VisaView.entryRow`: when `f.draft()` is true → text "Draft, verify at the official source", css `text-bg-warning`, regardless of origin. When the requirement confidence is LOW but not draft → "Curated (low confidence), verify".
- **Internal ids.** No user-facing string may contain `\b[RO]\d{1,2}\b` (see the T13 snapshot test). Fix:
  - `budget.py:368/370`: "Flights: {_flight_desc_tail(opt)}".
  - The lean description (A8.9c).
  - Any trade-off text.
  - `agents/flights.py` picks summary (already by label; assert it).
  - Java never prints `o.id()`.
- **Plug adapter** (data-driven):
  - `country_facts.yaml` `plug_types: [C, F]` per ISO2, for every country in `cost_levels.yaml`, `visa_centres.yaml` (residence and destination) and the app's country list. Source: the IEC World Plugs pages (`iec.ch/world-plugs`), with `# src` + `last_checked` per row.
  - `country_facts.adapter_needed(home, dest) -> bool | None`: None if either is missing; otherwise `not set(dest.plug_types) <= set(home.plug_types)`.
  - `fallbacks.deterministic_checklist`:
    - True → "Plug adapter (destination uses type {dest types}; home uses {home types})".
    - False → no adapter line.
    - None → "Check whether you need a plug adapter".
  - Server sets `EssentialsSection.power.plug_types` and `adapter_needed_from_residence` from the table when both rows exist. This overrides model values; the essentials agent may still fill voltage.
  - LB→DE: {C, F} ⊄ {C, D, G} → adapter line, consistent with the review.
- **Labels.** "Other carrier" (A8.2e); "Between cities" (A8.8); "Draft, verify" (above).
- Tests:
  - `tests/test_overview.py` (new): `test_title_has_origin`, `test_an_8_night`.
  - `test_visa_checklist.py::test_demonym_lebanese`.
  - `test_synthesizer.py::test_restaurant_count_excludes_search`.
  - `tests/test_country_facts.py` (new): `test_adapter_eg_nl_none_needed`, `test_adapter_lb_de_needed`, `test_adapter_unknown_generic_line`, `test_country_facts_checksum_fail_closed`.
  - Java: `VisaViewTest::draftFactShowsDraftBadge`.
  - Snapshot test in T13.

## A8.11 Contract 1.6 (additive)

`contracts/openapi.yaml` `info.version: "1.6"`, `PlanResult.contract_version` default "1.6", and a new `contracts/examples/plan_result_1_6.json` (this brief: WITHIN budget, open-jaw flight with FLOOR basis and `return_stops: null`, a TRANSFER item, an INTERCITY line, a BLOCKED link, a CityStay with `coverage_note`). A version bump is needed because existing enums gain values. All new fields are server-only (`json_schema_extra=SERVER_ONLY`) except `FlightLabel.OTHER`, which the model may set.

- Enums:
  - `LinkCheck` += BROKEN, BLOCKED, UNREACHABLE.
  - `FlightLabel` += OTHER.
  - New `FigureBasis{QUOTED, OBSERVED, FLOOR}`.
  - New `ItemKind{SIGHT, TRANSFER, LOGISTICS, MEAL, FREE_TIME}`.
  - New `BudgetLineKind{STANDARD, INTERCITY}`.
- Fields:
  - `FlightOption` += `figure_basis: FigureBasis|null`, `return_stops: int|null (≥ 0)`; the `label` default becomes OTHER.
  - `FlightSection` += `open_jaw_suggestion: Txt|null`.
  - `CityStay` += `coverage_note: Short|null`.
  - `ItineraryItem` += `item_kind: ItemKind|null`.
  - `PlaceVerification` += `osm_class: Short|null (≤ 40)`.
  - `BudgetLine` += `line_kind: BudgetLineKind|null`.
  - `LeanItem` += `cost_unknown: bool = false`.
- Pydantic: `models/common.py`, `models/sections.py`, `models/result.py`. Java: `contract/PlanResult.java` and `contract/Link.java` (enums as String, all nullable). The 1.5, 1.4 and 1.3 examples must still parse. `PlanRequest` is unchanged.

## A8.12 Config and data

**Config** (in `config.py` as a bounded Field; mirrored in `docker-compose.yml` `agent.environment` as `${VAR:-default}` and in `.env.example` with a comment):

| Variable | Default | Bounds |
|---|---|---|
| `BUDGET_TIER_MID_MIN_RATIO` | 1.0 | 0.6-1.3 |
| `HOTELS_TOKENS_PER_CITY` | 150 | 90-220 |
| `PLACE_VERIFY_ELSEWHERE_CHECK` | true | |
| `NEARBY_MIN_KM` | 12 | 5-40 (must be < `NEARBY_RADIUS_KM`; startup validation) |
| `NEARBY_DAYTRIP_MIN_NIGHTS` | 3 | 2-14 |
| `RAIL_DETOUR_FACTOR` | 1.25 | 1.0-1.6 |
| `RAIL_MAX_KM` | 900 | 300-1500 |
| `INTERCITY_ENABLED` | true | |
| `LEAN_FREE_OSM_CLASSES` | see A8.9a | comma list of `key=value`, ≤ 12, each `^[a-z_]+=[a-z_]+$` |

`LLM_ENRICH_STEPS` default: `ITINERARY,VISA_EXPLAIN,DINING,FLIGHTS_SUMMARY,HOTELS,SYNTH,MENU_READ,REVIEW_SUMMARY` (LEAN_TEXT removed; still in `KNOWN_STEPS`).

**Data** (every new row has a source plus `last_checked`. CHECKSUMS are regenerated and fail closed. No Wikipedia, Wikivoyage or review sites. Visa data uses official pages only):
- New `data/country_facts.yaml` (pinned in CHECKSUMS, loader `services/country_facts.py` with a checksum check, cached): per ISO2 `plug_types`, `demonym`, `languages` (ISO 639-1, first = phrase language), `city_aliases` (endonym → plan spelling). Later: `transit_pass` (A8.L5).
- `diet_terms.yaml`: `over_restriction`, `phrases`, `generic_name_words`. **Add it to CHECKSUMS.** The loader in `tabs._diet_data` verifies it. On a mismatch, the whole AI dining tab is rejected (fail closed, like the other tables) and the rule-based dining section is used, because a dining tab without its deny-lists is unsafe for diets.
- `cost_levels.yaml`: `intercity_rail_per_km` (at least DE, FR, NL, IT, ES, AT, CH, BE).
- `official_domains.yaml`: `rail_operators` (DE, FR, NL, IT, ES, AT, CH, BE). This file is not in CHECKSUMS today; keep it that way unless the T2 owner adds it consistently on both sides.
- `visa_centres.yaml`: `centre.lb.de` URL plus the optional `walk_in` (A8.3).
- **H1 (HUMAN MAINTAINER ONLY).** `visa_requirements.yaml` `req.lb.schengen`: a named maintainer opens EUR-Lex Regulation (EU) 2018/1806 (consolidated), Annex I, confirms that Lebanon is listed, then:
  - sets `last_checked` to that date and `checked_by: maintainer:<initials>`
  - replaces "SEED, to confirm" in the note
  - sets the confidence they judge right
  - regenerates CHECKSUMS and runs `make check-visa-kb`.

  Engineers and agents must not do this. Until H1 is done, the LB→DE page correctly shows "Draft, verify" and "not confirmed".

## A8.13 Decisions only the user can make **[ASK]**

1. **H1 owner.** Who confirms `req.lb.schengen` against Annex I (and, while there, the other `SEED` rows such as `req.lb.gb`)?
2. **LEAN_TEXT.** Remove it from the default (recommended; it already produced two semantic errors) or keep it with the hardened validator?
3. **Dining names.** Promote OSM-first vegetarian candidates (A8.L2) into this cycle? Separately: should AI restaurant names that place-verify NOT_FOUND be dropped instead of flagged? That changes the A6 "keep and flag" decision.
4. **Tier cut-off.** `BUDGET_TIER_MID_MIN_RATIO = 1.0` (MID only when the MID ground cost fits) vs the reviewer's 0.7. 1.0 is recommended.
5. **Data curation.** Who sources `intercity_rail_per_km`, `rail_operators` URLs, `plug_types` (IEC) and the diet phrase rows? Is "one source plus `last_checked` per row" still enough?

## A8.14 Ordered tasks

**P** means the task can run in parallel within its wave; **S** means serialized. Maven work is always serialized, one Java task at a time. Every Python task ends with `pytest -q` on its files plus `ruff` and `mypy` on the files it touched. Tests are offline, with hand-written fixtures only.

**Wave 0 (S)**
- **T1 Contract 1.6** (A8.11). Files: `contracts/openapi.yaml`, `contracts/examples/plan_result_1_6.json`, `agent/app/models/{common,sections,result}.py`, `web/.../contract/PlanResult.java`, `Link.java`.
  - AC: new `tests/test_contract_16.py` (the example validates; 1.5/1.4/1.3 parse; new server-only fields are absent from LLM tool schemas; `FlightLabel.OTHER` is present in the flights tool schema). `ContractExamplesTest` gets a 1.6 case. Run `make test-py` and `make test-java`.

**Wave 1 (P, Python, after T1; disjoint files)**
- **T2 Data** (one owner for `data/CHECKSUMS`; needs web access to official sources): `country_facts.yaml` (new), `diet_terms.yaml`, `cost_levels.yaml`, `official_domains.yaml`, `visa_centres.yaml`, `CHECKSUMS`, plus the `services/country_facts.py` loader. **Not** `visa_requirements.yaml`.
  - AC: `tests/test_country_facts.py`, `test_cost_levels.py`, `test_visa_kb_data.py` and `make check-visa-kb` are green. Every row has a source and `last_checked`.
- **T3 Config** (A8.12): `config.py`, `docker-compose.yml`, `.env.example`.
  - AC: `test_research_config.py` covers bounds, the LEAN_TEXT removal and `NEARBY_MIN_KM < NEARBY_RADIUS_KM`. The compose/env parity test passes.
- **T4 Budget tier** (A8.1): `services/flight_figure.py` (new), `services/budget_tier.py`, `services/budget.py` (tier call, tip wording, no ids in the flight line), `orchestration/tabs.py` (re-export), `orchestration/enrich.py` (one call site only).
  - AC: A8.1 tests.
- **T5 Flight evidence** (A8.2 Python): `tools/flight_research.py`, `services/flight_data.py` (`airport_short_name`, `city_coords`), `agents/flights.py`.
  - AC: A8.2 flight tests.
- **T6 Visa channel** (A8.3 code): `orchestration/hybrid.py`, `services/visa_centres.py`, `orchestration/fallbacks.py` (`visa_fallback(channel=)` only).
  - AC: A8.3 tests except the synth note.
- **T7 Link check** (A8.4 Python): `services/netguard.py` (subclass only), `services/link_checker.py`, `services/link_policy.py`.
  - AC: A8.4 Python tests, and `test_web.py` / netguard tests stay green.

**Wave 2 (P, after the Wave 1 tasks named)**
- **T8 Hotels** (A8.5; needs T2, T3): `orchestration/tabs.py` (hotels functions only), the hotels prompt, `tools/place_verify.py` (`city_on_page`, `elsewhere`, `osm_class`), `orchestration/places.py`.
- **T9 Dining** (A8.6; needs T2): `orchestration/tabs.py` (dining functions only), `agents/prompts/dining_ai.md`.
- **T10 Itinerary and transfers** (A8.7, A8.8 item part; needs T2, T3, T5 for `city_coords`): `tools/nearby_candidates.py`, `orchestration/tabs.py` (itinerary functions only), new `services/transfers.py`, the itinerary prompts.
- **T11 Lean and intercity budget** (A8.9, A8.8 budget part; needs T4, T10): `services/lean_plan.py`, `services/budget.py` (intercity line, lean description), `orchestration/lean_text.py`.
- T8, T9 and T10 all touch `tabs.py`, in disjoint functions. Merge them in the order T8 → T9 → T10, rebasing each.

**Wave 3 (S, Python, shared orchestration files, in this order)**
- **T12 Overview and wording** (A8.10, A8.3e, A8.2d synth part): `orchestration/synthesizer.py`, `orchestration/fallbacks.py` (title, a/an, checklist adapter, highlights), `services/visa_checklist.py` (demonym), new `services/text_util.py`, `orchestration/orchestrator.py` (title assignment).
- **T13 Wiring and snapshot** (after T12): `orchestration/enrich.py`:
  - `ensure_day_trip` call, transfer insertion, uncovered-hotel notices, the per-chunk log, the budget refresh including intercity, and the `budget_level(flights=)` call already done in T4.
  - New `tests/test_plan_snapshot_cycle2.py` runs the full hybrid pipeline with the LLM stubbed (fixture outputs reproducing the review's defects: "München", Hotel Sacher site page, generic restaurant names, vegan wording, Day-4 repeat, "option R1"). It asserts:
    - title contains "Beirut"
    - "an 8-night"
    - "Lebanese passport"
    - no tlscontact/bls URL
    - budget WITHIN and tier MID
    - one flight figure with a FLOOR basis on card, overview and budget
    - no "non-stop" except "Outbound non-stop … return not checked"
    - Munich has entries or a coverage note
    - no Sacher
    - no "dairy" or "animal products"
    - the DE phrase comes from the table
    - ≥ 1 day trip ≥ 12 km
    - a transfer item to bahn.de
    - an INTERCITY line
    - no `\b[RO]\d{1,2}\b` in any user-facing string (walk the model, skip `id`, `*_id`, `source_item_id`, URLs)
    - `assert_pct_semantics`
    - no LLM call for LEAN_TEXT.
  - Also extend `test_logging_redaction.py`: none of the fixture city or place names appear in captured logs.

**Wave 4 (S, Java, one at a time, `make test-java` after each)**
- **J1 Flights.** `FlightView.java`, `plan/flights.html`:
  - The headline is `priceFigure` (fallback: the old logic) with a basis badge (FLOOR "Estimate (distance-based floor)", OBSERVED "Unverified prices seen online", QUOTED "Quoted").
  - Observations stay below. "typical upper"/"max seen" are shown only for OBSERVED.
  - Stops line: "Outbound non-stop; return not checked" when `returnStops == null` on open-jaw.
  - Label OTHER → "Other carrier".
  - The open-jaw suggestion callout.
  - `MarkdownExporter` gets the same wording.
  - AC: `FlightsTemplateTest` (headline = figure, FLOOR badge, no "from USD 114.51" when the figure differs, no "Alternative dates").
- **J2 Links and visa.** `LinkPolicy.java`, `LinkView.java`, `fragments/link.html`, `VisaView.java` (draft badge), `plan/visa.html` (steps render unchanged).
  - AC: `LinkPolicyTest`, `VisaViewTest`, `VisaTemplateTest`, and `MarkupSafetyTest` (no `style=`, no inline script).
- **J3 Hotels, itinerary, budget.** `plan/hotels.html` (coverage note), `ItineraryView.java` / `plan/itinerary.html` (TRANSFER item with a train icon and "rough planning figure"), `plan/budget.html` + `fragments/lean-plan.html` (INTERCITY line label "Between cities", "cost unknown" badge on lean items), `plan/overview.html` (title), `MarkdownExporter`, `plan-print.html`.
  - AC: `ItineraryDiningHotelsTemplateTest`, `BudgetTemplateTest`, `MarkdownExporterTest`, `PdfExporterSsrfTest` green, `UiSnapshotTest` updated.

**Wave 5 (S)**
- **T14 Docs and verification.** Update `README.md` "Current status", the `CLAUDE.md` status line (contract 1.6, A8, LEAN_TEXT off by default, H1 pending) and `SECURITY.md` (link-check exclusions, the name-only Nominatim "elsewhere" query, rail links link-only). Then run `make lint`, `make test-py`, `make test-java`, `make up`, one manual LB→DE plan with this brief, and the EG→NL R1 brief as a regression.
  - AC (LB→DE): WITHIN at MID; no TLS/BLS; no "did not respond" on VFS; Munich covered; no Sacher; vegetarian wording; a day trip; a transfer plus a "Between cities" line; no "R1"; title with Beirut.
  - AC (EG→NL): still BUDGET/OVER with the lean plan.
  - Job p50 is no worse than the A7 baseline + 10 s, and LLM calls are no more than baseline (LEAN_TEXT removed, so −1 is expected).
  - A visual mobile check at 375 px of the flights and budget tabs.
- **H1 (human, any time, independent):** see A8.12.

## A8.L Later (not in this cycle's acceptance)

- **L1 OSM-first hotels** (E5d): an Overpass `tourism=hotel|hostel|guest_house` query per stay city through the shared `OsmState`, filtered by tier (`stars` tag when present, hostels for BUDGET). The LLM picks from a numbered list, as nearby candidates do.
- **L2 OSM-first vegetarian dining** (E6a): `amenity=restaurant|cafe|fast_food` with `diet:vegetarian|diet:vegan = yes|only` per stay city, ranked `only` > `yes`, then `website` presence. The LLM selects and describes from the numbered list. The AI fallback keeps its labels. AC: ≥ 3 Berlin items with an OSM id and no "may not exist".
- **L3 Dated events** (E7c): new `data/events.yaml` (CHECKSUMS), rows `{id, city, country, name, start, end, recurrence: null|ANNUAL_FIXED_DATE, source (official city or institution page), last_checked}`.
  - Show only when the row's date lies inside the trip dates, `last_checked` ≤ 365 days old, and the source host is GOVERNMENT or the institution's own domain.
  - Rows whose `end` is in the past are dropped at load.
  - Rendered as "Event in your dates (official source), verify".
  - A city-order suggestion is offered only when an event falls on a stay boundary.
  - The LLM never writes event dates.
- **L4 `booking_required`** (E7d): curated hints for places whose official site requires registration (Reichstag dome, Neuschwanstein).
- **L5 Transit pass** (E8b): `country_facts.yaml` `transit_pass {name, price, currency, period, coverage, source, last_checked}`. When it covers the stay, local transport is capped at the pass price × the months touched.
- **L6** A per-centre `appointment_lead_days` in `visa_centres.yaml` (VFS Beirut in spring).
- **L7** A DE `funds_daily` row from the official EU reference-amounts notice (official source only; the review's figure is secondary).

## A8.15 Risks

- **Under-costing a luxury traveller with no star preference.** Accepted: stars are the explicit signal, and the UI shows the tier and its reason.
- **Fewer flight observations** (stricter direction and leg checks). The floor covers it and is labelled.
- **Nominatim load from the "elsewhere" check.** It is capped by `place_verify_max_nominatim`, cached, paced, and runs only for site-verified-without-city hotel and restaurant names.
- **The generic-name filter dropping a real place called "Green Garden".** Low impact (the name would be dropped with a count), and L2 replaces the heuristic.
- **Rail rate variance.** Every rail figure is labelled "rough planning figure", and a missing rate means no line plus a warning, never an invented figure.
- **Data staleness** (walk-in hours, plug tables, phrases): `last_checked` on every row; walk-in hours are shown "as stated by the embassy on {date}".
- **Contract drift.** T1 goes first and alone; later tasks may not add fields without amending A8.11 and T1's tests.
