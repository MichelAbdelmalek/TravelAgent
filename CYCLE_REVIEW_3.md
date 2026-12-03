# Cycle review 3: Beirut to Berlin and Munich, 14 to 22 June 2027 (after cycle 2 / A8)

Brief: 1 adult (born 1990), Lebanese citizen resident in Lebanon. Tourism and culture, balanced pace, vegetarian. Budget is USD 2,500 total for flights, stay, food, activities and local transport (visa and insurance excluded). Review date 2026-12-02.

- **A** is the reference plan written by a researcher with web access (`scratchpad/cycle2/opus_plan.md`).
- **B** is the TravelAgent output after cycle 2 / A8 (`scratchpad/cycle2/project_plan_after.txt`, a text dump of the HTML page).

A is the yardstick, not the truth. I traced every enhancement to code on `main` as it is today (no code was changed). "Certain" means I read the code path that produces the defect. "Likely" means the code makes it very probable, but this run's logs were not available to confirm it.

**Short answer:** cycle 2 fixed the dimensions that were broken by logic: tier and budget, the flight figure, the visa channel, link labels, the lean plan and the overview wording. B is now **trustworthy on visa, budget and flights**. B is **not yet good enough on hotels, restaurants and the itinerary**. Almost all of what remains comes from one root cause: the OpenStreetMap layer fails as a block, and every grounding guard added in A6 to A8 depends on it. One public Overpass 502 during this run turned off the vegetarian list, the day trips, the bulk place check and the "found only elsewhere" check, all at the same time. The AI names then went through unguarded.

---

## 1. Verdict by dimension

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **B (checklist and steps), A (practical tips)** | B is now clean. The channel is VFS Global Hamra, the steps are "Fill in the application form → videx.diplo.de", then "Book an appointment with VFS Global, or walk in daily 11:00 to 13:00 … as stated by the embassy on 2026-12-02". There are no TLScontact or BLS URLs and no "did not respond". The entry card shows "Draft, verify at the official source", which matches "Overall confidence: Low". That is honest, because H1 (`req.lb.schengen`) is still a draft. The one new defect is the AI document-pack text: "The visa appointment is **bookable from 2027-04-02**, with the earliest date being 2026-12-14". This contradicts the timeline: 2 Apr is the *recommended latest booking* date, and applications open on 14 Dec 2026 (item 8). A still adds things B lacks: the Eid closure, booking the Sunday deadline on the Friday before, and EES at the border. |
| Documents | **B** | The embassy-specific sheet is unchanged since cycle 2 and still good: translations, EUR 30,000 insurance, "simple hotel vouchers are not accepted". |
| Flights | **B (honesty), A (advice)** | One figure everywhere: USD 559.94, labelled "Estimate (distance-based floor)" on the card, the overview and the budget. The teaser observations now go in the right direction (BEY→BER at Eurowings US$129.99, MUC→BEY at Expedia), and the open-jaw return reads "return not checked". There is no "Alternative dates" any more; the label is "Other carrier". What is left: **ME is still shown as "Outbound non-stop", comfort 96**, and I found no evidence for that (item 9). The **AI summary still says "an unverified price of $559.94 … a non-stop route"**. That calls a floor a price and claims non-stop, because the A8.2d checks guard only the overview, not the flights summary (item 8). The card says "Seen on www.eurowings.com" right under the floor figure, but the floor was not seen there. A still gives better advice: the carriers per airport, the open-jaw on one airline site, and the USD 450 to 750 range. |
| Berlin + Munich split | **A** | B now has a real transfer item: "Train Berlin to Munich (about 578 km) … Deutsche Bahn", linked to bahn.de. But there is no cost ("Travel between cities is not included", because only NL has a rail rate). The figure of 578 km comes from airport coordinates (rail is about 620 km). In the lean list the train shows as **"free"** (item 7). A has the ICE at about 4 h, EUR 40 to 70, with the city order planned around the Fête de la Musique. |
| Hotels | **A (by far)** | Munich now has entries (the A8.5 coverage works). But **Hotel Adlon** (Kempinski, 5-star) and **Hotel Sacher** (a Vienna/Salzburg brand) are still listed for Berlin, and **"Hotel Bayerische Hof"** (the 5-star Bayerischer Hof) and the unknown "Hotel De Luis" for Munich. Every name is "AI-suggested, may not exist": none was checked. MID was sent to the model, which ignored it, and nothing downstream checks the price level (item 4). A names Motel One, a&o, Meininger, Wombat's and Generator by area, with June price ranges. |
| Itinerary | **A** | Better than cycle 2: the Day-4 repeat of the Brandenburg Gate is gone (A8.7a dropped it and rule-filled the day), the transfer day is server-built, and the Deutsches Museum hours come from OSM. Still wrong: **"Visit Neues Museum" on a Munich day** (it is on Berlin's Museum Island), **no day trip** (Potsdam, Dachau), no events (Pergamon reopening on 4 June 2027, Fête de la Musique on 21 June), and two days that are only "Things to do in X" search links. "Food & Gardens" and "Culture & Gardens" themes appear although the prompt forbids garden themes without that tag: the rule is prompt-only and is not validated. **8 of 14 places are unchecked**, including the Brandenburg Gate and Marienplatz (item 2). |
| Restaurants (vegetarian) | **A (by far)** | The wording is fixed: no "dairy-free" or "animal products", and the phrases come from the table ("Ich esse kein Fleisch und keinen Fisch."). Generic names are gone. But both AI names ("Kellerhof Vegetarian Restaurant", "Bistro Käse") are unverified, and **the OSM vegetarian list did not appear** because Overpass was down. Munich has no named place at all. A names Kopps, Tian, Prinz Myshkin, Max Pett and the beer-garden staples. |
| Budget | **B (now), with one fragile spot** | WITHIN, USD 2,413.94 at the MID level. That is the cycle-2 review's own MID re-run to the cent (8 × 135 + 9 × 50 + 9 × 25 + 9 × 11 + 559.94). All arithmetic checks (section 5). The ECB rate (1.0856, 2026-12-02) is dated, and the lean version (USD 1,226.94, 49% of the budget, template text) is correct. **The fragile spot:** the margin is USD 86, and the unpriced Berlin to Munich train costs USD 50 to 165 depending on the fare. The status is therefore WITHIN with a saver fare and OVER with a flexible fare, and the page does not say this (item 7). A's balanced total is USD 2,494, train included. |
| Essentials | **A** | B still has only Google search links for health and safety, plus "Check whether you need a plug adapter" (the IEC pages answered 403 and were correctly not bypassed). A has the Deutschlandticket, cash-only beer gardens, Lebanese cards blocked abroad, EES, 112/110 and Monday closures. |
| Labelling honesty / UX | **B** | The title is "Beirut to Berlin and Munich · 14–22 Jun 2027", with "An 8-night trip", "a Lebanese passport", no "R1" and a draft badge consistent with the confidence. Cosmetic leftovers: "1 traveler(s)", "1 adult(s)", the channel shown as "Vfs global (VFS Global)", VFS "Germany visa information" listed twice, and the info line "offline entry-type table is missing" shown twice. |

**Overall:** B now wins or ties on visa, documents, budget and honesty. A still wins clearly on hotels, food, itinerary and essentials. These are the parts a traveller sees first, and B's defects there are now almost all grounding failures, not logic errors. **Important gaps remain, and they are concentrated.** Items 1 to 4 below share one root cause and should be done together.

---

## 2. Ranked enhancements (max 10, most valuable first)

### 1. The OpenStreetMap layer fails all at once: one Overpass 502 turns off every grounding guard for 15 minutes, and the default host's policy discourages app use. **do-now**
- **Problem:**
  - During this run the public Overpass API answered 502.
  - As a result, the nearby day trips, the OSM vegetarian list, the bulk place check and the A8.5 "found only elsewhere" check all failed.
  - Hotel Sacher stayed in the plan, Munich got no vegetarian place, and no day trip was added.
- **Evidence:**
  - The run (per the lead) shows the vegetarian list and nearby trips as DOWN.
  - B shows no `osm_r*` restaurant, no `day_trip` item, and Sacher kept.
- **Root cause (certain):**
  - `tools/place_verify.py`: `BREAKER_STATUSES = {429, 502, 503, 504}`. `_get_json()` trips the breaker on the **first** such status, with no retry.
  - The breaker comes from `shared_osm_state()` and is process-wide, with `BREAKER_TTL_S = 900`.
  - `_find_nearby` runs first in `Enricher.run` (`enrich.py:231`). So one 502 there makes every later Overpass call (the per-chunk bulk check, `_veg_osm`) raise `_Down("breaker open")` at once.
  - `_verify_city()` sets `overpass_down = True` and then, for each miss, takes the branch `elif ran_all and not overpass_down:`. That branch is the **only** path to NOT_FOUND and to `_elsewhere()`. With Overpass down, every name Nominatim did not match becomes UNCHECKED and is never checked "elsewhere", **even though Nominatim was up**. The comment in the same function says "Overpass is a bulk shortcut only", but the code makes it a precondition.
  - Policy: the OSM wiki page "Overpass API" (read 2026-12-02) says the main instance `overpass-api.de` "is for use by the OSM community only", and that use in websites or apps that only consume OSM data is "strongly discouraged". The default `PLACE_VERIFY_OVERPASS_URL` is that host. Retrying harder against it is not the fix.
- **Change:**
  - (a) **Decouple the elsewhere check from Overpass.** In `_verify_city`, run NOT_FOUND / `_elsewhere()` whenever the Nominatim lookup ran (`ran_all`), whatever the state of Overpass. The cap `place_verify_max_nominatim` is unchanged.
  - (b) **Polite transient handling.**
    - 502/504 get **one** retry after `max(Retry-After, 8 s)`, inside the remaining deadline. 429 is never retried.
    - The breaker opens on 429, or on a second 502/504. Its TTL is per status class: 429 = 900 s, 502/504 = 120 s (config `OSM_BREAKER_TRANSIENT_S`).
    - No header change, no parallel requests, the same pacer. This stays inside the "no bot-detection bypass" rule, because a 502 is a gateway error, not a block.
  - (c) **An ordered Overpass list instead of one URL.**
    - `PLACE_VERIFY_OVERPASS_URLS` (comma list, max 3), tried in order. Fall over to the next only on a transport error or 5xx, never on 429.
    - `_place_verify_hosts` already validates each host against `secondary_sources` or `PLACE_VERIFY_SELF_HOSTS`, and `PlaceVerifier.policy` builds its allowlist from those same hosts. `netguard` and `tools/web.py` are unchanged (public IPs only, pinned connection, redirects re-validated, JSON only, 512 KB).
    - A public fallback host may be added to `official_domains.yaml` `secondary_sources` only with `{purpose, licence: ODbL, policy_url, policy_summary, last_checked}`. The OSM wiki lists `overpass.private.coffee` as free with "no rate limit in place" and asks for prior notice for large-scale use. **[ASK] the user**: is a single-user planner "large-scale"? Write to the operator first.
  - (d) **Recommended default for anything beyond personal use:** an optional compose profile with a self-hosted Overpass loaded from a regional extract (Geofabrik Germany/Europe). It sits on an internal network only, `web` stays the only published service, and it is listed through the existing `PLACE_VERIFY_SELF_HOSTS`. This fixes both availability and the policy problem.
  - (e) **Do not use Nominatim as a list source.** Nominatim's search cannot filter on `diet:vegetarian`, and its usage policy forbids bulk or systematic queries. A Nominatim fallback for the vegetarian list or for day-trip discovery would be neither correct nor polite. Nominatim stays a per-name lookup only.
  - (f) Add one user-facing INFO line when OSM is down: "The map service was busy: places, vegetarian list and day trips could not be checked this time." The per-section `_place_unavailable` warnings exist, but they do not name the vegetarian list or the day trips.
- **Acceptance test:**
  - Mock a first Overpass 502 → the retry succeeds → the vegetarian list and nearby candidates are present, and the breaker is not open.
  - Mock persistent 502 → the breaker is open for 120 s, not 900 s.
  - Mock 429 → no retry.
  - Overpass down and Nominatim up, with a Sacher fixture (name-only hits in Vienna) → Sacher is dropped (`elsewhere=True`), and missed names are NOT_FOUND, not UNCHECKED.
  - URL list: a second host not in `secondary_sources` and not self-listed fails startup validation.
  - The SSRF tests (`test_web.py`, netguard) stay green.
- **Risk:** A little more load on public OSM servers (at most one extra request per failure). The self-host profile needs about 10 to 60 GB of disk for an extract. A public mirror's policy can change, so keep `last_checked` and re-read it each cycle.

### 2. Place matching misses English exonyms and squares: 8 of 14 itinerary places unchecked, including the Brandenburg Gate. **do-now**
- **Problem:** Famous, real places show "AI-suggested, may not exist": Brandenburg Gate, Marienplatz (twice), Nymphenburg Palace, Old Town (twice), Berlin Food Market and Neues Museum. That makes 8 of 14, exactly the 8 that are not VERIFIED in B.
- **Root cause (certain for the matcher, likely for this run's numbers):**
  - `services/place_match.match()` compares the AI name only with the OSM `name` tag (local language). It never reads `name:en`, `int_name`, `alt_name` or `old_name`. With `SIMILARITY_MIN = 0.85`, the following all fail: "Brandenburg Gate" vs "Brandenburger Tor", "Nymphenburg Palace" vs "Schloss Nymphenburg", "Old Town" vs "Altstadt", "Museum Island" vs "Museumsinsel".
  - `build_overpass_query()` matches only `["name"~…]`.
  - `place_verify._nominatim()` does not request `namedetails=1`, so the English names are not even in the response.
  - `type_consistent("any")` has no class for `place=square` or `highway=pedestrian`, so "Marienplatz" (Nominatim category `place`, type `square`) is rejected, even though it is one of the A8.9 lean "free" OSM classes.
  - Museum Island and English Garden were rescued only by the website fallback.
  - With Overpass down (item 1), every miss became UNCHECKED rather than NOT_FOUND.
- **Change:**
  - (a) Nominatim gets `namedetails=1` and `accept-language=en,<dest lang>` (static values, no traveller data). `candidates_from_nominatim` and `candidates_from_overpass` keep `name`, `name:en`, `int_name`, `alt_name` and `old_name` (values sanitised).
  - (b) `match()` uses the best similarity over all name variants.
  - (c) The Overpass bulk query uses the key regex `nwr[~"^(name|name:en|int_name|alt_name)$"~"^(…)$",i]`.
  - (d) `type_consistent("attraction"|"any")` accepts `place=square`, `highway=pedestrian` (named) and `boundary=protected_area`.
  - (e) The generic names "Old Town" and "City Centre" map to the area kind and to `place=quarter|suburb` named "Altstadt", or skip verification with a neutral label ("district"), instead of "may not exist".
- **Acceptance test:** Fixtures (hand-written Nominatim JSON with `namedetails`): "Brandenburg Gate"/Berlin, "Nymphenburg Palace"/Munich and "Marienplatz"/Munich are VERIFIED, while "Berlin Food Market" stays NOT_FOUND. Rerunning this brief: at most 2 unchecked real landmarks.
- **Risk:** More false matches through `alt_name`. Keep the bbox and type checks, and keep 0.85.

### 3. No city-membership guard: a Berlin museum on a Munich day, and Vienna hotels for Berlin can pass. **do-now (a, b), later (c)**
- **Problem:** "Visit Neues Museum" is placed on Day 7 in Munich. Hotel Sacher is placed in Berlin (item 1 explains why the A8.5 check did not run). Nothing checks that an AI place belongs to the city of its day or stay. A wrong city in the AI visa or dining text would also go unnoticed.
- **Root cause (certain):**
  - `places.itinerary_queries()` checks each place only inside its own day's city. A miss stays a "may not exist" item.
  - `_elsewhere()` runs only for `kind in ("hotel", "restaurant")`, so itinerary items never get the elsewhere check.
  - `tabs.parse_itinerary_days()` and `itinerary_chunk_payload()` send only the day's city. The prompt says "in that city", but nothing validates it.
  - The garden-theme rule (A8.7f) is also prompt-only.
- **Change (deterministic):**
  - (a) **Cross-stay-city check.** After verification, for each AI item that is not VERIFIED in its own city, try the **other stay cities of this trip**. Their `CityGeo` is already cached in `v.cities` / `_city_centers`, so this costs at most one bulk query per other stay, or the name-only Nominatim query (within the cap).
    - If it matches inside another stay's bbox, an itinerary item is **moved** to that city's first FULL day with room (or dropped and rule-filled), and a hotel or restaurant is dropped.
    - Extend `_elsewhere()` to `attraction` and `any` within the existing cap.
    - Neues Museum is a good test because the name exists in Berlin **and** Nuremberg: any hit outside Munich and no hit inside means "elsewhere".
  - (b) Add `other_stays: [city…]` to the chunk payload, with the rule "never use a place that is in another listed city". This is cheap and reduces how often the deterministic guard has to fire.
  - Add a validator for themes: when `nature`/`flowers_gardens` is not in the tags, `(?i)garden|flower|park` in a theme is replaced by the rule theme.
  - (c) Later: a small curated `landmarks.yaml` (name and aliases → city, ISO2, OSM id, `last_checked`), built from OSM ids for the top sights of each supported destination. It is an offline backstop when OSM is down. It must not be the main mechanism: it does not generalise and it goes stale.
- **Acceptance test:**
  - Fixture: a Day-7 Munich item "Neues Museum" whose OSM hit is in the Berlin bbox → moved to Berlin or dropped. It never stays on a Munich day.
  - A "Hotel Sacher" fixture with Nominatim hits in Vienna → dropped, with Overpass up or down.
  - A garden theme without the tag → replaced.
- **Risk:** Same-name places in two stay cities (for example "Altstadt"). Apply this only when the name matches outside and **does not** match inside.

### 4. Named AI hotels are unsafe with a 4B model: two luxury hotels, one wrong-city brand and one unknown name, all unchecked. **do-now**
- **Problem:** At the MID level, B lists the Adlon Kempinski and the Bayerischer Hof (both 5-star), Sacher (Vienna/Salzburg) and an unknown "Hotel De Luis". All are "may not exist".
- **Root cause:**
  - (certain) `hotels_plan(level=…)` sends `budget_level: "MID"`, but `validate_hotels` / `_hotel_rec` never check the price level. The prompt forbids star ratings in the text, but the model is not grounded, so it falls back on famous names.
  - (certain) The `stars` tag from OSM is never read.
  - (likely) The hotels check got no time: `_verify_places` shares one `place_verify_deadline_s` (40 s) across itinerary, dining and hotels through `_place_spent`, and the HOTELS step runs last. Even with time left, Overpass down blocked the elsewhere check (item 1).
  - "Hotel Adlon" vs the OSM name "Hotel Adlon Kempinski Berlin" probably scores below 0.85 (item 2).
- **Change:**
  - (a) Default the hotels step to **area mode**: `HOTELS_NAMED=false`, new config; the existing `named=False` schema produces "Stay around Mitte" with a Booking.com search filtered by dates and stars. Show named hotels only when they come from a server-built OSM list (A8.L1: `tourism=hotel|hostel|guest_house`, filtered by tier). This is the same pattern as the vegetarian list.
  - (b) When a named hotel is VERIFIED from OSM, read `stars`. If `stars ≥ 5` (or ≥ 4 at the BUDGET level) and `min_stars` is not set, drop it and count it (`hotels_tier_dropped n=`).
  - (c) Give each section its own place budget (for example itinerary 20 s, dining 10 s, hotels 10 s, `PLACE_VERIFY_SECTION_SHARES`), so the last step is never left with nothing.
- **Acceptance test:**
  - This brief in default config: no hotel names unless from OSM, and two areas per city with search links.
  - An OSM fixture with `stars=5` at MID → dropped.
  - A hotels fixture after a long itinerary check still gets at least 10 s.
- **Risk:** Fewer named suggestions until L1 lands. That is the honest result for a 4B model.

### 5. Vegetarian dining: invented names remain whenever the OSM list is missing. **do-now (b), decision (a)**
- **Problem:** "Kellerhof Vegetarian Restaurant" and "Bistro Käse" are shown with no grounding. Munich has no name at all. The OSM list (A8 decision 2) is implemented, but it disappears whenever Overpass fails.
- **Root cause (certain):**
  - `veg_restaurants.find_veg_restaurants` returns DOWN on `_Down`, and `_veg_osm` then adds nothing.
  - `is_generic_name` catches only all-generic names, so "Kellerhof" passes.
  - The A6 "keep and flag" rule keeps NOT_FOUND and UNCHECKED AI names.
  - The cache `_PLACE_CACHE` is in memory only, so even a successful earlier run does not help after a restart.
- **Change:**
  - (a) **[ASK] the user (open since cycle 2, A8.13-3):** show AI restaurant names only when VERIFIED. Otherwise keep the AI's *dishes to look for* and *areas*, plus the search rows. I recommend yes for dining and hotels; itinerary sights can keep the A6 rule once item 2 lands.
  - (b) Item 1 makes the list available far more often. Also persist the VEG_OSM and NEARBY cache entries (OSM data only, no traveller data) on disk with the existing 30-day TTL, so repeat cities do not depend on a live Overpass call.
- **Acceptance test:**
  - Overpass down → no unverified restaurant names (if (a) is approved) and a visible "map service busy" line.
  - Overpass up (fixture) → at least 3 Berlin and 3 Munich rows with an OSM id.
- **Risk:** An emptier tab when OSM is down. That is better than invented names for a diet brief.

### 6. Day trips: the nearby query cuts its result list before the distance filter, so Potsdam and Dachau can be missed even when Overpass works. **do-now (a, b), later (c)**
- **Problem:** There is no day trip, although A8.7c's `ensure_day_trip` would place one if any candidate existed.
- **Root cause:**
  - (certain) This run: Overpass was down.
  - (likely, latent) `nearby_candidates.build_query` ends with `out tags center 40;`. Overpass returns the first 40 elements in its default order (by type, then by id), not the nearest or the most notable.
  - Within 40 km of Berlin, the CULTURE selectors (`tourism=museum|gallery`, `historic=*`) match hundreds of elements, mostly inside the city. `rank_candidates(min_km=12)` then filters the 40 it got, and can easily end with zero candidates.
  - This needs a fixture to confirm. It may also explain why cycle 1 had no day trip.
- **Change:**
  - (a) Do the ring on the server side, with an Overpass set difference: `(…around:R…)->.all; (…around:MIN…)->.near; (.all; - .near;); out tags center 40;`.
  - (b) Require `["wikidata"]` for day-trip selectors (the id is never fetched; this is only a "notable" signal).
  - (c) Later, A8.L3 `events.yaml` (Fête de la Musique on 21 June, berlin.de; the Pergamonmuseum reopening on 4 June 2027, smb.museum). This is official, dated and curated. Neuschwanstein (about 100 km) is outside `NEARBY_RADIUS_KM = 40` on purpose. A curated "classic day trips" row could cover it later.
- **Acceptance test:** A fixture with 60 in-city museums plus Sanssouci at 27 km → Sanssouci is a candidate, and the Overpass query string contains the difference block.
- **Risk:** A heavier query. Keep the 20 s timeout and the limit of 40.

### 7. Intercity cost and the transit pass: an unpriced train can flip WITHIN to OVER, and the lean list calls the train "free". **do-now (b, d), data task (a, c)**
- **Problem:**
  - The budget is WITHIN with USD 86 left. The Berlin to Munich train is excluded ("Travel between cities is not included", LOW).
  - DB fares for this leg range from about EUR 18 (Super Sparpreis floor) to about EUR 150 or more (flexible). So the verdict depends on a missing line.
  - Local transport is USD 99 (9 × 11), while one Deutschlandticket (EUR 66.80 for June 2027, confirmed in cycle 2) costs about USD 72.50 and covers both airport trains and all S-Bahn and U-Bahn.
  - The lean day list shows "Train Berlin to Munich … **free**" and "Transfer to airport **free**".
- **Root cause (certain):**
  - `cost_levels.yaml` `intercity_rail_per_km` has only NL. `budget.intercity_missing_warning` emits LOW and does not compare the gap with the margin.
  - `lean_plan._lean_item()` sets **cost 0 for every NEUTRAL item**: `if kind in (NEUTRAL, FREE) and (cost is None or kind == NEUTRAL)`. `fragments/lean-plan.html:90` renders 0 as "free". This even overwrites a priced transfer.
  - `transfers.intercity_legs` uses airport coordinates (BER→MUC), which gives 578 km against about 620 km by rail.
  - `transit_pass` is A8.L5 (later).
- **Change:**
  - (a) **Data, human-curated, because bahn.de refused automated access:** add a DE rate from DB's own published fares: the Sparpreis "from" floor for budget/mid, and one Flexpreis for a named route (for example Berlin–München) ÷ its rail km for high. Each gets a `# src` line and `last_checked`. Alternatively, an `intercity_routes` table per city pair. Rail is never priced from another country's rate.
  - (b) **Margin guard, deterministic:** when a leg is unpriced and `left_over < km × min(known rates in the table)` (here 578 × 0.18 = USD 104 > 86), raise MEDIUM `BUDGET_INTERCITY_MAY_NOT_FIT` "Within budget before the Berlin–Munich train; a flexible fare may take it over." The overview highlight then reads "WITHIN before intercity travel".
  - (c) **A8.L5 now:** `country_facts.yaml` `transit_pass` for DE (Deutschlandticket, EUR 66.80 per calendar month, regional and local transport, not ICE/IC). Source: bahn.de or deutschlandticket.de, plus the federal/state press release, with `last_checked`. Cap local transport at pass × months touched. Add an essentials line.
  - (d) A NEUTRAL item keeps its own cost (or None → "not priced"). It is never rendered as "free". Use city coordinates (the Nominatim `CityGeo` cache, falling back to airports) for leg distance.
- **Acceptance test:**
  - This brief without a DE rate → the MEDIUM warning, and the overview says "before intercity travel".
  - With a test rate → a "Between cities" line, and the status is recomputed.
  - With the pass row → local transport ≤ USD 75.
  - The lean list never shows "free" for a TRANSFER item.
- **Risk:** Fare variance. Label it "rough planning figure", as A8.8 does.

### 8. AI text validators check numbers, not their meaning: the visa dates contradiction and a "non-stop … price" flight summary. **do-now**
- **Problem:**
  - The visa explanation says "bookable from 2027-04-02, with the earliest date being 2026-12-14". The timeline says to apply from 14 Dec 2026 and book by 2 Apr 2027.
  - The flight summary says "unverified price of $559.94 … a non-stop route" for a floor on an open-jaw trip whose return was not checked.
- **Root cause (certain):**
  - `visa_explain.explain_facts()` sends `"dates": {"earliest": …, "book_appointment": …, "latest": …, "travel": …}`. The 4B model read `book_appointment` as the date bookings open. `validate()` checks only `numbers_grounded` (the date exists in the facts), not the role of the date. This is the same class of error as cycle 1's "shorter trip" and cycle 2's "49% of the planned total".
  - `synthesizer.validate_flights_summary()` has only a length check and `numbers_grounded`. The A8.2d rules (`overview_consistent`: no non-stop unless both legs are 0, and no "price"/"fare" for FLOOR without "estimate") were applied to the overview only.
- **Change:**
  - (a) Remove dates from the LLM's job. The server appends one template sentence: "Applications open on {earliest}; book your appointment by {book} (recommended) and submit by {submit}; the legal latest is {latest}." `validate()` rejects any ISO or written date in the AI text.
  - (b) Rename the payload key to `recommended_book_by` in any case.
  - (c) Run `overview_consistent`-style checks inside `validate_flights_summary` (shared helper `claims_consistent(text, picks)`).
- **Acceptance test:**
  - A visa fixture reply containing "bookable from 2027-04-02" → rejected, and the template sentence is shown.
  - A flights fixture "non-stop route" with `return_stops=None` → rejected, and the rule-based summary is used.
  - "price of $559.94" with FLOOR and no "estimate" → rejected.
- **Risk:** More AI text rejected. The rule-based fallbacks already exist.

### 9. Nonstop evidence is still too loose (MEA "non-stop", comfort 96), and the floor figure is attributed to eurowings.com. **do-now**
- **Problem:** ME is listed as "Outbound non-stop" with comfort 96. I found no evidence that MEA flies to Berlin (same as cycle 2). The card shows "USD 559.94 Estimate (distance-based floor) … Seen on www.eurowings.com".
- **Root cause:**
  - (likely) `_process_results()` accepts nonstop evidence when `_NONSTOP_RE` matches, both endpoints of one leg are in the snippet, and `0 < len(named) <= 2`. All named carriers are added.
  - An aggregator snippet such as "Nonstop flights Beirut to Berlin … Eurowings, Middle East Airlines" therefore credits both carriers. There is no negation handling ("no nonstop flights").
  - The "Seen on" line lists the hosts of the observations, not of the figure.
- **Change:**
  - Credit nonstop only when (i) the result's host is that carrier's own domain (`_carrier_for_host`), or (ii) exactly one carrier is named and the snippet has no negation (`(?i)\bno\s+(direct|non-?stop)`).
  - A non-nonstop carrier with no price and no stops evidence gets `stops=None` ("not stated"), not 0.
  - For FLOOR figures, the card reads "Distance-based floor; teaser prices seen on {hosts}".
- **Acceptance test:**
  - Fixture: an aggregator snippet naming EW and ME nonstop → ME is not in `run.nonstop`. A eurowings.com result → EW is.
  - Snippet "no nonstop flights" → nobody is credited.
- **Risk:** EW could lose nonstop evidence on a run where only aggregator snippets come back. Then "stops not stated" is shown, which is honest.

### 10. Human data tasks still decide what the visa and essentials tabs can say. **data task (human), do-now (b)**
- **Problem:**
  - "Overall confidence: Low" and "draft" still dominate the visa tab for a requirement that is not in doubt (Lebanon is in Annex I of Reg. 2018/1806).
  - The essentials tab is still made of Google links.
  - Plug types are unfilled, and the diet phrases and demonyms are AI-drafted and unreviewed (README "Current status").
- **Root cause:**
  - H1 (`req.lb.schengen`) is reserved to a person by A8.12. EUR-Lex gave no text to the cycle-2 agent.
  - `country_facts.yaml` has no emergency-number or border-procedure rows.
- **Change:**
  - (a) A named maintainer does H1, reviews the DE phrase rows and fills `plug_types` from an official source other than the IEC page if it keeps refusing (for example a national standards body page), with `last_checked`.
  - (b) Code: add `country_facts` rows `emergency_numbers` (EU 112, official EU page) and a Schengen-wide `border_note` (EES biometric registration at first entry, official EU EES page). Render them in essentials with the source badge.
- **Acceptance test:** After H1, the LB→DE visa tab shows MEDIUM or higher, and the overview note says "checked {date}". Essentials shows 112 and the EES line with official sources.
- **Risk:** Stale facts. Keep `last_checked` per row.

---

## 3. Cycle-2 items: fixed vs still open

| Cycle-2 item | Status in B | Evidence | Still open |
|---|---|---|---|
| 1. Tier from whole budget, false OVER | **Fixed** | MID level, WITHIN, USD 2,413.94 (equals the reviewer's MID re-run). No "current level" wording. | The intercity gap against the margin (item 7). |
| 2. One flight figure, direction, open-jaw, label | **Mostly fixed** | One figure with a FLOOR badge on the card, overview and budget. Observations go in the right direction. "return not checked". "Other carrier". | ME nonstop (item 9). AI summary "non-stop … price" (item 8). "Seen on eurowings.com" next to the floor (item 9). |
| 3. Curated channel wins; no hard-coded "not confirmed" | **Fixed (code)** | No TLS/BLS. VFS and videx steps. Walk-in hours with date. Draft badge consistent. | H1 (human data task, item 10). |
| 4. Link check 403 ≠ "did not respond" | **Fixed** | No "did not respond" anywhere. VFS URL `visa.vfsglobal.com`. | None. |
| 5. Hotels: wrong city, luxury, Munich missing | **Partly fixed** | Munich is covered, and MID is sent. | Adlon, Sacher, Bayerischer Hof and "De Luis" are shown unchecked (items 1, 3, 4). |
| 6. Vegetarian dining | **Partly fixed** | No vegan drift. Table phrases. Generic names dropped. OSM list implemented. | The list did not appear (Overpass). Invented names remain (items 1, 5). |
| 7. Itinerary repeats, day trips, events | **Partly fixed** | Day-4 Brandenburg repeat dropped and rule-filled. Transfer item server-built. | No day trip (items 1, 6). Wrong-city item (item 3). 8/14 unchecked (item 2). Events (later). |
| 8. Transfer and transit pass | **Partly fixed** | Train item with a bahn.de link. | No DE rate, no margin guard, no Deutschlandticket. Lean shows "free" (item 7). |
| 9. Lean plan quality | **Fixed** | Template intro, "49% of your budget" correct, logistics neutral, "cost unknown" labels, no R1. | The NEUTRAL→"free" display bug (item 7). |
| 10. Overview hygiene | **Fixed** | "Beirut to Berlin and Munich", "An 8-night", "a Lebanese passport", adapter line generic. | Cosmetic: "1 traveler(s)", "1 adult(s)", "Vfs global", duplicate VFS source and info lines. |

---

## 4. The lead's remaining defects: verified, with root cause and whether generic

| Defect reported | Verified? | Root cause | Generic? | Item |
|---|---|---|---|---|
| Adlon (luxury) and Sacher (Vienna) for Berlin at MID, not dropped | **Yes** (also Bayerischer Hof and "De Luis" for Munich) | No price-level check. The elsewhere check is skipped when Overpass is down. The shared place budget is likely exhausted before HOTELS. | Yes | 1, 4 |
| "Visit Neues Museum" on a Munich day | **Yes** | No city-membership guard. Elsewhere runs only for hotel and restaurant. | Yes | 3 |
| Brandenburg Gate on Day 1, no day trip, no June 2027 events | **Partly**: Day 1 is fine (arrival-day sight). No day trip and no events: **yes** | Overpass down. The `out 40` cut before the distance filter (likely). Events deferred (L3). | Yes | 6 |
| AI restaurant names invented, OSM vegetarian list missing | **Yes** | Overpass DOWN → `_veg_osm` adds nothing. A6 keep-and-flag. | Yes | 1, 5 |
| Overpass 502 → nearby and vegetarian list DOWN | **Yes** | Breaker on the first 502, 900 s, shared, no retry. Main-instance policy discourages app use. | Yes | 1 |
| Place check left 8 of 14 unchecked | **Yes** | Exonyms vs local `name`, `place=square` not accepted, Overpass down → UNCHECKED instead of NOT_FOUND. | Yes | 2 |
| "Outbound non-stop (seen in search results, unverified)" for a Munich-Beirut figure | **Mostly a false positive** (section 6). The text refers to EW on BEY→BER, which is real. The figure is the open-jaw floor. | The real defects are the ME nonstop and the "Seen on" attribution. | Yes | 9 |
| "Travel between cities is not included" | **Yes** (honest, but it hides a verdict risk) | Only NL has a rail rate. No margin comparison. | Yes | 7 |
| "bookable from 2027-04-02, earliest 2026-12-14" | **Yes** | Role-less date keys plus a validator that checks only that numbers exist in the facts. | Yes | 8 |
| AI tabs may place items in the wrong city | **Yes** for itinerary and hotels. Not seen in the visa or dining text this run. | No per-city membership check anywhere after the place check. | Yes | 3 |

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Source / method |
|---|---|---|---|
| Budget USD 2,413.94 = 559.94 + 540 + 540 + 450 + 225 + 99 | B | **Right** | Arithmetic. MID table `cost_levels.yaml` DE. |
| Insurance USD 120.70 (5%), all items USD 2,632.34 | B | **Right** (2,413.94 × 0.05; + 97.70 + 120.70) | Arithmetic |
| Visa fee USD 97.70 | B | **Right** (EUR 90 × 1.0856, ECB 2026-12-02) | Arithmetic |
| Lean USD 1,226.94, 49% of the budget | B | **Right** (559.94 + 140 + 140 + 225 + 108 + 54; ÷ 2,500) | Arithmetic |
| Share of budget used 97% | B | **Right** (96.6%, rounded) | Arithmetic |
| "WITHIN" | B | **Right before the train; fragile.** The margin of USD 86 is below a flexible ICE fare. A's balanced total, train included, is USD 2,494. | A; DB "from" fares per A |
| Germany in Lebanon: VFS Hamra, walk-in 11:00 to 13:00, EUR 90 in USD, not refunded | A and B | **Both right** (unchanged since cycle 2) | beirut.diplo.de (cycle 2, 2026-12-02) |
| "bookable from 2027-04-02" | B (AI text) | **Wrong**: 2 Apr is the recommended booking deadline, not an opening date | B's own timeline |
| Eurowings BER–BEY nonstop | A and B | **Right** | Lufthansa Group route network (cycle 2) |
| MEA BEY–BER nonstop | B | **No evidence found** | Search (cycle 2); unchanged |
| "a non-stop route" / "price of $559.94" in the flight summary | B (AI) | **Wrong framing**: the figure is a floor, and the return was not checked | B's own badges |
| Hotel Sacher in Berlin | B | **Wrong city** (Sacher hotels are in Vienna and Salzburg) | — |
| Hotel Adlon, Bayerischer Hof at the MID level | B | **Wrong level**: both are 5-star landmark hotels | — |
| "Hotel De Luis", "Kellerhof Vegetarian Restaurant", "Bistro Käse" | B | **Unverified**. Not in A and not checked by the app. I did not search for them online. | — |
| Neues Museum is in Munich | B (implied) | **Wrong**: it is on Berlin's Museum Island. A "Neues Museum" also exists in Nuremberg, which is a useful test case for item 3. | — |
| Berlin to Munich about 578 km | B | **Low**: that is the airport-to-airport distance × 1.25. The rail route is about 620 km. | `transfers.intercity_legs` uses airport coordinates |
| Deutschlandticket EUR 66.80 from Jan 2027, not valid on ICE/IC | A | **Right** | Confirmed in cycle 2 |
| Pergamonmuseum reopens 4 June 2027; Fête de la Musique Berlin 21 June 2027 | A | **Right** | Confirmed in cycle 2 |
| overpass-api.de suitable as an app backend | config default | **No**: "for use by the OSM community only", and use in apps is "strongly discouraged". `overpass.private.coffee` states no rate limit and asks for notice for large-scale use. | OSM wiki "Overpass API", read 2026-12-02 |
| Nominatim as a fallback list source for vegetarian places or day trips | lead's question | **Not suitable**: no tag filtering, and its usage policy forbids bulk or systematic queries. Per-name lookups only. | Nominatim usage policy (known); code `_nominatim` |

---

## 6. False-positive checks (looked wrong, is not)

- **"Outbound non-stop (seen in search results, unverified); return not checked"** is about EW on BEY→BER, which is a real Eurowings nonstop. The 559.94 is the open-jaw distance floor, labelled as such, not a Munich–Beirut nonstop fare. The MUC→BEY Expedia teasers sit in the separate "Other carrier" row. The real defects nearby are the ME nonstop and the "Seen on eurowings.com" attribution (item 9).
- **The Brandenburg Gate on Day 1** is a reasonable light item for an arrival day in Berlin. Cycle 2's defect was the *Day-4 repeat*, and A8.7a removed it, which is why Day 4 is rule-filled.
- **Days 4 and 8 are "Things to do" search links.** These are the designed rule-fill after a dropped repeat (Day 4) and a missing AI day. They are thin, but correct and labelled. `ensure_day_trip` would have filled one of them if Overpass had answered.
- **"Travel between cities is not included"** follows the "nothing invented" rule (no DE rate). The defect is the missing data and the missing margin comparison, not the honesty of the line.
- **"Overall confidence: Low" and "Draft, verify"** are correct until H1 is done by a person. They are not a code defect.
- **"Check whether you need a plug adapter"** is the designed fallback when `plug_types` is empty (IEC answered 403 and was not bypassed).
- **The offline entry-type table missing** is the documented licence state (`/healthz entry_table`).
- **Lean dorm USD 35/night and "Fits your budget"** are sourced and correct.
- **Day 6 (Saturday) Deutsches Museum and Day 8 (Monday) outdoors** fit the opening days (OSM hours shown).

---

## 7. Constraints reminder for implementers

- **Fetch sources**: official government pages, airline sites, OSM Nominatim and Overpass (configured hosts in `secondary_sources` or `PLACE_VERIFY_SELF_HOSTS` only), and restaurants' and hotels' own sites. No Wikipedia or Wikivoyage. VFS, TLS, BLS, rail operators and review sites are link-only.
- **Politeness**: Overpass gets one retry for 502/504 with backoff, honouring Retry-After. 429 is never retried. No header changes and no parallel requests. Nominatim stays at 1 request per second, per-name only, never used to build lists. Any new public Overpass host needs its usage policy recorded with `last_checked`, and the user's decision.
- **No PII in queries or logs**: place names, city names, ISO2 codes and fixed tag filters only. Log counts and enums, never names.
- **Additive contract changes** (if any: a `not priced` lean state, a new warning code, essentials rows) go into `contracts/openapi.yaml` and the examples, the Pydantic models and the Java records together. Then run `make test-py` and `make test-java`.
- **Curated data** (DE rail rate or `intercity_routes`, `transit_pass`, `emergency_numbers`, `border_note`, any `landmarks.yaml`, `events.yaml`) needs a source and `last_checked` per row and regenerated CHECKSUMS (fail closed). H1 and phrase reviews are human-only.
- **Unchanged**: the HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, secrets from env only, and only `web` published, on 127.0.0.1. A self-hosted Overpass joins an internal network only.
