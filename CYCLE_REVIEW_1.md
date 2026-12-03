# Cycle review 1: Cairo to Amsterdam, 12 to 19 April 2027

Brief: 1 adult, Egyptian passport, resident in Egypt. Interests are tulips and nature, no diet limits. Budget is about USD 500 for flights, stay, food, activities and local transport (visa and insurance excluded). Review date 2026-12-02.

- **A** is the reference plan written by a researcher with web access (`scratchpad/cycle1/opus_plan.md`).
- **B** is the TravelAgent output (`scratchpad/cycle1/project_plan.txt`).

A is the yardstick, not the truth. I checked every disputed claim against a source (section 4).

---

## 1. Verdict by dimension

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **A** | Both say a Schengen C visa is needed, the fee is EUR 90 and the window is 6 months to 15 days before travel. A names the channel (VFS Global Cairo) and the form (consular.mfaservices.nl), and a fetch of the official Egypt page confirms both. A also gives the EUR 55/day funds rule and the EUR 30,000 insurance rule (both confirmed on ind.nl) and a submit-by date that leaves room for the 45-day worst case. B found the right official page but still says "application centre is not confirmed". It lists TLS and BLS search links that do not apply, says "No official funds figure was found", and never shows the insurance minimum. |
| Documents | **B (structure), A (content)** | B has a better tool: grouped categories, per-item legal or official reference, a tick list kept in the browser, and VERIFY/draft badges. Its content leaks other countries: "(France: online on the portal…)", france-visas.gouv.fr sources, and lb.diplomatie.gouv.fr (France in **Lebanon**) for an Egyptian applicant going to the Netherlands. A names the NL form and the fingerprint reuse rule and says plainly that the VFS checklist was unreadable. |
| Flights | **A** | A names both nonstop carriers (EgyptAir and Transavia), gives a dated Kayak price history and a realistic April range of USD 330 to 500. B's "from USD 138" comes from generic route-page teaser prices: one is the reverse route (AMS→CAI), one is "next month" (GBP 210). "Seen up to USD 240.14" is false, because USD 274.18 was observed. B also shows three different figures for the same option (206.09 summary, 138–240.14 card, 240.14 budget), misses Transavia, and leaks the internal label "route strategy". |
| Hotels | **A** | A recommends a base that fits the interests (Haarlem: parade finish, bus 850 to Keukenhof, dunes) and dorm options with dated "from" prices plus an honest April adjustment. B gives one AI-named "Hotel De Lijn" (labelled "may not exist") described as "near nature", with no hostel options despite a USD 71/day budget. |
| Itinerary | **A (by far)** | B never mentions Keukenhof, bulb fields or the Flower Parade, even though the trip is a tulip trip in peak week and the parade falls on Sat 17 April. It is Amsterdam-only, has 1 item on several days, repeats Vondelpark three times and the Amstel three times, and includes a non-existent "Oudezijlstraat", the Rijksmuseum "Evening" next to OSM hours of 09:00 to 17:00, and "Sunset at IJsselmeer". A gives a coherent 8-day plan with sourced hours, transit (bus 850, Region Travel Ticket) and nature (Zuid-Kennemerland). |
| Restaurants | **A** | B has one invented "Amsterdam Market Bistros" plus a search link. Its only phrase is "I am vegetarian" (untranslated) for someone who eats everything. A gives named, located, priced picks per day (FEBO, Vleminckx, herring stands, Foodhallen, Keukenhof pavilion prices from the official PDF), with honest confidence tags. |
| Budget | **A** | Both conclude the budget is over. B's figure (USD 2,254) is inflated by a mid-tier hotel default (USD 170/night) despite a budget that implies LOW. It shows "Over budget by USD **-**1,754.14" and "Share of budget used 100%" (really 451%). It gives no realistic-minimum figure. A gives lean (≈USD 805) and comfortable (≈USD 1,140) totals, savings levers and a shorter-trip option. B does better on FX: it cites the ECB rate with a date, where A uses an undated converter. |
| Essentials | **A** | B shows only Google search links for health and safety, and says "Plug adapter for the destination", which is wrong here because Egypt also uses Type C/F at 230 V. A covers plugs, cards versus cash, OVpay, weather, cycling rules, 112 and early bookings. |
| Labelling honesty / UX | **B (labels), with defects** | B labels every item with its provenance (official, reviewed list, draft, OSM-found, AI-suggested), date-stamps sources, keeps ticks local and offers "Delete my data". It also contradicts itself: "Places could not be checked against OpenStreetMap" sits beside items marked "Found on OpenStreetMap", and "Official pages are read again on every request" sits beside every source marked "Not read automatically". It has 11 stacked notices with duplicates, leaks internal ids ("schengen.passport", "route strategy") and has grammar slips ("a Egypt passport"). A's confidence tags are good but hand-made. |

**Overall:** A is far more useful. B is more honest about uncertainty, but several gaps in B are pipeline defects, not missing data.

---

## 2. Ranked enhancements (max 10, most valuable first)

### 1. Budget-aware cost tier and a "realistic minimum": **do-now**
- **Problem:** B costs accommodation at USD 170/night (mid tier) for a USD 500 total budget. Food, activities and transport are also at mid tier, so the headline figure is USD 2,254 and the plan never says what the trip would minimally cost.
- **Evidence:** B shows Accommodation USD 1,190 (7 × 170), Food USD 480 (8 × 60), Activities USD 240 (8 × 30), Transport USD 104. A shows lean dorm EUR 30–50/night, food EUR 14–20/day and a total of about USD 805.
- **Root cause:**
  - `agent/app/services/budget.py` `BudgetCalculator.compute` uses `cl.tier_for(acc.min_stars, acc.max_stars, …)`, which returns `Tier.MID` when no stars are given (`services/cost_levels.py` `tier_for`).
  - Meanwhile `orchestration/tabs.py` `budget_level()` computes **LOW** from the same request and sends it to the LLM. The two disagree.
  - The table has no per-bed figure for solo travellers: `hotel_room_night.budget` is NL 100.
- **Change:**
  - When there is no star or type preference, map `budget_level()` LOW/MID/HIGH to the cost tier, so one function decides for both.
  - Add an additive `hostel_bed_night` level to `data/cost_levels.yaml` (sourced, rounded, regenerate CHECKSUMS). Use it for BUDGET tier when the party is 1 to 2 adults or when the types are hostel-only.
  - When status is OVER, also compute an additive `minimum_estimate` (all categories at BUDGET tier, cheapest flight figure). Add it to `contracts/openapi.yaml`, the Pydantic `BudgetSection` and the Java `BudgetSection` record, and render it as "Realistic minimum for this trip: …".
- **Acceptance test:**
  - For this brief, the tier is BUDGET, the accommodation line uses the bed rate, status is OVER, and `minimum_estimate` is roughly USD 750–1,100.
  - A brief with `min_stars=4` still uses HIGH.
  - A unit test asserts that `tabs.budget_level` and the budget tier agree.
- **Risk:** Table values need curated sourcing, and too-low figures could under-warn. Mitigate by keeping the "rough planning figures" label and adding a tier note to the line description.

### 2. Flight price evidence integrity: **do-now**
- **Problem:** Undated teaser prices, reverse-direction prices and "next month" prices are accepted as April evidence. Range labels are wrong, and three different numbers are shown for one option.
- **Evidence:** B observations include "$138 Flights from Amsterdam (AMS) to Cairo (CAI)", "return fares start from £210" "next month" and "$100 … Skyscanner". It shows "seen up to USD 240.14" although USD 274.18 was seen, a summary of 206.09, and a budget figure of 240.14. A gives a Kayak 12-month average of GBP 381, April high season, and a realistic USD 330–500.
- **Root cause:**
  - `agent/app/tools/flight_research.py` `_page_supports()` returns `mname in low or "from" in low`. Almost every page contains "from", so the month check is a no-op.
  - `_text_mentions_route()` does not check direction.
  - `_price_stats()` returns median and p75 as `price`/`price_high`, and the UI labels p75 "seen up to".
  - `agents/flights.py` `_deterministic_summary()` prints `o.price` (median), while `services/budget.py` `flight_figure()` uses `price_high`.
- **Change:**
  - (a) Require the travel month/year or an explicit date in the snippet or page. Otherwise tag the observation `ROUTE_MINIMUM` (any-date teaser), using an additive enum value in contracts, Pydantic and Java.
  - (b) Reject observations whose title or snippet puts the destination before the origin ("X to Y" order), unless the trip is round-trip with a return context.
  - (c) Reject "next month" or "this week" phrasing when the trip month is more than 45 days away.
  - (d) Never use `ROUTE_MINIMUM` alone as the budget figure. Use `max(dated p75, distance estimate × season factor)`, and say so in the line description.
  - (e) Rename the UI label to "typical upper (75th pct)" and add a true "max seen".
  - (f) Make the summary, highlights and budget read one shared `flight_figure()`.
- **Acceptance test:**
  - Fixture snippets from this run: the AMS→CAI $138 and the "next month" £210 are excluded, $100 becomes `ROUTE_MINIMUM`, and the budget flight line is at least the distance floor.
  - Overview, card and budget show the same figure.
  - Property test: "max seen" ≥ every non-outlier observation.
- **Risk:** Fewer observations means more "no price found". That is acceptable, because honest absence beats a misleading low price. Check that existing flight tests encode the old `"from"` behaviour and update them.

### 3. Budget and visa rendering correctness bugs: **do-now** (small, high trust impact)
- **Problem:** A negative "over by", a capped percentage, "null to 15 days", and a latent wrong `difference`.
- **Evidence:** B shows "Over budget by USD -1,754.14", "Share of budget used 100%" and "Processing time null to 15 days".
- **Root cause:**
  - `web/src/main/resources/templates/plan/budget.html:37-38` prints the signed `b.difference()` under "Over budget by".
  - `web/.../view/Fmt.java` `percent()` caps at 100, and the label uses the same capped value.
  - `templates/plan/visa.html:202-203` concatenates `typicalDaysMin()`, which is null.
  - `agent/app/services/visa_checklist.py` (around line 771) sets `typical_days_min=None, typical_days_max=days` (15) and ignores `days_extended` (45).
  - **Latent bug:** in `services/budget.py` `compute()`, the OVER branch reassigns `diff = (cf[0] - kf[0]) * scale`. That overwrites the budget difference with the flight delta whenever best-value ≠ cheapest, so `difference` becomes wrong.
- **Change:**
  - Print the absolute value when OVER.
  - Add `Fmt.percentUncapped` for the label and keep the cap only for the bar width.
  - Guard null min/max in the template.
  - Set `typical_days_min=days`, `typical_days_max=days_extended`.
  - Rename the local variable to `flight_delta`.
- **Acceptance test:**
  - Java view test: OVER renders "Over budget by USD 1,754.14" and "451%".
  - Visa renders "15 to 45 days".
  - Python test: best-value ≠ cheapest plus OVER keeps `difference == budget_total - total_scope`.
- **Risk:** Low. `visa_lead` in `postprocess.py` uses `typical_days_max + 14`, so its deadline moves earlier. That move is intended; see item 6.

### 4. Ground the itinerary in interests, nearby day trips and dated events: **do-now (a, b), later (c)**
- **Problem:** A tulip and nature trip in peak tulip week produces an Amsterdam-only plan with no Keukenhof or bulb fields, repeated places and thin days.
- **Evidence:** B Days 2–8: Vondelpark ×3, Amstel ×3, a single item on days 4–6, and no flower content. A: Keukenhof, a bulb-field bike ride, the Aalsmeer auction, dunes, the Flower Parade on 17 April (confirmed on bloemencorso-bollenstreek.nl and iamsterdam).
- **Root cause:**
  - `orchestration/tabs.py` `itinerary_plan()`: "free-text interests are never sent". Only `travel_styles` enum tags are sent, so "tulips" is lost.
  - Prompts `itinerary_ai.md` and `itinerary_chunk_ai.md` say "in the listed city" and "a well-known sight … in that city", which forbids day trips.
  - `itinerary_chunk_payload()` passes `earlier_themes` but not earlier places, so places repeat.
  - Nothing supplies date-specific events.
- **Change:**
  - (a) Add `data/interest_tags.yaml`, a closed vocabulary mapping keywords (any language list) to tags (e.g. `flowers_gardens`, `beaches`, `hiking`, `museums`). Map free text locally and send tags only: the prompt-injection and PII posture stays intact.
  - (b) For each stay city, run one Overpass query for candidates within about 40 km matching the tags' OSM selectors (e.g. `leisure=garden`, `boundary=national_park`, `tourism=attraction` with name). Rank by tag completeness and pass up to 8 as `nearby_candidates` facts with distance. Let the prompt use either city sights or these candidates (labelled "day trip", verified by construction). Pass `earlier_places`, and reject repeats in `parse_itinerary_days`, except on arrival and departure days.
  - (c) Later: a dated-events step. Run SearXNG queries "<region> <month> <year> festival/parade", use snippets only, and fetch only pages on official government domains. Label events "found by search, verify date". No review or aggregator fetches.
- **Acceptance test:**
  - This brief (styles NATURE, interest "tulips") yields at least one item whose place comes from the Overpass candidate list outside the city.
  - No place appears more than once on FULL days.
  - Every FULL day has at least 2 items at BALANCED pace.
  - A unit test proves raw interest text never appears in the LLM payload.
- **Risk:**
  - Overpass load and latency: cache per city with the existing TTL and respect the place-verify deadline.
  - Candidate quality from OSM.
  - The keyword map needs maintenance.

### 5. Read the application channel and form from the fetched official page: **do-now**
- **Problem:** B fetched netherlandsworldwide.nl's "apply-egypt" page, but the channel stays "Likely channel (not confirmed)" with TLS and BLS search steps.
- **Evidence:** A, and my fetch of the official page, show "go to the VFS Global application centre in Cairo" and the form at consular.mfaservices.nl.
- **Root cause:**
  - `agent/app/tools/entry_research.py` extracts only the entry type, and its docstring says researched pages "never confirm a channel".
  - `services/visa_centres.py` `resolve_centre()` only knows curated entries (`data/visa_centres.yaml` has LB pairs only) or search-result URL families.
  - `orchestration/hybrid.py` `_centre_search` emits `site:` searches for every provider family.
- **Change:**
  - Add a deterministic extractor over the already-fetched official-government text. It finds provider names (VFS Global, TLScontact, BLS) and the application-form URL on official domains, and keeps the verbatim quote.
  - Add `origin="OFFICIAL_PAGE"` at MEDIUM confidence, rendered as "Named on the official page (checked <date>), verify". Keep `channel_confirmed=False`, so curated confirmation stays distinct.
  - When a channel is named, drop the search steps for the other families.
  - Add an additive enum value or field in contracts, Pydantic and Java.
- **Acceptance test:**
  - Fixture text of the Egypt page yields channel VFS_GLOBAL, origin OFFICIAL_PAGE, a quote that is a substring of the page, and the form link from mfaservices.nl.
  - No TLS or BLS search steps appear.
  - A page that names two providers gives UNKNOWN with both as candidates.
- **Risk:**
  - A wrong extraction if a page lists providers for other countries. Mitigate by requiring the residence country name within ±300 characters of the provider mention.
  - Provider sites are still never fetched.

### 6. Destination-correct visa facts, funds and insurance minimum, and one coherent timeline: **do-now**
- **Problem:** Core Schengen items cite French and Lebanese sources and say "(France: …)". The funds rule is missing, and the insurance minimum is "held as a separate fact" but never shown. There are two conflicting appointment dates, and insurance is due after the appointment-booking date.
- **Evidence:**
  - B: "Book appointment 11 Feb 2027" (60-day margin) versus "14 Mar 2027 Book visa appointment" versus "11 Mar Buy insurance before the visa appointment".
  - B's latest safe date is 28 Mar, although the decision can take 45 days.
  - A: submit by about 15 Feb to cover 45 days, funds EUR 55/day and insurance EUR 30,000. Both rules are confirmed on ind.nl.
- **Root cause:**
  - `data/visa_kb.yaml`: core docs `schengen.form` (detail mentions France) and `schengen.passport_copies`, `civil_status`, `translations` cite `france-visas.gouv.fr`.
  - `data/visa_guidance.yaml` cites `lb.diplomatie.gouv.fr`.
  - There is no fact type for per-destination daily funds.
  - `schengen.insurance_min` is a draft (null `last_checked`) and is not rendered.
  - Deadlines come from two code paths: `visa_checklist.py` (`APPOINTMENT_MARGIN_DAYS=60`) and `orchestration/postprocess.py` `visa_lead()` (`typical_days_max + 14`).
- **Change:**
  - (a) A loader rule in `services/visa_checklist.py` drops or replaces any source whose country-specific official domain ≠ destination for items in the core rule set. Cite EC or EUR-Lex instead and move France wording into `fr.form`.
  - (b) Add a generic `funds_daily` fact schema (amount, currency, per person per day, source, last_checked) per destination. The funds check renders it, or keeps today's honest fallback when it is absent. Curating it is a data task, not code.
  - (c) Render draft facts such as `insurance_min` with the VERIFY badge instead of hiding them.
  - (d) Use one deadline function: `submit_by = start − days_extended − 7`, `book_by = submit_by − APPOINTMENT_LEAD_DAYS` (config, default 21), and `insurance_by = book_by`. `visa_lead()` and the timeline both read it.
- **Acceptance test:**
  - For an NL trip, no france-visas or lb.diplomatie URL appears unless the destination is FR.
  - The timeline has exactly one appointment item and the insurance date ≤ the appointment date.
  - For this brief, submit_by is 2027-02-19 (45 + 7 days before 12 Apr) and book_by is about 2027-01-29.
  - The insurance minimum is visible with VERIFY.
- **Risk:** Earlier deadlines may alarm users with short lead times. Keep the existing "latest legal date" line separate from the "recommended" line.

### 7. Grounded restaurant and hotel candidates from OSM: **later**; phrase fix **do-now**
- **Problem:** The names come from a 4B model and are generic or invented.
- **Evidence:** B has "Amsterdam Market Bistros" and "Hotel De Lijn", both "may not exist". Its only phrase is "I am vegetarian" for a no-restriction diet, untranslated. A has named, located, priced options.
- **Root cause:**
  - The hybrid tabs (`orchestration/tabs.py` `dining_plan`/`validate_dining`, the hotels tab) ask the LLM to name places, and verification comes afterwards (`orchestration/enrich.py`, `tools/place_verify.py`).
  - The prompt example in `agents/prompts/dining_ai.md:13` is copied verbatim, and the validator accepts phrase == translation.
- **Change:**
  - Discover candidates first with Overpass:
    - Dining: `amenity=restaurant|fast_food|cafe|marketplace` near each day's anchor places, with `cuisine`, `diet:*` and `website` tags.
    - Stays: `tourism=hostel|hotel|guest_house` at the stay city or base, filtered by budget level (LOW → hostel and guest_house first).
  - The LLM only selects and describes from the numbered list, and the existing `restaurant_research` (own-site menus) runs on those.
  - Do now: remove the diet example from the prompt. Drop phrases where phrase == translation or where they reference a diet not in the user's tags, and skip diet phrases when the diet list is empty.
- **Acceptance test:**
  - Every dining or hotel item has an OSM id, so none is labelled "may not exist" when Overpass succeeds.
  - A LOW budget yields at least one hostel.
  - The no-diet brief has no "vegetarian" phrase.
- **Risk:** OSM coverage is uneven outside Europe, so keep the AI-named fallback with its labels. Respect the Nominatim and Overpass usage policy: user agent, rate limits, caching.

### 8. Label and notice hygiene: **do-now**
- **Problem:** Contradictory or duplicated notices and internal identifiers in user text.
- **Evidence:**
  - The global "Places could not be checked against OpenStreetMap" notice appears while itinerary items show "Found on OpenStreetMap".
  - "Official pages are read again on every request" appears above 8× "Not read automatically (link only)".
  - "route strategy", "Prepare the schengen.passport first", "Holders of a Egypt passport".
  - The VFS link shows as "did not respond" in one block and Official in another.
  - 11 notices, some repeated in three places.
- **Root cause:**
  - `orchestration/enrich.py` sets `_place_unavailable` globally when **any** section's checks were all UNCHECKED.
  - `templates/plan/visa.html:293` has static copy.
  - `agents/flights.py` `_deterministic_summary` and `orchestration/fallbacks.py` use `or "route strategy"`.
  - `orchestration/visa_explain.py` sends `[id, name, status]` and does not scrub ids from `summary`.
  - `services/visa_checklist.py:1061` uses the article "a" unconditionally.
- **Change:**
  - Scope the OSM warning per section ("for food ideas") and only when none of that section's places were checked.
  - Make the visa.html copy conditional on whether any source was read live.
  - Replace "route strategy" with "carrier not stated".
  - Replace any sent doc id in the explanation with its name, or reject the text.
  - Choose a/an from the first letter.
  - Group notices by tab and de-duplicate by code.
- **Acceptance test:**
  - Snapshot test of this plan: no "route strategy", no `\b[a-z]+\.[a-z_]+\b` doc ids in AI text, and no OSM-unavailable notice when any itinerary place is OSM-found.
  - Each notice code appears once per tab.
- **Risk:** Low.

### 9. Country essentials facts and a home-versus-destination comparison: **later**
- **Problem:** The essentials are generic search links, and the advice is wrong for this pair.
- **Evidence:** B shows "Plug adapter for the destination" and Google links for health and safety. A shows Type C/F at 230 V (same as Egypt, no adapter), the euro, card-heavy payments, contactless transit, weather and 112.
- **Root cause:**
  - `agents/essentials.py` (40 lines) and `orchestration/fallbacks.py` `deterministic_checklist` have no country facts.
  - The packing list always adds an adapter.
- **Change:**
  - Add a curated, sourced `data/country_facts.yaml`: plug types, voltage, currency, emergency number, driving side, and the official advisory and health URL per country. Pin it in CHECKSUMS.
  - Compare the origin's and destination's plug types to decide whether to show the adapter line.
  - Link the official advisory of the traveller's residence country, not a Google search.
- **Acceptance test:**
  - EG→NL: no adapter line, emergency 112, currency EUR.
  - EG→GB: adapter line Type G.
- **Risk:** Curation effort and staleness. Use a `last_checked` per row, with the same fail-closed checksum as the other tables.

### 10. Missing carrier coverage and the entry-type table in the image: **do-now** (ops and data)
- **Problem:** Transavia is absent from flights, and the entry-type table is not installed.
- **Evidence:** B notices "Our offline entry-type table is not installed, so we searched…", and its flights show only MS and AF. A says Transavia (HV) flies the route nonstop, which I confirmed via news.transavia.com and aeroroutes.
- **Root cause:**
  - `agent/app/data/airlines.yaml` has only `TO` (Transavia France), not `HV` Transavia (transavia.com), so carrier extraction and the official link cannot name it.
  - The passport-index dataset is missing from the built image or volume (`services/passport_index.py` W_UNAVAILABLE path).
- **Change:**
  - Audit `airlines.yaml` for missing major low-cost carriers (HV, U2, FR, W6, PC, J9, G9 …) with official domains, and regenerate CHECKSUMS.
  - Make `make up` or the Docker build fail loudly, or log a startup health warning, when the entry table is absent.
- **Acceptance test:**
  - An extraction fixture mentioning "Transavia" maps to HV with transavia.com.
  - `/health` reports `entry_table: ok`.
- **Risk:** Low. Domain accuracy must be verified per carrier.

---

## 3. What B does better than A (must be preserved)

1. **Provenance on every item**: official, reviewed list, draft awaiting review, found on OSM, confirmed by source page, AI-suggested. A's tags are manual. Keep this taxonomy, and make sure items 4 and 7 put candidates through it rather than around it.
2. **Official-source links with checked dates** and "Not an official site" badges on commercial links. Applications are steered to official portals and authorised providers only.
3. **A document checklist as a tool**: categories, legal references (EUR-Lex articles), a local-only tick list, and draft versus reviewed separation.
4. **Raw price evidence shown**: each observation with host, timestamp and outlier flag. That transparency made the teaser-price defect easy to spot. Keep it after item 2.
5. **FX from a dated, citable source** (ECB via Frankfurter, 2026-12-01) instead of an undated converter.
6. **Privacy and safety**: "Delete my data", ticks never sent, no passport numbers, no free-text interests sent to the LLM. Item 4 keeps this by sending tags, not text.
7. **Deterministic rule-based fallbacks**: the plan still renders when the LLM times out, and it is labelled as such.
8. **Correct core visa numbers**: EUR 90, 6 months / 15 days, 15 days decision up to 45 days, and passport valid 3 months after exit.
9. **An honest OVER status** with a funds-consistency reminder ("declared means should cover the trip").

---

## 4. Claims checked: who is right

| Claim | In | Verdict | Source |
|---|---|---|---|
| Egyptian residents apply at VFS Global Cairo; form at consular.mfaservices.nl | A | **A right**. B's "not confirmed" is too cautious given the page it fetched. | netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt (fetched 2026-12-02) |
| "No official funds figure was found" | B | **B wrong**: EUR 55 per person per day | ind.nl/en/short-stay/short-stay-holiday-or-business-visa |
| Insurance minimum EUR 30,000 | A (B hides it) | **A right** | same IND page; Visa Code Art. 15 |
| Flower Parade on Sat 17 Apr 2027, Noordwijk to Haarlem; illuminated parade 16 Apr | A | **A right**. The organiser marks the times provisional. | bloemencorso-bollenstreek.nl (2027: 14–18 April); iamsterdam listing |
| Keukenhof 18 Mar – 9 May 2027 | A | **Right** | keukenhof.nl FAQ |
| Keukenhof adult EUR 21 online / EUR 27 at the gate | A | **Unconfirmed**. 2027 prices are not published; third parties show EUR 21.50–25 for 2026. A's own tag should be Medium/Low, not High. | keukenhof.nl; amsterdamtips |
| Dutch accommodation VAT 21% from 1 Jan 2026 | A | **Right** | belastingdienst.nl "btw-tarief logies" |
| Amsterdam tourist tax 12.5% → 16% in 2027 | A | **Right** (council vote 12 Nov 2026) | nltimes.nl 2026-11-12; KHN |
| Transavia flies CAI–AMS nonstop, launched winter 2025/26, Mon/Wed/Sat | A | **Route right; days uncertain**. One aggregator shows Mon/Wed/Fri. | news.transavia.com; aeroroutes |
| "About 14 nonstops a week" | A | **Doubtful**. Another aggregator says 9 combined (MS+HV). Treat as Low. | directflights.com |
| Plug: Egypt uses C/F, no adapter needed | A | **A right**. B's "Plug adapter for the destination" is unnecessary here. | general reference (both countries Type C/F, 230 V) |
| "Cheapest from USD 138, seen up to USD 240.14" | B | **B wrong**. USD 138 is the AMS→CAI page; USD 274.18 was observed (above 240.14); the prices are undated teasers. | B's own price-source list |
| Overview "around 206.09 USD", card 138–240.14, budget 240.14 | B | **Inconsistent** (median versus p75) | `tools/flight_research.py` `_price_stats` |
| "Processing time null to 15 days" | B | **Wrong**: 15 to 45 days | EC page; B's own note |
| "Over budget by USD -1,754.14", "Share 100%" | B | **Display bugs** (the share is 451%) | `budget.html`, `Fmt.percent` |
| Most comfortable MS "est. 4h 35m" | B | **Slightly off**. That is the southbound or great-circle figure; northbound is about 5h05 (A, Kayak). It is labelled "est.", so a minor issue. | flightconnections / Kayak |
| France and Lebanon sources (france-visas.gouv.fr, lb.diplomatie.gouv.fr) for an NL visa from Egypt | B | **Wrong jurisdiction** for these items | `data/visa_kb.yaml`, `data/visa_guidance.yaml` |
| "Oudezijlstraat" | B | **Does not exist** (likely Oudezijds Voorburgwal). Labelled AI-suggested, so it is honest but useless. | — |
| Rijksmuseum as an "Evening" visit | B | **Conflicts with its own** OSM hours of 09:00 to 17:00 | B's own output |
| Phrase "I am vegetarian" | B | **Irrelevant** (no diet) and untranslated | `dining_ai.md` example |
| EUR/USD 1.13 (A) versus 1.0907 (B) | both | **Not settled here**. B's ECB-dated source is more citable than A's undated converter. | — |

---

## 5. Constraints reminder for implementers

- **Fetch sources**: only official government pages, airline official sites, OpenStreetMap Nominatim and Overpass, restaurants' own sites, and press found by search. **No Wikipedia or Wikivoyage.** Review sites (Tripadvisor, Yelp, Google Maps, TheFork) are deep links only and never fetched. VFS, TLS and BLS stay link-only unless `VISA_PROVIDER_FETCH` says otherwise. The item 4c events step uses snippets only, and fetches only official government domains.
- **No bot-detection bypass**: robots fail-closed, `PoliteFetcher` spacing and breaker, honest user agent, Nominatim/Overpass rate limits and caching.
- **No PII in queries or logs**: queries use city, country, IATA codes and month only. Interests go out as closed-vocabulary tags. Logs carry ISO codes, counts and outcomes.
- **Additive contract changes** (`minimum_estimate`, `ROUTE_MINIMUM`, `OFFICIAL_PAGE` origin, `nearby_candidates`) go into `contracts/openapi.yaml` and the example JSON, the Pydantic models in `agent/app/models`, and the Java records in `web/.../contract` together. Then run both suites (`make test-py`, `make test-java`).
- **Curated data** (`cost_levels.yaml`, `visa_kb.yaml`, `airlines.yaml`, the new `interest_tags.yaml` and `country_facts.yaml`) needs a source and `last_checked` per row and a regenerated `CHECKSUMS` (fail-closed). No hard-coded country facts in code.
- **Unchanged**: secrets from env only, the HMAC between web and agent, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance checks and output sanitisation in web, and only `web` published, on 127.0.0.1.
