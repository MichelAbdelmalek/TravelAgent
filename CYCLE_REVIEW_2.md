# Cycle review 2: Beirut to Berlin and Munich, 14 to 22 June 2027

Brief: 1 adult (born 1990), Lebanese citizen resident in Lebanon. Tourism and culture, balanced pace, vegetarian. Budget is USD 2,500 total for flights, stay, food, activities and local transport (visa and insurance excluded). Review date 2026-12-02.

- **A** is the reference plan written by a researcher with web access (`scratchpad/cycle2/opus_plan.md`).
- **B** is the TravelAgent output after cycle 1 / A7 (`scratchpad/cycle2/project_plan.txt`, a text dump of the HTML page).

A is the yardstick, not the truth. I checked disputed claims against sources (section 5), and I traced each enhancement to code. This budget is feasible, which makes this run a good test of whether B wrongly reports "over budget".

---

## 1. Verdict by dimension

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **A (content), B (checklist)** | Both name the right channel: VFS Global in Hamra, booked through VFS, with walk-ins at set hours. B gets this from the curated `centre.lb.de` entry, and it matches the embassy page I fetched. Both give EUR 90, 15 to 45 days, earliest 14 Dec 2026 and legal latest 30 May 2027. B undermines its own correct data in four ways. It says "Overall confidence: Low", shows "0 required … 18 to be verified" and calls the entry rule "a draft or out-of-date entry" (because `req.lb.schengen` is a draft), yet the top card says "Curated from the official source". It still lists TLScontact and BLS search steps and a TLScontact "Authorized provider" source, although Germany uses VFS in Lebanon. The VFS link shows "did not respond" five times. A adds walk-in hours, the sworn-translation cost, the VIDEX form and a booking order (refundable first, buy after the visa). |
| Documents | **B (structure), A (completeness)** | B's checklist now comes from the embassy's own sheet (beirut.diplo.de, sections "1) Allgemeine Unterlagen" … "Übersetzung"). It covers German translation of Arabic documents, insurance of EUR 30,000 and "simple hotel vouchers are not accepted". This is a clear improvement on cycle 1, with no foreign-jurisdiction leaks. One defect: "The list does not say what self-funded applicants submit" sits next to an item asking for "Current account statements … proof of income". A has the same content in a better order. |
| Flights | **A** | A gives carriers per airport: Eurowings nonstop to BER, nothing nonstop to MUC (LH via FRA, TK, PC, A3, LX). It recommends an open-jaw multi-city ticket on one airline site and gives a USD 450 to 750 range. B shows three different numbers for one option. The card says "from USD 114.51", which is the Eurowings **BER→BEY** any-date teaser: wrong direction, and not a leg of this open-jaw at all. The overview, the AI summary and the budget say USD 559.94 "non-stop". The 559.94 figure is a distance floor, not a fare, and the return MUC→BEY has no nonstop. B also lists "ME, Non-stop, comfort 96" for BEY–BER; I found no evidence that MEA flies to Berlin. Non-pick options carry the label "Alternative dates", which is meaningless here. |
| Berlin + Munich split | **A** | A argues for an open-jaw with one ICE (about 4 h, Sparpreis EUR 30 to 60) and orders the cities so the traveller is in Berlin on Mon 21 June for the Fête de la Musique. B's order (Berlin first, return from MUC) is defensible because the Eurowings nonstop flies into BER. But B never says how to get from Berlin to Munich ("Transfer to Munich, AI-suggested, may not exist"), there is no train link or cost, and the whole of Day 5 is lost. |
| Hotels | **A (by far)** | B's Berlin picks are **Hotel Adlon** (5-star luxury), **Hotel Sacher** (a Vienna/Salzburg hotel, not in Berlin) and "Hotel Berliner Hof". Munich has **no suggestions at all** and no notice saying so. A gives areas per city with named hostels, budget chains and Motel One, June price ranges, and a visa tip (the booking must show the full address and the traveller's name). |
| Itinerary | **A** | A has 2 to 3 anchors a day, Monday museum closures planned around, the Pergamonmuseum reopening (4 June 2027), Reichstag pre-registration, Neuschwanstein and Dachau, and the Fête de la Musique. In B, the Munich sights (Nymphenburg, Marienplatz, English Garden) are all "AI-suggested, may not exist". Day 4 is "Visit Brandenburg Gate" (a repeat of Day 1) plus a "Things to do in Berlin" filler. Day 3 is themed "Flowers & Gardens" for a culture brief. There are no day trips and no events. Positives: Day 8 (Monday) is outdoors and Day 7's Deutsches Museum hours come from OSM. |
| Restaurants (vegetarian) | **A (by far)** | B has 4 invented names ("Vegetarian Bistro at Mitte", "Green Garden Bistro", "Bistro Alte Münchner", "EcoBistro Bavaria"), each "may not exist". It confuses vegetarian with vegan ("no animal products", "without meat or dairy", "Ask for dairy-free options"). Its one phrase, "Vegetarische Speisen = Vegetarian dishes", is a menu heading, not something a traveller can say. Berlin is one of Europe's easiest vegetarian cities: A names Kopps, Chay Viet, Cookies Cream, Mustafa's, Tian, Prinz Myshkin and Max Pett, and explains beer-garden staples and the bring-your-own-food rule. |
| Budget | **A** | **B wrongly says over budget**: USD 4,061.94, "Over budget by USD 1,561.94", 162%. Its accommodation line is the **HIGH** tier (USD 260/night), food USD 90/day and activities USD 50/day, although the user gave no star preference. Re-running B's own table at MID gives about **USD 2,414** (within budget), close to A's balanced USD 2,494. B then advises "choosing mid-range (3-star) stays instead of your current level", which implies the user chose luxury. The lean plan (USD 1,227) is mechanically correct but leaves a gap with nothing between 1,227 and 4,062. FX: B's ECB-dated rate (1.0907) is more citable than A's buffered 1.15. |
| Essentials | **A** | B shows Google search links for health and safety, plus a packing list. A covers the Deutschlandticket (EUR 66.80, confirmed), cash-only beer gardens, **Lebanese bank cards often blocked abroad**, EES at the border, roaming, 112/110, Sunday closures and June weather. |
| Labelling honesty / UX | **B (labels), with defects** | B keeps provenance on every item, a dated FX source, local-only ticks and "Delete my data". Defects: the title is "Berlin to Munich Trip in Germany" (Beirut is missing); "A 8-night trip"; "Holders of a Lebanon passport"; the internal id "option R1" / "(R1)" appears in budget lines; "6 restaurant visits planned" counts 2 search-link rows; the overview's "rule is not confirmed" is hard-coded even though the channel is curated; and the AI lean paragraph says "49% of the planned total" when it means 49% of the budget. |

**Overall:** A is far more useful. Cycle 1 clearly improved B's visa checklist (embassy-specific, no foreign leaks), the price-evidence labels and the lean plan. But the cycle-1 tier fix has created a new, high-impact error: a comfortable budget is now read as a request for luxury, which produces a false "over budget". Hotels and dining are still ungrounded LLM output.

---

## 2. Ranked enhancements (max 10, most valuable first)

### 1. The budget tier is derived from the whole-trip budget against a hotel-room price: a false "over budget" and luxury picks. **do-now**
- **Problem:** A feasible USD 2,500 trip is costed at the HIGH tier and reported as USD 1,562 over budget. The same HIGH level goes to the hotels LLM, which then suggests the Adlon.
- **Evidence:**
  - B: Accommodation "High level" USD 1,040 per city (4 × 260), Food USD 810 (9 × 90), Activities USD 450 (9 × 50), Transport USD 162 (9 × 18), total USD 4,061.94.
  - The tip "Choosing mid-range (3-star) stays instead of your current level could save about 1,000 USD".
  - At MID with B's own table: 8 × 135 + 9 × 50 + 9 × 25 + 9 × 11 + 559.94 ≈ **USD 2,414**, which is WITHIN. A's balanced total is USD 2,494.
- **Root cause:**
  - `agent/app/services/budget_tier.py` `_derive()` computes `budget_amount / travellers / nights`, which here is 2,500 / 8 = USD 312.5, and `budget_level_value()` compares it with **one** mid hotel room-night (`cost_levels.yaml` DE `hotel_room_night.mid: 135`). The ratio 2.31 is above 1.6, so the level is HIGH.
  - The budget covers flights, food, activities and transport as well, so this ratio overstates the room budget by roughly 2 to 2.5×. Any balanced long-haul budget becomes HIGH.
  - `resolve_tier()` maps HIGH to `Tier.HIGH` (reason BUDGET_LEVEL). `tabs.hotels_plan(level=…)` sends `budget_level: HIGH` to the LLM.
  - `services/budget.py` (around lines 165 to 176) phrases the saving as "instead of your current level", even when the tier was inferred rather than chosen.
- **Change:**
  - (a) Derive the level from the **ground budget per person-day**: `(budget_in_scope − flight_figure_or_distance_floor) / travellers / nights`. Compare it with the destination's MID **daily ground cost** (`hotel_room_night.mid / occupancy + food_pp_day.mid + activities_pp_day.mid + local_transport_pp_day.mid`), using the same 0.7 and 1.6 cut-offs. Flights count only when `FLIGHTS` is in `budget.covers`.
  - (b) Never pick HIGH from BUDGET_LEVEL alone. Use "the highest tier whose total fits the budget, capped at MID unless `min_stars ≥ 4`". If even BUDGET does not fit, show OVER plus the lean plan, as today.
  - (c) When `tier_reason == BUDGET_LEVEL`, word the saving tip as "a cheaper level", not "your current level".
- **Acceptance test:**
  - This brief: tier MID, status WITHIN, total about USD 2,350 to 2,500, and `budget_level` sent to the hotels and dining LLMs is MID.
  - The cycle-1 brief (EG→NL, USD 500): still BUDGET and OVER.
  - `min_stars=5`: still HIGH.
  - The parametrised agreement test between `budget_level` and `resolve_tier` still passes.
- **Risk:** Under-costing a genuinely luxury traveller with no star preference. That is acceptable, because the star filter is the explicit signal. Update the A7.1 tests that encode the old ratio.

### 2. One flight figure everywhere, direction filtering that handles airport names and "von…nach", and open-jaw honesty. **do-now**
- **Problem:** The card shows a wrong-direction teaser. The overview, budget and summary show a different number labelled "non-stop" for an open-jaw whose return has no nonstop. An unverified MEA nonstop is shown with comfort 96.
- **Evidence:**
  - Card: "from USD 114.51", which comes from the snippet "Flights from **Berlin Brandenburg to Beirut** From as little as €104.99".
  - Overview: "non-stop option from BEY to BER at $559.94". Budget: 559.94 "(the figure is not lower than the distance-based estimate)".
  - "ME Non-stop … comfort 96": I found no source for an MEA Berlin service (section 5).
- **Root cause:**
  - `web/.../view/FlightView.java` lines 258 to 279 render `priceLow` ("from …") and never read `priceFigure`. That breaks A7.3f, which wanted one figure everywhere.
  - `agent/app/tools/flight_research.py` `_endpoint_re()` matches only `city` or `city (XXX)` or the IATA code. "Berlin Brandenburg to Beirut" therefore fails the reverse pattern, because "Brandenburg" sits between the city and "to". `_SEP` has no German "nach" or "von … nach" (the German Eurowings title also passed). So `_direction_ok()` keeps reverse-direction prices.
  - For open-jaw, a BER→BEY observation belongs to neither leg (the legs are BEY→BER and MUC→BEY), and nothing checks this.
  - The option's stops and comfort describe the outbound leg only.
  - `synthesizer.flights_summary_payload()` sends `price` without saying that it is a distance floor.
  - `models/sections.py:598` defaults `FlightOption.label` to `ALTERNATIVE_DATES`.
- **Change:**
  - (a) FlightView: show `priceFigure` as the headline, with the basis badge ("estimate (distance-based floor)" when the figure came from the floor), and keep the observations below.
  - (b) Let `_endpoint_re` accept the airport name from `airports.csv` (for example "Berlin Brandenburg") and add `nach|à|a|naar|إلى`-style separators for the languages SearXNG returns (keep the list closed).
  - (c) For open-jaw, accept an observation only if it matches outbound (O→D) or return (R→O) direction.
  - (d) Add `return_stops_known: bool`. When the return-leg nonstop is not established, show "outbound non-stop; return not checked". Pass `figure_basis` (`FLOOR | OBSERVED`) to the synthesizer and forbid "non-stop" unless both legs are nonstop.
  - (e) Default the label to `OTHER`, rendered as "Other carrier" (an additive enum value in contracts, Pydantic and Java).
- **Acceptance test:**
  - A fixture with this run's snippets: the BER→BEY and "von Berlin Brandenburg nach Beirut" snippets are rejected. The card, overview and budget show the same figure with a floor badge.
  - The overview text for an open-jaw with an unknown return never contains "non-stop".
  - No "Alternative dates" label appears unless the option really has other dates.
- **Risk:** Fewer observations. That is fine, because the floor already covers it.

### 3. A curated channel must win everywhere; confirm the LB Schengen requirement; no hard-coded "not confirmed". **do-now (code), data task (requirement)**
- **Problem:** VFS is correctly named, yet the page shows TLScontact and BLS search steps, a TLScontact "Authorized provider" source, "Overall confidence: Low", "18 to be verified, 0 required" and the overview's "the rule is not confirmed".
- **Evidence:**
  - Visa tab "Step by step": `site:tlscontact.com`, `site:blsinternational.com`. Sources: "Germany visa application centre, visas-de.tlscontact.com, Authorized provider".
  - "This comes from a draft or out-of-date entry of our knowledge base". The top card says "Curated from the official source".
  - The embassy page (fetched 2026-12-02) names only VFS.
- **Root cause:**
  - `orchestration/hybrid.py` `_drop_other_families()` filters only on an official-page `hit`, never on a curated channel (`centre.lb.de` VFS_GLOBAL).
  - `hybrid.py:365-368` falls back to `fallbacks.visa_fallback` steps, which come from `deeplinks.visa_search_queries()`: all 3 provider families, always.
  - `services/visa_scope.py` `_tls()` keeps any `visas-de.tlscontact.com` URL for any residence, because it checks only the destination code in the host.
  - `data/visa_requirements.yaml` `req.lb.schengen` has `last_checked: null` (a SEED), so every item is downgraded to VERIFY and the confidence to LOW.
  - `orchestration/synthesizer.py` `synth_payload_compact()` hard-codes `"note": "Entry rule not confirmed; …"`.
- **Change:**
  - (a) Pass the resolved centre's channel (curated or OFFICIAL_PAGE) to `_drop_other_families` and to step generation.
  - (b) When a channel is known, build steps from the centre entry: "Fill in the form on {form_url}", "Book on {provider} or walk in (hours as stated by the embassy)", "Pay the visa fee as stated by the embassy". Add an optional `walk_in` and `steps` field to `visa_centres.yaml` (sourced, CHECKSUMS).
  - (c) Drop provider-family sources that disagree with a known channel.
  - (d) Have a maintainer confirm `req.lb.schengen` against EUR-Lex Reg. 2018/1806 Annex I (Lebanon is listed) and set `last_checked`. This is a data task, not code.
  - (e) Derive the synthesizer's visa note from requirement confidence and channel origin.
- **Acceptance test:**
  - LB→DE: no tlscontact or blsinternational URL anywhere in the visa section, the steps name VFS and videx.diplo.de, and the overview has no "not confirmed" once `req.lb.schengen` is reviewed.
  - EG→NL (no curated entry, official page names VFS): the same filtering applies.
  - LB→FR (channel UNKNOWN): all families are kept.
- **Risk:** Low. Keep `channel_confirmed` semantics unchanged.

### 4. Link check: a bot block (403) is not "did not respond"; provider links are link-only. **do-now**
- **Problem:** The official VFS page is shown 5 times as "Link did not respond when checked", which makes users distrust the only correct booking channel. This is the same leftover as in EG→NL.
- **Evidence:** `curl -IL https://www.vfsglobal.com/germany/lebanon` returns 302 to `visa.vfsglobal.com/lbn/en/deu`, which returns **403** (bot protection). The server responded.
- **Root cause:**
  - `agent/app/services/link_checker.py` `check()` returns False for any status ≥ 400 and for exceptions, and `verify_result` sets `LinkCheck.FAILED`.
  - `web/.../fragments/link.html:10` renders every failure as "did not respond".
  - Provider hosts are not in `is_never_fetch`, so the app HEAD/GETs vfsglobal.com although the rules say providers are link-only.
- **Change:**
  - Split `LinkCheck` (additive enum values in contracts, Pydantic and Java): `OK`, `BROKEN` (404/410), `BLOCKED` (401/403/429/503 or a challenge), `UNREACHABLE` (DNS, timeout).
  - Render BLOCKED as "Site does not allow automatic checks; open it yourself" and hide it for authorised-provider domains.
  - Add `providers` from `official_domains.yaml` to `is_never_fetch` for the link checker.
  - Data: update `centre.lb.de.provider_urls` to the final URL `https://visa.vfsglobal.com/lbn/en/deu` (regenerate CHECKSUMS).
- **Acceptance test:** A mocked 403 shows the BLOCKED label, not "did not respond". No request reaches vfsglobal.com during link checking.
- **Risk:** Low.

### 5. Hotels: wrong-city and luxury names, a city silently missing. **do-now (a to c), later (d)**
- **Problem:** "Hotel Sacher" is not a Berlin hotel, the Adlon is a luxury hotel for a balanced budget, and Munich has nothing.
- **Evidence:** B's Hotels tab shows Berlin with 3 AI names and Munich with only search links, with no notice.
- **Root cause:**
  - The level comes from item 1 (HIGH).
  - `orchestration/tabs.py` `validate_hotels()` drops a city entry when the LLM's `city` does not match `plan.stays` exactly after casefold (for example "München"), or when the output for the second city was cut off. `max_tokens = min(400, 40 + n×135)`. No warning is raised for an uncovered stay.
  - Names are not checked for existence in the stay city.
- **Change:**
  - (a) Fix item 1.
  - (b) Map city aliases through the Nominatim or `airports.csv` names before matching. For each uncovered stay, add a rule-based "areas to search" entry (centre or main station) and a per-city INFO notice.
  - (c) Run the existing `place_verify` on hotel names, bounded to the stay city's bbox. Drop names found only in another city (this drops Sacher) and keep the "may not exist" label for unchecked names.
  - (d) Later: the deferred OSM-first candidates (`tourism=hostel|hotel|guest_house` with tier filters, so a MID budget shows Motel One, a&o or Meininger-type options).
- **Acceptance test:**
  - A fixture where the LLM returns "München" maps to Munich.
  - Any uncovered stay gives a notice and at least 1 rule-based area.
  - A name located in Vienna is dropped for a Berlin stay.
- **Risk:** Nominatim load. Reuse the cache and pacer.

### 6. Vegetarian dining: grounded candidates and no vegan drift. **do-now (b, c), later (a)**
- **Problem:** Every restaurant is invented, and the advice is vegan rather than vegetarian.
- **Evidence:**
  - "Classic German dishes made without meat or dairy", "no animal products", tips "Ask for dairy-free options" and "Verify dishes are free of animal products".
  - The phrase "Vegetarische Speisen".
  - "Places for food ideas could not be checked against OpenStreetMap this time".
- **Root cause:**
  - OSM-first candidates were deferred in cycle 1 (A7.D).
  - `tabs.diet_violation()` only rejects forbidden groups (`diet_terms.yaml` VEGETARIAN = meat, poultry, fish, animal_other). Nothing rejects over-restriction (dairy or egg exclusions for a vegetarian).
  - Phrases are LLM-written, and `phrase_ok()` checks only that phrase ≠ translation.
- **Change:**
  - (a) Later, but this is the highest-value dining change: an Overpass query per stay city for `amenity=restaurant|cafe|fast_food` with `diet:vegetarian=yes|only` or `diet:vegan=yes|only`, ranked by `only` > `yes` and by `website` presence. The LLM selects and describes from the numbered list. Berlin and Munich have dense tagging.
  - (b) Do now: for VEGETARIAN without VEGAN or LACTOSE_FREE, reject tips and descriptions containing "dairy-free", "no animal products", "without … dairy" or "vegan-only". Put that list in `diet_terms.yaml`, not in code.
  - (c) Do now: serve diet phrases from a curated per-language table in `diet_terms.yaml` (for example DE "Ich esse kein Fleisch und keinen Fisch." / "Ist da Fleisch oder Speck drin?"). Do not ask the 4B model for them.
- **Acceptance test:**
  - A vegetarian brief has no "dairy" or "animal products" wording.
  - The DE phrase comes from the table.
  - With the Overpass fixture, at least 3 Berlin items carry an OSM id and no "may not exist" label.
- **Risk:** Uneven OSM tagging outside Europe. Keep the AI fallback with its labels.

### 7. Itinerary: a FULL day that only repeats an edge-day place, no day trips, no events. **do-now (a, b), later (c, d)**
- **Problem:** Thin and repeated days, no Potsdam, Neuschwanstein or Dachau, and no Pergamon reopening or Fête de la Musique.
- **Evidence:**
  - Day 4 (FULL) is "Visit Brandenburg Gate" (also Day 1) plus "Things to do in Berlin".
  - Day 5 is only "Transfer to Munich" and "Arrival".
  - The Munich sights are unverified. No `day_trip` item.
- **Root cause:**
  - `tabs.parse_itinerary_days()` checks FULL-day repeats only against `used.full`, so a place from an ARRIVAL day (`used.edge`) can be a FULL day's only anchor. A7.5 allowed this on purpose, but not as the sole item.
  - `tools/nearby_candidates.py` ranks Overpass results by completeness and then distance, with no minimum distance. Within 40 km of Berlin centre, the `tourism=museum` and `historic=*` matches for CULTURE are mostly in the city, so no "day trip" survives (likely; confirm with the `nearby outcome` log).
  - The dated-events step (R4c) was deferred.
  - Place verification for the Munich chunk probably hit the deadline (all "AI-suggested").
- **Change:**
  - (a) A FULL day may reuse an edge-day place only when it has at least 1 other non-filler item. Otherwise drop the repeat and rule-fill.
  - (b) Nearby candidates: require `distance_km ≥ NEARBY_MIN_KM` (config, default 12) so they are true day trips (Potsdam/Sanssouci, Dachau memorial, Schloss Schleißheim).
  - (c) Later: a curated, sourced `data/events.yaml` for recurring, officially dated events (Fête de la Musique 21 June per berlin.de; museum reopenings per smb.museum). Show it as "Event in your dates (official source), verify", and suggest a city order when an event falls on a stay boundary.
  - (d) Later: add a `booking_required` hint for places whose official site requires registration (Reichstag dome, Neuschwanstein), as curated data.
- **Acceptance test:**
  - This brief: no FULL day whose only anchor repeats Day 1, and at least 1 `day_trip` item at least 12 km away.
  - With `events.yaml`, 21 June shows the Fête de la Musique in Berlin.
- **Risk:** The events data goes stale. Use `last_checked` per row and drop events older than their date.

### 8. Multi-city transfer and the national transit pass: not described or costed. **do-now (a), later (b)**
- **Problem:** The Berlin to Munich leg has no mode, link or cost. The local transport cost (USD 162 at HIGH) ignores the Deutschlandticket (EUR 66.80 a month, which covers U-Bahn, S-Bahn and regional trains, including both airport trains).
- **Evidence:** B Day 5 shows "Transfer to Munich, AI-suggested, may not exist", and there is no inter-city line in the budget. A shows ICE about 4 h at EUR 30 to 60 and the Deutschlandticket at EUR 66.80, which I confirmed.
- **Root cause:**
  - `services/budget.py` has no inter-city leg category.
  - The transfer item comes from the LLM.
  - `cost_levels.yaml` has no rail figure.
  - `fallbacks.deterministic_checklist` and `agents/essentials.py` have no country transit facts. That is deferred R9 (`country_facts.yaml`).
- **Change:**
  - (a) For each city change in `brief.city_plan`, add a deterministic transfer item on the official rail operator's site: a link-only deep link to bahn.de with the date and cities (a new `rail_operators` entry in `official_domains.yaml`), plus a "rail, about N km" estimate. Add an additive budget line "Between cities", priced as `distance × intercity_rail_per_km` from a sourced `cost_levels.yaml` key (rounded, CHECKSUMS).
  - (b) Later: `country_facts.yaml` with a `transit_pass` row (name, monthly price, coverage, source, last_checked). When it covers the stay, cap local transport at the pass price.
- **Acceptance test:**
  - This brief has a Day-5 transfer item linking bahn.de and a "Between cities" line of about USD 40 to 80.
  - With country facts, local transport is at most USD 80.
- **Risk:** Rail prices vary a lot. Label the figure "rough planning figure".

### 9. Lean plan quality: unknown cost is treated as paid, a semantic error in the AI paragraph, internal ids. **do-now**
- **Problem:** The lean plan drops "Check into Hotel", "Gendarmenmarkt Dinner" and the free Reichstag as "12 paid activities". The AI paragraph misstates the percentage. Internal ids leak.
- **Evidence:**
  - "12 paid activities dropped: Check into Hotel, Reichstag Building, Gendarmenmarkt Dinner and 9 more."
  - "fitting within the USD 2,500 budget at 49% of the planned total". The 49% is of the budget; 1,227 / 4,062 = 30%.
  - "Flights: option R1", "Cheapest option found (R1)".
- **Root cause:**
  - `services/lean_plan.py` `_is_free()` treats `estimated_cost is None` as paid, and AI items never carry a cost.
  - `orchestration/lean_text.py` `validate()` checks only that numbers are allowed, not what they refer to. This is the same class of error as cycle 1's "shorter trip duration".
  - Budget line descriptions in `services/budget.py` and `services/lean_plan.py` interpolate `opt.id`.
- **Change:**
  - (a) Classify items. Logistics (check-in, check-out, transfer, arrival, departure) and meals are neutral: never dropped and never counted. Places whose OSM tags are `leisure=park|garden`, `historic=memorial|monument`, `tourism=viewpoint` or the square/street types count as free. Unknown cost becomes "cost unknown": keep it and say so.
  - (b) Replace the LLM lean paragraph with a deterministic template, and remove `LEAN_TEXT` from `LLM_ENRICH_STEPS`. The facts are fixed numbers; an LLM adds risk and no value here.
  - (c) Describe options by carrier ("Eurowings, nonstop outbound"), never by id. Add a snapshot assertion against the regex `\b[RO]\d+\b` in user text.
- **Acceptance test:**
  - This brief's lean list keeps logistics and parks, and the "dropped" count excludes them.
  - The lean paragraph is template text.
  - There is no "R1" anywhere in the rendered page.
- **Risk:** Low.

### 10. Overview and label hygiene: origin missing, articles, counts, unconditional adapter. **do-now**
- **Problem:** Small errors that cost trust.
- **Evidence:**
  - Title "Berlin to Munich Trip in Germany" and "8-night trip from Berlin to Munich" (the traveller comes from Beirut).
  - "A 8-night trip", "Holders of a Lebanon passport".
  - "6 restaurant visits planned" (4 names and 2 search rows).
  - "Entry at a glance: Curated from the official source" next to "Overall confidence: Low".
  - "Plug adapter for the destination" (not wrong for LB→DE, see section 4, but still unconditional).
- **Root cause:**
  - `synthesizer.synth_payload_compact()` sends `cities` but no origin city or country, so the model treats the first stay as the origin.
  - The `fallbacks.py:343` template and `visa_checklist.py` (around line 1176) use the article "a" and the country name, not the demonym.
  - `out["restaurant_count"] = len(dining.restaurants)` counts SEARCH entries.
  - The entry card reads the KB provenance, not the requirement's draft status.
  - `fallbacks.py:409` always adds the adapter line.
- **Change:**
  - Add `origin: {city, country}` to the synth payload and build a deterministic title "{origin} to {cities} · {dates}".
  - Choose a/an from the first letter. Add a `demonym` column to the country names data ("Lebanese passport").
  - Count only non-search restaurants.
  - Show "Draft, verify" on the entry card when the requirement is a draft.
  - Gate the adapter line on `EssentialsSection.adapter_needed_from_residence` (the field exists at `models/sections.py:986`) and later on `country_facts.yaml`.
- **Acceptance test:** A snapshot of this brief shows the title containing "Beirut", "an 8-night", "Lebanese passport", "4 restaurant ideas" and an entry-card badge consistent with the confidence.
- **Risk:** Low.

---

## 3. Cycle-1 leftovers from the EG→NL rerun: do they recur here, and are they generic?

| Leftover | In B (LB→DE)? | Generic? | Covered by |
|---|---|---|---|
| Visa centre "not confirmed" although the official page names VFS | **Not as such**: LB→DE has a curated VFS entry. A related defect is present: TLS and BLS steps and sources, Low confidence and "rule not confirmed" next to the curated channel. "No official page was read automatically this time", so `channel_extract` never ran. For EG→NL the likely cause is the same: no live read, or `_drop_other_families` and the steps ignoring the channel. | Yes | Item 3 |
| AI lean text "shorter trip duration" while dates are unchanged | That phrase is gone. A new semantic error appears: "49% of the planned total". | Yes (the validator checks numbers, not meaning) | Item 9b |
| Plug adapter suggested when not needed | The line is present, but it is defensible here (Lebanon also uses Type G/D). | Yes (unconditional) | Item 10 |
| Internal flight id shown ("option R4") | Yes: "option R1", "(R1)" | Yes | Item 9c |
| VFS link "did not respond" | Yes, 5 times; it is really a 403 bot block | Yes | Item 4 |

---

## 4. What B does better than A (must be preserved)

1. **An embassy-specific checklist** with section references to the Beirut sheet ("1) Allgemeine Unterlagen", "Übersetzung", "Reisekrankenversicherung"), checked dates, VERIFY badges and local-only ticks. The cycle-1 foreign-jurisdiction leaks are gone.
2. **A correct curated channel** (VFS Hamra, booking through VFS, walk-in, a separate service fee) and the embassy detail that the EUR 90 is paid in USD and not refunded. A does not mention the USD payment.
3. **One coherent visa timeline** (earliest 14 Dec, book by 2 Apr, submit by 23 Apr, latest 30 May), with the planning margin labelled as such. Cycle-1 item 6 works.
4. **Insurance minimum EUR 30,000 shown** (with the draft badge), plus the "means must match your plan" check.
5. **The lean plan with its own table** and "dates unchanged". The concept is right; fix the inputs (items 1 and 9).
6. **Any-date teaser labelling** of price observations, with host and timestamp. This transparency made the direction bug easy to see.
7. **A dated ECB FX source**, provenance on every item, "Delete my data", no PII in queries, and free-text interests mapped to tags.

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Source |
|---|---|---|---|
| Germany in Lebanon: apply through VFS Global, book online, walk-ins daily 11:00 to 13:00, EUR 90 paid in USD, not refunded, VFS fee extra | A and B | **Both right** | beirut.diplo.de "Terminvereinbarung" page (fetched 2026-12-02) |
| `www.vfsglobal.com/germany/lebanon` "did not respond" | B | **Misleading**: it redirects to `visa.vfsglobal.com/lbn/en/deu`, which answers 403 (bot protection) | curl, 2026-12-02 |
| TLScontact listed as a Germany "authorized provider" for this applicant | B | **Wrong for Lebanon** (Germany uses VFS here) | embassy page above |
| Lebanese nationals need a Schengen C visa | A and B | **Right** (Annex I of Reg. 2018/1806). B's "draft" label is a data gap, not doubt about the fact. | EUR-Lex 2018/1806 |
| Pergamonmuseum reopens 4 June 2027; Ishtar Gate wing closed until about 2037 | A | **Right** | smb.museum press release; preussischer-kulturbesitz.de; AP |
| Fête de la Musique Berlin on Mon 21 June 2027, free, programme not yet published | A | **Right** | berlin.de event listing |
| A Munich Fête on 21 June | — | **Not confirmed**. The Institut français München held it on Fri 26 June in 2026, so B's Munich-on-21-June order does not get an equivalent event. | in-muenchen.de; city flyer 2026 |
| Deutschlandticket EUR 66.80 from Jan 2027 | A | **Right** | Bavarian ministry press release; zdfheute; ADAC |
| Tollwood 2027 dates | A (Low) | **Unconfirmed**, correctly tagged. Sources conflict (11 June or 19 June start). The 2026 edition ran 19 June to 19 July. | festivalhopper; muenchen.de |
| Eurowings flies BER–BEY | A and B | **Right**: the Lufthansa Group route network lists Beirut from Berlin | business.lufthansagroup.com Eurowings network |
| MEA flies BEY–BER nonstop | B ("ME Non-stop") | **No evidence found**. Treat it as wrong until shown otherwise. | search, 2026-12-02 |
| "Cheapest from USD 114.51" | B | **Wrong direction**: it is the BER→BEY any-date teaser (€104.99) | B's own observation list |
| Flight figure USD 559.94 | B | **Plausible** as a floor for an open-jaw (A: USD 450 to 750). But calling it "non-stop" is wrong, because there is no MUC–BEY nonstop. | A; B's own basis text |
| Over budget by USD 1,561.94 | B | **Wrong**: caused by the HIGH tier. The same table at MID gives about USD 2,414 (within). | `budget_tier.py`; `cost_levels.yaml` DE |
| "Hotel Sacher", Prenzlauer Berg, Berlin | B | **Wrong city** (the Sacher hotels are in Vienna and Salzburg) | — |
| Germany funds reference amount | — | **EUR 45/day per secondary sources**. B's "no official figure found" is honest but incomplete; A gives no figure. Needs a curated `funds_daily` row from the EU reference-amounts notice. | wego / ibz summaries of Annex 25 (secondary) |
| Eid al-Adha around mid-May 2027 may close VFS | A | **Right** (about 16 to 17 May 2027) | — |
| "Lebanese two-pin plugs usually fit" | A | **Mostly right**. Lebanon uses C, D and G, Germany C and F. Type C fits; D and G need an adapter. | general reference |

---

## 6. False-positive checks (looked wrong, is not)

- **The plug adapter line** is not an error for LB→DE, because Type G/D plugs are common in Lebanon. It remains a generic defect only because it is unconditional (item 10).
- **"Book appointment 2 Apr 2027 / submit by 23 Apr"** is correct under the A7.7 formula (start − 45 − 7, minus a 21-day lead). A recommends 15 March, which is more cautious. Not a defect. Possible later work: a per-centre `appointment_lead_days` in `visa_centres.yaml` for high-demand centres such as VFS Beirut in spring.
- **The legal latest date of 30 May 2027** (a Sunday) is correct as a legal date. A adds that VFS is closed that day. A nice addition, but not an error in B.
- **The Brandenburg Gate repeat on Day 4** is allowed by the A7.5 design (a FULL day may repeat an edge-day place). The problem is that it is the day's only real item (item 7a).
- **The lean dorm rate of USD 35/night** is sourced (a&o floor × 2.5) and consistent with A's EUR 30 to 50 dorms.
- **Visa fee USD 98.16** is EUR 90 × 1.0907 (ECB, 2026-12-01). It is consistent and correctly excluded from scope.
- **"Per person per day USD 312.50"** in the funds check is just budget / 8 nights. That is correct arithmetic, though it is the same quantity that misleads the tier (item 1).
- **Day 8 (Monday 21 June)** being outdoors is correct for Monday museum closures in Munich. The Deutsches Museum on Sunday (Day 7) is open.
- **Reverse-direction prices on a round trip** are allowed by design. Here, though, the trip is open-jaw and the BER→BEY leg does not exist (item 2c).

---

## 7. Constraints reminder for implementers

- **Fetch sources**: official government pages, airline sites, OSM Nominatim and Overpass, and restaurants' own sites only. No Wikipedia or Wikivoyage. VFS, TLS and BLS stay link-only, and item 4 also removes them from link checking. Review sites stay deep-link only.
- **No bot-detection bypass**: a 403 is reported as "blocked", never retried with other headers.
- **No PII in queries or logs**: city, country, IATA codes and month only. Interests stay as tags.
- **Additive contract changes** (`LinkCheck` values, `FlightLabel.OTHER`, `figure_basis`, `return_stops_known`, a "Between cities" budget category, the synth `origin`) go into `contracts/openapi.yaml` and the examples, the Pydantic models and the Java records together. Then run `make test-py` and `make test-java`.
- **Curated data** (`visa_requirements.yaml` `req.lb.schengen`, `visa_centres.yaml` URL and walk-in, `cost_levels.yaml` rail rate, `diet_terms.yaml` phrases and over-restriction words, the new `events.yaml` and `country_facts.yaml`) needs a source and `last_checked` per row and regenerated CHECKSUMS (fail closed).
- **Unchanged**: the HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist, URL provenance and output sanitisation in web, secrets from env only, and only `web` published, on 127.0.0.1.
