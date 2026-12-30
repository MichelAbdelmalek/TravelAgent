# Cycle review 6: Cairo to Amsterdam and Beirut to Berlin/Munich (after cycle 5 / A11)

Two briefs, reviewed on 2026-12-03. They are the same briefs as review 5:

- **Case 1, EG→NL:** 1 adult, Egyptian passport. Cairo to Amsterdam, 12 to 19 April 2027. Interests: tulips, Keukenhof, flower markets. No diet. USD 500.
- **Case 2, LB→DE:** 1 adult, Lebanese passport. Beirut to Berlin and Munich, 14 to 22 June 2027. Interests: museums, history, beer gardens. Vegetarian. USD 2,500.

Sources:

- **A1 / A2** are the independent reference plans (`scratchpad/cycle1/opus_plan.md`, `scratchpad/cycle2/opus_plan.md`).
- **B1 / B2** are the outputs after five cycles (`scratchpad/cycle2/eg_c5.txt`, `scratchpad/cycle2/lb_c5.txt`). The baselines are `eg_c4.txt` and `lb_c4.txt`.

Method: I diffed c4 against c5 and traced every new finding to code on `main`. No code was changed and no container was run. "Certain" means I read the code path that produces the output. "Likely" means the code makes it very probable, but proof needs the agent log, and no logs or export.json were saved for these runs.

**Short answer:**

- **A11 worked on what it targeted.**
  - The "Not an official site" badge now appears only twice per page: the legend and the Passport Index link.
  - Pergamonmuseum is on Berlin Day 4.
  - The Bloemencorso is on Sat 17 April and cites the organiser's Saturday rule.
  - The near-miss hint for the Fête de la Musique is shown.
  - Day items are in time order, and the Keukenhof day has no filler lines.
  - The 15 empty meal rows are gone.
  - The lean heading reads "Lowest plausible". The day-trip line is in the as-planned budget, so planned and lean transport are both USD 86.
  - B2 got an AI day plan with 9 days and 11 verified places.
  - `VEG_WEB_NONE` now says why there are no web vegetarian rows.
- **Four code defects are new or newly visible, and all are small:**
  1. The AI visa summary prints internal ids ("de.passportrules, de.passportcopy …").
  2. The AI overview gives the teaser low end as the flight price ("USD 263.35 per person").
  3. A Chinese character leaks into an itinerary row ("Mun或").
  4. The web vegetarian search can only ever find a few own-site results. Its queries are English-only and it reads only 8 results per query. A title in the common "keyword | brand" form is rejected.
- **Case 1's AI content went backwards** (itinerary, food and overview all rule-based, with no reason shown). The cause cannot be told from the dump. It needs one log read, not a guess.
- **Verdict:** two important code-fixable gaps remain, and both are tiny correctness fixes: items 1 and 2. One gap could add useful content: the vegetarian web query, item 3. Do these as **one last patch set** (items 1 to 4, 6 and 7; about one engineer-day, no contract change, no new host). Check it with one rerun of both briefs. **Then stop code cycles.** Do not write a review 7. What is left after that is Overpass, the model, fares and human data (section 7).

---

## 1. Verdict by dimension

### Case 1: Cairo to Amsterdam (A1 vs B1)

| Dimension | Better | Why (c5 evidence) |
|---|---|---|
| Visa / entry | **Tie** | Unchanged and right: "Found on official page 3 Dec 2026", VFS Cairo, the form on consular.mfaservices.nl, and the timeline. The live-check sentence is now consistent: "The entry rule above was read from an official page for this plan …". The passport-index wording no longer reads like a fault. The AI document-pack text now runs (the cd8aa01 token fix), but it repeats itself: "application form (Completed and signed application form)" (item 1). A1 adds the VFS fee (EGP 1,410). |
| Flights | **A1** | The card shows "USD 323 to 680". The highlights now show the range: "about 323.15 USD to 680.41 USD (estimate; low end from teaser prices)". EgyptAir and Transavia non-stop are still absent (no fare source). "Most comfortable: AF, about 33952.00 EGP" has no USD and no thousands separator (cosmetic). |
| Base, day trips, events | **A1, close** | The Haarlem hint and the Keukenhof day trip are shown. The Bloemencorso is on **Day 6, Sat 17 Apr**, with "The organiser says it takes place on a Saturday; the only Saturday in your dates is 17 April". Day 6 still keeps the Amsterdam filler lines around a parade that runs from Noordwijk to Haarlem (cosmetic). |
| Itinerary content | **A1 (by far)** | Still rule-based. "The itinerary tab shows search links only (no AI text)". In c4 the reason was "skipped … not enough time". In c5 no reason is given, so the step ran and failed, timed out, or raised an error (item 5). Days 3 to 8 each have the same two search lines. |
| Hotels | **A1** | AI areas De Pijp, Jordaan and Oud-Zuid. In c4 they were found on OSM. In c5 they were **not checked** ("Places for stays could not be checked against OpenStreetMap this time"), which is variance in the place-check budget. Labels are honest. A1 names hostels and the 2027 tax changes (data). |
| Food | **A1** | The AI dining step also produced nothing in c5: "The food tab shows search links only". Only one search row is left. This removed the c4 review-mismatch problem by accident. A11.7 could not be observed live. |
| Budget verdict | **Tie** | USD 1,551.41 = 680.41 + 385 + 280 + 120 + 56 + 30 (day trip). Over by 1,051.41 (310%). "Not feasible" matches A1. |
| Lean plan | **A1, B1 honest** | "Lowest plausible for these dates: USD 1,114.15". Planned and lean local transport are both USD 86, so the c4 inversion is fixed. "Shortening the trip by one night saves roughly 112 USD" is shown. The gap to A1's ≈ USD 805 is cost-level data (H8). |
| Essentials | **A1** | Search links only. Plugs, 112 and OVpay are human data (H2, H3). |
| Honesty / labels | **B1** | No contradictory labels are left. One new gap: a failed AI step and a deliberately rule-based step look the same to the user (item 5). |

### Case 2: Beirut to Berlin and Munich (A2 vs B2)

| Dimension | Better | Why (c5 evidence) |
|---|---|---|
| Visa / entry | **B2 (checklist), but one visible defect** | VFS, videx, the 18 reviewed items and the dates are good. The AI pack text reads: "Prepare the Valid passport, de.passportrules, de.passportcopy, de.form, de.photo, … de.fundingsponsor, de.insurance". That is **internal ids on the most important tab** (item 1). The entry rule is still a draft (H1). |
| Flights | **A2** | "USD 263 to 560". TK via IST disappeared this run (search variance). The only round-trip observation shown is the MUC-origin $263, but 263.35 = 229 × 1.15 (DE June is a peak month), so the low end came from an observation **that is not shown** (item 6). Then the **AI overview** says "Flight from BEY to BER with estimated price of USD 263.35 per person". That is half the as-planned figure of USD 559.94 (item 2). A2: open-jaw USD 450 to 750. |
| City split, events | **A2, gap closed on advice** | Pergamonmuseum is on Day 4 (Thu 17 Jun, Berlin) with the SMB source. The hint "Visiting Munich first and Berlin second would include it" is A2's key routing advice. Day 4 still keeps a "Things to do in Berlin" filler next to Pergamon, and Pergamon sits on Museum Island, which is already Day 1 (cosmetic). |
| Hotels | **A2** | Berlin: Mitte, Prenzlauer Berg and Kreuzberg found on OSM. Munich: "Marienplatz", flagged **"Could not be confirmed on OpenStreetMap"**, although Marienplatz is VERIFIED on the same page in the itinerary (item 7). "Oberaudorf" is a village about 80 km away and is unchecked (model; honestly labelled). A2 names Wombat's, a&o and Meininger (data). |
| Itinerary | **A2, B2 better than c4** | Brandenburg Gate, Museum Island, Wall Memorial, Potsdamer Platz, Reichstag, Cathedral, Marienplatz, Nymphenburg and Deutsches Museum are all verified, with hours where OSM has them. The order is right and the transfer comes first on Day 5. Defects: "Museum of Fine Arts", location **"Mun或"**, which also appears in the Google Maps link (item 4). Several "dinner / night walk / food tour" fillers remain (model). There is still no beer garden although it is a stated interest (model). |
| Restaurants | **A2 (by far)** | Two AI names: "Kaiser Kellner" (checked, not found) and "Biergarten Vegetarian" (generic and not even checked) (item 4). Zero web rows, now explained: "Web search found no vegetarian restaurant on its own website this time, only guides and review sites". See item 3 for why that is mostly built into the code. A2 names Kopps, Cookies Cream, Tian, Prinz Myshkin and Max Pett. |
| Budget | **B2** | USD 2,387.46, within budget before travel between cities, USD 112.54 left. Unchanged and right. |
| Lean plan | **A2** | USD 918.35 = 263.35 + 140 + 140 + 225 + 96 + 54. "Lowest plausible" is the honest label now. But the flight input is a round-trip teaser (not open-jaw) whose source is not shown, and the dorm and food levels are low against A2's dorm variant (≈ USD 1,670). That is item 6 and H8. |
| Essentials | **A2** | The Deutschlandticket row is good. The rest is human data. |
| Honesty / labels | **B2, with two leaks** | The badges are fixed. The internal ids in the visa text and the overview's price statement are the only places where B2 now **misstates** something (items 1 and 2). |

**Overall:** the deterministic layer (visa rules, dates, budget arithmetic, seasonal placement, labels) is now correct in both cases. The defects left are **leaks in validators of LLM text** (ids, a number's role, foreign script) and **one search step that is built to find almost nothing**. The content gap to A1/A2 is now almost entirely Overpass, the 4B CPU model, fares and curated data.

---

## 2. Ranked enhancements (max 8; code-fixable first)

### 1. The visa explanation leaks internal document ids. **do-now (certain, trivial)**

- **Problem:** B2's "Make your file complete and consistent" text lists "de.passportrules, de.passportcopy, de.form, de.photo, de.fee, de.flight, de.accommodation, de.tiesfinancial, de.fundingsponsor, de.insurance". B1's text has "(Completed and signed application form)" right after the same name.
- **Root cause (certain):** `orchestration/visa_explain.py:180` uses `_ID_RE = (?<![A-Za-z0-9_.])[a-z]{3,}\.[a-z_]{3,}…`, and the payload sends `[id, name, status]` (`:149`). There are two holes:
  - (a) `[a-z]{3,}` needs a prefix of at least 3 letters, so every 2-letter country id (`de.form`, `nl.form`) passes. `schengen.passport` was caught and replaced, which is why "Valid passport" appears.
  - (b) `_replace_doc_ids` runs **after** `clean_llm_text` (`:208-211`). `clean_llm_text` strips `_` (`synthesizer._MD_CHARS_RE = [*_`#>|~]+`), so `de.passport_rules` reaches the matcher as `de.passportrules` and could not be mapped to its name even with a fixed regex.
- **Change:**
  - Run `_replace_doc_ids` on the raw summary **before** `clean_llm_text`.
  - Use `[a-z]{2,}` in `_ID_RE`.
  - Also match the underscore-less form of a sent id (a map from `id.replace("_","")` to the name).
  - After the substitution, collapse "X (X)" where both sides fold equal.
  - An id-shaped token that was not sent still rejects the text (DOC_ID), as today.
- **Acceptance test:**
  - `test_two_letter_ids_replaced`: a reply with "de.form, de.passport_rules" becomes the two document names.
  - `test_underscore_stripped_id_replaced`: "de.passportrules" becomes "Passport conditions …".
  - `test_unknown_two_letter_id_rejected`: "xx.made_up" gives `DOC_ID`.
  - `test_name_then_id_not_doubled`.
  - B2 rerun: no `\b[a-z]{2,}\.[a-z_]+\b` token in the explanation.
- **Risk:** none. The fallback stays the rule-based text.

### 2. The AI overview states the teaser low end as the flight price. **do-now (certain, small)**

- **Problem:** B2's overview highlight says "Flight from BEY to BER with estimated price of USD 263.35 per person". The card says "USD 263 to 560", and the budget uses USD 559.94. The overview halves the biggest cost.
- **Root cause (certain):** A11.5c added `price_low` to `flights_summary_payload` (`synthesizer.py:101`), and the SYNTH overview reads the same facts. The only number check is `numbers_grounded`, which tests whether the number occurs in the facts at all. It does not check the number's role. A 4B model picks the lower number.
- **Change:**
  - Do not send `price_low` to SYNTH. Keep it for the deterministic highlights (`fallbacks.deterministic_highlights` already prints the range correctly).
  - Or, cheaper and stricter: in the SYNTH validator, reject a text that contains the `price_low` integer unless the figure's integer also appears within 40 characters, so it is a range.
  - Apply the same rule to the FLIGHTS_SUMMARY validator.
- **Acceptance test:**
  - `test_overview_low_end_alone_rejected`: an LLM reply "estimated price of USD 263.35" with figure 559.94 and low 263.35 is rejected and falls back.
  - "USD 263 to 560" is accepted.
  - B2 rerun: the overview does not cite 263 without 560.
- **Risk:** slightly more SYNTH fallbacks. That is correct.

### 3. Web vegetarian rows: the step is built to find almost nothing. **do-now (certain on the mechanism; live yield unknown)**

The lead asked whether `NO_OWN_SITE_RESULTS` (searches=4, candidates=0) is a code defect. **Partly yes.** The filters are not wrong, but the query and the title parsing cut the yield by design. I found no bug that throws away a good own-site result that was actually returned. I did find three constraints that make own-site results rare, and one gap that would mislabel a review site as an "own website".

- **Evidence:** `tools/veg_candidates.py`.
  - `queries_for` builds only "vegetarian restaurant {city}" and "vegan restaurant {city}", in English, for German cities.
  - `find_web_veg` asks for `max_results=8`.
  - `name_from_title` takes only the segment **before** the first separator.
  - `candidates_from_results` blocks `AGGREGATORS | official.commercial`. Neither list contains happycow.net, guide.michelin.com, reddit.com or ccTLD review hosts (tripadvisor.de, tripadvisor.fr). `review_platforms_never_fetch` lists only `.com` hosts.
- **Root cause:**
  - (a) **Query language (certain).** English queries for Berlin and Munich return mostly English guides and listicles (HappyCow, Time Out, Tripadvisor, Michelin, visitBerlin). All of them are correctly rejected as aggregators or listicles. German restaurant sites are in German, and `diet_terms.yaml` already holds "vegetarisch", "vegan" and "vegane".
  - (b) **Title parsing (certain).** Own sites very often use the SEO form "Veganes Restaurant Berlin | Kopps" or "Vegan Restaurant Munich – Max Pett". The left segment is generic, so `is_generic_name` drops it, and the brand on the right is never tried.
  - (c) **Depth (certain).** SearXNG returns about 20 to 30 results per page across brave, bing and yahoo. The step reads 8, so a second-page own site is never reached. The extra results cost nothing: same request, no new query.
  - (d) **Mislabel risk (certain, not seen in this run).** A HappyCow detail page titled "Kopps - Berlin Restaurant - HappyCow", or a tripadvisor.de page, passes the host filter. The row would then say "Found on its own website", which is false.
- **Change (no new host, no new query count):**
  - (a) When the stay country has a local diet word in `diet_terms.yaml`, the **second** query becomes local, for example "vegetarisches Restaurant {city}" (country DE/AT/CH) or "vegetarisch restaurant {city}" (NL). The first stays English. Still 2 queries per city. Add German and Dutch listicle words to `_LISTICLE`: `besten`, `die besten`, `tipps`, `restaurants in`, `beste`, `top`.
  - (b) `name_from_title`: when the left segment is generic or a listicle, try the **last** segment. Accept it only if it is not generic, not the city and not a host brand (for example "HappyCow" or "Tripadvisor").
  - (c) `max_results=20`. The lookups stay capped by `veg_web_max_per_city` (6) and the 15 s deadline.
  - (d) Add `happycow.net`, `guide.michelin.com`, `reddit.com`, `tripadvisor.*` and `yelp.*` (by second-level label) and `thefork.*` to the blocked set.
- **Acceptance test:**
  - Fixture "Veganes Restaurant Berlin | Kopps" on kopps-berlin.de gives the candidate "Kopps".
  - "Kopps - Berlin Restaurant - HappyCow" on happycow.net gives no candidate.
  - A tripadvisor.de result gives no candidate.
  - "Die 10 besten vegetarischen Restaurants in Berlin" gives no candidate.
  - The query list for DE is `["vegetarian restaurant Berlin", "vegetarisches Restaurant Berlin"]`.
  - The existing Kopps fixture and the `VEG_WEB_NONE` tests stay green.
- **Risk:** low. Every row still needs a Nominatim VERIFIED match. **Do not oversell it:** realistic live yield is 0 to 3 rows per city. A2-level lists need Overpass `diet:vegetarian` tags or a curated list.
- **Other approved routes, checked:**
  - **Restaurant own sites:** this item.
  - **Press/blog pages:** approved in A6 only for **review text about an already named restaurant** (`"{name}" {city} review`, at most 2 fetches). Reading press listicles to **discover** names is a new use. It needs the LLM to extract names, so it needs a user decision ([ASK] in section 7) even though the hosts are the same kind.
  - **Snippets of guide results** (allowed, never fetched): pulling names out of free text is fragile. I do not recommend it.
  - **Review sites:** never fetched. That stays.
  - **Nominatim:** has no diet tags, so it cannot find vegetarian places on its own.

### 4. Model-text hygiene: foreign script and generic restaurant names. **do-now (certain, small)**

- **Problem:** B2 Day 8 shows "Museum of Fine Arts", location "Mun或", and the map link "Google Maps: Mun或". The AI restaurant "Biergarten Vegetarian" is shown as a name, and it was not even place-checked.
- **Root cause (certain):**
  - `synthesizer.clean_llm_text` strips URLs, HTML and markdown but has no script check, so a Qwen token-sampling slip (a CJK character) reaches the page and a link.
  - `tabs.is_generic_name` uses `_generic_words()`, which does not contain "biergarten" (or "Bierhalle", "Wirtshaus", "Gasthaus").
- **Change:**
  - In `clean_llm_text`, when `output_language` uses Latin script, remove the characters of the Han, Hiragana, Katakana and Hangul blocks. In the itinerary and dining parsers, drop a place or location field that changed because of this, and fall back to the city.
  - Add the local generic venue words to the generic list (data, in the same file that feeds `_generic_words`).
- **Acceptance test:**
  - "Mun或" becomes "Mun". The parser then replaces it with the day's city, so the map link says "Munich".
  - "Biergarten Vegetarian" is generic and gets no named row.
  - Arabic output (`output_language=ar`) is unaffected.
- **Risk:** none for Latin-script outputs.

### 5. Case 1's AI steps fail silently, two runs in a row. **investigate first (needs the agent log); then a small code fix**

- **Problem:** in B1, ITINERARY, DINING and SYNTH are all rule-based. There is no "skipped" message and no `MODEL_UNRELIABLE` message. VISA_EXPLAIN, FLIGHTS_SUMMARY and HOTELS did run. In c4, ITINERARY was skipped for time. In B2, the same code produced a full AI itinerary.
- **Root cause (not provable from the dump):** `enrich.py:320-331` sends a `TimeoutError`/`TokenBudgetExceeded` (tab reason `TIMEOUT`) and any other exception to `continue` without adding to `steps_skipped`. An INVALID or REJECTED outcome also shows only `rule_based_warning`. So "timed out", "failed our checks" and "error" all render as "shows search links only".
  - In `_itinerary_chunked` (`:583-586`), a per-chunk `TimeoutError` **continues to the next chunk**. With `LLM_TIMEOUT_S=240` on CPU, each timed-out chunk can burn up to 4 minutes of the LLM phase. That would also starve DINING and SYNTH. This is plausible for B1, not proven.
- **Change:**
  - (a) First, read one EG run's log: `tab_chunk_generated`, `tab_generated`, `enrich_step_failed` and `llm_step_skipped` (enum lines only).
  - (b) Code: after a per-chunk `TimeoutError`, stop new chunks (`stopped_for_time = True; break`) instead of continuing. The A11.4 partial publish then keeps any good day.
  - (c) Give the rule-based warning a reason suffix from `tab_reasons`: TIMEOUT gives "(the AI model took too long)", and a reject gives "(the AI text failed our checks)". These are fixed texts.
- **Acceptance test:**
  - A fake LLM that times out on chunk 2 makes exactly 2 chunk calls and publishes chunk 1 as a partial.
  - The warning text for `tab_reasons[ITINERARY] == "TIMEOUT"` contains "took too long".
- **Risk:** none. Do (a) before (b), so the fix matches the cause.

### 6. The flight low end's source is not visible. **do-now (small; likely)**

- **Problem:** B2's "Price sources" list shows 5 observations. The only round trip in it is MUC-origin $263. A11.5a excludes that one for an open-jaw, and its value × 1.15 would be 302.45, not 263.35. So the low end (229 × 1.15) comes from an observation the page does not show. The note says "(6 sources)" while only 4 usable observations are listed.
- **Root cause (likely):** the observation behind `figure_low` is either outside the rendered list or dropped between `_build_option` (`price_observations=items[:10]`) and the page, for example by URL provenance in postprocess. Which of the two cannot be told without export.json.
- **Change:** put the observations used for `figure_low` first in `price_observations` and mark them (an internal sort only; no new field). Assert that the rendered list contains a ROUND_TRIP, `from_origin` observation whenever `figure_low` is set. If provenance drops it, drop `figure_low` too (fail closed).
- **Acceptance test:**
  - A fixture with 12 observations where the qualifying round trip is the 12th: it is rendered first.
  - A dropped source gives `figure_low is None`.
- **Risk:** fewer low ends. That is correct.

### 7. A real square is labelled "Could not be confirmed" as a hotel area. **do-now (likely, one line)**

- **Problem:** B2 Munich hotels: "Stay around Marienplatz … Could not be confirmed on OpenStreetMap". The itinerary on the same page has Marienplatz VERIFIED.
- **Root cause (likely):** `place_match.type_consistent("area", …)` (`place_match.py:165-169`) accepts `place=square` but not `highway=pedestrian`. Nominatim returns Munich's Marienplatz as a pedestrian highway area. The `attraction` kind accepts it (`:162`).
- **Change:** accept `highway=pedestrian` (with `area=yes` or as a polygon) for `area`.
- **Acceptance test:** a Nominatim fixture `class=highway type=pedestrian name=Marienplatz` gives an area VERIFIED.
- **Risk:** none.

### 8. Not code: the levers that close the rest of the gap. **[ASK] / data task (human)**

See section 7. These are Overpass, the model size, a fare source, H0 to H8, and the press-listicle discovery decision.

---

## 3. Cycle-5 items (A11): fixed vs still open

| A11 item | Status | Evidence in c5 | Still open |
|---|---|---|---|
| A11.1a OSM link without the badge | **Fixed** | "Not an official site": 2 per page (legend and the Passport Index link). It was 8 / 23. | — |
| A11.1b no AI warning on a rule itinerary | **Fixed** | B1: only "itinerary tab shows search links only". No MEDIUM AI warning. | — |
| A11.1c verified restaurant notes | **Not observable** | No verified AI restaurant in either run. | — |
| A11.1d live-check sentence | **Fixed** | "The entry rule above was read from an official page for this plan …" | — |
| A11.1e passport-index wording | **Fixed** | "This installation does not include a passport-index table …" | — |
| A11.2a Pergamon `in_city` | **Fixed** | B2 Day 4: "Pergamonmuseum (reopened …) from 4 June 2027", SMB link. | Filler line on the same day (cosmetic). |
| A11.2b weekday | **Fixed** | B1 Day 6, 17 Apr, with the Saturday sentence. | — |
| A11.2c near-miss hint | **Fixed** | "Visiting Munich first and Berlin second would include it." | — |
| A11.3 order, fillers, meal rows | **Fixed** | Morning before Evening everywhere. Keukenhof day is clean. 0 "No researched restaurant" rows. No "paid item(s) dropped". | — |
| A11.4 1-day chunk retry | **Not exercised in B1** | B1 shows no "skipped" message, so the scheduler did not refuse (or the step failed some other way). B2's AI itinerary ran. | Item 5 (silent failure, per-chunk timeout). |
| A11.5a open-jaw low end | **Partly** | The MUC teaser can no longer be the low end (263 × 1.15 ≠ 263.35). | The real source is not visible (item 6). |
| A11.5b "Lowest plausible" | **Fixed** | Both lean headings. | — |
| A11.5c range in highlights | **Fixed (rule), regressed (AI)** | B1 deterministic highlight shows the range. | B2 AI overview cites the low end alone (item 2). |
| A11.6 day-trip transport | **Fixed** | B1 planned line "Day-trip transport … USD 30". Planned = lean = 86. | — |
| A11.7 review title match | **Not observable** | No AI dining row in B1. | — |
| A11.8 `VEG_WEB_NONE` | **Fixed** | B2: "Web search found no vegetarian restaurant on its own website this time …" | Yield is built-in low (item 3). |
| Overpass | **Still down** | "The map service was busy …" in both runs. | [ASK] 1. |

---

## 4. The lead's specific question: why does the web vegetarian step find zero?

- **What the log line means:** `searches=4 candidates=0` means 2 queries per city ran and none of the up to 32 results passed `candidates_from_results`. The path that rejects them is right for what came back: listicles ("best", "top 10", "restaurants in") and aggregator or commercial hosts.
- **Why "zero" is expected rather than unlucky:**
  1. English-only queries for German cities.
  2. Only 8 of about 20 to 30 returned results are read.
  3. A brand on the right of the title ("… | Kopps") is never tried.
- **Is it a code defect?** It is not a bug in the filters. It is a **query-construction and parsing limit** in code, and it is fixable without a new host or query (item 3).
- **The false-positive hole:** HappyCow and ccTLD Tripadvisor pages are not blocked, so a widened search could mislabel them as "own website". Item 3d closes it before item 3a-c widens anything.
- **Another approved route:** only the restaurant's own site, through better queries. Discovering names from press or blog listicles would reuse an approved fetch class for a **new purpose** (A6 approved them for review text about a named place), so it needs the user's yes. Review sites stay deep-link only.
- **Expected effect:** a few verified rows per city at best. A2-level lists (Kopps, Tian, Prinz Myshkin, Max Pett) come reliably only from the Overpass `diet:*` list, which is already built and waiting on [ASK] 1, or from a curated city list (data).

---

## 5. Claims checked: who is right

| Claim | In | Verdict | Method |
|---|---|---|---|
| Total USD 1,551.41 = 680.41 + 385 + 280 + 120 + 56 + 30; over by 1,051.41; 310% | B1 | **Right** | Arithmetic |
| All items USD 1,726.68 = 1,551.41 + 97.70 + 77.57 (5%) | B1 | **Right** | Arithmetic |
| Lean USD 1,114.15; transport 86 = planned 86 | B1 | **Right**; the A11.6 guard holds | Arithmetic |
| Bloemencorso parade on Sat 17 Apr | B1, A1 | **Inference stated as such** ("the organiser says … Saturday; the only Saturday …") | A11.2b |
| Pergamonmuseum reopens 4 Jun 2027 | B2, A2 | **Right** | smb.museum (A10.0c) |
| Fête de la Musique Berlin 21 Jun; the reverse order would include it | B2, A2 | **Right** (Munich 14 to 18, Berlin 18 to 22 puts 21 June in Berlin) | `day_infos` reasoning |
| Total USD 2,387.46, USD 112.54 left | B2 | **Right** | Arithmetic |
| Lean USD 918.35 = 263.35 + 140 + 140 + 225 + 96 + 54 | B2 | **Arithmetic right.** The flight input's source is not shown (item 6), and it is a round trip, not the open-jaw. | Arithmetic; `_figure_low` |
| "Flight from BEY to BER with estimated price of USD 263.35 per person" | B2 (AI overview) | **Wrong role**: that is the teaser low end. The estimate is USD 559.94. | Item 2 |
| "Prepare the Valid passport, de.passportrules, …" | B2 (AI visa) | **Defect**: internal ids | Item 1 |
| "Marienplatz … could not be confirmed on OpenStreetMap" | B2 hotels | **Wrong**: it exists and is verified in the itinerary | Item 7 |
| "Kaiser Kellner", "Biergarten Vegetarian" exist | B2 (AI) | **Almost certainly invented.** The first is correctly flagged. The second is generic and unchecked. | Item 4 |
| "Mun或" | B2 (AI) | **Garbage token** | Item 4 |
| A1 lean ≈ USD 805; A2 open-jaw USD 450 to 750; A2 dorm total ≈ USD 1,670 | A1, A2 | **Plausible**. They explain why B1 is higher and B2 lower than reality: cost-level data (H8) and a round-trip teaser. | Reference plans |

---

## 6. False-positive checks (looked wrong, is not)

- **No Fête item in B2:** correct. 21 June is a Munich day in the user's order, and the hint explains the swap.
- **B1 Bloemencorso on a Saturday that the organiser has not confirmed for 2027:** the text says it is derived.
- **"Not an official site" still twice:** both are intended: the legend, and the Passport Index checker, which is not official.
- **No vegetarian map list:** the Overpass outage, correctly announced. Separate from item 3.
- **TK disappeared from B2 flights:** search-result variance (3 searches this run). No code path removed it.
- **B1 hotel areas "may not exist" (found on OSM in c4):** place-check budget variance, with the `PLACE_VERIFY_UNAVAILABLE_HOTELS` notice shown. Honest.
- **B2 "Oberaudorf" not dropped as "elsewhere":** the drop needs a geocode, and the check did not reach it. The label says "may not exist, verify". This is a model problem, not a code problem.
- **B2 entry "Draft, verify":** correct until H1.
- **"Within budget before travel between cities" in B2:** the A9.8 margin guard is working.

---

## 7. Is a further cycle worthwhile?

**One last patch set, then stop code cycles.**

- **Still important and code-fixable: two items, both tiny and certain.**
  - Item 1: internal ids in the visa text.
  - Item 2: the overview misstates the flight price.
  - Each is a validator change of a few lines with offline tests.
- **Worth doing in the same patch:**
  - Item 3, the vegetarian query and parsing: the only code change that can add real content.
  - Item 4, foreign script and generic names.
  - Item 6, low-end provenance.
  - Item 7, the Marienplatz area class.
  - Item 5 (b)/(c), only after the log read in item 5 (a).
  - In total about one engineer-day. No contract change, no new host, no new config.
- **Verification:** one rerun of both briefs with `make lint`, `make test-py` and `make test-java`. **No review 7.** Every remaining gap after that is outside code.
- **Non-code levers, ranked, with what each needs from the user:**
  1. **Overpass availability ([ASK] 1, the biggest lever).** It unlocks the OSM vegetarian list (Kopps, Tian, Max Pett-class rows with `diet:*` tags), generic day trips and fast place checks. It needs **one decision**: approve one additional public Overpass instance (name it), or approve a self-hosted Overpass compose profile. A self-hosted profile means a regional extract of Germany plus the Netherlands at about 5 to 10 GB of disk, a one-time import, and a security review of one more internal container with no published port.
  2. **Local model size ([ASK] 6).** B1's AI itinerary failed two runs in a row on `qwen3:4b` on CPU, and B2's Munich days are thin and contain a garbage token. It needs the user to choose `make up-gpu` (an NVIDIA GPU) or `make up-hostllm` (a larger model on the host, for example a 7 to 14B instruct model). The cost is RAM or VRAM and job time. Nothing in code can replace this.
  3. **Fare source.** Amadeus Self-Service is shut down, so carriers by name and dated fares (EgyptAir and Transavia non-stop; LH and Eurowings open-jaw) are impossible today. It needs the user to approve and pay for a fare API (for example Duffel or Kiwi Tequila, under their terms, with a key from env) or to accept teaser-only ranges for good.
  4. **Human data tasks H0 to H8.** Each needs a named owner, the official source opened, `last_checked` and `checked_by`:
     - H0/H1: `req.eg.schengen` / `req.lb.schengen`. Until then B2 stays "Draft".
     - H2/H3/H4: plugs, 112/110 and the EES note.
     - H5: the DE rail rate. B2's train is "not priced".
     - H6: phrases.
     - H7: the seasonal re-read. Optionally add curated anchors such as the Bloemenmarkt or Aalsmeer, under the "official page, fetched, dated" rule.
  5. **Cost-level review (H8).** NL April dorm and food levels explain most of B1's lean gap (USD 1,114 vs A1 ≈ 805). DE dorm and food levels make B2's lean optimistic (USD 918 vs A2's dorm variant ≈ 1,670). It needs a person with current hostel and supermarket figures for NL and DE, about 2 hours, sourced rows and regenerated CHECKSUMS.
  6. **Press-listicle discovery ([ASK], optional).** Allow the approved press/blog fetch class (at most 2 pages, robots fail-closed) to be read for **restaurant names**, each then confirmed by Nominatim. It needs a yes or no from the user, because it is a new purpose for an approved route.
  7. **D2 policy ([ASK] 4, unchanged).** Decide whether checked-and-not-found AI names ("Kaiser Kellner") are kept and flagged (today), moved below, or hidden.

## 8. Constraints reminder for implementers

- **Hosts:** no new host or query count. Item 3 changes the wording of the existing second query and reads more results from the same response. No Wikipedia or Wikivoyage. Review platforms are never fetched. No retry after a 403, 429 or challenge.
- **No PII:** queries carry the city and diet words only. Logs carry enums, counts and curated ids. Extend `test_logging_redaction` if new log lines are added in item 5.
- **Contract:** no change (stays 1.8). Item 6 is an ordering change of an existing list. The item 5 suffix is fixed text in an existing warning.
- **Labels:** never remove an "AI-suggested" or "Could not be confirmed" label from an unverified item. Item 7 only stops a false NOT_FOUND.
- **Unchanged:** the HMAC, the SSRF guard (`netguard.py`, `tools/web.py`), the official-domain allowlist for visa fetches, URL provenance and output sanitisation in web, secrets from env, and only `web` published, on 127.0.0.1.
- **Security:** no critical or high issue found. Item 1 is an information-hygiene leak (internal ids, not secrets). Item 4 is output hygiene: the text is still escaped, and the CJK character in a Google search URL is harmless but wrong.
