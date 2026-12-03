# Cycle review 4: Cairo to Amsterdam and Beirut to Berlin/Munich (after cycle 3 / A9)

Two briefs, reviewed on 2026-12-02:

- **Case 1, EG→NL:** 1 adult, Egyptian passport, resident in Egypt. Cairo to Amsterdam, 12 to 19 April 2027. Nature style; interests "tulip fields, Keukenhof, flower markets"; balanced pace; no diet. USD 500 total for flights, stay, food, activities and local transport.
- **Case 2, LB→DE:** 1 adult, Lebanese passport, resident in Lebanon. Beirut to Berlin and Munich, 14 to 22 June 2027. Culture; "museums, history, beer gardens"; vegetarian. USD 2,500 on the same scope.

Sources:

- **A1 / A2** are the reference plans written by a researcher with web access (`scratchpad/cycle1/opus_plan.md` and `scratchpad/cycle2/opus_plan.md`).
- **B1 / B2** are the TravelAgent outputs after three improvement cycles (`scratchpad/cycle2/project_plan_eg_c3.txt` for job `6def66b3…` and `scratchpad/cycle2/project_plan_c3.txt`, text dumps of the HTML pages).

A is the yardstick, not the truth. I traced every enhancement to code on `main` as it is today, and no code was changed. "Certain" means I read the code path that produces the defect. "Likely" means the code makes it very probable, but this run's logs were not available to confirm it.

**About logs:** I was not allowed to run docker. The agent logs exist only in Docker's json-file driver, and nothing from this run was saved to disk. Instead I read B1's own run record: a read-only GET of `/plans/6def66b3…/export.json` from the running web app on 127.0.0.1, saved as `scratchpad/eg_c3.json`. It holds `visa.entry_research = [{EG, NL, NOT_FOUND}]`, `application.channel_origin = null`, `usage.web_fetches = 6` and `itinerary.days` of length 1.

**Short answer:**

- **Case 2 (LB→DE): cycle 3 worked.** Wrong-city hotels are gone, the luxury names are gone, there is no Berlin museum on a Munich day, the intercity margin warning and the Deutschlandticket appear, the visa date text is right and the false ME non-stop is gone. B2 is now trustworthy on visa, budget, flights and hotels-as-areas.
- **Case 1 (EG→NL) regressed** against the cycle-1 run in two places, both caused by deterministic code defects:
  1. The entry rule is shown as "Not confirmed", and the channel is "likely" with TLS and BLS search steps. In cycle 1 the rule was "Embassy visa, found on official page". The entry research now searches the wrong Dutch domains (item 1).
  2. The itinerary for a 7-night trip is **one day**. The rule fallback builds one day per city, not one per calendar day (item 2).
- **Both items are cheap, certain fixes, and they matter.** After them, the remaining gap against A is usefulness:
  - named events in the dates,
  - an interest-driven base and day trip (Haarlem, Keukenhof, the 17 April Flower Parade),
  - real vegetarian restaurants,
  - a concrete lean plan.
- **That gap is closable without new hosts**, using SearXNG plus per-name Nominatim plus a small curated seasonal file (items 4, 5 and 7). Beyond that, the rest is bounded by data curation and the 4B model, not by code.

---

## 1. Verdict by dimension

### Case 1: Cairo to Amsterdam (A1 vs B1)

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **A1 (by far)** | **B1 regressed.** It shows "We could not confirm the entry rule for Egypt (EG) passport holders" and "Likely channel (not confirmed) VFS Global". The steps include `site:tlscontact.com` and `site:blsinternational.com` searches, all 16 documents are VERIFY, and the visa fee is left out of "All items". The cycle-1 run (`cycle1/project_plan.txt`) showed "Embassy visa, up to 90 days, Found on official page 2 Dec 2026 · Applying for a Schengen visa for the Netherlands in Egypt". B1 is still right on the timeline (12 Oct 2026, book by 29 Jan, submit by 19 Feb, latest 28 Mar 2027), on EUR 55 per day (ind.nl) and on EUR 30,000 insurance (draft). But the web labels the GOVERNMENT ind.nl source "Not an official site" (item 8). A1 has VFS Cairo, the form at consular.mfaservices.nl, the VFS fee of EGP 1,410 and fingerprints reused within 59 months. |
| Flights | **A1** | A1: EgyptAir and Transavia non-stop, USD 330 to 500, Transavia Mon/Wed/Sat. B1: one figure, USD 680.41, labelled "Estimate (distance-based floor)". That is above A1's upper bound and above every observed teaser, including Expedia's "$297 for round trip" (item 6). B1's "Most comfortable" is **Air France via CDG** while two non-stop carriers exist; EgyptAir gets no option at all (item 6). Labels and provenance are honest. |
| Base city, day trips, events | **A1 (by far)** | A1 bases the trip in Haarlem, with Keukenhof (18 Mar to 9 May 2027), the Bollenstreek Flower Parade on Sat 17 Apr, Aalsmeer, the Kennemerland dunes and Zaanse Schans. **B1 has "Day 1: Things to do in Amsterdam" and nothing else**: no day 2 to 8, no day trip and no event. The interest tags in the section are empty (`interest_tags: []`). |
| Hotels | **A1** | A1 names Stayokay Haarlem, Flying Pig Noordwijk and Amsterdam hostels with April price caveats, plus the 2026 VAT and 2027 tourist-tax changes. B1 has "City centre" and "Near the main railway station" search areas (AI skipped). It is honest, but generic. |
| Food | **A1** | B1 has one "Find local restaurants in Amsterdam" search row. A1 has dated Keukenhof menu prices, FEBO, herring stalls, Foodhallen and Winkel 43. |
| Budget verdict | **Tie on the verdict, A1 on the figures** | Both say USD 500 is not feasible. B1: USD 1,521.41, over by USD 1,021.41 (304%). All arithmetic checks (section 5). But B1's as-planned figure is above A1's *comfortable* USD 1,140, mainly because of the USD 680 flight estimate. |
| Lean plan | **A1** | A1: about USD 805 (flight USD 330, dorm EUR 30 to 45, EUR 14 to 20 food a day, Keukenhof and a bike) and a 4-night variant. B1: USD 1,336.41 "realistic minimum", with a lean day list of one line, "Things to do in Amsterdam: cost unknown". The "shorten by one night saves roughly 157 USD" tip uses a hotel-room rate, not the dorm rate the plan uses (item 7). |
| Essentials | **A1** | A1 covers OVpay, the Region Travel Ticket (EUR 23/34/44), Type C/F plugs (no adapter needed from Egypt), cycling rules and 112. B1 has Google search links only. |
| Honesty / UX | **B1 (labels), with a defect** | Every failure is announced: "map service was busy", "AI model returned unusable output twice", "search links only". But the one-day itinerary is not flagged as incomplete, and the overview still counts "A 7-night trip". |

### Case 2: Beirut to Berlin and Munich (A2 vs B2)

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **B2 (checklist and steps), A2 (tips)** | Unchanged and good: VFS Hamra, videx, walk-in 11:00 to 13:00 dated, and the embassy sheet. The AI pack text is now right: "Book your appointment by 2027-04-02. Apply between 2026-12-14 and 2027-05-30." (A9.10 worked.) A2 still adds Eid closures, EES and a booking order. |
| Flights | **B2 (honesty), A2 (advice)** | One floor figure, USD 559.94, with "Distance-based floor; teaser prices seen on expedia.com, skyscanner.com". ME non-stop is gone, and the summary no longer says "non-stop" or "price". "Most comfortable" is TK via IST with no price. A2 gives carriers per airport and a USD 450 to 750 open-jaw range. |
| City split | **A2** | B2: "Within budget before travel between cities … the 113 USD left may not cover a flexible fare", plus a Deutschlandticket line of USD 72.52 (A9.8 worked). Still no train price, because there is no DE rate (human task). A2 prices the ICE (EUR 40 to 70) and orders the cities to catch the Fête de la Musique. |
| Hotels | **A2 (content), B2 now honest** | B2 shows "Stay around Mitte / Prenzlauer Berg / Kreuzberg" with Booking searches, and Munich gets rule areas. No luxury or wrong-city names (A9.5 worked). A2 names budget chains and hostels by area. |
| Itinerary | **A2** | Days 1 and 2 are VERIFIED on OSM (Brandenburg Gate, Museum Island, Berlin Wall Memorial, Potsdamer Platz: the A9.2 matcher worked). **Days 3 to 9 are all "AI-suggested, may not exist"**, including Reichstag, Marienplatz, Deutsches Museum, English Garden and Nymphenburg (item 3). Other defects: English Garden appears on Day 6 and again on Day 9; "Munich City Hall Visit" points to Nymphenburg Palace; the themes "Museums & Gardens" (×2) and "Relax in a garden café → Gartenstadt" appear because "beer gardens" maps to the flowers tag (item 9). There is no day trip and no event (Pergamon reopening on 4 June 2027, Fête de la Musique on 21 June). |
| Restaurants | **A2 (by far)** | B2 has three invented names, all flagged: "Kaiser Wilhelm Restaurant", "Potsdamer Hof" and "Biergarten Vegetarier". There is no OSM list (Overpass 502) and the dining place check did not run ("could not be checked against OpenStreetMap"). A2 names Kopps, Chay Viet, Mustafa's, Tian, Prinz Myshkin and Max Pett (item 4). |
| Budget | **B2** | USD 2,387.46, WITHIN "before travel between cities", margin USD 112.54. All arithmetic checks. A2's balanced total, train included, is USD 2,494. |
| Lean plan | **A2 (content), B2 (figures)** | B2: USD 1,226.94 (49%) is correct, and the train shows as "not priced", not "free". But 20 of 21 lean rows say "cost unknown". A2's tight variant (USD 2,079) is built from named, priced choices. |
| Essentials | **A2** | B2 now has the Deutschlandticket with source and date. A2 adds cash-only beer gardens, Lebanese cards blocked abroad, EES and 112/110. |
| Honesty / UX | **B2** | Clear notices. Cosmetic leftovers: "1 adult(s)", "Vfs global", "The journey includes 3 restaurants", "Budget total: $2500, with $112.54 difference". |

**Overall:** B2 has reached the point where its remaining defects are missing *content*, not wrong logic. B1 shows two certain code defects that make the reference case worse than in cycle 1. **Important gaps remain.** Items 1 and 2 are bugs. Items 3 to 7 are the usefulness gap. Items 8 to 10 are hygiene and data.

---

## 2. Ranked enhancements (max 10, most valuable first)

### 1. EG→NL regression: the entry research searches the wrong Dutch domains, and the channel extractor depends entirely on it. **do-now**

- **Problem:**
  - B1 says the entry rule is "Not confirmed". The channel is only "likely", the steps include TLScontact and BLS searches, all documents are VERIFY and the visa fee is missing from the totals.
  - The A7.6 channel-from-official-page never fired, although the official page names VFS Global Cairo.
  - Cycle 1, with the same brief, found the rule on netherlandsworldwide.nl.
- **Evidence (the run record):**
  - `export.json`: `entry_research: [{"nationality":"EG","destination":"NL","outcome":"NOT_FOUND"}]`.
  - `application.channel_origin: null`, `channel_quote: null`.
  - `candidates: [visa.vfsglobal.com/egy/en/nld]`, coming from the search resolver, not from an official page.
  - `per_traveler[0].requirement: "UNKNOWN"`.
  - Cycle 1 (`cycle1/project_plan.txt` l.66-75): "Found on official page … Applying for a Schengen visa for the Netherlands in Egypt, www.netherlandsworldwide.nl".
- **Root cause (certain for the code path; the search results themselves are not recorded):**
  - (a) **Wrong sites.**
    - `tools/entry_research.py:96-105` `search_queries()` uses `sites = sorted(official.by_country[dest])[:2]`.
    - `official_domains.yaml:24` has `NL: [netherlandsworldwide.nl, mfaservices.nl, ind.nl]`. Sorted alphabetically, that gives `['ind.nl', 'mfaservices.nl']`, plus the EC site.
    - **netherlandsworldwide.nl, the only domain that has the per-country "apply-egypt" page, is never searched.** `tools/web.py:186-190` turns `site` into a hard `site:` filter.
    - ind.nl (the funds page) and mfaservices.nl (the form host) do not name Egypt next to a visa rule. The EC page is generic. So the result is NOT_FOUND, and no page is kept for the extractor.
    - The file's mtime (2026-12-02 17:09) is after the cycle-1 run (13:10). ind.nl was most likely added for the A7.7b funds rule, which pushed netherlandsworldwide.nl out of the top 2.
    - Tests miss this because `FakeWeb` in `tests/test_entry_research.py` returns the same results for every `site` (`test_visa_research_wiring.py:209-232`).
  - (b) **The channel extractor has no source of its own.**
    - `orchestration/hybrid.py:206-233` `channel_hit_from_research()` reads only `researched.pages`. Those are pages fetched by the *entry-type* research, which runs only for UNKNOWN pairs (`hybrid.py:447-479`).
    - So the channel can come from an official page only while the entry rule is unknown. Once `req.eg.schengen` is curated (item 10), it will never fire for EG again.
    - The PLAN said "pages fetched by `_live_research` / `entry_research`", but only the second is wired.
  - (c) **A warm cache drops the page.**
    - `entry_research.py:266-271`: on a cache hit only `ResearchedEntry` is restored. `result.pages` stays empty, so the channel is lost on every repeat run within the TTL.
  - (d) **The "likely" channel does not filter steps.**
    - `hybrid.py:236-243` `known_channel()` returns a family only for CURATED or OFFICIAL_PAGE origins.
    - The search-only resolution ("Likely channel VFS Global", from a residence- and destination-scoped VFS URL) leaves the TLS and BLS fallback steps in place (B1 l.154-168).
  - (e) **Not diagnosable from logs.** The only log line is `entry_research outcome=EG>NL:NOT_FOUND pairs=1 ms=…`. It has no searches, kept-results or fetch-outcome counts, so even with docker access the cause could not be told apart (no results, robots, 403, no match).
- **Change:**
  - (a) `search_queries`: order the sites by role, not alphabetically.
    - First the host of `visa_hints.yaml` `official_portal` for the destination (NL: netherlandsworldwide.nl).
    - Then the other `by_country` hosts, then EC, up to `entry_research_max_searches`.
    - Add a second query string `"{dname} visa apply {residence name}"` (country names only) when residence ≠ nationality or as a fallback.
  - (b) **Decouple the channel lookup.** When the centre is not CURATED, run `channel_extract` over:
    - (i) entry-research pages, and
    - (ii) at most **one** extra fetch: the top `_official_search` result that is GOVERNMENT, on the destination's official domains, and in scope for the residence (`scope_of` ≠ OTHER_COUNTRY).
    - Use the existing `VisaFetcher`, allowlist mode, robots fail-closed and the shared breaker. Provider sites are still never fetched.
  - (c) Cache the `ChannelHit` (quote ≤ 240, form URL, source URL, date) next to the `ResearchedEntry`, under the same TTL, and restore it on a hit.
  - (d) In `known_channel`, also accept a SEARCH origin when exactly one provider family was found **and** its URL is scoped to the residence and destination (`/egy/en/nld`). Keep the "likely, not confirmed" label, but drop the other families' steps.
  - (e) Log `entry_research searches=%d kept=%d fetched=%d fetch_outcomes=%s parse=%s` (enums and counts only). Add an additive enum `EntryResearchInfo.reason ∈ {NO_RESULTS, FETCH_FAILED, NO_MATCH, LLM_FAILED, CACHED}` to the contract so the export shows it.
  - (f) **Data (agent curation, as for `centre.lb.nl`):** add `centre.eg.nl` from the apply-egypt page (VFS Global Cairo, form consular.mfaservices.nl, `last_checked`, CHECKSUMS). This fixes the reference case at once, whatever the search returns.
- **Acceptance test:**
  - `search_queries("EG","NL")[0][1] == "netherlandsworldwide.nl"`.
  - A `FakeWeb` that **honours `site`** returns the apply-egypt fixture only for `site:netherlandsworldwide.nl`. Expect FOUND_OFFICIAL and `channel_origin == OFFICIAL_PAGE`, with a quote that is a substring and the form on mfaservices.nl.
  - A warm-cache second run keeps the channel.
  - A curated-requirement fixture (entry research not run) still gets the channel from the single `_official_search` fetch.
  - A search-only VFS `/egy/en/nld` result → no TLS or BLS steps.
  - `test_logging_redaction` stays green.
  - Rerun of the brief: "Named on the official page (checked {date})", no TLS or BLS, requirement VISA_REQUIRED (researched, MEDIUM).
- **Risk:** One extra official fetch per plan at most, on the same allowlist. A page that lists several residences is handled by the ±300-char rule and the two-provider → UNKNOWN rule (unchanged).

### 2. When the AI itinerary fails, the rule fallback gives one day per city (B1: a 7-night trip shows "Day 1" only), and content rejections switch off three tabs. **do-now**

- **Problem:**
  - B1's itinerary has exactly one day.
  - DINING and HOTELS were also reduced to search links ("The AI model returned unusable output twice in a row").
  - So the lean day list has one row and lean activities are USD 15 (one day).
- **Root cause (certain):**
  - `orchestration/fallbacks.py:292-302` `itinerary_fallback()` loops over `brief.city_plan` (one entry per stay), not over calendar days.
  - `enrich._tab_itinerary` (`enrich.py:602-611`) returns OUTCOME_INVALID and leaves this base section in place. The per-day `tabs.rule_day()` is used only for partial AI itineraries (`assemble_itinerary`).
  - `enrich.py:308-316`: any OUTCOME_INVALID counts towards `UNRELIABLE_AFTER = 2`. That includes a semantic validator rejection (the VISA_EXPLAIN validator on a 16-VERIFY, UNKNOWN-entry pack is an easy reject) as well as unparseable JSON. Two content rejections in a row then skip DINING and HOTELS (`enrich.py:276-278`).
  - Why the itinerary chunks failed is in the agent log (`tab_chunk_generated reason=…` for job 6def66b3), which I could not read.
- **Change:**
  - (a) `itinerary_fallback` builds `[tabs.rule_day(info, …) for info in tabs.day_infos(brief)]`: one day per calendar day, ARRIVAL, TRANSFER and DEPARTURE kinds included. Then the existing `ensure_day_trip` and transfer insertion apply.
  - (b) Only `R_INVALID_JSON` / `R_SHAPE` (and the equivalent parse failures of other steps) count towards MODEL_UNRELIABLE. Validator rejections (`R_DIET`, `DATE_ROLE`, claims checks, `TOO_FEW_DAYS`) keep their rule-based text but do not stop the next step.
  - (c) Log the reason enum on `model_unreliable`.
- **Acceptance test:**
  - LLM off → B1's brief has 8 itinerary days (12 to 19 April), each FULL day with ≥ 2 items.
  - A fake LLM returning valid JSON that the visa validator rejects, followed by an itinerary rejected for DIET → DINING still runs.
  - Two INVALID_JSON in a row → unreliable, as today.
- **Risk:** More LLM calls after content rejections. They stay bounded by the scheduler's phase cutoff.

### 3. Place checks run out of time in day order while Overpass is down: Days 3 to 9 of B2 are unchecked, and the dining check did not run. **do-now**

- **Problem:**
  - B2 VERIFIED only the first four itinerary places (Days 1 and 2).
  - Reichstag, Marienplatz, Deutsches Museum (VERIFIED with hours in cycle 2), English Garden and Nymphenburg are "may not exist".
  - Dining shows `PLACE_VERIFY_UNAVAILABLE_DINING`.
  - Both runs show OSM_BUSY. Per the brief, public Overpass answers 502 from this machine every time.
- **Root cause:**
  - (certain) `enrich._verify_places` (`enrich.py:624-693`) sends all itinerary queries in day order, with a section allowance of 20 s (A9.4). With Overpass down, each name is a paced Nominatim lookup (1/s). Each miss now adds a name-only `_elsewhere` lookup, because A9.3 extended it to attraction and any. The later days always lose.
  - (likely) A9.1's retry makes each Overpass attempt cost `max(8 s, Retry-After)` of sleep plus the gateway wait, inside the same allowance. The short breaker (120 s) re-arms several times during a 3 to 5 minute plan, so the cost is paid again by dining and hotels.
  - The log line `itinerary_places places_checked=%d places_unchecked=%d chunk=%d` exists to confirm the per-chunk split.
- **Change:**
  - (a) **Persistent-outage memo.** When the Overpass host has tripped the transient breaker ≥ 2 times within 30 min, treat it as down for 15 min (`OSM_OUTAGE_MEMO_S`, process-wide, counts only). Skip the retry sleep whenever `section allowance < 2 × backoff`. No new host and no extra requests: this only does fewer of them.
  - (b) Order queries **round-robin by day**, not by day number, so every day gets its first place checked before any day gets its second.
  - (c) With Overpass down, skip `_elsewhere` for itinerary kinds unless the trip has ≥ 2 stay cities (it is only needed for the wrong-city guard).
  - (d) Cache VERIFIED Nominatim results per (name, city) for 30 days in the existing in-memory cache. That is the same data, not new data.
- **Acceptance test:**
  - Fake clock, Overpass 502 always, Nominatim 1 s per call. The B2 itinerary fixture has ≥ 1 checked place on every FULL day.
  - After two transient trips in the window, no Overpass request and no sleep are made in the next section.
  - The dining check runs with ≥ 3 s left.
- **Risk:** A long single-city trip still cannot check every place. That is fine: the labels stay honest.

### 4. Named vegetarian restaurants from search plus a per-name OSM check, with no Overpass and no new host. **do-now**

- **Problem:**
  - B2's three restaurant names are invented ("Biergarten Vegetarier") and B1 has none.
  - The A9.6 OSM list depends on Overpass, which never answers from this machine.
  - A2 shows that real, well-known places exist (Kopps, Chay Viet, Tian, Max Pett).
- **Root cause (certain):**
  - `veg_restaurants.find_veg_restaurants` is Overpass-only.
  - DINING names come only from the 4B model (kept and flagged, D2).
  - Nothing builds candidates from the web search that the app already runs.
- **Change (new `tools/veg_candidates.py`, deterministic):**
  - (1) Run one or two SearXNG queries per city: `"vegetarian restaurant {city}"`, `"vegan restaurant {city}"`. City and diet words only.
  - (2) Take candidates **only** from results whose host is not a review site or aggregator (`classify` ≠ COMMERCIAL, and not on the review-site list). The name is the title segment before the first `|`, `–` or `-`, ≤ 60 characters, and must not be generic (`is_generic_name`).
  - (3) Look up each candidate (max 6 per city) with the existing **per-name** Nominatim call (`namedetails=1`, `extratags=1`), inside the city bbox, with kind `restaurant`. A match ≥ 0.85 becomes VERIFIED. `extratags` already returns `diet:vegetarian` / `diet:vegan`, which gives the diet evidence for `order_restaurants` group 3.
  - (4) Optionally run MENU_READ on the restaurant's own site (already allowed by A6).
  - (5) Show only VERIFIED rows from this path. They are not AI names, so D2 (keep and flag AI names) is unaffected. AI names still go after them, flagged.
  - Politeness: per-name lookups at 1 per second, inside the existing `place_verify_max_nominatim` cap and the dining allowance. This is not a list query, which keeps the Nominatim policy point from review 3 (item 1e).
- **Acceptance test:**
  - Fixtures: search results with titles "Kopps | Vegan Restaurant Berlin" (own site) and "THE 10 BEST … Tripadvisor" (skipped), plus a Nominatim JSON with `diet:vegan=only` → one VERIFIED row "Kopps" with evidence `diet:vegan=only`, placed before the AI names.
  - A candidate with no Nominatim hit is not shown.
  - No traveller data in queries (`test_logging_redaction`).
- **Risk:**
  - Depends on what SearXNG engines return, so some cities will get few rows.
  - Title parsing is heuristic, but the Nominatim match is the gate.

### 5. Events, interest anchors, a base hint and a day trip in the stay dates, without Overpass. **do-now (a, b, c), [ASK] (d)**

- **Problem:**
  - Neither B mentions a dated event or a day trip.
  - A1's best value is that the dates hit Keukenhof (open 18 Mar to 9 May 2027) and the Flower Parade on Sat 17 Apr 2027, which makes Haarlem the better base.
  - A2's are the Pergamonmuseum reopening (4 Jun 2027) and the Fête de la Musique (21 Jun 2027).
- **Root cause:**
  - (certain) Day trips come only from `nearby_candidates` (Overpass).
  - `events.yaml` / `landmarks.yaml` were deferred twice (A8.L3, A9.L3).
  - There is no notion of an interest anchor outside the stay city, so no base or day-trip suggestion is possible.
- **Change:**
  - (a) **New curated `data/seasonal_highlights.yaml`** (CHECKSUMS, fail closed). Each row: `{country, city_or_region, kind: EVENT|ANCHOR, name, tags[], date_from, date_to, official_url, coords_source: nominatim, suggested_base?, price_from?, last_checked}`. Only official sources:
    - keukenhof.nl (dates, hours, adult price from EUR 21),
    - the Bloemencorso organiser's site (17 Apr 2027),
    - smb.museum (Pergamon 4 Jun 2027),
    - berlin.de (Fête de la Musique 21 Jun 2027).
    - Unofficial listings (for example Tollwood) are excluded.
    - Every 2027 date is re-read on the day the row is added. This is a human or agent data task.
  - (b) **Insertion (pure).**
    - An EVENT whose dates overlap a stay day in its city or region becomes an itinerary item on the best FULL day, with `item_kind=EVENT`, the official link, and "dates as stated by the organiser on {last_checked}".
    - An ANCHOR matching the trip's interest tags and within `NEARBY_RADIUS_KM` of a stay city becomes the day trip (through the existing `ensure_day_trip` path). Its coordinates come from a per-name Nominatim lookup, not stored.
  - (c) **Base hint.** When ≥ 2 matched anchors or events share a `suggested_base` that differs from the stay city, add one INFO line: "For {interests} in these dates, {base} is closer; {stay city} is {n} km away." This is advice only. The user's city is never changed.
  - (d) **[ASK the user] Generic events beyond the curated list.**
    - One SearXNG query `"{city} events {Month YYYY}"`, restricted with `site:` to a new `tourism_boards` list (for example iamsterdam.com, visitberlin.de, munich.travel).
    - Results are shown as link-only "Events to check", with the snippet date, and are never fetched.
    - **No new network host:** requests still go only to SearXNG. But the list widens what the app labels "official", so it needs the user's approval.
- **Acceptance test:**
  - B1's brief → the 17 Apr event on Day 6 (Saturday), a Keukenhof day trip and the base hint naming Haarlem.
  - B2's brief → Fête de la Musique on Day 8 (21 Jun) **only if Berlin is the stay city that day** (in B2's order it is Munich, so no insertion and no false event).
  - A row without `official_url` or `last_checked` fails the load.
- **Risk:**
  - Curated rows go stale and cover only seeded destinations.
  - Keep the file small, review `last_checked` each cycle, and label every row with its source date.

### 6. The flight "floor" is not a floor, and non-stop carriers whose hub is an endpoint disappear. **do-now**

- **Problem:**
  - B1's headline is USD 680.41, "Estimate (distance-based floor)". A1's realistic range is USD 330 to 500, and B1 itself observed "$297 for round trip" (Expedia, not an outlier).
  - That one figure drives "flights 45%", the lean minimum of USD 1,336 (A1: about 805) and "Start there".
  - B1's "Most comfortable" is AF via CDG; EgyptAir (non-stop, hub CAI) has no option.
- **Root cause (certain):**
  - `services/flight_figure.py:13-27`: `max(150, 0.09 × km × 2)`. For 3,287 km that is USD 591.66, and `season_factor` (April is a peak month) multiplies it by 1.15 (`flight_research.py:918-938`).
  - It is a mid-to-high planning estimate, but it is labelled "floor" and used as the lean "cheapest".
  - The hub-at-endpoint rule (A9.0 fact 18) drops MS when no non-stop snippet names it alone.
- **Change:**
  - (a) Rename the figure "distance estimate" everywhere, as a label change in contract text and Java (no enum change).
  - (b) Add a **low end**: the median of non-outlier, right-direction, round-trip-labelled ROUTE_MINIMUM observations × the season factor. Show "USD {low} to {estimate}". AS_PLANNED keeps the estimate (conservative). LEAN uses the low end, labelled "lowest teaser seen × peak factor; not a dated fare".
  - (c) For a carrier whose hub is an endpoint, create a "stops not stated" option instead of skipping it, when the carrier is named in ≥ 1 right-direction result (no price needed). The airline-direct link already exists.
- **Acceptance test:**
  - B1 fixture → low end 297 × 1.15 = USD 341.55, lean flight line USD 341.55, card "USD 342 to 680".
  - An MS result naming CAI–AMS → an MS option with "stops not stated".
  - No teaser → the figure is unchanged.
- **Risk:** Teasers are any-date and can be stale. The low end is shown only as a range end and in the lean plan, always labelled.

### 7. The lean plan is figures without a plan: rows are "cost unknown", and the "shorten" tip uses the wrong rate. **do-now (after 2, 5, 6)**

- **Problem:**
  - B2: 20 of 21 lean rows say "cost unknown".
  - B1: one row.
  - B1's tip "Shortening the trip by one night saves roughly 157 USD" is wrong for a dorm plan: it should be 55 + 35 + 15 + 7 = USD 112.
  - Neither says plainly what the minimum workable trip is (A1: about USD 805, or a 4-night variant).
- **Root cause (certain):**
  - `lean_plan` keeps AI items with unknown prices; only OSM-classed FREE items get 0.
  - `budget.py:157-165` uses `cl.hotel_cost()` (BUDGET hotel room, NL USD 100) even when the plan prices `hostel_bed_night` (USD 55).
- **Change:**
  - (a) Build lean rows from:
    - DISTRICT and VERIFIED free-class items (cost 0, "free"),
    - seasonal anchors with `price_from` (item 5, for example Keukenhof from EUR 21, with source),
    - the transit pass row where present,
    - otherwise one "free walk: {district}" per day.
    - "cost unknown" only remains for paid-looking AI items.
  - (b) Fix the tip to use the same accommodation basis as the plan (dorm in LEAN or BUDGET-hostel).
  - (c) Add a deterministic "Minimum workable trip" line: `lean total` and the largest `n ≤ nights` with `lean(n) ≤ budget`, else "No length fits: the flight low end alone is {x}% of your budget."
- **Acceptance test:**
  - B1 → the tip says USD 112.
  - With items 2, 5 and 6 → ≥ 1 priced or free row per lean day, and "No length fits" is false. The flight low end is USD 342 < 500; at 2 nights the line computes honestly.
  - B2 → ≥ 50% of lean rows are priced or free.
- **Risk:** Little. Every figure keeps its label.

### 8. Visa-page consistency and allowlist parity between agent and web. **do-now**

- **Problem:**
  - B1's funds rule is sourced from ind.nl, which the agent classifies GOVERNMENT, but the web shows "Not an official site" (B1 l.357-359).
  - An application form on consular.mfaservices.nl (item 1) would get the same wrong label.
  - B1's per-traveller notes say "The document list for this destination is not curated yet", although `nl.*` delta items exist. That follows from UNKNOWN (item 1), but the wording is wrong.
- **Root cause (certain):**
  - `web/src/main/resources/application.yml` `app.links.government` lacks `ind.nl` and `mfaservices.nl`, which are in the agent's `official_domains.yaml:24`.
  - There is no parity test.
- **Change:**
  - Add the two hosts on the web side.
  - Add a test that every `official_domains.yaml` `by_country` host is GOVERNMENT for the web `LinkPolicy`, or that the web uses the agent's `trust` when it is GOVERNMENT and the host passes the web's provenance check.
  - Reword the note to "Entry rule not confirmed: these items apply only if a visa is required".
- **Acceptance test:** The parity test fails today and passes after the change. B1's funds source shows "Official".
- **Risk:** None.

### 9. Interest-tag false positive and itinerary hygiene. **do-now**

- **Problem (B2):**
  - The themes "Museums & Gardens" (×2) and "Relax in a garden café → Gartenstadt" appear for a culture brief.
  - English Garden appears on Day 6 and again on Day 9.
  - "Munich City Hall Visit" points to place "Nymphenburg Palace".
  - The overview says "includes 3 restaurants".
- **Root cause:**
  - (certain) `interest_tags.yaml:14` `flowers_gardens.keywords` contains `gardens`. `match_text` (`services/interest_tags.py:117-122`) matches whole words, so "beer gardens" yields `flowers_gardens`. That disables the A9.3 theme check, and the Overpass day-trip selectors would ask for botanical gardens.
  - (likely) The repeat guard skips DEPARTURE days.
  - There is no check that the title and the place agree.
- **Change:**
  - Add `exclude_phrases: [beer garden, beer gardens, biergarten]`, removed before matching (and add "biergarten" to `food_drink`).
  - Extend the repeat guard to every day kind.
  - When the title names a known landmark (VERIFIED or in `seasonal_highlights`) different from `place`, keep the place and use the template title "Visit {place}".
  - Drop the restaurant count from the overview facts.
- **Acceptance test:**
  - "museums, history, beer gardens" → no `flowers_gardens`.
  - Fixture with English Garden on Days 6 and 9 → Day 9 rule-filled.
  - The title/place fixture → "Visit Nymphenburg Palace".
- **Risk:** None.

### 10. Human data tasks still decide the visa confidence. **data task (human)**

- **`req.eg.schengen`:** Egypt is in Annex I of Reg. 2018/1806, like Lebanon. It is reserved to a person (A8.12), as is H1 `req.lb.schengen`. Until done, EG→NL depends on item 1's live research every time.
- **`centre.eg.nl`:** agent-curatable from the official page (item 1f).
- **Other rows:**
  - `plug_types` (H2),
  - `emergency_numbers` (H3) and EES `border_note` (H4); the loader exists, no rows,
  - the DE rail rate or `intercity_routes` (H5),
  - phrase reviews (H6),
  - the 2027 dates in item 5's file.
- **Acceptance test:** After the requirement rows, B1 and B2 show the rule with "checked {date}", and the visa tab confidence is ≥ MEDIUM.

---

## 3. Cycle-3 items: fixed vs still open (judged on B2, plus B1 where relevant)

| Cycle-3 item (review 3) | Status | Evidence | Still open |
|---|---|---|---|
| R1 Overpass failure mode, OSM_BUSY line | **Partly fixed** | "The map service was busy, so day trips, the vegetarian list and place checks could not be fully checked this time" (B1, B2). Wrong-city drops work (no Sacher). | Overpass never answers from this machine, so every OSM feature is off in practice. The retry eats the place-check time (item 3). |
| R2 Matcher (exonyms, squares, districts) | **Fixed where it ran** | Brandenburg Gate, Museum Island, Berlin Wall Memorial and Potsdamer Platz are VERIFIED. "Old Town" shows as "District, explore on foot". | Marienplatz, Nymphenburg and English Garden were not checked at all (item 3), not mismatched. |
| R3 Wrong-city guard, theme validator | **Fixed (guard), defeated (theme)** | No Berlin museum on a Munich day, no Vienna hotel. | Garden themes return through the "beer gardens" tag (item 9). |
| R4 Hotels: area mode, tier, per-section budget | **Fixed** | "Stay around Mitte/Prenzlauer Berg/Kreuzberg", no named hotels. Munich has rule areas plus a notice. | Area text is generic. Kreuzberg is described as "great for partying" for a culture traveller (cosmetic). |
| R5 Vegetarian dining | **Open** | Three invented names, no OSM rows, dining place check unavailable. | Item 4. |
| R6 Day trips (ring query) | **Not observable** | Overpass 502. No day trip in either B. | Items 3 and 5. |
| R7 Intercity margin, Deutschlandticket, lean "free" | **Fixed** | MEDIUM "Within budget before travel between cities … 113 USD left". Local transport USD 72.52 (66.80 × 1.0856). Lean "not priced". Essentials transit-pass row with bahn.de and date. | DE rail rate (H5). |
| R8 AI text claims (visa dates, flights) | **Fixed** | "Book your appointment by 2027-04-02. Apply between 2026-12-14 and 2027-05-30." Flights summary: "estimate price of $559.94 per person based on distance". | None. |
| R9 Non-stop evidence, floor attribution | **Fixed** | No ME option. "Distance-based floor; teaser prices seen on expedia.com, skyscanner.com". | The floor calibration and the hub-endpoint carriers (item 6). |
| R10 Human data | **Open** | Draft badge on LB, no plugs and no emergency numbers. EG requirement absent. | Item 10. |
| Cycle-1 R5 (EG channel from official page) | **Regressed** | `channel_origin: null`, TLS and BLS steps back. | Item 1. |

---

## 4. The lead's specific question: why "Likely channel (not confirmed) VFS Global" for Cairo to Amsterdam

1. **The A7.6 extractor works** (unit tests with the Egypt fixture pass). But it only reads pages that the entry-type research fetched (`hybrid.py:206-233`).
2. **The entry research did run** (the pair is UNKNOWN because `visa_requirements.yaml` has only LB rows), and it returned **NOT_FOUND** (`export.json`).
3. **It searched the wrong sites.** `search_queries` takes `sorted(by_country["NL"])[:2]` = `ind.nl, mfaservices.nl`, plus the EC site, as hard `site:` filters. netherlandsworldwide.nl, where "apply-egypt" lives, was not queried. With those three sites, NOT_FOUND is the expected outcome, and no page was kept, so the extractor had no input.
4. **The resolver then fell back to the search-only VFS candidate** (`visa.vfsglobal.com/egy/en/nld`). That is why the page shows "Likely channel (not confirmed)". The "likely" origin does not filter steps, so TLS and BLS searches return.
5. **Two latent defects would hide the channel even after the site fix:** a warm entry-research cache drops the pages, and a curated requirement stops the research entirely.
6. **What the logs could and could not show.** I could not read logs (docker not allowed; nothing persisted). But the run record plus the deterministic site selection is sufficient. The only uncertainty is *which* results SearXNG returned for the three wrong sites, and that does not change the conclusion. Even the agent log would only have shown `entry_research outcome=EG>NL:NOT_FOUND pairs=1 ms=…` (item 1e).

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Source / method |
|---|---|---|---|
| B1 total USD 1,521.41 = 680.41 + 385 + 280 + 120 + 56; over by 1,021.41; 304% | B1 | **Right** | Arithmetic. `cost_levels.yaml` NL budget: dorm 55, food 35, activities 15, transport 7 |
| B1 insurance USD 76.07; all items USD 1,597.48 | B1 | **Right** (5%; no visa fee because the requirement is UNKNOWN) | Arithmetic |
| B1 lean USD 1,336.41 (680.41 + 385 + 200 + 15 + 56), 267% | B1 | **Arithmetic right.** Lean activities of USD 15 cover one day only (item 2). | Arithmetic |
| "Shortening by one night saves roughly 157 USD" | B1 | **Wrong for this plan**: 100 (hotel room) + 35 + 15 + 7. The plan prices a dorm bed at 55, so the saving is about USD 112. | `budget.py:157-165` |
| Flight "floor" USD 680.41 | B1 | **Not a floor**: 0.09 × 3,287 × 2 × 1.15. It is above A1's USD 330 to 500 and above the observed USD 297 round-trip teaser. | `flight_figure.py`, `flight_research.py:918-938`; A1 (Kayak data, Medium) |
| Egyptian citizens need a Schengen C visa; apply at VFS Global Cairo; form on consular.mfaservices.nl | A1 (and B1 in cycle 1) | **Right** (cycle-1 review fetched the official page on 2026-12-02) | netherlandsworldwide.nl apply-egypt (CYCLE_REVIEW_1 §5) |
| EUR 55 per person per day, EUR 30,000 insurance | A1, B1 | **Right** | ind.nl (CYCLE_REVIEW_1 §5); B1's daily rule cites it |
| Timeline: earliest 12 Oct 2026, book by 29 Jan 2027, submit by 19 Feb 2027, latest 28 Mar 2027 | B1 | **Right by the app's rule** (12 Apr − 45 − 7 = 19 Feb; − 21 = 29 Jan). A1's "submit by about 15 Feb" is consistent. | Arithmetic |
| Keukenhof 18 Mar to 9 May 2027; Flower Parade Sat 17 Apr 2027 | A1 | **Not re-verified by me.** A1 tags them High and Medium from keukenhof.nl and the organiser's site. They must be re-read when curated (item 5). | A1 |
| B2 total USD 2,387.46 = 559.94 + 540 + 540 + 450 + 225 + 72.52; left over 112.54; 95% | B2 | **Right** | Arithmetic |
| Deutschlandticket USD 72.52 = EUR 66.80 × 1.0856 | B2 | **Right** (price verified in A9 from bahn.de; ECB rate dated 2026-12-02) | Arithmetic |
| B2 insurance USD 119.37, all items USD 2,604.53 | B2 | **Right** (2,387.46 × 0.05; + 97.70 + 119.37) | Arithmetic |
| B2 lean USD 1,226.94, 49% | B2 | **Right** | Arithmetic |
| Margin guard fires (USD 112.54 < 578 km × 0.33 = 190.74) | B2 | **Right** | `cost_levels.max_rail_rate_usd_per_km` (NL high 0.33) |
| "Kaiser Wilhelm Restaurant", "Potsdamer Hof", "Biergarten Vegetarier" | B2 (AI) | **Unverified, flagged.** The last name is almost certainly invented. I did not search for them online. | — |
| "beer gardens" means a garden interest | B2 (implied by themes) | **Wrong** | `interest_tags.yaml:14`, `interest_tags.py:117-122` |
| Pergamon reopens 4 Jun 2027; Fête de la Musique Berlin 21 Jun 2027 | A2 | **Right** (confirmed in cycle 2) | smb.museum, berlin.de (CYCLE_REVIEW_2/3) |
| ind.nl is "Not an official site" | B1 (web label) | **Wrong**: Dutch Immigration and Naturalisation Service. The agent marks it GOVERNMENT; the web list lacks it. | `application.yml` vs `official_domains.yaml:24` |

---

## 6. False-positive checks (looked wrong, is not)

- **B1 "Over budget by USD 1,021" is the right verdict.** A1 also says USD 500 is not feasible. Only the size is inflated (item 6).
- **B1's dorm bed at USD 55 a night** is a sourced, deliberately high April planning level (`cost_levels.yaml` comment, Stayokay and Generator floors). It is not an error, and A1's EUR 30 to 50 overlaps.
- **B1 "Visa fee EUR 90 applies only if a visa is required" and no fee in "All items"** are consistent with an UNKNOWN requirement. The defect is the UNKNOWN (item 1), not the budget rule.
- **"Overall confidence: Low"** on both visa tabs is correct while the requirement rows are drafts or absent.
- **B2's city order (Berlin first, return from MUC)** is defensible (Eurowings non-stop into BER). A2's reversed order is a preference for the Fête, not a correction. Item 5 does not invent the event for Munich.
- **B2's Munich hotels "No AI suggestions … use the areas"** is the designed coverage note in area mode.
- **B2 "Within budget before travel between cities"** is the A9.8 guard working, not a hedge.
- **B2's flights summary "estimate price … based on distance"** passes the A9.10 claims check ("estimate" is present). It is clumsy but honest.
- **The OSM_BUSY line in both runs** reflects the real 502 from this machine, not a bug in the notice.

---

## 7. Is a further cycle worthwhile?

**Yes, one focused cycle.**

- **Items 1 and 2** are certain, cheap bugs that make the reference case worse than in cycle 1. They should not ship as they are.
- **Item 3** stops the Overpass outage from also costing the Nominatim checks.
- **Items 4 to 7** close most of the usefulness gap with existing hosts only (SearXNG, per-name Nominatim, official pages, restaurants' own sites) plus one small curated file. One part needs the user's approval: the tourism-board search list (5d).

After that cycle, what remains is mostly data (human requirement rows, event dates, rail fares) and the ceiling of a 4B model writing day plans. More code cycles would then give little, and the effort should move to curation.

## 8. Constraints reminder for implementers

- **Fetch sources and hosts.** Use only official government pages on the allowlist, airline sites, OSM Nominatim and Overpass (the configured hosts, D1 unchanged) and restaurants' or hotels' own sites. No Wikipedia, no Wikivoyage. Review sites, VFS, TLS, BLS and rail operators are link-only. No new network host. The `tourism_boards` list (5d) needs the user's decision.
- **Politeness.** Nominatim is per-name only, 1 per second, within `place_verify_max_nominatim`, and never used to build lists. The outage memo (item 3) reduces requests and adds none.
- **No PII.** Queries carry country, city, diet and interest words only. Logs carry counts and enums only, never place names or traveller data.
- **Contract changes** (additive: `EntryResearchInfo.reason`, an EVENT item kind if not present, the flight range fields) go into `contracts/`, the Pydantic models and the Java records together. Then run both test suites.
- **Curated data** (`centre.eg.nl`, `seasonal_highlights.yaml`) needs a source and `last_checked` per row, plus regenerated CHECKSUMS (fail closed). Requirement rows are human-only.
- **Unchanged:** HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, secrets from env only, and only `web` published, on 127.0.0.1.
