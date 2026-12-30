# Cycle review 5: Cairo to Amsterdam and Beirut to Berlin/Munich (after cycle 4 / A10)

Two briefs, reviewed on 2026-12-02:

- **Case 1, EG→NL:** 1 adult, Egyptian passport, resident in Egypt. Cairo to Amsterdam, 12 to 19 April 2027. Nature style; interests "tulip fields, Keukenhof, flower markets"; no diet. USD 500 for flights, stay, food, activities and local transport.
- **Case 2, LB→DE:** 1 adult, Lebanese passport, resident in Lebanon. Beirut to Berlin and Munich, 14 to 22 June 2027. Culture; "museums, history, beer gardens"; vegetarian. USD 2,500 on the same scope.

Sources:

- **A1 / A2** are the reference plans written by a researcher with web access (`scratchpad/cycle1/opus_plan.md`, `scratchpad/cycle2/opus_plan.md`).
- **B1 / B2** are the TravelAgent outputs after four improvement cycles (`scratchpad/cycle2/eg_c4.txt`, `scratchpad/cycle2/lb_c4.txt`, text dumps of the HTML pages). The previous runs (`project_plan_eg_c3.txt`, `project_plan_c3.txt`) are the baseline.

A is the yardstick, not the truth. I traced each finding to code on `main` as it is today. No code was changed and no container was run. "Certain" means I read the code path that produces the output. "Likely" means the code makes it very probable, but the run record or agent log needed to prove it was not available (no export.json was saved for the cycle-4 runs, and Docker logs could not be read).

**Short answer:**

- **Cycle 4 worked on the things it targeted.** EG→NL is fixed on visa (rule "Found on official page", VFS Cairo channel, the form on consular.mfaservices.nl, no TLS/BLS steps, visa fee in "All items", ind.nl labelled Official). It now has 8 days, the Keukenhof day trip, the Bloemencorso inside 14 to 18 April and the Haarlem base hint. The flight card shows "USD 323 to 680", which matches A1's USD 330 low end. The shorten tip says USD 112. In LB→DE the garden themes are gone, and Days 3, 5 and 6 now have verified places (Reichstag, Marienplatz, Deutsches Museum).
- **What is left splits into two groups.**
  1. **Code-fixable, cheap, mostly presentation:** labels that contradict each other, a seasonal anchor that is dropped without trace (Pergamon), item order inside a day, a wrong-direction flight teaser in LB's lean plan, and one review snippet attributed to the wrong café. These are items 1 to 8.
  2. **Not code:** named restaurants, rich day plans, named hostels and the non-stop carriers. These are capped by the Overpass outage (502 every time from this machine), by the 4B CPU model (B1's AI itinerary did not run at all, B2's Munich days are thin), by having no fare data, and by human data tasks (H0 to H7, the cost levels).
- **Verdict on a further cycle:** worthwhile only as **one short hygiene cycle** (items 1 to 8, all small and testable offline). After that, stop code cycles. The usefulness gap to A1/A2 is then mostly data, the Overpass decision (A10.15 [ASK] 3) and the model ceiling, and more code will not close it.

---

## 1. Verdict by dimension

### Case 1: Cairo to Amsterdam (A1 vs B1)

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **Tie (B1 now right; A1 adds the VFS fee)** | B1: "Embassy visa, up to 90 days, Found on official page 2 Dec 2026 · Applying for a Schengen visa for the Netherlands in Egypt" (netherlandsworldwide.nl). VFS Global Cairo comes from the curated row's note. The form is on consular.mfaservices.nl (Official), with no TLS/BLS steps. Timeline: 12 Oct 2026 / 29 Jan / 19 Feb / 28 Mar 2027. Funds EUR 55 a day from ind.nl, now **Official**. Visa fee USD 97.70 in "All items". A1 adds the VFS fee of EGP 1,410 and fingerprint reuse within 59 months. Leftovers: "The document list for this destination is not curated yet" (wording; R8 only changed it for UNKNOWN), "Vfs global" (cosmetic), "The offline entry-type table is missing from this installation" (reads like a fault; item 1e), and "Live source check: No official page was read automatically this time" next to "Found on official page" (item 1d). |
| Flights | **A1** | B1: "USD 323 to 680" with "Low end: lowest round-trip teaser seen × season factor" (281 × 1.15). The low end matches A1's lean USD 330. But EgyptAir and Transavia (both non-stop) are still absent; "Most comfortable" is AF via CDG at EGP 33,952, shown without USD. The AI overview still says "cheapest option at $680.41" (item 5b). The non-stop carrier option was deferred (A10.L4). Without a fare source, the rest is data. |
| Base, day trips, events | **A1, but close** | B1 has the hint "Haarlem is closer (about 16 km on average) than Amsterdam (about 28 km)", "Day trip: Keukenhof" (open 18 Mar to 9 May 2027, organiser link) and "Bloemencorso Bollenstreek … 14 to 18 April 2027 … parade day not stated yet". Defects: the event sits on **Wed 14 Apr**, while the organiser says the parade runs every year on a Saturday (the only Saturday in the window is 17 Apr) (item 2b). Day 3 shows the "Morning" event after an "Afternoon" line (item 3a). The day-trip day keeps two Amsterdam search lines (item 3b). A1 adds Aalsmeer, the dunes, Zaanse Schans and the Region Travel Ticket. |
| Itinerary content | **A1 (by far)** | **The AI itinerary did not run**: "The AI itinerary was skipped because there was not enough time left". Days 1 to 8 are 13 lines of "Things to do in Amsterdam" / "Parks, viewpoints and walks", plus 15 "Lunch/Dinner: No researched restaurant within walking distance" lines (item 3c). The section also carries a contradictory **Medium** "written by an AI model" warning (item 1b). Part of this is code (item 4) and part is the 4B CPU ceiling. |
| Hotels | **A1** | B1 has AI areas De Pijp, Jordaan and Oud-Zuid, each "Found on OpenStreetMap", with Booking searches. That is honest but generic. A1 names Stayokay Haarlem and the Flying Pig hostels and explains the 2026 VAT and 2027 tourist-tax changes. Haarlem is not offered as an area although the base hint names it. This gap is data and the model, not a bug. |
| Food | **A1** | B1 shows one AI row, "De Koffiehuis", labelled **both** "Found on OpenStreetMap" **and** "AI-suggested, may not exist, verify" (item 1c). Its review line is about a **different** café, "Koffiehuis De Hoek has 339 traveler reviews" (item 7). A1 has FEBO, herring stalls, Foodhallen and Keukenhof menu prices. No vegetarian path applies (no diet). |
| Budget verdict | **Tie on the verdict; A1 on the size** | B1: USD 1,521.41, over by USD 1,021.41 (304%). The arithmetic is right (section 5). The verdict "not feasible" matches A1. |
| Lean plan | **A1, B1 now honest** | B1's lean is USD 1,114.15 (223%): "Even the lean version costs about USD 1,114 … plan on at least USD 1,114, or raise the budget." That is honest and clear. Against A1's ≈ USD 805, the gap is **data**: a dorm at USD 55 vs EUR 30 to 45, food USD 200 vs EUR 110, activities USD 120 vs EUR 34. Two code defects: lean local transport (USD 86) is **higher** than as-planned (USD 56), because day-trip transport is costed in the lean plan only (item 8). Lean activities stay at USD 120, with every row "cost unknown" (A10.L5, deferred). A1's "4 nights ≈ USD 655, still over" has no equivalent. |
| Essentials | **A1** | B1 has Google search links for health and safety, and "Check whether you need a plug adapter". A1 covers OVpay, the Region ticket, Type C/F (no adapter needed from Egypt) and 112. These are human data rows (H2, H3). |
| Honesty / labels | **B1, with contradictions** | Failures are announced. But the page also shows: an AI warning on a rule-based itinerary; "Found on OSM" next to "may not exist" on one restaurant; 6 OSM evidence links with the warning badge "Not an official site"; and "No official page was read automatically" while the entry rule cites a page read in this run (item 1). |

### Case 2: Beirut to Berlin and Munich (A2 vs B2)

| Dimension | Better | Why |
|---|---|---|
| Visa / entry | **B2 (checklist and steps), A2 (tips)** | Unchanged and good: VFS Hamra, videx, walk-in hours dated, 18 reviewed embassy items, and the AI pack text with the right dates. The requirement row is still a draft (H1), so confidence is Low. A2 adds Eid closures, EES and the booking order. |
| Flights | **A2** | B2: "USD 283 to 560". The low end comes from round-trip teasers, but the only one shown is "MUC→BEY … $263 for round trip", a **Munich-origin** fare used for a Beirut-origin open-jaw (item 5a). A2's open-jaw range is USD 450 to 750. TK via IST has no price. The A2 carriers (Eurowings non-stop BER, LH via FRA) are absent. |
| City split, events | **A2** | No Pergamonmuseum item, although it is a curated row that matches "museums" (item 2a). No Fête de la Musique, which is **correct**: 21 June is a Munich day in B2's order (false-positive check). But B2 never tells the user that swapping the cities would catch it, which is A2's key advice (item 2c). The train has a DB link and "not priced" (H5). |
| Hotels | **A2 (content), B2 honest** | Berlin: AI areas Mitte, Prenzlauer Berg and Kreuzberg, found on OSM. Munich: "No AI suggestions … use the areas" with two rule areas. A2 names Wombat's, a&o, Meininger, Motel One and Circus. That is data and the model. |
| Itinerary | **A2** | Better than cycle 3: Days 1 to 3 and 5 to 6 have places found on OSM, with hours (Brandenburg Gate, Wall Memorial, Cathedral, Reichstag, Marienplatz, Deutsches Museum), and the garden themes are gone (R9 worked). Remaining issues: Day 4 is "Dinner in Mitte" (Evening) followed by a "Morning" search line, and Days 7 and 8 have the same order bug (item 3a). English Garden and Nymphenburg are unchecked, and "Munich Art Museum" is "Could not be confirmed" (a vague model name). There is no beer garden although it is a stated interest (model). Day 9 is "Munich City Tour" (model). |
| Restaurants | **A2 (by far)** | One AI name, "Kaiser Kekse & Greens", correctly flagged "Could not be confirmed on OpenStreetMap or an official site", plus two search-link rows. **Zero web vegetarian rows** (A10.5), and nothing on the page says why (item 6). A2 names Kopps, Chay Viet, Mustafa's, Tian, Prinz Myshkin and Max Pett. |
| Budget | **B2** | USD 2,387.46, "Within budget before travel between cities", USD 112.54 left. The arithmetic is right. A2's balanced plan comes to USD 2,494 with the train. |
| Lean plan | **A2** | B2: USD 937.90 (38%), "fits". The arithmetic is right, but it is **optimistic**: USD 282.90 flights from the wrong-direction teaser, a USD 35 dorm, USD 25 a day for food. A2's dorm variant is about USD 1,670 and its tight variant USD 2,079. Calling USD 938 the "Realistic minimum for these dates" overstates what is known (item 5). |
| Essentials | **A2** | The Deutschlandticket row is still good. A2 adds cash-only beer gardens, the Lebanese card warning, EES and 112/110. Those are human data rows. |
| Honesty / labels | **B2, with noise** | 21 of the 23 "Not an official site" badges are on "View on OpenStreetMap" evidence links (item 1a). "The offline entry-type table is missing from this installation" (item 1e). "Dorm bed instead of a hotel room (saves about USD 800). (about USD 800 less)" repeats itself (cosmetic). |

**Overall:** both plans are now **correct and honest on the hard facts** (visa, deadlines, budget arithmetic, verdicts). What is left are **visible inconsistencies that are cheap to fix** (items 1 to 8) and a **content gap that code cannot close** (section 7).

---

## 2. Ranked enhancements (max 10, most valuable first; code-fixable first)

### 1. Contradictory labels: OSM evidence marked "Not an official site", an AI warning on a rule-based itinerary, "Found on OSM" next to "may not exist". **do-now**

- **Problem:** these labels are what users read first, and in several places they contradict each other.
  - (a) B2 shows "Not an official site" 23 times. 21 are on "View on OpenStreetMap" links that come right after "Found on OpenStreetMap" (B1: 6 of 8). The other two are the Passport Index link and the visa legend. **None is on a plain search link**, so this is a labelling problem, not a search-link problem.
  - (b) B1's itinerary has the Medium warning "The day-by-day plan was written by an AI model" and also "The itinerary tab shows search links only (no AI text)" and "The AI itinerary was skipped".
  - (c) B1's "De Koffiehuis" shows "Found on OpenStreetMap 2 Dec 2026" and also "AI-suggested, may not exist, verify" in the same row.
  - (d) B1's "Live source check" says "No official page was read automatically this time", while the entry rule says "Found on official page 2 Dec 2026". No "Automatic check: from a recent check" line is shown, so `reason` was null, which means the page was fetched in this run (likely).
  - (e) Both cases show "The offline entry-type table is missing from this installation". The passport-index dataset is deliberately not shipped (licence), so this reads like a fault, but it is a product decision.
- **Root cause (certain for a, b, c; likely for d):**
  - (a) `web/.../templates/fragments/ai-label.html:23` renders the OSM link with `fragments/link :: indicative`. That fragment (`link.html:18-24`) **always** prints the "Not an official site" warning badge. It was built for the Passport Index checker.
  - (b) `orchestration/enrich.py:1263-1265` `_place_meals` re-publishes ITINERARY and DINING with `ai_written_warning(...)` **unconditionally** whenever any meal row exists. That includes B1's rule-based itinerary, where every meal row is "No researched restaurant".
  - (c) `orchestration/tabs.py:1216-1217` writes `AI_LABEL` into `Restaurant.notes` when the row is generated. The later place check sets `verification=VERIFIED`, but the notes text is never updated.
  - (d) `VisaView.anyReadLive()` (`VisaView.java:187`) counts only `live` rows. Pages fetched by entry research (`entry_research`) are not represented there.
  - (e) `services/visa_requirements.py:61-62` and `services/passport_index.py:349`.
- **Change:**
  - (a) Add a neutral fragment `evidence(lv, text)`: the link plus the domain, with no warning badge, used by `ai-label.html` for OSM links. Keep `indicative` for the Passport Index only.
  - (b) In `_place_meals`, choose the warning the same way as line 1058: `ai_written_warning(step) if step in res.ai_tabs else rule_based_warning(step)`.
  - (c) Render the AI label from the verification status, not from stored text. Strip `AI_LABEL` from the notes when `verification.status` is VERIFIED (or SOURCE_CONFIRMED), and keep it otherwise.
  - (d) When `entry_research[i].outcome == FOUND_OFFICIAL` and `reason is None`, add the source page to the live rows as read live on that date (the date is already in the entry card). Or change the sentence to "No checklist page was read automatically …".
  - (e) Reword to: "This installation does not include a passport-index table, so we searched official pages for this rule" (and the no-search variant).
- **Acceptance test:**
  - `UiSnapshotTest`: an itinerary item that is VERIFIED with an `osmLink` has no `text-bg-warning`, and the Passport Index link keeps it.
  - `test_place_meals_rule_based_warning`: a rule-based itinerary with meal rows → INFO rule-based warning, no MEDIUM AI warning.
  - A VERIFIED AI restaurant → notes without "AI-suggested, may not exist".
  - A FOUND_OFFICIAL entry fetched in this run → the live-check block does not say "No official page was read".
  - B1/B2 rerun: "Not an official site" appears only in the visa legend and on the Passport Index link.
- **Risk:** none. Labels only, and the OSM link keeps its domain.

### 2. Seasonal rows: the Pergamon anchor is dropped without trace, the parade lands on a Wednesday, and there is no hint when an event is in another stay city. **do-now (a, c); (b) needs the curator's re-read of the page**

- **Problem:**
  - (a) B2 has no Pergamonmuseum item. The row matches (country DE, "from 4 Jun 2027", tags `museums, history` ∩ the trip tags `museums, history, food`), and Berlin has three FULL days (15 to 17 June).
  - (b) B1's Bloemencorso is on Day 3, Wed 14 Apr. A1 (and the organiser's own statement that the parade runs "every year on a Saturday") points to Sat 17 Apr, the only Saturday in the 14 to 18 April window.
  - (c) The Fête de la Musique is correctly not inserted (21 June is a Munich day), but the user is not told that the reverse city order would catch it. That is A2's main routing advice.
- **Root cause:**
  - (a) Certain for the code path, likely for this run. `services/seasonal.py:276-279`: an ANCHOR is placed in-city only when it has a geocoded point **and** a city centre. Otherwise it `continue`s, and `daytrip_candidate` (`:321`) also needs the point. So an anchor whose single Nominatim lookup (`enrich.py:1112-1124`) returned nothing, hit `_Down` or ran out of `budget_left` disappears without trace. The only log is `seasonal_insert n_event n_anchor …`, which has no per-row reason. B1's rows got points, so the lookup path works in general. **What failed for Pergamon in this run cannot be told from the dump.** The design flaw is that a row whose `city` is the stay city does not need a geocode to be placed in that city.
  - (b) Certain. `place_in_city` picks `min(targets, key=(real places, day))`, which is the earliest day on a tie (`seasonal.py:291`). With a rule-based itinerary every day has 0 real places, so the event goes on the first day of its window.
  - (c) Certain. `matches()` (`seasonal.py:214-215`) keeps an EVENT outside the day's city only by tag overlap (`nightlife` vs the trip tags), and no other output exists for a near miss.
- **Change:**
  - (a) New optional row field `in_city: true` (Pergamon, Fête). Such rows are placed on a FULL day of `city` **without** a point. The map link is the existing Google Maps search, and the OSM link is added only when a point exists. Log `seasonal_row id=%s outcome=%s` per row (row ids are curated data, never traveller data), with outcomes `PLACED | DAYTRIP | NO_POINT | NO_CENTRE | ALREADY | NO_FULL_DAY | DAY_FULL | NOT_MATCHED`.
  - (b) New optional row field `weekday` (ISO 1 to 7). It may be set only when the row's official page states it (the Bloemencorso page says the parade is on a Saturday). Placement then prefers that weekday inside the window. The description adds "The organiser says the parade is on a Saturday; the only Saturday in these dates is 17 April." It is derived and says so. **Data part:** the T3/H7 owner re-reads the page and sets `weekday: 6`, or leaves it out if the sentence is gone.
  - (c) **Near-miss hint (advice only):** an EVENT row in a stay country, whose window falls on a trip day spent in a different stay city of the same country, gives one INFO line: "{name} is in {row city} on {date}; your plan has you in {other city} that day. Reversing the city order would include it." The plan is not changed.
- **Acceptance test:**
  - A B2 fixture with Nominatim returning nothing for the Pergamon geocode → one SIGHT item on a Berlin FULL day with "from 4 June 2027" and the organiser link, and the log shows `outcome=PLACED`.
  - A B1 rule-based itinerary → the Bloemencorso item on 2027-04-17 (Day 6).
  - B2 → exactly one `SEASONAL_NEAR_MISS` INFO naming Berlin, 21 June 2027 and Munich, and no Fête item.
  - A row with `weekday` but without the page sentence is a curation rule, enforced by review (H7) and not by code.
- **Risk:** the hint must never move the user's cities. `weekday` is a curated field and goes stale like the dates.

### 3. Itinerary hygiene: item order, fillers on a day-trip day, empty meal rows. **do-now**

- **Problem:**
  - (a) Items are not ordered by time of day. B1 Day 3: "Afternoon: Parks …" comes before "Morning: Bloemencorso". B2 Day 4: "Evening: Dinner in Mitte" before "Morning: Things to do in Berlin". Days 7 and 8 have the same problem.
  - (b) B1 Day 2 ("Day trip: Keukenhof") still has "Things to do in Amsterdam" (Morning) and "Parks …" (Afternoon). The lean list then says "2 paid item(s) dropped from this day", although these were free search lines.
  - (c) B1 has 15 meal rows "No researched restaurant within walking distance; see the dining tab". They carry no information.
- **Root cause (certain):**
  - (a) No step sorts `day.items`. `_rule_fill` (`tabs.py:518-528`), `place_in_city` (`seasonal.py:305`) and `relocate_wrong_city` all append.
  - (b) `tabs.add_nearby_to_rule_itinerary` (`tabs.py:566`, the path `enrich._l0_nearby` takes when the AI itinerary did not run) inserts the day trip **without** removing the fillers. `ensure_day_trip` (`tabs.py:666`) does remove them. The lean trimmer counts fillers as paid items.
  - (c) `places.place_meals` writes a "no restaurant" row for every meal slot.
- **Change:**
  - At the end of `_finalize_itinerary`, stable-sort each day's items by `(MORNING, MIDDAY, AFTERNOON, EVENING, None)`, keeping a TRANSFER item first.
  - In `add_nearby_to_rule_itinerary`, drop the fillers as in `ensure_day_trip`.
  - Lean: an item with `_is_filler` is never "paid".
  - Meals: omit a meal row with no restaurant. Keep a single day-level line only when the dining tab has verified rows elsewhere.
- **Acceptance test:**
  - Fixtures B1 Day 3 and B2 Day 4 → the order is MORNING before AFTERNOON/EVENING.
  - B1 Day 2 → the day trip only (plus the event, if any).
  - B1 lean Day 2 → no "paid item(s) dropped".
  - B1 → 0 "No researched restaurant" rows.
- **Risk:** none.

### 4. The AI itinerary is skipped outright when its first chunk does not fit, even though smaller steps then run. **do-now (code part); the rest is the model ceiling**

- **Problem:** B1: "The AI itinerary was skipped because there was not enough time left; the search links are shown". Yet the AI hotels (areas), the AI dining row and the AI overview were produced **later** in the same job. ITINERARY is first in `LLM_ENRICH_STEPS` and is the most useful step.
- **Root cause:**
  - (certain) `enrich._itinerary_chunked` asks the scheduler for chunk 1 at full size (`tabs.chunk_max_tokens`, up to ITINERARY_CHUNK_DAYS days). On `text is None` (`decision.run == False`) it **breaks**, and the step is SKIPPED (`enrich.py` ~566). It never tries a smaller chunk. The later steps have small `max_tokens` estimates, so they fit.
  - (likely) The remaining budget was low after the pre-LLM phase: entry research, the new channel fetch, the seasonal geocodes and the nearby lookups under the Overpass outage. The EWMA estimate on a CPU 4B model is high. The `llm_step_skipped estimate_s remaining_s` log line would confirm this.
- **Change:**
  - When the scheduler refuses chunk 1, retry **once** with a 1-day chunk at `chunk_max_tokens(plan, [day])`. Then continue day by day while the scheduler agrees. Days not generated stay rule-based (the existing `itinerary_rule_days` partial warning).
  - Optionally, reserve a minimum budget share for ITINERARY before the non-LLM enrichment: run `_find_nearby` / `_seasonal` with their existing caps, but not past `sched.budget_s() - itinerary_reserve_s`.
- **Acceptance test:**
  - A fake scheduler that refuses estimates above X and accepts a 1-day chunk → ≥ 1 AI day, `STEP_ITINERARY in res.ai_tabs`, and the partial warning lists the rule days.
  - A scheduler that refuses everything → as today.
- **Risk:** more, shorter LLM calls, still bounded by `LLM_PHASE_CUTOFF_S`. On this CPU the result is still a 4B day plan. Do not expect A1-level content.

### 5. Flight low end: wrong-direction teasers, and the overview ignores the range. **do-now**

- **Problem:**
  - (a) B2's low end of USD 282.90 is built from round-trip teasers. The only round-trip teaser shown is "Munich (MUC) to Beirut (BEY) … $263 for round trip", a Munich-origin market fare used for a Beirut-origin open-jaw. That figure drives B2's lean plan, "USD 938, fits", called the "Realistic minimum for these dates". A2's open-jaw range is USD 450 to 750. I could not reproduce 282.90 exactly from the observations displayed, so the median includes at least one observation that is not shown.
  - (b) B1's AI overview says "cheapest option at $680.41", and the highlights say "Estimated flight cost: $680.41", while the card says "USD 323 to 680".
- **Root cause (certain):**
  - (a) `tools/flight_research._figure_low` (`:784-798`) filters on `outlier`, `ROUTE_MINIMUM` and `ROUND_TRIP` only, with no origin check. A10.8 promised "right-direction" (review 4, item 6b), but it was not implemented.
  - (b) The overview and synth facts carry `figure` only.
- **Change:**
  - (a) Keep only observations whose parsed origin is `req.origin_iata` (or the same metro). For an open-jaw, keep only round trips from the trip origin, and skip the low end when none exists.
  - Rename the lean summary "Realistic minimum" to "Lowest plausible for these dates" when the lean flight uses the low end.
  - (b) Pass `figure_low` to the overview facts and the highlights ("USD 323 to 680, estimate").
- **Acceptance test:**
  - A B2 fixture (only MUC-origin round trips) → `figure_low is None`, and the lean flight line is the estimate.
  - B1 → unchanged (USD 323.15).
  - The overview fact string contains the range.
- **Risk:** fewer low ends. That is correct, because the low end was never a fare.

### 6. Vegetarian web rows: they run late, have no own reason, and the result filter lets known guides through. **do-now (small), low expected yield**

- **Problem:** B2 has 0 web rows. The only notice is the shared "map service was busy … the vegetarian list …", so the user (and the reviewer) cannot tell whether the SearXNG + Nominatim path ran, found nothing, or ran out of time.
- **Root cause:**
  - (certain) `_veg_osm` runs inside the LLM loop at the MENU_READ position (`enrich.py:266-271`), after ITINERARY, VISA_EXPLAIN, DINING, FLIGHTS_SUMMARY, HOTELS and SYNTH. The web part then requires `budget_s - 15 > 5` (`:947`). On this CPU that is late in the job.
  - (certain) `AGGREGATORS` (`place_verify.py:60-64`) lacks happycow.net, guide.michelin.com, reddit.com and ccTLD variants (tripadvisor.de/.fr). Their titles are usually listicles and are rejected anyway, but they take slots in the top-8 results.
  - (likely) For "vegetarian restaurant Berlin" the top results are mostly guides, so the own-site yield is small. This is a **search-engine limit, not a code bug**.
- **Change:**
  - Call `_veg_osm` once **before** the LLM loop, right after `_seasonal`. It needs no LLM, the AI names come later, and the skip rule still deduplicates.
  - Fetch `max_results=15`.
  - Widen the blocked host list.
  - Add `VegWebReason ∈ {RAN_FOUND, NO_OWN_SITE_RESULTS, NO_MAP_MATCH, NO_TIME, DISABLED}`, and change the notice to "The vegetarian list from the web found no restaurant on its own site this time" (separate from the Overpass notice).
- **Acceptance test:**
  - A slow fake LLM → the web rows are still published before ITINERARY starts.
  - A fixture with only guide results → reason NO_OWN_SITE_RESULTS and the separate notice.
  - The Kopps fixture still passes.
- **Risk:** low. Do not oversell it: named vegetarian places at A2's level need Overpass or a curated list (section 7).

### 7. A review snippet attributed to the wrong place. **do-now**

- **Problem:** B1's "De Koffiehuis" shows "Koffiehuis De Hoek has 339 traveler reviews on Tripadvisor", which is a different venue.
- **Root cause (certain):** `tools/restaurant_research._reviews` (`:181-192`) accepts a result when **all name tokens** occur anywhere in the title and snippet. "De Koffiehuis" reduces to the token `koffiehuis`, so "Koffiehuis De Hoek" passes.
- **Change:** require the folded full name as a contiguous phrase in the title, **and** reject titles whose leading name segment (before ` - `, ` | `, `:`) differs from the folded name by more than the city word or a generic suffix ("restaurant", "cafe").
- **Acceptance test:** "Koffiehuis De Hoek - Amsterdam" is rejected for "De Koffiehuis", and "De Koffiehuis Amsterdam | Tripadvisor" is accepted.
- **Risk:** fewer review lines. That is correct.

### 8. Budget consistency: day-trip transport only in the lean plan, and lean activities not lowered. **do-now (a); (b) is A10.L5**

- **Problem:**
  - B1's lean local transport is USD 86, while the as-planned figure is USD 56. The cheaper plan has a dearer line.
  - Lean activities are USD 120, the same as as-planned, with every lean row "cost unknown".
- **Root cause (certain):**
  - `services/budget.py:558-570` adds `day_trip_transport_pp × day-trip days` only `if lean`. The as-planned plan has the same Keukenhof day trip but no such cost.
  - The lean activities are the table level (A10.L5 was deferred).
- **Change:**
  - (a) Apply the same day-trip transport key to AS_PLANNED, and say it in both descriptions: "includes 1 day trip (rough planning figure)".
  - (b) Do A10.L5 only as far as "free" for DISTRICT, filler and VERIFIED free-class rows. Do not invent prices.
- **Acceptance test:**
  - B1 → as-planned local transport ≥ lean, and both mention the day trip.
  - The lean activities total ≤ the as-planned total.
- **Risk:** the as-planned total goes up by the key (NL USD 30). That is more honest.

### 9. Second-city place checks (English Garden, Nymphenburg unchecked). **later (needs the agent log)**

- **Problem:** B2 Day 6 "English Garden" and Day 8 "Nymphenburg Palace" stay "AI-suggested, may not exist" (UNCHECKED). Berlin's third item on Day 2 (Potsdamer Platz) was checked.
- **Root cause:** likely, not proven. `PlaceVerifier.verify` (`place_verify.py:620-642`) now shares the time and the 12-lookup cap per city, but the itinerary is verified per chunk (`itinerary_places … chunk=`). The Munich chunk probably gets what the Berlin chunk and the dining checks left. The labels are honest.
- **Change:** confirm with the `itinerary_places` and `place_verify` log lines first. If confirmed, give each chunk a share of the cap proportional to its days.
- **Acceptance test:** the existing `test_b2_every_full_day_checked`, extended to a two-chunk run.
- **Risk:** none. This is coverage only.

### 10. Not code: data tasks and the user's decisions. **data task (human) / [ASK]**

- **Overpass (A10.15 [ASK] 3).** This is the single biggest lever. It unlocks the OSM vegetarian list, the generic day trips and fast place checks. Options: approve one additional public instance, or a self-hosted profile. No code cycle can replace it.
- **Cost levels.** The NL April dorm level (USD 55) and food levels explain most of B1's lean gap to A1 (USD 1,114 vs ≈ 805). They are sourced and deliberately high (review 4 false positives). Review them with current hostel and supermarket figures. This is data, not code.
- **H0 to H7** are unchanged:
  - `req.eg.schengen` and `req.lb.schengen` (B2's entry rule is still a draft, so Low confidence);
  - plugs, emergency numbers and the EES note;
  - the DE rail rate (B2's train is "not priced");
  - phrase reviews;
  - seasonal re-reads, plus `weekday` for the Bloemencorso (item 2b).
- **[ASK] D2 policy.** Should an AI restaurant name that was **checked and not found** (Kaiser Kekse & Greens) be hidden, or moved below the search rows, instead of kept and flagged? Today's behaviour is correct under D2. Changing it is the user's call.

---

## 3. Cycle-4 items: fixed vs still open

| Review-4 item | Status | Evidence | Still open |
|---|---|---|---|
| R1 EG entry sites, channel from the official page | **Fixed** | "Found on official page 2 Dec 2026 · Applying for a Schengen visa for the Netherlands in Egypt". Channel VFS Global with the curated note, form consular.mfaservices.nl, no TLS/BLS steps. The visa fee is in "All items" (USD 97.70). | "Not curated yet" note wording; "Live source check" contradiction (item 1d). |
| R2 one rule day per date; rejections do not stop steps | **Fixed** | B1 has Days 1 to 8, and AI hotels and dining ran. | The AI itinerary itself was skipped for time (item 4). |
| R3 place checks during the outage | **Mostly fixed** | B2 Days 1 to 3 and 5 to 6 checked (Reichstag, Marienplatz and Deutsches Museum now VERIFIED with hours). | English Garden and Nymphenburg are unchecked (item 9). |
| R4 web vegetarian rows | **Not observed** | 0 rows in B2, no reason shown. | Item 6. Mostly a data/search limit. |
| R5 seasonal file, base hint | **Fixed for EG, missed for DE** | Keukenhof day trip, the Bloemencorso inside 14 to 18 April, the Haarlem hint (16 vs 28 km). The Fête is correctly absent in B2. | Pergamon not placed, parade on a Wednesday, no near-miss hint (item 2). |
| R6 flight label and low end | **Fixed (EG), defective (open-jaw)** | "USD 323 to 680", "Estimate (distance-based)", lean 323.15. | Wrong-direction teaser in B2; the overview cites 680.41 only (item 5). |
| R7b savings tip | **Fixed** | "Shortening the trip by one night saves roughly 112 USD". | — |
| R8 ind.nl / mfaservices.nl labels | **Fixed** | Both "Official". | — |
| R9 "beer gardens" | **Fixed** | Themes "History & Food" and "Culture & Museums"; no garden theme. | No beer garden in the plan (model). |
| R10 human data | **Open** | B2 entry still "Draft"; no plugs or emergency numbers; train not priced. | Item 10. |
| New in cycle 4 | **Regressions/new defects** | An AI warning on a rule-based itinerary (via meals), OSM links badged as unofficial, the review snippet mismatch, lean transport above as-planned. | Items 1, 7 and 8. |

---

## 4. The lead's specific questions

1. **Why are the Pergamonmuseum and the Fête de la Musique not in the Berlin days?**
   - **Fête:** by design, and correct. The curated row is `city: Berlin`, 21 June 2027, `tags: [nightlife]`. In B2's order, 21 June is a **Munich** day (Berlin 14 to 18, Munich 18 to 22). So `matches()` neither finds the event in the traveller's city nor sees a tag overlap. The test `test_b2_fete_not_inserted_on_munich_day` encodes this on purpose. What is missing is the advice to swap the city order (item 2c).
   - **Pergamon:** a dates or interests problem is ruled out. The window "from 4 Jun 2027" covers the trip, the city is Berlin with FULL days 15 to 17 June, and `museums`/`history` match. The row is dropped **because an ANCHOR needs a geocoded point and a city centre** to be placed (`seasonal.py:276-279`). If its one Nominatim lookup fails, the row vanishes and nothing records why. This path does **not** depend on Overpass, but it does depend on Nominatim answering in the seasonal phase. Which of no hit, `_Down`, a budget refusal or an exception happened in this run cannot be told from the dump or the code alone. Item 2a removes the dependency and adds a per-row reason.
2. **Several AI restaurant names are still "Could not be confirmed".** In B2 this is **one** restaurant ("Kaiser Kekse & Greens") plus one itinerary item ("Munich Art Museum"). The check ran, found nothing, and flagged them, which is the intended D2 behaviour. These names are very likely invented by the 4B model. Hiding them is a policy decision ([ASK] in item 10). The real gap is that no **verified** vegetarian rows replace them (item 6, and Overpass in item 10).
3. **"Not an official site" appears very often.** It is a labelling defect, not a search-link problem: 21 of 23 badges in B2 and 6 of 8 in B1 sit on the "View on OpenStreetMap" evidence link, rendered with the Passport-Index fragment that always shows the warning (item 1a). Plain search links carry no badge.
4. **Overpass still returns 502.** It is still down from this machine. Cycle 4's outage memo and fair ordering reduced the damage (more checked places in B2). But every Overpass-only feature (OSM vegetarian list, generic day trips) stays off. Code cannot fix this. It needs the [ASK] 3 decision.
5. **Case 1 is 304% over budget. Are the lean plan and its honesty right?**
   - The verdict, the arithmetic and the wording are right and honest: "Even the lean version costs about USD 1,114 (223% of your budget) … plan on at least USD 1,114, or raise the budget."
   - The lean flight (USD 323) now matches A1.
   - The remaining gap to A1's ≈ USD 805 is **cost-level data** (dorm, food, activities), plus one code inconsistency: lean transport is above as-planned (item 8).
   - What B1 still lacks against A1 is a "shorter trip" figure (A1: 4 nights ≈ USD 655, still over). That was deferred as A10.L5. It is worth adding only together with item 8.

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Source / method |
|---|---|---|---|
| Total USD 1,521.41 = 680.41 + 385 + 280 + 120 + 56; over by 1,021.41; 304% | B1 | **Right** | Arithmetic |
| All items USD 1,695.18 = 1,521.41 + 97.70 (EUR 90 × 1.0856) + 76.07 (5%) | B1 | **Right** | Arithmetic |
| Lean USD 1,114.15 = 323.15 + 385 + 200 + 120 + 86; 223%; insurance 55.71 | B1 | **Arithmetic right.** Transport 86 includes day-trip transport that as-planned omits (item 8). | Arithmetic; `budget.py:558-570` |
| Low end USD 323.15 = 281 (Expedia round trip CAI→AMS) × 1.15 | B1 | **Right**, and consistent with A1's USD 330 lean flight | Arithmetic; A1 §6 |
| "Shortening by one night saves roughly 112 USD" | B1 | **Right** (55 + 35 + 15 + 7) | `cost_levels` NL budget |
| Haarlem about 16 km on average vs Amsterdam about 28 km | B1 | **Plausible** (Keukenhof about 26 km and Noordwijk about 30 km from Amsterdam; both 14 to 18 km from Haarlem) | Straight-line estimate |
| Keukenhof 18 Mar to 9 May 2027 | B1, A1 | **Right** (verified on keukenhof.nl in A10.0c) | A10.0c |
| Flower Parade on Sat 17 Apr 2027 | A1 | **Not stated by the organiser for 2027.** The page gives the festival window (14 to 18 April) and "every year on a Saturday", so 17 April is an inference, though a strong one. B1's "parade day not stated yet" is correct. Its placement on Wednesday is not (item 2b). | A10.0c |
| Egyptian citizens need a Schengen C visa; apply at VFS Cairo; form on consular.mfaservices.nl | A1, B1 | **Right** | netherlandsworldwide.nl apply-egypt (A10.0c) |
| Total USD 2,387.46 = 559.94 + 540 + 540 + 450 + 225 + 72.52; left 112.54; 95% | B2 | **Right** | Arithmetic |
| All items USD 2,604.53 (+ 97.70 + 119.37) | B2 | **Right** | Arithmetic |
| Lean USD 937.90 = 282.90 + 140 + 140 + 225 + 96 + 54; 38%; insurance 46.90 | B2 | **Arithmetic right; the flight input is wrong-direction** (item 5) | Arithmetic; `_figure_low` |
| "Dorm bed … saves about USD 800" | B2 | **Right** (1,080 − 280) | Arithmetic |
| Low end USD 282.90 | B2 | **Not reproducible from the displayed observations.** The only round-trip teaser shown is USD 263, MUC-origin. | Dump; `_figure_low` |
| Pergamonmuseum reopens 4 Jun 2027; Fête de la Musique Berlin 21 Jun 2027, 14:00 to 22:00, free | A2 | **Right** | smb.museum, berlin.de (A10.0c) |
| A2: arrive MUC and end in Berlin to catch the Fête | A2 | **Right as advice.** B2's order (Berlin first) is also valid; it just misses the Fête. | Item 2c |
| "Koffiehuis De Hoek has 339 traveler reviews" describes "De Koffiehuis" | B1 | **Wrong venue** | `restaurant_research._reviews` token match (item 7) |
| "Kaiser Kekse & Greens" exists | B2 (AI) | **Not found on OSM or an official site; almost certainly invented.** Correctly flagged. | Place check result on the page |
| "The day-by-day plan was written by an AI model" (B1) | B1 | **Wrong**: the itinerary is rule-based | `enrich.py:1263-1265` (item 1b) |

---

## 6. False-positive checks (looked wrong, is not)

- **No Fête de la Musique in B2:** correct. 21 June is a Munich day in the user's own order. Inserting it would be a false event.
- **"Kaiser Kekse & Greens" and "Munich Art Museum" "Could not be confirmed":** the check worked. The label is the intended D2 behaviour.
- **"Not an official site" is technically true for openstreetmap.org.** The defect is that it is a warning badge on positive evidence, not that the statement is false (item 1a).
- **B1 "Over budget by USD 1,021" and "Even the lean version … USD 1,114":** both are the right verdict. The size of the lean figure comes from sourced cost levels, not from a code error.
- **B2 entry "Draft, verify at the official source", confidence Low:** correct while `req.lb.schengen` is a draft (H1).
- **B1 "9 checklist items … shown as VERIFY":** correct. They are draft Visa-Code rows awaiting review.
- **B2 "Within budget before travel between cities":** the A9.8 margin guard is working (USD 112.54 < 578 km × rail rate).
- **B2 Munich "No AI suggestions … use the areas":** the designed coverage note in area mode.
- **"Link did not respond when checked" on eur-lex.europa.eu:** the link checker reports what it saw. EUR-Lex often refuses automated checks, and the label already says the link may still work.
- **B1 Keukenhof "Found on OpenStreetMap" while Overpass is down:** correct. The seasonal geocode uses Nominatim, not Overpass.

---

## 7. Is a further cycle worthwhile?

**Yes, but only one short hygiene cycle, and then stop code cycles.**

- **Items 1 to 3 and 5 to 8** are certain, small, offline-testable fixes. They remove the contradictions a user notices first: labels, order, a wrong review, a wrong-direction low end, a dearer lean line. Item 4 (chunk fallback) is the one change that can put AI text back into B1's itinerary, within the model's limits. Together this is roughly one wave of small tasks, with no contract change except two optional curated-file fields (`in_city`, `weekday`), a `VegWebReason` enum if exposed, and a new INFO warning code.
- **What another code cycle will not fix:** the remaining usefulness gap to A1/A2:
  - named vegetarian restaurants, hostels by name and carriers by name;
  - day plans with an anchor sight and a beer garden every day;
  - EgyptAir/Transavia/Eurowings options with fares.

  These are bounded by:
  - **the Overpass outage**, a user decision (A10.15 [ASK] 3);
  - **the 4B CPU model**, which in B1 could not even start the itinerary in time and writes thin Munich days in B2;
  - **no fare source** (Amadeus Self-Service shut down; teasers only);
  - **human data tasks**: H0 to H7, the cost levels, more seasonal rows under the "official page, fetched, dated" rule.
- **Recommendation:** run the hygiene cycle (items 1 to 8). Then move the effort to:
  - (a) the Overpass decision;
  - (b) the H0 to H7 owners and a cost-level review;
  - (c) optionally, a larger or GPU-hosted model (`make up-gpu` / `make up-hostllm`) if richer day plans matter.

  A sixth review cycle on code alone would mostly re-find the same data and model limits.

## 8. Constraints reminder for implementers

- **Hosts.** No new network host. Items 1 to 8 use only SearXNG, Nominatim (per name, 1 per second, within `place_verify_max_nominatim` and `seasonal_max_lookups`) and the existing allowlisted official pages. Organiser URLs stay link-only. No Wikipedia or Wikivoyage. No retry after a 403, 429 or challenge.
- **No PII.** Logs carry ISO2 codes, enums, counts, hosts and curated row ids only. They never carry place names from the model or traveller data. Extend `test_logging_redaction` for the new `seasonal_row` and `veg_web` reason lines.
- **Contract.** Any new enum or field (a `VegWebReason` if exposed, a new warning code) goes into `contracts/`, the Pydantic models and the Java records together, followed by both test suites. `in_city` and `weekday` are curated-file fields: update the loader validation and regenerate CHECKSUMS (fail closed). `weekday` is set only when the official page states it.
- **Labels.** Never remove an "AI-suggested" or "Could not be confirmed" label from an unverified item. Item 1 only stops showing those labels on items that **were** verified, and stops showing the warning badge on evidence links.
- **Unchanged:** HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, secrets from env only, and only `web` published, on 127.0.0.1.
- **Security:** no critical or high security issue was found in what I reviewed (two plan outputs and the code paths above). The review-snippet mismatch (item 7) is an integrity issue, not a security issue.
