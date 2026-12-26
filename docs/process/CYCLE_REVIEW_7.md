# Cycle review 7: Cairo to Crete (Rethymno), mixed-nationality party (after cycle 6 / A12, before A13)

Reviewed on 2026-12-03. One brief:

- **Case C, EG→GR (Crete):** 2 adults aged 29. Traveller A holds an Egyptian passport and Traveller B a US passport. Cairo to Crete, 17 days, 20 Oct to 5 Nov. The original trip was in 2026, which is now past, so the project ran with **2027** dates. They stay free with a friend in Rethymno old town. Public transit and walking only. Party diet: vegetarian. Interests: local food and coffee, hiking, live music, history. Budget: USD 3,400 total for food, activities and local transport (about USD 100 per person per day). Flights and accommodation are outside the budget.
- **Parts of the original brief the form cannot hold:** skip 20, 24 and 29 Oct (already planned); arrival in Heraklion at 14:20 and departure at 18:25; one vegetarian and one omnivore; a budget per person; a mix of early and late days; Morning, Afternoon and Evening blocks; a "why it fits" note for each item; 2 or 3 food picks a day; a logistics tip only when it is useful.

Sources (P = the cycle-7 scratchpad):

- **R1** is `P/cycle7/crete_plan_1_gemini.md` and **R2** is `P/cycle7/crete_plan_2.md`. Both are digests of earlier AI-chat plans and are **unverified**. R2 includes a note on its own errors.
- **C** is `P/cycle7/crete_project_output.txt`, a text dump of the plan page.

Method: I traced every finding in C to code and data on `main` (`e412274`). I checked the disputed facts with web search; section 5 says which ones I could not verify. No code was changed and no container was run. "Certain" means I read the code path that produces the output. "Likely" means the code makes it very probable, but proof needs the agent log, and no log or export.json was saved for this run.

**Short answer:**

- **For this party, C is the weakest plan of all the review cases so far.** It is honest about almost everything it does not know. It is wrong in four places that matter:
  1. **The visa tab treats the US citizen like the Egyptian.** Both get "Not confirmed" and "Ask the Greece (GR) embassy in Egypt", and both get the 16-item Schengen C checklist and the appointment timeline. A US passport holder is visa-exempt for short stays in Schengen. The cause is data, not reasoning: `visa_requirements.yaml` has no EG or US row for Schengen, and there is no Greece centre row (item 1).
  2. **The budget says "USD 2,074 left, 39% used".** The real cause is a code defect: the cost tier counts a hotel share although accommodation is outside the budget. The tier therefore drops to BUDGET, which prices food at USD 25 per person per day for a party that planned USD 100 (item 2).
  3. **The Flights tab is empty ("CAI to", 0 searches).** Rethymno has no airport, and the code only matches an airport by exact city name (item 3).
  4. **The AI overview calls the budget the cost:** "total estimated costs at $3400". The estimate is USD 1,326. This is the same number-role defect as review 6 item 2, now on the budget figures (item 4).
- **Itinerary, food and day trips are effectively empty.** There are 17 identical "Things to do in Rethymno" days, and the three skip days are filled. Food is one invented chain name ("Olive Garden Rethymno", correctly flagged) plus a search link. R1 and R2 are far richer. Their facts are unverified, but their structure is right: front-load the gorges, use the 28 Oct holiday, plan buffer days and give KTEL tips.
- **The missing form fields matter more here than in any earlier case.** Five of the brief's constraints cannot be entered. Two of them (**stay already arranged** and **skip days**) change budget, hotels, visa and itinerary, so they must be **fields**. The others are derived defaults or one A13 question (section 4).
- **Verdict:** fix items 1 to 4 before A13 Part 2 (about one engineer-day of code, plus two human data rows). Item 2 is a **prerequisite** for A13's `BUDGET_SCOPE` gap: with the bug, that gap fires for this request, and once the bug is fixed it correctly stays silent. Then add the two fields to A13's contract 1.9 instead of a separate bump (item 5).

---

## 1. Verdict by dimension (R1 / R2 vs C)

| Dimension | Better | Why (evidence) |
|---|---|---|
| Visa / entry | **C on caution, but wrong for Traveller B** | C: "Not confirmed" for both, "Ask the Greece (GR) embassy in Egypt" for **both**, and the 16-item Schengen C checklist ×2, with appointment dates "For: Traveller A, Traveller B". The VFS Greece Egypt page is found but listed as an unconfirmed candidate. The dates are right for the Egyptian: earliest 20 Apr 2027, book by 8 Aug 2027, submit by 29 Aug 2027 (45 + 7 days), latest 5 Oct 2027. Neither reference covers entry, so neither notices that the US citizen needs no visa, or that ETIAS may apply by Oct 2027 (section 5). |
| Flights | **None (C broken)** | "CAI to · … Checked 0 searches and 0 pages". The destination is empty because Rethymno is not an airport city (item 3). The brief's flights were already booked (HER 14:20 / 18:25), so the right output is "flights outside the plan, arrival HER". |
| Stay / hotels | **R1/R2** | The stay is free with a friend. C still suggests "Old Town" and "Kamari Beach", which is almost certainly on Santorini and is flagged "may not exist". It also prices accommodation at USD 960 in "All items" and builds insurance on top of it. The form has no way to say "already arranged" (item 5). |
| Itinerary | **R1/R2 (by far)** | C has 17 rule-based days, each with only "Things to do" plus "Parks and viewpoints". The reason is "the AI text failed our checks". The skip days 20, 24 and 29 Oct are filled. Day 1 shows a "Morning" item although the party arrives at 14:20. None of the 4 interests appear (item 6). R1 front-loads gorges and southern-coast bus trips before the winter timetable and uses Ohi Day. R2 adds buffer days and a rain swap, but it fills skip day 24 Oct. |
| Day trips / transit | **R1/R2** | C shows none: Overpass is down, and the GR cost table has no `day_trip_transport_pp`. R1/R2 give KTEL lines, last buses and seasonal cuts (unverified). C's local transport is USD 4 per person per day, which is too low for a party relying on buses for day trips (item 2, H-tasks). |
| Food | **R1/R2** | C: "Olive Garden Rethymno" (AI, not found on OSM; a US chain name) plus one search link. The web vegetarian rows found none that OSM could confirm. R1 names about 45 places (unverified). R2 gives the useful vegetarian tip "horis kreas" and staples (dakos, fava, horta, gemista). C has no omnivore/vegetarian split. |
| Budget | **C arithmetic, wrong level** | 850 + 340 + 136 = 1,326. 3,400 − 1,326 = 2,074. That is 39%. All items: 1,326 + 960 + 114.30 = 2,400.30. The sums are right, but the **tier is wrong** (item 2), so the verdict "Under, 39%" misleads. R2's free-entry-day budgeting is the better idea. |
| Seasonal / events | **R2** | C has no GR row in `seasonal_highlights.yaml`. R2 has Ohi Day free entry, the raki kazani season and the panigyri for Agios Dimitrios. R1 has Ohi Day and the timetable thinning. |
| Rhythm / format | **R1** | R1 sets a pace per day (early, night or balanced), uses M/A/E blocks and gives logistics tips only where useful. C's blocks are fixed (Morning, or Morning plus Afternoon) and its tips are generic ("Visit during daytime for best ambiance"). |
| Honesty / labels | **C** | Every unverified item is labelled, and the AI itinerary failure has a reason. The only places where C **misstates** something are the overview's budget sentence (item 4) and, by implication, the US traveller's visa tab (item 1). |

**Overall:** C is honest but nearly empty for an island trip from a home base. The deterministic layer that worked for EG→NL and LB→DE breaks here on three assumptions that did not hold: every stay city has an airport, every party has one entry rule, and a party pays for accommodation. All three can be fixed. The content gap (day trips, food, events) is Overpass, the model and GR data, as in review 6.

---

## 2. Ranked enhancements (max 10; by harm to this party, code-fixable marked)

### 1. Mixed-nationality party: the US citizen gets the Egyptian's visa path. **do-now (data H0 + new H9; small code)**

- **Problem:** Traveller B (US) is shown "Not confirmed", "Ask the Greece (GR) embassy in Egypt", "Based on … your residence in Egypt", the 16 Schengen C items, the VFS candidate and "Book appointment 8 Aug 2027 … For: Traveller A, Traveller B". A US citizen is in Annex II of Regulation (EU) 2018/1806, so she needs no visa for 90 days in any 180. The page pushes her toward a VFS appointment she cannot use (or should not use). Traveller A (EG) is correctly told a visa may be needed, but the page also says "Not confirmed".
- **Evidence:**
  - `agent/app/data/visa_requirements.yaml` holds only `req.lb.schengen`, `req.lb.gb`, `req.lb.us` and `req.lb.ca`. **There is no `req.eg.schengen`** (review 6's H0 was never added as a row; EG→NL worked only because live research found the rule) **and no US row at all**. The header says "A pair that is not listed means UNKNOWN".
  - `visa_centres.yaml` has `centre.eg.nl` but **no `centre.eg.gr`**.
  - `visa_hints.yaml` has no GR portal.
  - The passport-index dataset is not shipped.
  - The live check reports "page did not state the rule".
  - Nothing in `agent/app` mentions ETIAS.
- **Root cause (certain):**
  - (a) Data gap.
  - (b) `PlanRequest.residence` is one value for the whole party (`models/request.py:215`), so every UNKNOWN traveller gets the residence-country advice.
  - (c) The timeline and checklist list every UNKNOWN traveller, which is correct as fail-safe behaviour, but it makes (a) visible to both.
- **Change:**
  - **Data (human, sourced, `last_checked`, `checked_by`, CHECKSUMS):**
    - **H0** `req.eg.schengen` (Annex I, VISA_REQUIRED, Schengen C).
    - **H9 (new)** `req.us.schengen` (Annex II, VISA_FREE, 90/180), with a note row for **ETIAS**. Its status must come from the official europa.eu ETIAS page. Press reports say the Q4-2026 start was withdrawn in July 2026 and 2027 is likely, so the row must say "check before travel", never "not needed".
    - **H10** `centre.eg.gr` from the Greek embassy in Cairo page on mfa.gr. VFS's Greece/Egypt one-pager exists (`vfsglobal.com/one-pager/greece/egypt/english/`), but it is a provider page and stays link-only.
    - A GR entry in `visa_hints.countries` with the official portal.
  - **Code (small):** in the "Ask the … embassy in …" text, when the traveller's nationality differs from `residence.country`, add "(if you live elsewhere, ask in your country of residence)". This is fixed text. No contract change.
- **Acceptance test:**
  - KB fixture with `req.us.schengen`: a party of EG plus US to GR gives Traveller B VISA_FREE, no Schengen C checklist and **no** timeline row naming Traveller B. Traveller A stays VISA_REQUIRED or Draft.
  - `test_unknown_foreign_national_advice_text`.
  - `make check-visa-kb` passes.
- **Risk:** low. The rows stay "Draft, verify" until a person confirms them, as for LB.

### 2. The cost tier counts a hotel share even when accommodation is outside the budget. **do-now (certain, one function)**

- **Problem:** "Left over USD 2,074 · Under · 39%". Food is USD 850, which is 25 × 2 × 17 (BUDGET level). Activities are 340 (10 × 2 × 17) and transport 136 (4 × 2 × 17). The party asked for about USD 100 per person per day. The plan prices a backpacker day and then reports a large surplus.
- **Root cause (certain):** `services/budget_tier.mid_daily_ground_usd` always adds `hotel_room_night * rooms / n` (`budget_tier.py:66-79`). `_derive` removes flights from the ground budget only when FLIGHTS is in `covers`, but it never removes the hotel share when ACCOMMODATION is not in `covers`. GR MID per person-night = 110/2 + 45 + 22 + 8 = 130. Ground = 3,400 / 2 / 16 = 106.25. The ratio is 0.82, below 1.0, so the tier is BUDGET. Without the hotel share, MID = 75 and the ratio is 1.42, so the tier is MID.
- **Change:** in `mid_daily_ground_usd`, add the hotel share only when `BudgetItem.ACCOMMODATION in req.budget.covers`. Apply the same rule in A13's `gap_facts.mid_ground_usd_pppn`, which calls this function.
- **Acceptance test:**
  - `test_tier_ignores_hotel_when_not_covered`: this request gives `TierReason.BUDGET_LEVEL` and MID. Food = 45 × 2 × 17 = 1,530, activities = 748, transport = 272, so in scope = 2,550 (75%).
  - The existing EG→NL and LB→DE snapshots are unchanged, because accommodation is covered there.
  - A13 `test_budget_scope_fires_only_when_tiers_differ` gains a case without ACCOMMODATION in covers.
- **Risk:** none for covered-accommodation plans. **It must land before A13 `BUDGET_SCOPE`**: with the bug, this request gives r_total 0.82 and r_pp 1.63, so the gap fires and asks a pointless question. After the fix, r_total is 1.42 and r_pp 2.83, so it stays silent.

### 3. A stay city without an airport gives an empty Flights tab. **do-now (certain; data plus fail-loud)**

- **Problem:** "CAI to · 20 Oct 2027 … Checked 0 searches and 0 pages", "Google Flights" with an empty destination, and the overview says "no route is specified". Every island or small-town base (Rethymno, Hallstatt, Cinque Terre) hits this.
- **Root cause (certain):** `agents/flights.py:_airport_for_city` and `services/flight_data.city_airport` match `airports.csv` by **exact folded city name**. `airports.csv` has HER but neither CHQ nor any Rethymno mapping. `city_coords` also reads `airports.csv`, so there is no distance fallback either.
- **Change:**
  - (a) Data: add CHQ (Chania) to `airports.csv`. Add `nearest_airports: {Rethymno: [CHQ, HER]}` under GR in `country_facts.yaml`, next to the existing `city_aliases` (ordered list, distances from the airports' own coordinates).
  - (b) `_with_airports` uses that map when the exact match fails.
  - (c) When still none: a fixed INFO warning "No airport is known for {city}; flights were not searched", and the overview and highlights rule says the same thing instead of the LLM's guess.
  - No new host, no contract change.
- **Acceptance test:**
  - Rethymno gives `arrival_airport_iata == "CHQ"`, and the deep links contain `CAI` and `CHQ`.
  - An unknown village gives the INFO warning and no "CAI to" link with an empty destination (assert that no link has an empty destination).
- **Risk:** the choice of airport (CHQ vs HER) matters. The map is ordered, and the Flights tab can show both as "also compare".

### 4. The AI overview calls the budget the estimated cost. **do-now (certain, small; same family as A12.2)**

- **Problem:** "Budget is under by $2074, with total estimated costs at $3400". The highlight says "total estimated cost is $3400". The estimate is USD 1,326, and 3,400 is the budget.
- **Root cause (certain):** `synthesizer.py:301-306` sends `total_in_scope`, `budget_total` and `difference` to SYNTH. `numbers_grounded` (`:92`) checks only that a number occurs somewhere in the facts. A12.2's `low_end_alone` handles only flight `price_low`.
- **Change:** do not send the three budget amounts to SYNTH. Send `status` only, and let `fallbacks.deterministic_highlights` render the budget line from fixed text. The overview can say "within budget" or "over budget", but never a figure. This is the stricter variant of review 6 item 2's suggestion and needs no new validator.
- **Acceptance test:** `test_overview_budget_has_no_amounts`: the facts contain no budget money. A reply that invents "$3400" is rejected (`UNGROUNDED_NUMBER`). The deterministic highlight shows "Estimated USD 1,326 of USD 3,400".
- **Risk:** none.

### 5. Two inputs that change several tabs cannot be entered: "stay already arranged" and "skip days". **do-now with A13 contract 1.9 (fields; see section 4)**

- **Problem:**
  - The free stay produces the hotels tab, USD 960 accommodation and insurance on it, and "Proof of accommodation: hotel reservation" in the visa tab. For an Egyptian applicant the right item is the host's invitation or proof of hosting, and the consulate decides the form.
  - The skip days produce 3 filled days, and the itinerary LLM spends tokens on them.
- **Root cause (certain):** no field. `AccommodationPrefs` and `Dates` have nothing for either (`models/request.py:79-86`, `167-172`).
- **Change (contract 1.9, additive; `contracts/openapi.yaml`, `agent/app/models/request.py`, `web/.../contract/PlanRequest.java`, `wizard.html`, both suites):**
  - `preferences.accommodation.arranged: bool = false`. When true:
    - The hotels tab shows one fixed line, "You told us your stay is arranged".
    - The accommodation budget is 0 and is marked "arranged" in "All items".
    - The insurance base excludes it.
    - The tier uses no hotel share (item 2 covers the case where it is merely outside the budget).
    - The visa "Proof of accommodation" item shows the host-invitation variant text that already exists in its description.
    - No address, no host name: privacy.
  - `dates.skip_dates: list[date]` (max 10, each within the trip, validated). A skipped day gets one fixed item, "Already planned by you", no LLM chunk, no seasonal placement and no activities cost. The food, transport and activities budget for that day is kept (they still eat).
  - `extra="forbid"` on `_Req` means the **agent must deploy before web**. That is the opposite of A13.P2.8's order for the status enum, so write it down.
- **Acceptance test:**
  - A request with `arranged=true` gives no hotel area rows, accommodation USD 0 and insurance 5% of the in-scope items only.
  - `skip_dates=[2027-10-20, 2027-10-24, 2027-10-29]` gives exactly those 3 days with the fixed item and 14 LLM-eligible days.
  - Contract parity tests (`test_contract_19.py`, `ContractExamplesTest`).
- **Risk:** low. Both default to today's behaviour.

### 6. The rule-based itinerary ignores interests, arrival and departure times, and the trip shape. **do-now (certain, small; no contract)**

- **Problem:** 17 identical days. Day 1 shows "Morning" for a 14:20 arrival. Hiking, live music, history and coffee are absent although `interest_tags.yaml` maps them to tags.
- **Root cause (certain):** `orchestration/fallbacks.rule_day` (`:301-315`) builds only "Things to do in {city}" and "Parks and viewpoints". The first item has no `time_of_day`, so it renders as Morning.
- **Change:**
  - (a) On full days, rotate one search link per **matched interest tag** ("hiking trails near Rethymno", "live music Rethymno", "museums Rethymno", "coffee Rethymno") from a fixed query per tag in `interest_tags.yaml`. These are search links only, no names.
  - (b) Arrival and departure days get the fixed blocks "After arrival" and "Before you leave" (an existing `TimeOfDay` or a label in the web; no new enum if the web maps `kind`).
  - (c) After 7 or more full days in one city, mark every 7th day "Buffer day (weather or rest)". This reproduces R2's swap day without inventing facts.
- **Acceptance test:** this request gives at least 4 distinct titles over days 2 to 16, no "Morning" item on day 1, and one buffer day per week.
- **Risk:** none. All of it is labelled rule-based.

### 7. Crete-specific data that can be sourced: seasons, holidays, free-entry days, KTEL. **later (human data H11, fetched official pages only)**

These are the references' best ideas that the project can reproduce **without inventing facts**, using the existing `seasonal_highlights.yaml` schema (A10.6) and the `rail_operators` pattern:

| Idea (from) | Sourceable? | How |
|---|---|---|
| Ohi Day 28 Oct, national holiday (R1, R2) | **Yes** | EVENT row `gr.ohi_day`, date fixed by law. Official source: a gov.gr holiday page (to be read). It also drives a fixed tip: "public holiday: reduced buses, shops shut". |
| Free entry to state sites on 28 Oct and on the first Sunday from Nov to Mar (R2) | **Yes, if culture.gov.gr states it** | Search results agree, but only third-party pages were read. Read the Ministry of Culture page first. **In 2027 the first Sunday of November is 7 Nov, after departure; 1 Nov 2027 is a Monday.** So only 28 Oct (Thu) applies, and R2's "free on 1 Nov" is true only for 2026. This needs a new `weekday_rule: first_sunday` field or a precomputed `dates` list per year. |
| Samaria Gorge season (R1, R2) | **Yes** | The park site samaria.gr states "1st May until 31st October each year", with closures on rainy days. ANCHOR row with `date_to: 10-31`. The 2026 season opened late (19 May), so the note must say "dates vary; closed in rain". The itinerary rule puts it in the first week. |
| KTEL winter timetable thinning (R1) | **Partly** | KTEL Heraklion-Lasithi published a winter express-route notice. Plakias pages show fewer winter runs. Add `bus_operators` GR rows (e-ktel.com, ktelherlas.gr) as **links only**, plus the fixed tip "intercity buses switch to winter timetables in autumn; check the operator's page the day before". No times. |
| Raki kazani season, panigyri (R2) | **No (not dated)** | No official page gives dates or villages. At most a seasonal note with a Region of Crete tourism source; never a dated item. |
| Restaurant names (R1, about 45) | **No** | Unverified, and many are probably wrong. They come only through Overpass `diet:*` or a human-curated list. |
| Logistics tip only when useful (R1) | **Yes (rules)** | Fire fixed tips from conditions: a holiday on the date, a day trip by bus, a gorge (one-way: return by ferry or bus), the last full day before an evening flight. Replace the generic "Visit during daytime for best ambiance". |

- **Acceptance test:** each row carries `official_url`, `last_checked` and `checked_by`, and CHECKSUMS is regenerated. This request then places Ohi Day on Day 9 (28 Oct 2027) with "free entry at state sites (as stated by …)", and Samaria only on days up to 31 Oct.
- **Risk:** stale dates. Keep A10.6's rule: a row is removed, never edited from memory.

### 8. A13 Part 2 gap list: adjust it to what this case shows. **plan change (do with A13.P2)**

- `BUDGET_SCOPE` depends on item 2 (see there).
- **Add `STAY_ARRANGED`** as a gap, the fallback for when the field is unset. It fires when HOTELS is in sections, ACCOMMODATION is not in `covers` and `arranged` is false. Choices: `arranged` or `need_stay`. Default: `need_stay` (today's behaviour). It provably changes the plan (hotels, budget, visa text).
- Do **not** add gaps for skip days, times or transport. They are not fixed-choice questions (section 4).
- `PASSPORT_CHOICE` does not fire here (each traveller has one passport), which is correct. Mixed nationality across travellers is not a gap. It is item 1 (data).

### 9. The AI itinerary fails on 17 days. **investigate first (needs the log)**

- C says "the AI text failed our checks", so a `REJECTED`/`INVALID` outcome with A12 fallback codes. The cause is not visible in the dump. Read `ai_fallback reason=` for ITINERARY in one run.
- A 17-day, one-city plan is the longest chunked run so far. Items 5 (skip days remove 3 chunks) and 6 (better fallback) reduce both the cost and the harm. Do not change validators before the log read.

### 10. Not code: the levers that close the rest of the gap. **[ASK] / data**

These are unchanged from review 6 section 7:

- Overpass (day trips, the vegetarian list, place checks). Here it would also have checked "Kamari Beach" and "Olive Garden".
- Model size.
- Fare source. Not needed for this brief, because the flights were booked.

New data:

- **H9** (US Annex II and the ETIAS note) and **H10** (`centre.eg.gr`).
- **H11** (the GR seasonal and bus rows in item 7).
- **H12:** GR `day_trip_transport_pp` from a KTEL fare page, plus Greece's funds reference amount. Sources conflict: EUR 50 per day (older, min EUR 300) vs a reported EUR 63 per day from Dec 2025. Use the official mfa.gr Annex 18 PDF, read by a person.

---

## 3. What in C is wrong, unsafe or misleading for this party

| Point | Verdict | Why |
|---|---|---|
| US traveller: "Ask the Greece embassy in Egypt", Schengen C checklist, appointment timeline | **Misleading, mild harm** (a wasted VFS slot or fee) | Item 1. Fail-safe "Not confirmed" wording, but it is the wrong path for an Annex II national. |
| Egyptian traveller: "Not confirmed" | **Over-cautious, not unsafe** | A visa is required (Annex I), and the checklist and dates are right. Only the missing row makes it "Not confirmed". |
| No ETIAS mention | **Gap** (both references miss it too) | It may be needed by Oct 2027. The status is unconfirmed (section 5). |
| "Proof of accommodation: hotel reservation or host's invitation" | **OK but generic** | The description already mentions a host's invitation. With `arranged`, the page should lead with it (item 5). |
| Budget "Under, 39%, USD 2,074 left" | **Misleading** | Item 2 (tier). Day-trip bus fares are also missing (no GR data). |
| "All items USD 2,400.30" including USD 960 accommodation and insurance on it | **Wrong for a free stay** | Item 5. The form cannot express it today. |
| Overview "total estimated costs at $3400" | **Wrong** | Item 4. |
| Flights "CAI to", 0 searches | **Broken** | Item 3. |
| 17 days / 16 nights | **Right** | 20 Oct to 5 Nov inclusive is 17 calendar days. "Per person per day USD 106.25" divides by 16 nights, not 17 days. This is cosmetic, but it should say "per night". |
| Skip days filled | **Wrong for the brief** | There is no field for them (item 5). |
| Day trips by public transit around Rethymno | **Absent, not wrong** | Overpass is down, and even with it the generic day-trip list has no transit reachability. The plan must not claim "by bus" without operator data. Today it claims nothing, which is correct. |
| Seasonal bus timetables | **Absent** | There is no tip. R1's warning is useful, and a fixed, sourced tip can reproduce it (item 7). |
| "Kamari Beach" hotel area | **Probably wrong city** (Santorini) | Labelled "may not exist". Wrong-city relocation needs Nominatim. Honest. |
| "Olive Garden Rethymno" | **Almost certainly invented** | Labelled "Could not be confirmed". Honest. |
| Diet: whole party vegetarian | **Simplification** | The form has one party diet. A vegetarian-first list still serves an omnivore. Section 4 covers it. |

---

## 4. Missing inputs: field, derived default, or one A13 question

A13's rule (A13.P2.1): a question only for a fixed-choice gap whose answer **provably changes the plan**, with a default equal to today's behaviour.

| Input from the brief | Decision | Why | Contract and code touched |
|---|---|---|---|
| **Stay already arranged** (free with a friend) | **Field** `preferences.accommodation.arranged` (+ A13 gap `STAY_ARRANGED` as the fallback when unset) | It changes hotels, budget, insurance base, tier and visa text. It cannot be derived: "not in covers" only means "outside the budget". | `openapi.yaml` 1.9, `models/request.py` `AccommodationPrefs`, `PlanRequest.java`, `wizard.html` (accommodation step), `services/budget.py`, `budget_tier.py`, `orchestration/tabs.py` (hotels), `services/visa_checklist.py` (accommodation item text), `gaps.py`. |
| **Skip days** (20, 24, 29 Oct) | **Field** `dates.skip_dates` (max 10) | A date list is not a fixed choice. It changes the itinerary, LLM chunks, seasonal placement and activities cost. | `openapi.yaml`, `models/request.py` `Dates` (validator: within the trip), `PlanRequest.java`, `wizard.html` (dates step, optional), `services/day_plan.py`/`fallbacks.day_infos`, `enrich._itinerary_chunked`, `services/seasonal.py`, `services/budget.py` (activities days). |
| **Arrival 14:20 / departure 18:25** | **Derived default now**, optional field later | The default "After arrival" and "Before you leave" blocks (item 6) cover most of the value. A later optional `dates.arrival_time`/`departure_time` (`HH:MM`) would trim day 1 and day 17 further. It is not worth a question, because the default is already safe. | Now: `fallbacks.rule_day`, web label only. Later: `Dates`, `PlanRequest.java`, `wizard.html`. |
| **One vegetarian, one omnivore** | **Field, minimal:** `dietary.applies_to: ALL / SOME` (one checkbox "only some of us") | Per-traveller diet linked to a traveller ref is health-adjacent personal data. A party-level flag gives the useful change (wording "places with good vegetarian **and** regular options"; the OSM filter stays `diet:vegetarian` = yes or only) without new PII. It is not a question: the default (ALL) is today's behaviour and the answer changes only wording. | `Dietary` in `openapi.yaml`/`models/request.py`/Java, `orchestration/tabs.py` (dining text), `tools/veg_restaurants.py` (keep `yes`, add the `only` ordering last). |
| **Per-person budgets** (one mid-range, one budget-conscious) | **No new input.** A13 `BUDGET_SCOPE` covers scope ambiguity, after item 2. | Separate budgets per traveller would need a per-traveller budget model. The plan is shared, so use the lower one in the notes. Out of scope (A13.L4). | None now. |
| **Transport mode** (transit and walking only; car days with the host) | **Derived default, later field** | Without transit data (no route source; Overpass `route=bus` is down) a mode field cannot provably change the plan. Today the plan assumes no car (no rental links) and prices local transport, which matches. Revisit together with H11 bus operators. | Later: `Preferences.transport_modes`, `day_plan`, nearby day-trip filter. |
| **Mixed early/late days, per-day rhythm** | **Derived** from `pace` (BALANCED alternates; item 6c buffer days) | Not a fact and not a question. | `fallbacks.rule_day`, itinerary prompt hint. |
| **Residence per traveller** (US citizen leaving from Cairo) | **No field.** Item 1 data plus the wording fix. | Residence matters only for visa-required travellers. A VISA_FREE traveller needs none. | `visa_requirements.yaml`, the advice text. |

**Order:** item 2, then the fields in contract 1.9 (one bump with A13.P2.5), then `STAY_ARRANGED` and the other A13 gaps behind `HITL_ENABLED`.

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Method |
|---|---|---|---|
| 850 + 340 + 136 = 1,326; 2,074 left; 39%; all items 2,400.30; insurance 114.30 = 5% of 2,286 | C | **Arithmetic right**, tier wrong | Arithmetic; `budget_tier.py` |
| Food USD 25 per person per day at "Budget level" | C | **Wrong level** for a USD 106 per person per day party | Item 2 |
| Visa dates: earliest 20 Apr, book by 8 Aug, submit by 29 Aug, latest 5 Oct 2027 | C | **Right** (183 days, 45 + 7, 15 days) | Arithmetic |
| "We could not confirm the entry rule for United States (US) passport holders visiting Greece" | C | **Data gap.** US nationals are visa-exempt (Annex II). Not re-read on EUR-Lex here, but this is a well-known, stable rule. | Item 1 |
| "total estimated costs at $3400" | C (AI) | **Wrong role** | Item 4 |
| VFS handles Greece visas in Cairo; service fee EGP 1,240 | C (candidate), web | **Provider page exists**. The fee comes from an undated provider page. The official mfa.gr page was not read. | Web search |
| ETIAS needed for US citizens in Oct 2027 | none | **Unverified.** Press says the EU removed the Q4-2026 date (Jul 2026) and 2027 is likely. The official ETIAS page was not read. | Web search |
| Knossos and the Heraklion museum are free on 28 Oct and the first Sunday from Nov to Mar | R2 (R1 for Rethymno) | **Plausible, unverified.** Several third-party pages agree, but one guide lists other days. The culture.gov.gr page was not read. For **2027**, 1 Nov is a Monday, so R2's free 1 Nov does not apply. | Web search; calendar |
| Samaria open 1 May to 31 Oct, closed in rain | R2 (R1: "often closes late Oct") | **Both partly right.** The park site states 1 May to 31 Oct each year. The 2026 opening was 19 May. Weather closures happen in October. | samaria.gr via search |
| KTEL bus times (Arkadi 07:30/10:15/14:15, Plakias 06:00 to 19:30, Chania 11:30, last Chania bus 20:30) | R1, R2 | **Unverified.** The two references and third-party pages conflict. Only the winter-reduction pattern is supported (KTEL Heraklion notice; an undated Plakias page). | Web search |
| Ticket prices (Fortezza EUR 5, Arkadi EUR 4, Imbros EUR 3, Knossos combined EUR 20, Samaria about EUR 10) | R1, R2 | **Not verified** | — |
| About 45 restaurant and café names | R1 (R2 fewer) | **Not verified.** Treat as AI suggestions. | — |
| Greece funds reference amount | none (C: "No official funds figure was found") | **C honest.** Sources conflict: EUR 50 per day (min EUR 300) vs EUR 63 reported from Dec 2025. Official Annex 18 PDF on mfa.gr not read (H12). | Web search |
| R2 fills skip day 24 Oct with Plakias | R2 | **Brief violation** (R2's own note) | Digest |
| Weekdays in R1/R2 ("Sat Oct 24", "Sun Nov 1") | R1, R2 | **Right for 2026, wrong for the 2027 run** (24 Oct 2027 is a Sunday; 1 Nov 2027 is a Monday). Sunday bus and free-day logic shifts. | Calendar |

---

## 6. False-positive checks (looked wrong, is not)

- **The checklist appears three times in the dump:** these are the Traveller A, Traveller B and All tabs flattened into text, not a duplication bug.
- **"Old Town" hotel area has no "may not exist" label:** intended. It is `DISTRICT` (contract 1.7, `places.py`), a generic district that is never checked.
- **"Not an official site" on the Passport Index and Google links:** intended.
- **No vegetarian map list, no day trips:** the Overpass outage, correctly announced ("The map service was busy …").
- **"Web search found vegetarian restaurants, but none could be confirmed on OpenStreetMap":** correct fail-closed behaviour (`VEG_WEB_*`).
- **"18 checklist item(s) … VERIFY" vs "7 from our reviewed list · 9 drafts":** the gap of 2 is probably the SEED fact rows shown under "Make your file complete" (minimum insurance cover, file consistency). That is not proven: I could not trace the count without export.json. Cosmetic either way.
- **17 days, 16 nights:** correct. The overview's "16-night trip" is also correct.
- **"Low" overall visa confidence:** correct given no rows.

---

## 7. Is a further cycle worthwhile?

**Yes, one short code patch before A13 Part 2.** The Crete case found defects that the EG→NL and LB→DE cases could not: those cases always had an airport city, a single entry rule and accommodation in the budget.

- **Code, do now (about 1 engineer-day, no contract change, no new host):**
  - Item 2: tier without the hotel share. It is certain, and A13's `BUDGET_SCOPE` depends on it.
  - Item 3: airport mapping plus the fail-loud notice.
  - Item 4: no budget amounts in SYNTH.
  - Item 6: interest-driven rule days, arrival and departure blocks, buffer days.
  - Item 1: the code half (advice wording).
- **Contract 1.9 (with A13.P2.5, one bump):**
  - Item 5: `accommodation.arranged`, `dates.skip_dates`, `dietary.applies_to`.
  - Item 8: the `STAY_ARRANGED` gap.
  - Deploy the agent before web for the request fields (`extra="forbid"`).
- **Human data:** H0 (EG Schengen), H9 (US Annex II plus the ETIAS note), H10 (`centre.eg.gr`), H11 (GR seasonal and bus rows), H12 (GR day-trip fare, funds amount). Each needs the official page opened, `last_checked`, `checked_by` and CHECKSUMS.
- **Verification:**
  - Rerun this Crete brief with the new fields set.
  - Expected: Traveller B VISA_FREE (Draft); tier MID with in-scope USD 2,550 (75%); flights CAI to CHQ; no hotel rows; 3 "Already planned" days; Ohi Day on 28 Oct if H11 has landed.
  - `make lint`, `make test-py`, `make test-java`, `make check-visa-kb`.
- **Not code:** Overpass, model size and fare source stay as in review 6 section 7.

## 8. Constraints reminder for implementers

- **Hosts:** none new. Airport mapping and seasonal rows are bundled data. Seasonal and bus URLs are links only and never fetched.
- **No PII:**
  - `arranged` is a boolean: never an address or host name.
  - `skip_dates` are dates inside the trip, logged only as a count.
  - `applies_to` is party-level. Per-traveller diet is deliberately not added (health-adjacent data).
  - Extend `test_logging_redaction` for the new fields.
- **Contract:** the item 5 fields go into A13's 1.9 bump (`contracts/`, Pydantic, Java together; both suites).
- **Labels:** never drop "Draft, verify" from H0 and H9 rows before a person confirms them. ETIAS wording must never say "not needed".
- **Unchanged:** HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist, URL provenance and output sanitisation in web, secrets from env, only `web` published, on 127.0.0.1.
- **Security:** no critical or high issue found. Item 1 is a correctness and safety-of-advice issue (a wrong visa path for one traveller), not a security flaw. The new request fields need the same `SafeText`/validator treatment as the existing ones; `skip_dates` is a bounded date list.
