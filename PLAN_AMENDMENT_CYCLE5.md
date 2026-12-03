# PLAN amendment A11: cycle 5 hygiene (Cairo to Amsterdam and Beirut to Berlin/Munich review, after A10)

**Precedence:** this overrides `PLAN.md` and A1 to A10 where they conflict. The input is `CYCLE_REVIEW_5.md`, cited as R1..R8 (its ranked enhancements 1 to 8). R9 and R10 are not code work in this cycle.

**Hard rules from `CLAUDE.md` / `SECURITY.md` (unchanged):** the HMAC between web and agent; the SSRF guard (`services/netguard.py`, `tools/web.py`); the official-domain allowlist for visa fetches; URL provenance and output sanitisation in web; no PII in logs or queries; no passport numbers; secrets from env only; only `web` is published, on 127.0.0.1; `contracts/` is the single source of truth.

**Fetch sources (unchanged):** no new network host, no new query type, no new fetch. Nothing in A11 adds a SearXNG query, a Nominatim lookup or a page fetch. Organiser URLs stay link-only. No Wikipedia or Wikivoyage. A 403, 429 or challenge is never retried.

**Scope binding (lead's brief, 2026-12-02):** a short hygiene cycle on R1 to R8 only, as listed in A11.1 to A11.8, plus regression tests and an end-to-end snapshot for both briefs (A11.SNAP). Everything else is in A11.L (later) or A11.ASK (needs the user).

**Contract:** **no contract change.** The contract stays **1.8**. All new outputs are either free-code `Warning_` rows (`code` is a plain string in the contract), text, internal fields or curated-file fields. Engineers must not add a contract field in this cycle. If one turns out to be needed, stop and amend this plan first (contracts + Pydantic + Java records together, then both test suites).

**Config:** no new environment variable.

---

## A11.0 Code facts this plan relies on (checked 2026-12-02 against the working tree)

### Labels (R1)
1. `web/.../templates/fragments/link.html:18-24` `indicative(lv, text)` always prints the warning badge "Not an official site". It is used by `fragments/ai-label.html:23` (the OSM link of a VERIFIED place), `fragments/entry-glance.html:58` (Passport Index checker) and `plan/visa.html:331` (dataset attribution). `ext(lv)` prints the badge only when `lv.warning() == 'UNOFFICIAL'`.
2. `web/src/test/.../view/ItineraryDiningHotelsTemplateTest.java:192` currently **asserts** the badge on the OSM link ("OSM link keeps the non-official treatment"). It must be inverted.
3. `orchestration/enrich.py:1250-1266` `_place_meals(self, req, sections, on_section)` publishes ITINERARY **and** DINING with `ai_written_warning(...)` whenever any day has meals. It has no `res` argument. `Orchestrator._publish_tab` (`orchestrator.py:253-265`) appends that warning to `job.warnings`, so a rule-based itinerary or dining tab gets the MEDIUM "written by an AI model" warning. The other republish sites (`enrich.py:904, 1006, 1058`) already choose by `step in res.ai_tabs`.
4. `orchestration/tabs.py:1215-1216` puts `AI_LABEL` ("AI-suggested, may not exist, verify.", `tabs.py:92`) into `Restaurant.notes` for named AI rows. `places.apply_dining` (`places.py:120-136`) sets `verification` but never touches `notes`. `VerifyStatus` is `VERIFIED | NOT_FOUND | UNCHECKED | DISTRICT` (`models/sections.py:301-305`).
5. `VisaView.anyReadLive()` (`VisaView.java:187-189`) looks only at the `live` rows. `plan/visa.html:306-307` prints "No official page was read automatically this time" otherwise. `EntryResearchInfo` (Java `PlanResult.java:107-110`) has `outcome` and `reason`; `reason == null` with `outcome == FOUND_OFFICIAL` means the page was fetched in this run (A10.1).
6. The text "The offline entry-type table is missing from this installation" is `services/visa_requirements.py:61-62` (`TEXT_TABLE_MISSING`, `TEXT_TABLE_MISSING_NO_SEARCH`) and `services/passport_index.py:349`. `tests/test_visa_research_wiring.py:92` asserts the first string.

### Seasonal (R2)
7. `services/seasonal.py:276-279`: an ANCHOR is placed in-city only with a point **and** a city centre, otherwise `continue` without trace. Two more silent drops exist: `already_in` (`:280`) and "day full of real places" (`:306`). `daytrip_candidate` (`:321`) also needs the point. The only logs are `seasonal_match n_rows ...` (`enrich.py:1169`) and `seasonal_insert n_event ...` (`enrich.py:1050`).
8. `place_in_city` picks `min(targets, key=(real places, day))` (`seasonal.py:291`), so on a rule-based itinerary (0 real places everywhere) an event lands on the **first** day of its window.
9. `matches()` (`seasonal.py:200-217`) keeps an EVENT outside the day's city only by tag overlap. Nothing reports a near miss. `Enricher._seasonal` returns early when `ms` is empty (`enrich.py:1099-1100`).
10. The loader `_row()` (`seasonal.py:132-161`) **ignores unknown keys**, so a new YAML key without loader support would be silently dropped. The file is SHA-256 pinned in `data/CHECKSUMS` (fail closed).
11. `DayInfo` is `day, date, city, kind` (`services/day_plan.py:11-16`); `day_infos(brief)` derives the city of each date from `city_plan[i].check_in`. `CityStop` has `check_in`, `check_out`, `nights` (`models/brief.py:26-34`).
12. `_l0_nearby` (deterministic or skipped AI itinerary) runs **before** `_finalize_itinerary` (`enrich.py:338-339`), so a rule-based day trip is already on the itinerary when `place_in_city` runs.

### Itinerary hygiene (R3)
13. No step sorts `day.items`. `_rule_fill` (`tabs.py:518-528`), `place_in_city` (`seasonal.py:305`) and `relocate_wrong_city` (`tabs.py:613`) append or insert. `TimeOfDay` = `MORNING, MIDDAY, AFTERNOON, EVENING, NIGHT` (`models/sections.py:170-175`); `time_of_day` may be None.
14. `tabs.add_nearby_to_rule_itinerary` (`tabs.py:551-568`) inserts the day trip at index 0 **without** removing the filler lines; `ensure_day_trip` (`tabs.py:666`) removes them. `_is_filler` is `tabs.py:622-626`.
15. The lean trimmer classifies fillers as UNKNOWN (no cost), **not** PAID (`services/lean_plan.py:103-116`). The text "N paid item(s) dropped from this day" is the Java template `fragments/lean-plan.html:95`, which counts **all** `dropped_item_ids` (`lean_plan.py:255, 269`).
16. The empty meal slot is produced by `services/meal_placement.assign` (`meal_placement.py:126-135`: `Meal(slot, "")` when the city has restaurants with coordinates) and rendered by Java `ItineraryView.meal()` as "No researched restaurant within walking distance; see the dining tab" (`ItineraryView.java:20, 137-138`). `MarkdownExporter.java:608-618` uses the same rows. `ItineraryViewTest.java:83-85` asserts a `none` dinner row.

### Chunked itinerary (R4)
17. `enrich._itinerary_chunked` (`enrich.py:522-638`): on `text is None` (scheduler refusal) it `break`s (`:568-569`); there is no retry with fewer days. `chunk_max_tokens(plan, days, settings)` = `40 + len(days) × (50 + 30 × chunk_max_items)` clamped (`tabs.py:754-757`).
18. `tabs.assemble_itinerary` rejects with `R_TOO_FEW_DAYS` when AI days < `MIN_DAYS_PRESENT = 0.7` × `n_gen` (`tabs.py:89, 712-713`). So a 1-day retry alone would almost never publish anything (see A11.0b). `tests/test_enrich_itinerary_chunks.py:119-131` asserts today's fallback after 3 of 10 days.

### Flights (R5)
19. `tools/flight_research._figure_low` (`flight_research.py:784-798`) filters `outlier`, `ROUTE_MINIMUM`, `ROUND_TRIP` only. `_Seen` (`:311-314`) has `obs, carrier, medium`; no direction. `_direction_ok` (`:496-510`) **accepts** an open-jaw text "R to O" (e.g. "Munich to Beirut") as the return leg, so a MUC-origin round-trip teaser reaches the low end.
20. `budget._compute` uses `lean_flight_figure(opt)` for LEAN and adds "(lowest round-trip teaser seen × season factor; not a dated fare)" (`budget.py:397-416`). The lean note is `lean_plan.LEAN_FIGURES_NOTE` "Realistic minimum for these dates, …" (`lean_plan.py:35`, set at `budget.py:870, 876`). Java prints the fixed heading "Realistic minimum for these dates:" (`lean-plan.html:103`, `MarkdownExporter.java:822`).
21. The synth flight facts carry `price` = the figure only (`synthesizer.py:95-115`); `fallbacks.deterministic_highlights` prints only the figure (`fallbacks.py:458-478`).

### Budget, reviews, vegetarian web rows (R6 to R8)
22. `budget.py:558-576` adds `day_trip_transport_pp × riders × day-trip days` to LOCAL_TRANSPORT **only if lean**. AS_PLANNED gets the plain table or the itinerary daily estimate (`:554-556`, `:584-585`). `day_trip_transport_pp` is tier-independent (`cost_levels.py:197-204`). `_attach_lean` has `cat_total` (`budget.py:809-810`) and receives `ctx` from `_compute` (`:794`).
23. `tools/restaurant_research._reviews` (`restaurant_research.py:179-212`) accepts a result when every name token (`_name_tokens`, generic words removed) occurs anywhere in title + snippet. "De Koffiehuis" reduces to `koffiehuis`, so "Koffiehuis De Hoek" passes.
24. `tools/veg_candidates.find_web_veg` returns `WebVegResult(by_city, searches, candidates, lookups, verified)` (`veg_candidates.py:55-60, 125-178`) and logs counts only. `Enricher._veg_web_rows` returns `[]` silently when time is short (`enrich.py:947-948`) or on an exception. No warning tells the user why there are zero web rows; `OSM_BUSY` only covers the Overpass part.

## A11.0b Review claims rejected or corrected

| Claim | Verdict | What A11 does |
|---|---|---|
| R1c "strip `AI_LABEL` when VERIFIED (or SOURCE_CONFIRMED)" | **Corrected** | There is no SOURCE_CONFIRMED status. "Confirmed by a source page" is VERIFIED without an OSM link (`ai-label.html:22`). Strip on VERIFIED only. |
| R1d "add the source page to the live rows" | **Changed** | Live rows are per checklist source. A11 adds one honest sentence instead (A11.1d). |
| R2a "root cause: the Nominatim lookup failed" | **Not provable** | Three silent drop paths exist (fact 7). A11 logs a per-row outcome and adds `in_city` so a stay-city anchor needs no point. |
| R2c "same country, different stay city → reversing would include it" | **Tightened** | The hint is **computed**: only for 2-stop trips, and only when the reversed order (re-derived with `day_infos`) puts a FULL day of the event's city inside its window. |
| R3b "the lean trimmer counts fillers as paid items" | **Wrong mechanism** | Fillers are UNKNOWN, not PAID (fact 15). The Java label counts every dropped id. A11 removes fillers from `dropped_item_ids` and fixes the label. |
| R3c "`places.place_meals` writes a no-restaurant row" | **Corrected** | The empty slot comes from `meal_placement.assign`; the sentence is Java (fact 16). A11 collapses it in `ItineraryView` (payload unchanged). |
| R4 "retry once with a 1-day chunk → ≥ 1 AI day in `ai_tabs`" | **Incomplete** | The 70% rule (fact 18) would reject it. A11 relaxes the rule **only** when the step stopped for time and no chunk was invalid. |
| R4 "optionally reserve a budget share for ITINERARY" | **Deferred (A11.L1)** | Not needed for the acceptance; touches the pre-LLM phase. |
| R5a "keep only observations whose parsed origin is `req.origin_iata`" | **Corrected** | Observations carry no parsed origin (fact 19). A11 records a per-observation `from_origin` flag from the title/snippet legs. |
| R6 "call `_veg_osm` before the LLM loop; `max_results=15`; widen AGGREGATORS" | **Out of scope (A11.L2)** | The lead's scope is "show a reason when the web step yields zero rows". |
| R6 "`VegWebReason` enum in the contract" | **Changed** | No contract change: the reason is an internal enum, one INFO warning and one log line. |
| R8b lean activities "free" for district/filler/verified rows (A10.L5) | **Out of scope (A11.L3)** | Not in the lead's list. |
| Review §7 "contract change for a new warning code" | **Rejected** | `Warning_.code` is free text in 1.8; no schema change is needed. |

All other R1 to R8 facts were confirmed at the cited lines (enrich.py:1263-1265, tabs.py:1216-1217, VisaView.java:187, seasonal.py:276-279/291/214-215/321, tabs.py:566/666, budget.py:558-570, restaurant_research.py:181-192, flight_research.py:784-798).

---

## A11.1 R1: labels

### (a) OSM evidence link without the warning badge (Java)
Files: `templates/fragments/link.html`, `templates/fragments/ai-label.html`.
- New fragment `evidence(lv, text)` in `link.html`: identical to `indicative` but **without** the badge span (link with `target="_blank" rel="noopener noreferrer nofollow"`, then `<span class="link-domain">`). Comment: "Positive evidence link (OpenStreetMap object of a checked place). Never Official, never a warning."
- `ai-label.html:23` uses `fragments/link :: evidence(${links.osm(v)}, 'View on OpenStreetMap')`.
- `indicative` is unchanged and stays on the Passport Index checker and the dataset attribution.
- Tests:
  - `ItineraryDiningHotelsTemplateTest.verifiedPlacesDropTheAiNoteAndShowTheOsmBadgeWithALink`: line 192 becomes `assertFalse(rest.contains("Not an official site"))` plus `assertTrue(rest.contains("openstreetmap.org"))` (domain still shown).
  - New `osmEvidenceLinkHasNoWarningBadge` (same class): in the rendered itinerary pane, the substring from each `place-verified` to the next `</li>` contains no `text-bg-warning`.
  - `VisaTemplateTest` lines 127 and 204 stay green (checker keeps the badge).

### (b) No AI warning from meal placement on a rule-based tab (Python)
File: `orchestration/enrich.py` (`_place_meals` and its call at line 337).
- Signature becomes `_place_meals(self, req, sections, res, on_section)`.
- Warnings: `ai_written_warning(STEP_ITINERARY) if STEP_ITINERARY in res.ai_tabs else rule_based_warning(STEP_ITINERARY)`, and the same for `STEP_DINING`.
- Test `test_place_meals_rule_based_warning` (`tests/test_enrich_places.py`): extend the `on_section` of `run_enrich` (`tests/test_enrich_tabs.py:162`) to also append `("warning", warning.code)` when `events` is given. Run with `patch_verify(monkeypatch)`, `FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE})` (itinerary invalid, dining valid). Assert: some day has meals; `("warning", "ITINERARY_AI_WRITTEN") not in events`; `("warning", "ITINERARY_RULE_BASED") in events`; `("warning", "DINING_AI_WRITTEN") in events`.

### (c) No "may not exist" text on a verified restaurant (Python)
File: `orchestration/places.py` (`apply_dining`).
- After `rest.verification = r.verification`: when `r.verification.status is VerifyStatus.VERIFIED` and `rest.notes`, remove the exact `AI_LABEL` text (local import `from app.orchestration.tabs import AI_LABEL` inside the function), collapse whitespace, strip; empty → `None`. NOT_FOUND and UNCHECKED keep the text.
- Tests (`tests/test_enrich_places.py`):
  - `test_verified_restaurant_notes_drop_ai_label`: in `test_places_verified_flagged_and_meals_placed`'s setup, every `ai_rest` has `"may not exist" not in (r.notes or "")`.
  - `test_unverified_restaurant_keeps_ai_label`: `patch_verify` answering NOT_FOUND for restaurants → `AI_LABEL` still in `notes`.

### (d) Live-check sentence when the entry rule was read in this run (Java)
Files: `view/VisaView.java`, `templates/plan/visa.html`, `export/MarkdownExporter.java` (only if it prints the same sentence; grep "No official page was read").
- New last record component `boolean entryReadLive` = any `plan.visa().entryResearch()` row with `"FOUND_OFFICIAL".equals(outcome)` and `reason == null`. `EMPTY` passes `false`.
- `visa.html:306-307`: if `anyReadLive()` → unchanged; else if `entryReadLive()` → "The entry rule above was read from an official page for this plan. The checklist sources below were not read automatically: open the links to check them yourself."; else unchanged.
- Test `VisaViewTest.entryReadLiveFromResearch`: a payload with `entry_research=[{outcome: FOUND_OFFICIAL, reason: null}]` and no live rows → `entryReadLive()` true; with `reason: "CACHED"` → false. `VisaTemplateTest.liveCheckSentenceWhenEntryRead`: the rendered tab does not contain "No official page was read automatically" for the first payload.

### (e) Passport-index wording (Python)
Files: `services/visa_requirements.py:61-62`, `services/passport_index.py:349`, `tests/test_visa_research_wiring.py:92`.
- `TEXT_TABLE_MISSING` = "This installation does not include a passport-index table, so we searched official pages for this rule."
- `TEXT_TABLE_MISSING_NO_SEARCH` and the `passport_index.py:349` text = "This installation does not include a passport-index table. Confirm the entry rule on the official source."
- Update the assertion at `test_visa_research_wiring.py:92`; add `test_table_missing_wording_not_a_fault` asserting neither text contains "missing".

## A11.2 R2: seasonal rows

Files: `services/seasonal.py`, `data/seasonal_highlights.yaml`, `data/CHECKSUMS`, `orchestration/enrich.py` (`_seasonal`, `_finalize_itinerary` seasonal block; wiring in T6).

### (a) Per-row outcome log, and `in_city` anchors
- **Loader** (`_row`), two optional keys, validated (anything else → `SeasonalError`, file fails closed):
  - `in_city`: must be a YAML bool if present; allowed only when `kind == ANCHOR`. `SeasonalRow.in_city: bool = False`.
  - `weekday`: int 1..7 (ISO) if present; allowed only when `kind == EVENT`, `date_to` is not None and `(date_to - date_from).days <= 13`. `SeasonalRow.weekday: int | None = None`.
  - Add both fields to the frozen dataclass with defaults (append at the end so existing constructors keep working).
- **Placement** `place_in_city(..., outcomes: dict[str, str] | None = None)`:
  - ANCHOR with `in_city` → the point check is skipped (the item uses the existing Google Maps search link; no OSM link).
  - ANCHOR without `in_city`: as today, but record `NO_POINT` (point None), `NO_CENTRE` (centre None) or `OUTSIDE_CITY` (distance > `min_km`).
  - Record `ALREADY` (`already_in`), `NO_FULL_DAY` (no target), `DAY_FULL` (`:306` not added) or `PLACED`.
  - `outcomes[row.id] = <value>` when `outcomes` is given. Return value unchanged (count).
- `daytrip_candidate` returns None when `row.in_city`.
- **Geocode status** in `Enricher._seasonal`: the inner `geocode()` returns `(geo, status)` with status `HIT | MISS | CAP` (lookup cap) `| NO_TIME` (`left <= 1`) `| DOWN` (`_Down`) `| OFF` (`place_verify_enabled` false or `seasonal_max_lookups == 0`). Keep `self._seasonal_geo: dict[str, str]` (row id → status). A queued day-trip candidate sets `self._seasonal_outcome[row.id] = "DAYTRIP_QUEUED"`.
- **One log line per row** at the end of the seasonal block of `_finalize_itinerary` (after `place_in_city`), for every matched row: `logger.info("seasonal_row id=%s outcome=%s geo=%s", row.id, outcome, geo)`. Precedence: `DAYTRIP_QUEUED` over `OUTSIDE_CITY`. Rows of a stay country that did not match log `outcome=NOT_MATCHED geo=NONE` (or `NEAR_MISS`, see c) from `_seasonal`.
  - Row ids are curated data (e.g. `de.pergamonmuseum_reopening`), never traveller or model data. No place name, no city, no date in the line.
- **Data (T1):** `de.pergamonmuseum_reopening` gets `in_city: true` (structural fact: the museum is in Berlin, the row's city). No other row gets it; Keukenhof must not.

### (b) Best day for a window event or an open anchor
- New pure `seasonal.best_day(row, targets, by_day) -> tuple[DayInfo, bool]` (bool = weekday rule used), called by `place_in_city` instead of the `min(...)` at `:291`:
  1. If `row.weekday` and some target has `date.isoweekday() == row.weekday`, keep only those (flag True).
  2. Drop targets whose day already has a `day_trip` item, unless that leaves none.
  3. `mid = (first.toordinal() + last.toordinal()) / 2` over the remaining target dates.
  4. Pick `min(key=(real places, abs(date.toordinal() - mid), day))`. Never "earliest" unless it is also the middle.
- When the flag is True, `item_description(row, weekday_note)` appends: " The organiser says it takes place on a {Weekday}; the only {Weekday} in your dates is {d} {Month}." (`"the first … in your dates"` when several match). Weekday name from `calendar.day_name`. Cap 600 as today.
- **Data (T1):** `nl.bloemencorso_bollenstreek` gets `weekday: 6` **only if** the T1 engineer re-opens `https://bloemencorso-bollenstreek.nl/en/` and the page still says the parade is held on a Saturday every year. If the page is unreachable (403, challenge, timeout: no workaround) or the sentence is gone, ship without `weekday`; the code then uses the middle day (16 April). Update the YAML header comment: "`weekday` is set only when the organiser's own page states the weekday; the 2027 parade date itself is not stated." Keep `last_checked` as the date actually read.

### (c) Near-miss hint when the reversed city order would catch an event
- New pure `seasonal.near_misses(rows, brief) -> list[NearMiss]` (`NearMiss`: frozen dataclass `row, day: date, other_city: str, first_city: str, second_city: str`):
  - Only when `len(brief.city_plan) == 2` and the two stops have different cities.
  - Reversed brief: `brief.model_copy(update={"city_plan": [s2r, s1r]})` where `s2r = city_plan[1]` with `check_in=start`, `check_out=start + nights2`, and `s1r = city_plan[0]` with `check_in=start + nights2`, `check_out=end` (`start`, `end` from `brief.resolved_dates`; nights kept).
  - For each `EVENT` row whose `country` equals a stop country and whose `city` folds equal to one of the two stop cities: skip when any original `day_infos(brief)` day inside the window is in `row.city`. Otherwise take the first reversed `day_infos` day inside the window with `city == row.city` and `kind == "FULL"`; if found, emit a `NearMiss` with `other_city` = the original city on that date.
  - No tag filter (same as A10.6 rule (i): an event in a stay city needs none).
- `Enricher._seasonal` computes it **right after** `rows = seasonal.load()` and **before** the `if not ms: return` and before the budget gate (pure, no network). At most 2 hints. Each adds one INFO `Warning_` code `SEASONAL_NEAR_MISS` to `self._extra_warnings`:
  "{row.name} is in {row.city} on {d} {Month YYYY}; your plan has you in {other_city} that day. Visiting {first_city} first and {second_city} second would include it. This is a suggestion only; your plan keeps your order."
- The plan, the cities and the dates are never changed.

### Tests (`tests/test_seasonal.py`)
- `test_in_city_and_weekday_loader_rules`: `in_city` on an EVENT, `weekday: 8`, `weekday` on an open-ended row, `in_city: "yes"` each fail the whole file (use `_dir_with`).
- `test_anchor_without_a_point_is_not_placed` → **rename** `test_in_city_anchor_without_point_is_placed`: the shipped Pergamon row with point None → returns 1, a SIGHT item on a Berlin FULL day with "from 4 June 2027", `outcomes["de.pergamonmuseum_reopening"] == "PLACED"`.
- `test_anchor_without_point_not_in_city_not_placed`: Keukenhof, point None → 0, outcome `NO_POINT`.
- `test_b1_event_on_middle_day_without_weekday`: Bloemencorso row with `weekday=None` (use `dataclasses.replace`), B1 rule section → item on 2027-04-16.
- `test_b1_event_on_stated_weekday`: `replace(row, weekday=6)` → item on 2027-04-17; description contains "the only Saturday in your dates is 17 April".
- `test_event_avoids_day_trip_day`: a B1 section whose 2027-04-16 has a `day_trip` item → the event goes to 2027-04-15 or 2027-04-17 (the nearest non-trip day to the middle; assert != 16 and within the window).
- `test_b2_near_miss_fete`: B2 brief (Berlin 4 nights then Munich) → exactly one `NearMiss`, `row.id == "de.fete_de_la_musique_berlin"`, `day == 2027-06-21`, `other_city == "Munich"`, `first_city == "Munich"`, `second_city == "Berlin"`.
- `test_no_near_miss_when_already_in_city` (B2_REV order) and `test_no_near_miss_three_cities` (3 stops) → `[]`.
- `test_b1_no_near_miss` (one city) → `[]`.
- The checksum test stays green after regeneration.

## A11.3 R3: itinerary hygiene

### (a) Items sorted by time of day
- New pure `tabs.sort_day_items(section) -> int` (days whose order changed). Stable sort per day with key: `-1` for `item_kind == TRANSFER`, else `MORNING 0, MIDDAY 1, AFTERNOON 2, EVENING 3, NIGHT 4, None 5`.
- Called at the end of `_finalize_itinerary` (after `insert_transfers`, before `if not changed: return`); `changed += n`.
- Tests (`tests/test_itinerary_hygiene.py`, new): `test_sort_morning_before_afternoon` (B1 Day 3 fixture: rule items Morning, Afternoon plus an appended Morning event → order MORNING, MORNING, AFTERNOON; the event keeps its relative order after the first morning item); `test_sort_transfer_first` (B2 Day 5 with an EVENING item before the transfer); `test_sort_is_stable_for_none`.

### (b) No filler lines on a day-trip day (rule itinerary)
- `add_nearby_to_rule_itinerary`: before inserting, `day.items = [x for x in day.items if not _is_filler(x, first.city)]`; after inserting, cap at `MAX_DAY_ITEMS`.
- `lean_plan.trim_itinerary`: filler items (local import `from app.orchestration.tabs import _is_filler`) are excluded from `dropped` (so from `dropped_item_ids` and the counts). They are still not kept.
- Java `fragments/lean-plan.html:95`: text becomes `{n} item(s) left out of this day` (the count is not "paid" only). Same wording in `MarkdownExporter` if it prints it.
- Tests: `tests/test_nearby_candidates.py:157-159` add `assert all(not tabs._is_filler(x, "Paris") for x in first_full.items)`; new `test_lean_fillers_not_counted_as_dropped` (`tests/test_lean_plan.py`): a day with a day trip and two `fb` fillers → `dropped_item_ids == []`. `BudgetTemplateTest` (or the lean fragment test): the old "paid item(s) dropped" string is absent.

### (c) One note instead of repeated empty meal rows (Java)
Files: `view/ItineraryView.java`, `templates/plan/itinerary.html`, `export/MarkdownExporter.java`.
- `ItineraryView` becomes `record ItineraryView(List<DayRows> days, int noRestaurantDays)`. `meal()` no longer returns a row for an empty `restaurantId`; `of()` counts the days that had at least one empty slot. `EMPTY = new ItineraryView(List.of(), 0)`. `MealRow.none` stays (always false now) to keep the record shape; mark it `@Deprecated` in a comment only.
- `itinerary.html`: above the day list, when `itineraryView.noRestaurantDays() > 0`, one muted line: "On {n} day(s) no researched restaurant is within walking distance of the plan; see the dining tab." Markdown prints the same line once under the Itinerary heading.
- The agent payload (`DayMeal` with empty id) is unchanged.
- Tests: `ItineraryViewTest` lines 83-85 become `assertEquals(1, v.noRestaurantDays())` and "day 0 has no meal row with `none()`"; new `ItineraryDiningHotelsTemplateTest.emptyMealSlotsCollapseIntoOneNote`: a payload with 3 days of empty slots → the rendered tab contains `NO_RESTAURANT` text 0 times and the note once.

## A11.4 R4: smaller chunk before giving up

File: `orchestration/enrich.py` (`_itinerary_chunked`), `orchestration/tabs.py` (`assemble_itinerary` parameter).
- Iterate over a mutable queue: `queue = [list(c) for c in chunks]`, `shrunk = False`, `stopped_for_time = False`.
- On `text is None`: if `not shrunk and len(days) > 1` → `shrunk = True`, `queue = [[d] for d in days] + [[d] for c in remaining_chunks for d in c]`, log `llm_chunk_shrunk chunk=%d days=1` (counts only) and continue with the first 1-day chunk. Otherwise `stopped_for_time = True` and `break`.
- Also set `stopped_for_time = True` on the phase-cutoff break (`:548-550`) and the `TokenBudgetExceeded` break.
- `assemble_itinerary(..., min_present: float = MIN_DAYS_PRESENT)`. `_itinerary_chunked` passes `min_present=0.0` when `stopped_for_time and not reasons and ai_days`, else the default. With `min_present=0.0`, any AI day is accepted; days not generated stay rule-based and are listed by the existing `ITINERARY_PARTIAL_AI` warning (`res.itinerary_rule_days`).
- Unchanged: one outcome per step; `ran == 0` → SKIPPED (or TIMEOUT); invalid chunks keep the 70% rule.
- Tests (`tests/test_enrich_itinerary_chunks.py`; monkeypatch `DeadlineScheduler.decide` to a fake returning `Decision(run=..., estimate_s=1.0, remaining_s=999.0)`):
  - `test_first_chunk_refused_retries_one_day_chunks`: run only when `max_tokens <= tabs.chunk_max_tokens(plan, [1], settings)` → 10 one-day calls (`len(itin_calls(rt)) == 10`), `"ITINERARY_PARTIAL_AI" not in codes(res)`, `STEP_ITINERARY in res.ai_tabs`.
  - `test_one_day_chunks_until_time_runs_out`: the fake also refuses after 2 accepted calls → 2 AI days, `"ITINERARY_PARTIAL_AI" in codes(res)` and `res.itinerary_rule_days == [3, …, 10]`.
  - `test_refuses_everything_as_today`: `run=False` always → `sections[ITINERARY] is originals[ITINERARY]`, step in `res.steps_skipped`.
  - `test_invalid_chunks_keep_70_percent_rule`: the existing `test_below_the_70_percent_share_over_all_days_falls_back` stays green unchanged.
  - **Update** `test_the_scheduler_stops_new_chunks_and_never_exceeds_the_budget`: still `len(rt.calls) == 1` and `clock() - t0 <= 300`, but now the 3-day partial is published: `"ITINERARY_PARTIAL_AI" in codes(res)` and `rule_day_numbers(...) == [4, …, 10]`.

## A11.5 R5: flight low end and lean figure sanity

Files: `tools/flight_research.py`, `services/budget.py`, `services/lean_plan.py`, `orchestration/synthesizer.py`, `orchestration/fallbacks.py`.
- **(a) Direction per observation.**
  - `_Seen` gets `from_origin: bool | None = None` (internal).
  - In `_process_results`, with `eo, ed, er = _eps(run)`: `fwd = _leg(route_text, eo, ed)`; `other = _leg(route_text, ed, eo) or (er is not None and (_leg(route_text, er, eo) or _leg(route_text, er, ed)))`; `from_origin = True if fwd else (False if other else None)`. Pass it through `_add_observations(..., from_origin=...)` into each `_Seen`. Fetched-page observations keep None.
  - `_figure_low`: keep `s.from_origin is True` for an open-jaw request (`run.req.return_origin_iata`), and `s.from_origin is not False` otherwise.
  - **Sanity floor:** new constant `LOW_END_MIN_RATIO = Decimal("0.4")`. Return None when `low < LOW_END_MIN_RATIO × figure`. Log nothing new (the option simply has no low end).
- **(b) Lean wording when the low end is used.**
  - `_compute` sets `lean_ctx["flight_low_end"] = low_end` (LEAN only).
  - New `lean_plan.LEAN_FIGURES_NOTE_LOW = "Lowest plausible for these dates: the flight is the lowest round-trip teaser seen, not a dated fare (rough planning figures)."` `budget.py:870, 876` use it when `ctx.get("flight_low_end")`.
  - Java `lean-plan.html:103` and `MarkdownExporter.java:822`: the heading reads "Lowest plausible for these dates:" when `minimumNote` starts with "Lowest plausible", else unchanged.
- **(c) Overview and highlights carry the range.**
  - `synthesizer.flights_summary_payload` facts (`synthesizer.py:93-115`, also read by the SYNTH overview) add `"price_low": _money(o.figure_low) if o.figure_basis == FigureBasis.FLOOR else None` (a number from the payload, so the grounding check accepts it).
  - `deterministic_highlights`: for FLOOR with `figure_low`, `price = ", about {low} to {figure} (estimate; low end from teaser prices)"`.
- Tests:
  - `tests/test_flight_research_a8.py`: `test_open_jaw_wrong_origin_teaser_no_low_end` (request BEY→BER, return MUC; result title "Munich to Beirut round trip flights from $263") → every option `figure_low is None`. `test_open_jaw_origin_round_trip_low_end` ("Beirut to Berlin round trip flights from $300") → `figure_low` set. `test_reverse_round_trip_no_low_end` (CAI→AMS request, "Amsterdam to Cairo round trip from $281") → None. `test_low_end_below_ratio_dropped` ($99 round trip CAI→AMS) → None. `test_floor_low_end_b1` stays green (341.55).
  - `tests/test_budget_a9.py`: `test_lean_note_lowest_plausible_when_low_end` and `test_lean_note_realistic_without_low_end`.
  - `tests/test_overview.py`: `test_flights_payload_has_price_low` (`synthesizer.flights_summary_payload` → `picks.cheapest.price_low.amount == "341.55"` for a FLOOR option with `figure_low`, None without) and `test_highlight_shows_floor_range` (`fallbacks.deterministic_highlights` line contains "341" and "to 680").

## A11.6 R6: lean local transport ≤ as planned (R8a)

File: `services/budget.py`.
- **AS_PLANNED day-trip transport.** In `_compute`, when `not lean` and `itinerary` is given, right **after** `_apply_transit_pass(...)` and before BETWEEN CITIES: for each stop, `k` = itinerary days in that city (`day.city` folds equal) with any `item.day_trip`. If `k` and `r = cl.lookup(st.country, tier)` has `day_trip_transport_pp`, add one line: category LOCAL_TRANSPORT, description "Day-trip transport: {k} day trip(s), regional return fare per adult (rough planning figure)", amount `day_trip_transport_pp × riders × k` USD, `Basis.ESTIMATED`, `EstimateKind.COST_TABLE`, `tier_=cost_tier`. Missing key → no line (never invented).
- **LEAN description.** When `trip_days` is non-empty and the key was used, append "; includes {k} day trip(s) (rough planning figure)" to the lean LOCAL_TRANSPORT table line (same pattern as `budget.py:573-576`).
- **Guard.** In `_attach_lean`, after the lean section is computed: if `cat_total(lean_sec, LOCAL_TRANSPORT) > cat_total(section, LOCAL_TRANSPORT)`, log `lean_category_above_planned category=LOCAL_TRANSPORT` (enum only). No figure is changed silently.
- Tests (`tests/test_budget_a9.py`): `test_planned_includes_day_trip_transport_nl` (NL, one day-trip day, 1 rider → a planned line of USD 30 with "Day-trip transport"); `test_lean_transport_not_above_planned_b1` (B1-like itinerary with the Keukenhof day trip → planned LOCAL_TRANSPORT sum ≥ lean sum, and caplog has no `lean_category_above_planned`); `test_no_key_no_day_trip_line` (FR: key omitted → no line).

## A11.7 R6: review snippet needs a proper name match (R7)

File: `tools/restaurant_research.py`.
- New pure `title_names_place(name: str, city: str, title: str) -> bool`:
  1. `lead` = `pm.fold(title)` cut at the first of `" - "`, `" | "`, `" – "`, `" — "`, `": "`, `" · "`.
  2. `clean(s)`: replace punctuation with spaces, drop the folded city tokens and the noise words `{restaurant, restaurants, cafe, bar, bistro, brasserie, eatery, diner, review, reviews, menu, tripadvisor, photos}`, collapse spaces.
  3. True iff `clean(lead) == clean(pm.fold(name))` and that string is not empty.
- `_reviews`: replace the token-subset test (`:191-193`) with `title_names_place(t.name, t.city, title)`. Snippet sources and page fetches both require it.
- Tests (`tests/test_restaurant_research.py`): `test_review_title_other_venue_rejected` ("Koffiehuis De Hoek - Amsterdam" for "De Koffiehuis" → no source); `test_review_title_exact_name_accepted` ("De Koffiehuis Amsterdam | Tripadvisor" and "DE KOFFIEHUIS, Amsterdam - Restaurant Reviews" → accepted); the existing `test_review_platforms_never_fetched_on_any_path` ("Blue Ghost Diner review", "Blue Ghost Diner - TripAdvisor") and `test_unrelated_snippets_and_aggregator_pages_skipped` stay green.

## A11.8 R6: reason when the web vegetarian step yields zero rows

Files: `tools/veg_candidates.py`, `orchestration/enrich.py` (`_veg_osm`, `_veg_web_rows`).
- `WebVegResult` gets `skipped: int = 0`, `search_failed: int = 0` (count of `search_results` returning None), `deadline_hit: bool = False` (any `clock() >= deadline` break or `left <= 1` break), `failed: bool = False` (exception).
- Internal `class VegWebReason(StrEnum)`: `NO_TIME, SEARCH_UNAVAILABLE, NO_OWN_SITE_RESULTS, NO_MAP_MATCH, ALREADY_SHOWN, FAILED`. Pure `web_veg_reason(res) -> VegWebReason | None` (None when `verified > 0`), in this order: `failed` → FAILED; `searches == 0 or deadline_hit and verified == 0 and candidates > lookups` → NO_TIME; `searches and search_failed == searches` → SEARCH_UNAVAILABLE; `candidates == 0 and skipped > 0` → ALREADY_SHOWN; `candidates == 0` → NO_OWN_SITE_RESULTS; else NO_MAP_MATCH.
- `_veg_web_rows` returns `(rows, reason)`. The early return for short time gives `NO_TIME`; the exception path gives `FAILED`. `_veg_osm` calls it whenever veg web is enabled and the diet wants it, even if `rows` ends up empty (today `_veg_osm` returns early when `not rows`; move the warning before that return).
- When web rows are 0 and the reason is not None and not ALREADY_SHOWN, add one INFO warning `VEG_WEB_NONE` to `self._extra_warnings`:
  - NO_TIME / FAILED: "The vegetarian list from web search could not run this time (not enough time left). Use the search links in the dining tab."
  - SEARCH_UNAVAILABLE: "The vegetarian list from web search could not run this time (the search service did not answer)."
  - NO_OWN_SITE_RESULTS: "Web search found no vegetarian restaurant on its own website this time, only guides and review sites."
  - NO_MAP_MATCH: "Web search found vegetarian restaurants, but none could be confirmed on OpenStreetMap this time, so none is listed."
- Log `veg_web_reason reason=%s` (enum only).
- Tests (`tests/test_veg_candidates.py`): `test_reason_no_own_site_results` (only a Tripadvisor listicle), `test_reason_no_map_match` (Kopps result, no Nominatim hit), `test_reason_search_unavailable` (search returns None), `test_reason_none_when_verified` (the Kopps fixture), `test_reason_already_shown` (skip returns True). `tests/test_enrich_places.py` or the dining enrich test: `test_veg_web_none_warning` (vegetarian diet, web search with guides only → `VEG_WEB_NONE` with "own website"). `test_logging_redaction` extended with the `veg_web_reason` and `seasonal_row` lines (no city or place names).

## A11.SNAP End-to-end snapshot (T7)

New `tests/test_plan_snapshot_cycle5.py`. Reuse from `test_plan_snapshot_cycle4.py`: `Router4`, `LLM4`, `run4`, `request_b1`, `request_b2_interests`, `app_log_text`, `all_items`, `A_LOG_NAMES`, `B_LOG_NAMES`, and the fixtures `osm4`, `flights_a`, `flights_b` (import them; `# noqa: F401`). Hand-written fixtures only.

**Variant A, EG→NL (B1)** — `NOMINATIM_A5 = {**NOMINATIM_A, "Cafe Het Gruene Huis": [nhit("Cafe Het Gruene Huis", 52.3740, 4.8830, "amenity", "cafe", 701)]}` so the AI restaurant is VERIFIED and meals are placed; the LLM itinerary is invalid (rule-based itinerary).
- Labels: no `ITINERARY_AI_WRITTEN` in `r.overview.warnings`; `ITINERARY_RULE_BASED` present; the verified restaurant's `notes` do not contain "may not exist".
- Seasonal: exactly one EVENT item; its date is 2027-04-17 if the shipped Bloemencorso row has `weekday == 6`, else 2027-04-16; never 2027-04-14. caplog contains `seasonal_row id=nl.bloemencorso_bollenstreek outcome=PLACED`.
- Hygiene: the day with the day trip has no item with `id` starting `fb`; on every day, the item order follows the A11.3a key.
- Budget: planned non-INTERCITY LOCAL_TRANSPORT sum ≥ lean sum; a planned line starts "Day-trip transport"; `lean.minimum_note` (or `budget.minimum_note`) starts with "Lowest plausible" (the `flights_a` option has `figure_low`).
- No `SEASONAL_NEAR_MISS` (one city).

**Variant B, LB→DE (B2)** — `NOMINATIM_B5 = {k: v for k, v in NOMINATIM_B.items() if k != "Pergamonmuseum"}` (the geocode misses).
- Seasonal: one Pergamonmuseum item on a Berlin FULL day with `event_source`; caplog contains `seasonal_row id=de.pergamonmuseum_reopening outcome=PLACED geo=MISS`; no "Fête de la Musique" item; exactly one `SEASONAL_NEAR_MISS` whose message contains "Fête de la Musique", "Berlin", "21 June 2027" and "Munich".
- Hygiene: every day sorted by the A11.3a key; the transfer item first on the transfer day.
- Dining: `web_r1` Kopps still first and VERIFIED; no `VEG_WEB_NONE`.
- Budget: `minimum_note` does not start with "Lowest plausible" (`flights_b` has no low end); the A10 assertions on "before travel between cities" and the Deutschlandticket line still hold.

**Both:** no `\b[RO]\d{1,2}\b` in user-facing strings; `assert_pct_semantics(r)`; none of `A_LOG_NAMES` / `B_LOG_NAMES` in `app_log_text(caplog)` (the check is case-sensitive; the lowercase row ids are curated and allowed).

**Existing snapshot to update:** `tests/test_plan_snapshot_cycle4.py:304` becomes "days 2-7 have ≥ 2 items, **or** exactly one item that is a day trip" (A11.3b removes the fillers from the day-trip day).

**Java snapshot:** `UiSnapshotTest` adds: in the v14 fixture render, no `place-verified` block is followed by `text-bg-warning` before its `</li>`; and the Passport Index checker still shows "Not an official site".

## A11.9 Logging and redaction (cross-cutting)
New lines carry only enums, counts and curated row ids: `seasonal_row id outcome geo`, `seasonal_near_miss n=%d`, `llm_chunk_shrunk chunk days`, `veg_web_reason reason`, `lean_category_above_planned category`. `tests/test_logging_redaction.py` is extended with "Koffiehuis", "Pergamon", "Fête", "Munich", "Berlin" asserted absent from these lines.

## A11.10 Outstanding data tasks (HUMAN MAINTAINER ONLY; unchanged by A11)
Each needs a named person, an opened official source, `last_checked`, `checked_by: maintainer:<initials>`, regenerated CHECKSUMS and `make check-visa-kb` where relevant. Until done, the app keeps its honest fallbacks.
- **H0** `req.eg.schengen` (Annex I, Regulation (EU) 2018/1806). **H1** `req.lb.schengen`.
- **H2** `country_facts.yaml` plug types. **H3** emergency numbers. **H4** Schengen `border_note` (EES).
- **H5** `cost_levels.yaml` `intercity_rail_per_km` DE.
- **H6** diet phrase rows and country-facts aliases.
- **H7** each cycle, re-read every `seasonal_highlights.yaml` row; keep or remove `weekday` (Bloemencorso) and `in_city` only as the page supports; add rows only under the "official page, fetched, dated" rule.
- **H8 (new, from review §10)** cost-level review of NL April dorm, cheap food and activities levels with current sourced figures (explains most of B1's lean gap to A1). Data only.

## A11.11 Ordered tasks

Every Python task ends with `pytest -q` on its test files plus `ruff` and `mypy` on touched files. Java tasks are serialized, `./mvnw -B test` (or `make test-java`) after each. Tests are offline with hand-written fixtures.

**Wave 1 (P; disjoint files)**
- **T1 Seasonal** (A11.2 data, loader, placement, `best_day`, `near_misses`): `services/seasonal.py`, `data/seasonal_highlights.yaml`, `data/CHECKSUMS` (**only task that writes CHECKSUMS**: `cd agent/app/data && shasum -a 256 seasonal_highlights.yaml`, replace that line), `tests/test_seasonal.py`. Needs web access only for the Bloemencorso re-read (A11.2b); without it, ship without `weekday`.
- **T2 Itinerary helpers and restaurant notes** (A11.1c, A11.3a/b): `orchestration/tabs.py` (`sort_day_items`, `add_nearby_to_rule_itinerary`, `assemble_itinerary(min_present=...)`), `orchestration/places.py` (`apply_dining`), `services/lean_plan.py` (`trim_itinerary` dropped ids only), new `tests/test_itinerary_hygiene.py`, `tests/test_nearby_candidates.py`, `tests/test_lean_plan.py`, `tests/test_enrich_places.py` (A11.1c tests).
- **T3 Flights** (A11.5a, c): `tools/flight_research.py`, `orchestration/synthesizer.py`, `orchestration/fallbacks.py` (`deterministic_highlights` only), tests as listed.
- **T4 Budget** (A11.5b, A11.6): `services/budget.py`, `services/lean_plan.py` (**constant `LEAN_FIGURES_NOTE_LOW` only; rebase on T2**), `tests/test_budget_a9.py`.
- **T5 Reviews, veg reason helpers, visa wording** (A11.7, A11.8 helper part, A11.1e): `tools/restaurant_research.py`, `tools/veg_candidates.py`, `services/visa_requirements.py`, `services/passport_index.py`, their tests.

**Wave 2 (S, Python; after T1, T2, T5)**
- **T6 Enrich wiring**: `orchestration/enrich.py` only — `_place_meals` (A11.1b), `_itinerary_chunked` (A11.4), `_seasonal` and the `_finalize_itinerary` seasonal block (A11.2 logs, near-miss warning, `outcomes`), `sort_day_items` call (A11.3a), `_veg_osm` / `_veg_web_rows` reason and warning (A11.8); `tests/test_enrich_tabs.py` (`on_section` events), `tests/test_enrich_itinerary_chunks.py`, `tests/test_enrich_places.py` (A11.1b), `tests/test_logging_redaction.py`.
- **T7 Snapshot** (A11.SNAP), including the cycle-4 snapshot update.

**Wave 3 (S, Java, one at a time)**
- **J1 Evidence link** (A11.1a): `link.html`, `ai-label.html`, `ItineraryDiningHotelsTemplateTest`, `UiSnapshotTest`.
- **J2 Meal note and lean wording** (A11.3b Java, A11.3c, A11.5b Java): `ItineraryView.java`, `plan/itinerary.html`, `fragments/lean-plan.html`, `MarkdownExporter.java`, `ItineraryViewTest`, `ItineraryDiningHotelsTemplateTest`, `BudgetTemplateTest`, `MarkdownExporterTest`.
- **J3 Visa live sentence** (A11.1d): `VisaView.java`, `plan/visa.html`, `VisaViewTest`, `VisaTemplateTest`. `MarkupSafetyTest` stays green (no `style=`, no inline script).

**Wave 4 (S) T8 Docs and verification**
- Update `README.md` "Current status" and the `CLAUDE.md` status line: A11, contract still 1.8, no new host, no new config.
- Run `make lint`, `make test-py`, `make test-java`. If the user allows a rebuild: `make up` and the two review briefs by hand.
- **Acceptance (EG→NL, 12 to 19 Apr 2027):** "Not an official site" appears only on the Passport Index checker, the dataset attribution and genuinely unofficial links (never next to "View on OpenStreetMap"); no "written by an AI model" warning on a rule-based itinerary; no restaurant shows both "Found on OpenStreetMap" and "may not exist"; the live-check block does not say "No official page was read" when the entry rule was found on an official page in this run; the Bloemencorso item on 17 April (with `weekday`) or 16 April; items ordered Morning → Evening; the Keukenhof day has no Amsterdam search lines; at most one "no researched restaurant" note; planned local transport ≥ lean; the lean heading "Lowest plausible for these dates" when the teaser low end is used.
- **Acceptance (LB→DE, 14 to 22 Jun 2027):** a Pergamonmuseum item on a Berlin day, with a `seasonal_row … outcome=PLACED` log; one Fête de la Musique near-miss hint, no Fête item; no MUC-origin teaser in the low end (the lean flight is the estimate unless a BEY-origin round-trip teaser was seen); a `VEG_WEB_NONE` line whenever there are zero web vegetarian rows; transfer item first; items ordered.
- Job p50 no worse than the A10 baseline + 5 s; LLM calls equal the baseline except the extra 1-day itinerary calls when the scheduler refused the first chunk.
- Visual mobile check at 375 px of the itinerary (meal note), dining and visa tabs (open since A7).

## A11.L Later (not in this cycle's acceptance)
- **L1** Reserve a minimum time share for ITINERARY before the non-LLM enrichment (R4 option).
- **L2** Run `_veg_osm` before the LLM loop, `max_results=15`, widen `AGGREGATORS` (R6 rest).
- **L3** Lean activities "free" for district, filler and verified free-class rows; "minimum workable trip" line (R8b, A10.L5).
- **L4** Second-city place-check share per chunk (R9), after reading the `itinerary_places` logs.
- **L5** A10.L leftovers (L1 tourism boards needs [ASK], L2 MENU_READ on web rows, L3 persistent OSM cache, L4 hub-endpoint carriers, L7 cosmetics such as "Vfs global", the repeated "(about USD 800 less)").

## A11.12 Risks
- **More, shorter LLM calls** after a refused first chunk; still bounded by the scheduler and `LLM_PHASE_CUTOFF_S`. A mostly rule-based itinerary may now carry the AI header plus the partial warning listing the rule days.
- **As-planned total rises** by the day-trip key (NL USD 30 per day trip). More honest, and it can move a borderline WITHIN to OVER.
- **Fewer low ends and review lines.** Correct: neither was ever a fare or a confirmed review of that venue.
- **Curated `weekday` / `in_city`** go stale like dates; H7 re-reads them.
- **Near-miss hint** is advice only and covers 2-stop trips only.

## A11.ASK Decisions only the user can make
1. **Overpass (A10.15 [ASK] 3).** Keep D1, approve one additional public Overpass instance, or approve a self-hosted Overpass compose profile (large download, security review). Not done in A11.
2. **New hosts of any kind** (including other map or events services). None added in A11.
3. **Tourism-board events search** (A10.15 [ASK] 2): one SearXNG query per city `site:`-restricted to a new `tourism_boards` list, link-only. Not done without approval.
4. **D2 policy for checked-and-not-found AI names** (e.g. "Kaiser Kekse & Greens"): keep and flag (today), move below the search rows, or hide.
5. **Owners for H0 to H8**, above all H0 (`req.eg.schengen`) and the H8 cost-level review.
6. **Model ceiling:** whether to try `make up-gpu` / `make up-hostllm` with a larger model if richer day plans matter (A11.4 only helps within the 4B CPU limit).
7. **Partial AI itinerary below 70% when time ran out** (A11.4): A11 publishes it with the partial warning. Confirm, or ask to keep the old all-or-nothing rule.
8. **Stop code cycles after A11?** The review recommends moving effort to items 1, 5 and 6 above.
