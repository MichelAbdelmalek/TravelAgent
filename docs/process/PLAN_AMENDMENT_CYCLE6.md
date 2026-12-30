# PLAN amendment A12: cycle 6 final patch (validators of model text, vegetarian web query, low-end provenance, fallback reasons)

**Precedence:** this overrides `PLAN.md` and A1 to A11 where they conflict. The input is `CYCLE_REVIEW_6.md`, cited as R1..R8 (its ranked enhancements 1 to 8). This is the **last code cycle**: after A12 there is one rerun of both briefs and no review 7 (R7 §7).

**Hard rules from `CLAUDE.md` / `SECURITY.md` (unchanged):** the HMAC between web and agent; the SSRF guard (`services/netguard.py`, `tools/web.py` fetch paths); the official-domain allowlist for visa fetches; URL provenance and output sanitisation in web; no PII in logs or queries; no passport numbers; secrets from env only; only `web` is published, on 127.0.0.1; `contracts/` is the single source of truth.

**Fetch sources (unchanged):** no new network host, no new query, no new fetch. A12.3 changes the **wording** of the existing second vegetarian query and reads more results **from the same SearXNG response**. Review platforms stay deep-link only. No Wikipedia or Wikivoyage. A 403, 429 or challenge is never retried.

**Scope binding (lead's brief, 2026-12-03):** exactly six items, A12.1 to A12.6, plus regression tests and the end-to-end snapshot for both briefs (A12.SNAP). Everything else is in A12.L (later) or A12.ASK (needs the user).

**Contract:** **no contract change.** The contract stays **1.8**. Every new output is text in an existing field (`Warning_.message`, `PriceObservation.context`), a removed value (`figure_low` set to null, a place dropped) or an internal enum/log line. If an engineer finds a contract field is needed, stop and amend this plan first.

**Config:** no new environment variable. New tunables are module constants.

**Java:** no Java change. The Java suite is run as a regression check only.

---

## A12.0 Code facts this plan relies on (checked 2026-12-03 against the working tree)

### Visa explanation (R1)
1. `orchestration/visa_explain.py:180` `_ID_RE = (?<![A-Za-z0-9_.])[a-z]{3,}\.[a-z_]{3,}(?![A-Za-z0-9_])`. Two-letter prefixes (`de.form`, `nl.form`) never match. **Also:** the suffix class has no digit, so `schengen.fee_under6` (a real id in `data/visa_kb.yaml`) can never match either: the regex backtracks and fails on the trailing `6`.
2. `validate()` (`:200-229`): URL/domain check on the raw text (`:206`), then `clean_llm_text` (`:208`), then `_replace_doc_ids` (`:211`). `clean_llm_text` removes `_` (`synthesizer._MD_CHARS_RE = [*_`#>|~]+`, `synthesizer.py:40`), so `de.passport_rules` reaches the matcher as `de.passportrules`.
3. The payload sends `[id, name[:45], status]` (`:149`); `ExplainFacts.id_names` holds the **full** names (`:156`), but `numbers_grounded` (`:218`) checks against `json_text`, which holds names cut at 45 characters.
4. Document names end with a country in parentheses, e.g. `de.form` = "Schengen visa application form (Germany)", `de.passport_rules` = "Passport conditions (Germany)" (`visa_kb.yaml:281-316`).

### Overview and flight-summary claims (R2)
5. `synthesizer.flights_summary_payload` adds `price_low` (FLOOR only, `synthesizer.py:101`); the SYNTH overview reuses it (`synth_payload_compact`, `:213`).
6. `numbers_grounded` (`:70-72`) compares **integer parts** only. `claims_consistent` (`:160-168`) checks the non-stop claim and "price word with a FLOOR pick unless the text says estimate". Nothing ties a number to its role. "estimated price of USD 263.35" passes both (it contains "estimate").
7. `parse_overview_json` (`:255-270`) and `validate_flights_summary` (`:273-281`) return None without a reason; `Enricher._synth` always records `NOT_JSON` (`enrich.py:1363`).

### Vegetarian web search (R3)
8. `tools/veg_candidates.py`: `queries_for` (`:79-86`) English only; `find_web_veg` asks `max_results=8` (`:171`); `name_from_title` (`:89-100`) keeps only the segment before the first separator; `candidates_from_results` blocks `AGGREGATORS | official.commercial` (`:118`). `tools/place_verify.AGGREGATORS` (`:60-64`) and `official_domains.yaml:67 review_platforms_never_fetch` are `.com` hosts only; no `happycow.net`, `guide.michelin.com`, `reddit.com`, `tripadvisor.de`.
9. **`WebSearchIn.max_results` is `Field(ge=1, le=10)`** (`tools/web.py:46`) and `WebToolkit.search_results` builds a `WebSearchIn` (`:142`). `max_results=20` raises a Pydantic `ValidationError`, which `find_web_veg`'s broad `except` turns into `failed=True` (reason FAILED) for every city. `_search` stops at `args.max_results` (`:211-212`); SearXNG page 1 holds more.
10. `tabs.is_generic_name` (`tabs.py:1104-1111`) uses `diet_terms.yaml generic_name_words` (`:175-181`, SHA-256 pinned in `data/CHECKSUMS`). The list has no `biergarten`, `wirtshaus`, `gasthaus`, nor the inflected German diet words `vegane(s)`, `vegetarische(s)`, `vegetarier`; so "Veganes Restaurant Berlin" and "Biergarten Vegetarier" both count as names. `_tokens` strips a final `s` (`_stem`, `:917-918`).

### Text hygiene (R4, R7)
11. `clean_llm_text(text, limit)` (`synthesizer.py:45-60`) has no script filter and no language input. Output languages offered by the UI include `zh`, `ja`, `ko` (`web/.../reference/ReferenceData.java:25-26`), so CJK cannot be stripped unconditionally. The plan objects already carry `language = req.preferences.output_language` (`ItineraryPlan`, `DiningPlan`, `HotelsPlan`: `tabs.py:304, 1040, 1347`).
12. Itinerary items: `tabs._itinerary_item` (`:352-372`) builds the place and its Google Maps link from `checked(place_raw, 80)`. Dining: `validate_dining` (`:1176-1199`). Hotels: `_hotel_rec` (`:1523-1555`).
13. `place_match.type_consistent("area", …)` (`place_match.py:165-169`) accepts `place=square` but not `highway=pedestrian`; `attraction` accepts it (`:162`). `candidates_from_nominatim` (`:360-395`) maps Nominatim `category`/`type` to one tag (`highway=pedestrian`) plus extratags; `type_consistent` sees tags only.

### Flight low end (R6)
14. **Certain root cause:** `FlightOption._cap_observations` (`models/sections.py:695-698`) truncates `price_observations` to **5**, while `_build_option` passes up to `MAX_OBS_PER_OPTION = 10` in arrival order (`flight_research.py:68, 898`). The option note counts every non-outlier observation (`({len(good)} sources)`, `:862-864`). So the round-trip teaser behind `figure_low` (`_figure_low`, `:797-815`) is cut when it arrives sixth or later. B2's "(6 sources)" with 5 listed matches this exactly.
15. `PriceObservation` has `amount`, `amount_converted`, `trip_kind`, `date_evidence`, `context` (`_Ctx`, 160 chars, `sections.py:592-606`). Java renders each observation's amount, "(converted …)", the "Any-date teaser price" badge and `context` in italics (`plan/flights.html:153-178`, `FlightView.java:242-253`). No Java change is needed to show an explanation.

### AI fallback reasons (R5)
16. `Enricher.run` loop (`enrich.py:296-344`): `TimeoutError`/`TokenBudgetExceeded` set `tab_reasons[step] = "TIMEOUT"` for tabs only and add no warning text; any other exception records nothing; INVALID/REJECTED record `tab_reasons` (tabs) or `_invalid_reason` (SYNTH, always `NOT_JSON`). The user sees the same "The {tab} tab shows search links only (no AI text)." (`rule_based_warning`, `:169-171`) or "The trip overview is rule-based (no AI text)." (`:405-408`) for all causes.
17. `rule_based_warning(step)` is called at `enrich.py:385, 942, 1044, 1103, 1254, 1336`. `Orchestrator._publish_tab` appends a section warning only if its code is new (`orchestrator.py:264`); `postprocess._dedupe_warnings` (`:184-192`) de-duplicates by `(code, message, refs)`, so two messages with one code would both show.
18. Log extras are allowlisted (`logging_setup.py:10-29`: `event`, `step`, `reason`, `error_code`, …). Printf-style message arguments are emitted as text.

## A12.0b Review claims rejected or corrected

| Claim | Verdict | What A12 does |
|---|---|---|
| R1 root cause (a) 2-letter prefix and (b) order with the cleaner | **Confirmed, and one more hole** | Digits in ids (`schengen.fee_under6`) also escape the regex (fact 1). The new regex allows digits. |
| R1 "collapse X (X) where both sides fold equal" | **Insufficient** | B1's echo is "application form (Completed and signed application form)": the two sides differ. A12 collapses when the words before the parenthesis are a suffix of the name's core (fact 4). |
| R2 acceptance "USD 263 to 560 is accepted" | **Wrong** | `numbers_grounded` uses integer parts; the facts hold 559.94, so "560" is ungrounded and the text is rejected before any role check (fact 6). Tests use "263.35 to 559.94". |
| R2 option "do not send `price_low` to SYNTH" | **Not chosen** | A11.5c sent it on purpose (range in the text). One role rule in `claims_consistent` covers SYNTH and FLIGHTS_SUMMARY together. |
| R3c "`max_results=20`" | **Would break the step** | It raises a `ValidationError` (fact 9) and every city reports FAILED. A12 adds a server-only cap path in `search_results`; the LLM tool schema stays at 10. |
| R3a "the local word comes from `diet_terms.yaml`" | **Changed** | The query templates are a small code constant (DE, AT, NL). No data change for the query. |
| R3b "try the last segment if not generic, not the city, not a host brand" | **Tightened** | The right-hand brand must also match the result's own host label, so a blog or board page cannot lend its title. |
| R3d "add happycow, michelin, reddit, tripadvisor.\*, yelp.\*, thefork.\*" | **Tightened** | Blocking is by host label (covers every ccTLD), plus an owner-mismatch rule ("Kopps \| visitBerlin" on visitberlin.de). |
| R4 "Mun或 becomes Mun, then the parser replaces it with the day's city" | **Changed** | A place whose raw text held a foreign-script character is **dropped** (no place, no map link). Using the city as a "place" would send it to the place check as if it were a sight. |
| R4 "strip CJK in `clean_llm_text` when `output_language` is Latin" | **Corrected** | `clean_llm_text` has no language input and zh/ja/ko are offered (fact 11). A12 adds a `keep_cjk` flag driven by the plan language. |
| R4 generic names: add "biergarten" | **Extended** | Also the inflected German diet words (fact 10); without them "Veganes Restaurant Berlin" counts as a name and A12.3's right-segment rule never runs. |
| R5 "root cause not provable" | **Confirmed** | A12.6 adds the diagnostic the lead asked for. The per-chunk timeout `continue` (R5 b) is **not** in the lead's scope: A12.L1, after one log read. |
| R6 "observation outside the list or dropped by provenance (likely)" | **Corrected: certain, and neither** | The Pydantic cap of 5 cuts it (fact 14). Java shows observations even without a link, so provenance is not involved. |
| R7 "accept `highway=pedestrian` with `area=yes` or as a polygon" | **Simplified** | `type_consistent` sees tags only and Nominatim extratags may omit `area=yes` (fact 13). A12 accepts `highway=pedestrian` for `area`. |

All other R1 to R7 facts were confirmed at the cited lines (visa_explain.py:149/180/208-211, synthesizer.py:101/160, veg_candidates.py:79/89/118/171, tabs.py:1104, place_match.py:165-169, enrich.py:320-331).

---

## A12.1 R1: no internal document id in the visa text

File: `orchestration/visa_explain.py` only (the enrich call is updated in T7).

- **Regex:** `_ID_RE = re.compile(r"(?i)(?<![A-Za-z0-9_.])[a-z]{2,}\.[a-z0-9_]{2,}(?![A-Za-z0-9_])")`. Case-insensitive, 2-letter prefix, digits allowed in the suffix.
- **Lookup table:** `_id_table(facts) -> dict[str, str]`: for every `(doc_id, name)` in `facts.id_names`, map `doc_id.lower()` and `doc_id.lower().replace("_", "")` to `name`.
- **`_replace_doc_ids(text, facts) -> str | None`:** substitutes every match whose `m.group(0).lower()` is in the table with the name. Any other match sets `bad`; return None when `bad`. Then, for each name in `facts.id_names.values()`, apply `_collapse_echo(text, name)`.
- **`_collapse_echo(text, name) -> str`** (pure): `core = re.sub(r"\s*\([^)]*\)\s*$", "", name)`. For each occurrence of `"(" + name + ")"` (allow spaces inside the parentheses): take the words before the `(`; for `j` from `min(6, len(words))` down to 1, `tail = " ".join(words[-j:])`; if `len(fold(tail)) >= 4` and (`fold(core).endswith(fold(tail))` or `fold(name).endswith(fold(tail))`), replace `tail + " (" + name + ")"` by `name` and stop. Otherwise leave the text unchanged.
- **New order in `validate()`:**
  1. `extract_json`; `text_raw = str(data.get("summary") or "")`.
  2. `replaced = _replace_doc_ids(text_raw, facts)`; None → `ExplainResult(False, "DOC_ID")`.
  3. URL/domain check on `replaced` (unchanged codes `URL`).
  4. `clean = clean_llm_text(replaced, MAX_SUMMARY_CHARS, keep_cjk=keep_cjk)`; `< _MIN_CHARS` → `TOO_SHORT`.
  5. **Residual check:** `_ID_RE.search(clean)` → `DOC_ID` (an id that only became id-shaped after cleaning, e.g. `de.**form**`).
  6. Promise wording, then `numbers_grounded(clean, facts.json_text + " " + " ".join(facts.id_names.values()))` (full names, fact 3), date roles, new-requirement check, priority ids: unchanged.
- Signature: `validate(raw, facts, kb="auto", *, keep_cjk: bool = False)`.
- Update the module docstring check list (step "no internal id" before the URL check).

Tests (`tests/test_visa_explain.py`; helper `_hand_facts()` builds an `ExplainFacts` by hand with `id_names = {"de.form": "Schengen visa application form (Germany)", "de.passport_rules": "Passport conditions (Germany)", "schengen.fee_under6": "Visa fee for children under 6", "nl.form": "Completed and signed application form"}`, `json_text` = `json.dumps` of a payload listing those ids, names and `document_count: 4`; call `validate(..., kb=None)`):
- `test_two_letter_ids_replaced`: "Prepare de.form and de.passport_rules before you book the appointment." → ok; both names present; `_ID_RE.search(r.summary) is None`.
- `test_underscore_stripped_id_replaced`: "Bring de.passportrules and the form." → contains "Passport conditions (Germany)".
- `test_markdown_wrapped_id_replaced`: "Bring **de.passport_rules** first, then the form." → name present (replaced before `_` and `*` are stripped).
- `test_digit_id_replaced`: "Children need schengen.fee_under6 paid at the centre." → contains "Visa fee for children under 6"; the "6" is grounded via the full names.
- `test_capitalised_id_replaced`: "De.form must be signed by hand before the appointment." → name present.
- `test_unknown_two_letter_id_rejected`: "Bring xx.made_up and the passport to the centre." → `DOC_ID`.
- `test_name_then_id_not_doubled`: "Fill in the application form (de.form) and sign it by hand." → summary contains "the Schengen visa application form (Germany) and sign" and the substring "form (Schengen" is absent. Second case with `nl.form`: "Bring the application form (nl.form) to the centre." → "Bring the Completed and signed application form to the centre."
- Existing `test_bad_replies_are_rejected` (URL cases included) and `tests/test_a7_hygiene.py:73-78` stay green.

## A12.2 R2: a number may only be used in its role

File: `orchestration/synthesizer.py`, prompts `agents/prompts/synth_overview.md`, `agents/prompts/flights_summary.md`.

- **Pure `low_end_alone(text, picks, other_amounts) -> bool`:** for each pick with a `price_low` and a `price`: `L` and `F` are the integer parts (same rule as `_int_parts`) of their amounts. Skip the pick when `L == F` or `L in other_amounts`. Find every `_NUM_RE` token in `text` (with its start offset). For each token whose integer part is `L`, the text must also hold a token whose integer part is `F` whose start offset is within **40 characters** of it (either side). If any `L` token has no such neighbour, return True. Constant `RANGE_WINDOW_CHARS = 40`.
- `other_amounts`: integer parts of every money `amount` in the facts **except** keys named `price_low` (the budget figures and the other picks' prices). The caller computes it from the parsed facts JSON with a small recursive walk (pure helper `_other_amount_ints(facts: dict) -> set[str]`).
- **Reason-coded checks (new, pure):**
  - `claims_reason(text, picks, other_amounts=frozenset()) -> str | None`: `"NONSTOP_CLAIM"`, `"FLOOR_CALLED_PRICE"` (today's two rules, same order), then `"LOW_END_ALONE"`; None when all pass. `claims_consistent(text, picks)` becomes `claims_reason(text, picks) is None` (keeps today's callers and tests).
  - `overview_check(text, facts_json, *, keep_cjk=False) -> tuple[SynthOverview | None, str]`: reasons `NOT_JSON`, `TOO_SHORT`, `UNGROUNDED_NUMBER`, then the `claims_reason` value; `"OK"` on success. `parse_overview_json(text, facts_json, *, keep_cjk=False)` returns `overview_check(...)[0]`.
  - `flights_summary_check(text, facts_json, *, keep_cjk=False) -> tuple[str | None, str]`: `EMPTY` (blank), `TOO_SHORT`, `UNGROUNDED_NUMBER`, `claims_reason`, `OK`. `validate_flights_summary` returns `[0]`.
- **Prompts** (bump `<!-- version: N -->` in each): add one rule line to both: "price_low is only the lower end of a range: never state it alone. If you mention it, write 'about {price_low} to {price}' with both numbers exactly as given."
- Tests (`tests/test_overview.py`; facts JSON with `{"flights": {"picks": {"cheapest": {"price": {"amount": "559.94", "currency": "USD"}, "price_low": {"amount": "263.35", "currency": "USD"}, "figure_basis": "FLOOR", "outbound_stops": 0, "return_stops": null}}}}` plus a title/summary that pass the other checks):
  - `test_overview_low_end_alone_rejected`: highlight "Flight from BEY to BER with estimated price of USD 263.35 per person" → `overview_check` returns `(None, "LOW_END_ALONE")`; `parse_overview_json` → None.
  - `test_overview_range_accepted`: "Flights are an estimate of about USD 263.35 to 559.94 per person." → accepted.
  - `test_overview_figure_alone_accepted`: "Flights are an estimate of about USD 559.94 per person." → accepted.
  - `test_overview_low_end_far_from_figure_rejected`: "USD 263.35 is our flight estimate, and after many other words the trip total is 559.94." (more than 40 characters apart) → `LOW_END_ALONE`.
  - `test_review_example_560_is_ungrounded`: "USD 263 to 560" → `UNGROUNDED_NUMBER` (documents A12.0b).
  - `test_low_end_rule_skipped_when_integer_shared`: facts with `budget.difference.amount = "263.00"` → the "263.35" text is not rejected for its role.
  - `test_flights_summary_low_end_alone_rejected`: same text through `flights_summary_check` → `(None, "LOW_END_ALONE")`.
  - Existing `test_overview_nonstop_rejected_open_jaw`, `test_flights_payload_has_price_low`, `test_highlight_shows_floor_range` and `tests/test_synthesizer.py:41-43` stay green.

## A12.3 R3: vegetarian web search that can find own sites

Files: `tools/veg_candidates.py`, `tools/web.py` (`search_results` and `_search` only), `data/diet_terms.yaml`, `data/CHECKSUMS`.

### (a) Local-language second query (no extra query)
- Constant `_LOCAL_VEG_QUERY = {"DE": "vegetarisches Restaurant {city}", "AT": "vegetarisches Restaurant {city}", "NL": "vegetarisch restaurant {city}"}`.
- `queries_for(city, diets, max_queries=2, country: str = "")`: when `"VEGETARIAN" in diets` and `country.upper()` is in the map → `[f"vegetarian restaurant {city}", local]`. Otherwise unchanged (VEGETARIAN elsewhere: English vegetarian + vegan; VEGAN only: `["vegan restaurant {city}"]`, because "vegan" is the same word in German and Dutch). Still cut to `max_queries`. `find_web_veg` passes `country`.
- City as in the brief (e.g. "Munich"); no exonym data is added.

### (b) More results from the same request
- `tools/web.py`: constant `SEARCH_RESULTS_SERVER_MAX = 30`. `search_results(query, *, site=None, max_results=8)`: `if not 1 <= max_results <= SEARCH_RESULTS_SERVER_MAX: raise ValueError("max_results")`; build `WebSearchIn(query=query, max_results=min(max_results, 10), site=site)` and call `self._search(args, _State(), 1, cap=max_results)`. `_search(self, args, state, limit, cap: int | None = None)` breaks at `cap or args.max_results`. The LLM tool path never passes `cap`, so `WebSearchIn` (`le=10`) and the tool schema are unchanged. No fetch path, guard or host changes.
- `veg_candidates`: constant `VEG_SEARCH_RESULTS = 20`; `find_web_veg` calls `search_results(q, max_results=VEG_SEARCH_RESULTS)`. Lookups stay capped by `veg_web_max_per_city` and the time budget.

### (c) Name from either side of the title, owned by the host
- Constants:
  - `_GUIDE_LABELS = frozenset({"tripadvisor", "yelp", "thefork", "happycow", "opentable", "zomato", "foursquare", "restaurantguru", "quandoo", "lieferando", "ubereats", "wolt", "timeout", "lonelyplanet", "michelin", "reddit", "facebook", "instagram", "google", "wanderlog", "mapcarta"})`.
  - `_LISTICLE` gains `besten|beste|die\s+\d+|\d+\s+besten|tipps|tips|empfehlungen|de\s+beste`.
- Pure helpers:
  - `host_label(host) -> str`: strip `www.`; `labels = host.split(".")`; if `len(labels) >= 3` and `labels[-2] in {"co", "com", "org", "net", "ac", "gov", "edu"}` → `labels[-3]`, else `labels[-2]` (or `labels[0]` for a one-dot host).
  - `is_guide_host(host) -> bool`: any label except the last is in `_GUIDE_LABELS` (`www.tripadvisor.de`, `tripadvisor.co.uk`, `guide.michelin.com`, `happycow.net`, `reddit.com`).
  - `_compact(s) = re.sub(r"[^a-z0-9]", "", pm.fold(s))`.
  - `owns(name, host) -> bool`: `c = _compact(host_label(host))`; True if `_compact(name)` (at least 3 characters) is in `c`, or any folded token of `name` with at least 4 characters is in `c`.
  - `split_title(title) -> list[str]`: split on every separator of `_SEPARATORS`, strip, drop empty parts.
  - `pick_name(title, host, city) -> str | None`:
    1. `parts = split_title(title)`; none → None.
    2. If `len(parts) >= 2` and `_compact(parts[-1]) == _compact(host_label(host))` and not `owns(parts[0], host)` → None (the site is the brand on the right, a third party).
    3. If `_acceptable(parts[0], city)` → `parts[0]`.
    4. Else if `len(parts) >= 2` and `_acceptable(parts[-1], city)` and `owns(parts[-1], host)` → `parts[-1]`.
    5. Else None.
  - `_acceptable(name, city)`: 2 to 60 characters, not `_BAD_NAME`, not `_LISTICLE`, not `tabs.is_generic_name(name, city)`, `pm.fold(name) != pm.fold(city)`, and `_compact(name)` is not a guide label.
- `candidates_from_results`: after the existing https / never-fetch / trust / blocked-host checks, also `continue` when `is_guide_host(host)`; replace `name_from_title` + generic + city checks with `pick_name(title, host, city)`. `name_from_title` stays (other callers and tests) but is no longer used here.

### (d) Generic names (data)
- `diet_terms.yaml generic_name_words` gains: `biergarten, bierhalle, bierkeller, wirtshaus, gasthaus, gasthof, brauhaus, kneipe, imbiss, beer, brewery, hall, vegane, veganer, vegetarische, vegetarischer, vegetarier, veganistisch, eetcafe` (the loader stems a final `s`, so `veganes` and `vegetarisches` fold to listed words). Update the comment line: "curated: AI (Claude), 2026-12-03, NOT reviewed by a person."
- Regenerate the `diet_terms.yaml` line in `data/CHECKSUMS` (`cd agent/app/data && shasum -a 256 diet_terms.yaml`).

### Tests
- `tests/test_veg_candidates.py`:
  - `test_queries_local_second_for_de_at_nl`: DE → `["vegetarian restaurant Berlin", "vegetarisches Restaurant Berlin"]`; NL → second `"vegetarisch restaurant Amsterdam"`; FR → `["vegetarian restaurant Paris", "vegan restaurant Paris"]`; DE VEGAN only → `["vegan restaurant Berlin"]`; `max_queries=1` → first only.
  - `test_brand_on_right_segment`: `{"url": "https://kopps-berlin.de/", "title": "Veganes Restaurant Berlin | Kopps", "snippet": "vegan"}` → one candidate "Kopps".
  - `test_right_segment_needs_own_host`: same title on `https://www.some-blog.de/x` → none.
  - `test_guide_hosts_blocked`: "Kopps - Berlin Restaurant - HappyCow" on `https://www.happycow.net/reviews/kopps-123`; "Kopps, Berlin - Restaurant Bewertungen" on `https://www.tripadvisor.de/x`; also `yelp.de`, `thefork.de`, `guide.michelin.com`, `reddit.com` → none.
  - `test_third_party_brand_on_right`: "Kopps | visitBerlin" on `https://www.visitberlin.de/de/kopps`, snippet "vegan" → none.
  - `test_german_listicle_rejected`: "Die 10 besten vegetarischen Restaurants in Berlin" → none.
  - `test_generic_left_without_brand`: "Vegetarisches Restaurant Berlin" alone → none.
  - `test_reads_twenty_results_same_query_count`: the fake `search_results` records `max_results`; every call has 20; `res.searches == 2` for one city.
  - Existing Kopps fixture, `web_veg_reason` and `VEG_WEB_NONE` tests stay green.
- `tests/test_web.py`: `test_search_results_server_cap`: a SearXNG mock with 25 results → `search_results("q x", max_results=20)` returns 20; `max_results=31` raises `ValueError`; `WebSearchIn(query="q x", max_results=11)` still raises `ValidationError`.
- `tests/test_tabs_dining.py`: `test_generic_local_venue_words`: `is_generic_name` is True for "Biergarten Vegetarian", "Biergarten Vegetarier", "Veganes Restaurant" (city Berlin) and False for "Augustiner Biergarten" (Munich) and "Kopps"; `test_diet_terms_in_checksums_and_fail_closed` stays green.

## A12.4 R4 + R7: foreign script and square/pedestrian anchors

### (a) Foreign script in model text
Files: `orchestration/synthesizer.py` (helpers), `orchestration/tabs.py` (wiring), `orchestration/enrich.py` (pass the flag; T7).
- `synthesizer.py`:
  - `_CJK_RE` covering U+1100–11FF, U+2E80–2FFF, U+3000–303F, U+3040–30FF, U+3100–318F, U+31A0–31FF, U+3200–32FF, U+3400–4DBF, U+4E00–9FFF, U+A960–A97F, U+AC00–D7FF, U+F900–FAFF, U+FE30–FE4F, U+FF00–FFEF, U+20000–2FA1F.
  - `cjk_output(lang: str) -> bool` = `lang.split("-")[0].lower() in {"zh", "ja", "ko"}`.
  - `has_foreign_script(text: str, keep_cjk: bool) -> bool` = `not keep_cjk and bool(_CJK_RE.search(text))`.
  - `clean_llm_text(text, limit, *, keep_cjk: bool = False)`: when `not keep_cjk`, `_CJK_RE.sub("", out)` right before the space collapse. Every existing caller keeps working (Latin-script outputs get the filter; Arabic, Cyrillic, Devanagari are untouched).
- `tabs.py`:
  - `checked(raw, cap, *, keep_cjk=False)` passes the flag to `clean_llm_text`.
  - `_itinerary_item(it, info, official, urls, *, keep_cjk=False)`: title and note use the flag; when `has_foreign_script(place_raw, keep_cjk)` the place becomes `""` (no `PlaceRef`, no map or verify links). `parse_itinerary_days` passes `keep_cjk=cjk_output(plan.language)`.
  - `validate_dining`: `kc = cjk_output(plan.language)`; an idea whose raw `title` has foreign script is dropped (`dropped += 1`); a raw `area` with foreign script becomes `""`; other fields use the flag.
  - `_hotel_rec`: raw `name` with foreign script → return None (dropped); raw `area` (named mode) with foreign script → `""`; other fields use the flag.
- `enrich.py` (T7): `parse_overview_json`/`overview_check`, `flights_summary_check` and `visa_explain.validate` get `keep_cjk=cjk_output(req.preferences.output_language)`.
- Tests (`tests/test_text_hygiene_a12.py`, new):
  - `test_clean_strips_cjk_unless_kept`: `clean_llm_text("Mun或 museum", 80) == "Mun museum"`; with `keep_cjk=True` unchanged.
  - `test_other_scripts_untouched`: an Arabic and a Russian sentence are unchanged.
  - `test_itinerary_place_with_cjk_dropped`: `parse_itinerary_days` on one day with `{"time": "AFTERNOON", "title": "Museum of Fine Arts", "place": "Mun或", "note": "A short visit."}` (plan language `en`) → item kept, `place is None`, no URL in `p.urls` contains `%E6%88%96`.
  - `test_itinerary_place_kept_for_zh`: same with plan language `zh` → `place.name == "Mun或"`.
  - `test_dining_name_with_cjk_dropped` and `test_hotel_area_with_cjk_dropped` (areas mode).
  - `test_overview_text_strips_cjk`: `overview_check` on a valid reply whose summary contains "Berlin或" → accepted, no CJK in title/summary/highlights.

### (b) Pedestrian areas and squares as hotel-area anchors
File: `services/place_match.py`.
- `type_consistent("area", tags)` also returns True for `tags.get("highway") == "pedestrian"` (with or without `area=yes`). `place=square` stays. Nothing else changes; labels of unverified items are untouched.
- Tests (`tests/test_place_match.py`): add parametrized rows to `test_type_consistency`: `("area", {"highway": "pedestrian"}, True)`, `("area", {"highway": "pedestrian", "area": "yes"}, True)`, `("area", {"highway": "residential"}, False)`. New `test_marienplatz_area_matches`: `pm.match("area", "Marienplatz", pm.candidates_from_nominatim([{"lat": "48.1374", "lon": "11.5755", "name": "Marienplatz", "category": "highway", "type": "pedestrian", "osm_type": "way", "osm_id": 603}]), <Munich bbox>, (48.137, 11.575))` returns a hit.

## A12.5 R6: show the observation behind the low end, or drop the low end

File: `tools/flight_research.py`.
- `_figure_low(run, items, fig) -> tuple[Money | None, list[_Seen], Decimal]`: also returns the `_Seen` items that fed the median (the `rt` items whose comparable currency equals `cur`) and the season factor. Every early return gives `(None, [], Decimal(1))`.
- Constant `LOW_END_CTX = "Used for the low end"`.
- `_build_option`:
  - `low, used, factor = _figure_low(run, items, fig)`.
  - Order: `ordered = used + [s for s in items if s not in used]` (stable; identity comparison).
  - For each `s` in `used`: `value` = its comparable amount (the same normalisation as `_normalised`: converted amount if present, one-way ×2 / round trip ÷2 as there), quantised to 2 decimals. Observation copy: `s.obs.model_copy(update={"context": f"{LOW_END_CTX}: {value} {cur} × season factor {factor.normalize()} = {low.amount} {cur} (median of {n} round-trip teaser{'s' if n > 1 else ''}); not a dated fare." + (f" · {s.obs.context}" if s.obs.context else "")})`. The copy is used only in this option's list (observations are not shared objects across options after this).
  - `price_observations=[...][:MAX_OBS_PER_OPTION]` from `ordered`.
- **Fail closed:** pure `guard_low_end(opt: FlightOption) -> FlightOption`: when `opt.figure_low is not None` and no item of `opt.price_observations` (after the model's cap of 5) has `context.startswith(LOW_END_CTX)`, set `opt.figure_low = None`. Called at the end of `_build_option` (`return guard_low_end(opt), conf`).
- Java needs no change: the observation shows "EUR 210 (converted USD 229)", the "Any-date teaser price" badge, and the context line.
- Tests (`tests/test_flight_research_a8.py`, reuse `_run`, `_cai_ams`, `result`):
  - `test_low_end_observation_listed_first`: 11 results "Cairo to Amsterdam one-way flights from ${140+k} | Site{k}" on hosts `https://site{k}.example/x` (k = 0..10), then "Cairo to Amsterdam round trip flights from $297 | Skyscanner" last → the option with `figure_low` (341.55) has `price_observations[0].trip_kind == ROUND_TRIP`, `date_evidence == ROUTE_MINIMUM`, and `context` starts with "Used for the low end: 297.00 USD × season factor 1.15 = 341.55 USD".
  - `test_low_end_dropped_when_not_listed`: `guard_low_end` on a `FlightOption(figure_basis=FLOOR, figure_low=USD 300, price_observations=[an observation with context ""])` → `figure_low is None`; with the context starting `LOW_END_CTX` → kept.
  - Existing `test_floor_low_end_b1`, `test_open_jaw_*`, `test_reverse_round_trip_no_low_end`, `test_low_end_below_ratio_dropped` stay green.

## A12.6 R5: a reason when an AI step falls back to rules

Files: `orchestration/enrich.py`, `orchestration/postprocess.py` (`_dedupe_warnings` only).

- **Internal enum** `class FallbackCode(StrEnum)`: `TIMEOUT, NO_TIME, UNREADABLE, FAILED_CHECKS, MODEL_UNRELIABLE, AI_UNAVAILABLE, ERROR, NOT_RUN`. `FALLBACK_STEPS = (STEP_ITINERARY, STEP_DINING, STEP_HOTELS, STEP_SYNTH)`.
- `EnrichResult.fallback: dict[str, tuple[str, str]] = field(default_factory=dict)` (step → (code, detail)). `detail` is a closed value: a tab reason (`INVALID_JSON`, `TOO_FEW_DAYS`, `DIET_VIOLATION`, …), a SYNTH reason from `overview_check` (`LOW_END_ALONE`, `UNGROUNDED_NUMBER`, …), `PHASE_CUTOFF`, `SCHEDULER`, `TOKEN_BUDGET`, `UNREACHABLE`, or `type(exc).__name__`. Never model text, names or exception messages.
- `Enricher._note_fallback(res, step, code, detail)`: only for `FALLBACK_STEPS`; first record wins.
- **Where it is set** (in the loop of `run`, `enrich.py:296-344`):
  - `res.llm_unreachable` skip and `except LLMUnreachable` → `AI_UNAVAILABLE`, `UNREACHABLE`.
  - model-unreliable skip → `MODEL_UNRELIABLE`, `MODEL_UNRELIABLE`.
  - `_past_cutoff()` skip → `NO_TIME`, `PHASE_CUTOFF`.
  - `except (TimeoutError, TokenBudgetExceeded)` → `TIMEOUT`, `TIMEOUT` or `TOKEN_BUDGET`.
  - `except Exception as exc` → `ERROR`, `type(exc).__name__`.
  - `OUTCOME_SKIPPED` → `NO_TIME`, `res.tab_reasons.get(step) or "SCHEDULER"`.
  - `OUTCOME_INVALID` → `UNREADABLE`; `OUTCOME_REJECTED` → `FAILED_CHECKS`; detail = `res.tab_reasons.get(step) or self._invalid_reason.get(step) or "UNKNOWN"`.
  - `_synth`: use `overview_check`; store its reason in `self._invalid_reason[STEP_SYNTH]`; INVALID when `json_unparseable(text)` (unchanged), else REJECTED.
  - After the loop: each step of `FALLBACK_STEPS` that was wanted (tab in `enabled_tabs`, or SYNTH in `settings.enrich_steps`), is not AI (`step not in res.ai_tabs`; SYNTH: `not res.ai_overview`), and has no record → `NOT_RUN`, `"RULES_MODE"` when `not mode_allows_llm`, else `"NOT_REACHED"`.
- **One log line per fallback step**, right after the loop: `logger.info("ai_fallback step=%s code=%s detail=%s", step, code, detail, extra={"event": "ai_fallback", "step": step, "reason": code})`.
- **User notice (plain INFO, fixed text):** `rule_based_warning(step, code: str | None = None)` appends `_FALLBACK_SUFFIX.get(code, "")`:
  - `TIMEOUT`: " Reason: the AI model took too long."
  - `UNREADABLE`: " Reason: the AI reply could not be read."
  - `FAILED_CHECKS`: " Reason: the AI text failed our checks."
  - `MODEL_UNRELIABLE`: " Reason: the AI model gave unusable replies earlier in this plan."
  - `ERROR`: " Reason: an internal error in the AI step."
  - `NO_TIME`, `AI_UNAVAILABLE`, `NOT_RUN`: no suffix (the existing `LLM_STEP_SKIPPED` / `AI_SUMMARY_UNAVAILABLE` notices already explain these).
  - All six call sites (fact 17) pass `res.fallback.get(step, (None, ""))[0]`. The overview notice (`enrich.py:405-408`) appends the suffix of `res.fallback.get(STEP_SYNTH)` the same way.
- **De-duplication:** `postprocess._dedupe_warnings`: after the existing pass, for codes in `{"ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED"}` keep only the warning with the longest message (the one with the reason).
- Tests (`tests/test_enrich_fallback_a12.py`, new; reuse `FakeRuntime`, `run_enrich`, `good_scripts`, `GARBAGE`, `codes` from `tests/test_enrich_tabs.py`):
  - `test_itinerary_timeout_reason`: scripts `{**good_scripts(), "ITINERARY": TimeoutError()}` (a list of exceptions if the step is chunked) → the `ITINERARY_RULE_BASED` message ends with "Reason: the AI model took too long."; caplog has `ai_fallback step=ITINERARY code=TIMEOUT`.
  - `test_itinerary_unreadable_reason`: `"ITINERARY": GARBAGE` → "could not be read"; log detail `INVALID_JSON`.
  - `test_dining_failed_checks_reason`: a dining reply that breaks the diet rule (vegetarian request, a meat dish) → "failed our checks"; log detail `DIET_VIOLATION`.
  - `test_overview_low_end_alone_reason`: `flights=True` with a FLOOR option carrying `figure_low` (as `tests/test_overview._floor_flights(True)`), SYNTH reply citing the low end alone → `OVERVIEW_RULE_BASED` message ends with "Reason: the AI text failed our checks."; log detail `LOW_END_ALONE`.
  - `test_error_reason_logs_class_only`: `"DINING": RuntimeError("SECRET_X")` → code `ERROR`, detail `RuntimeError`; "SECRET_X" not in caplog text.
  - `test_no_fallback_log_when_all_valid`: `good_scripts()` → no `ai_fallback` line for ITINERARY, DINING, HOTELS.
  - `test_dedupe_keeps_reasoned_warning` (`tests/test_postprocess*.py` or the new file): two `ITINERARY_RULE_BASED` warnings, one with a suffix → only the suffixed one remains.
  - `tests/test_logging_redaction.py`: `test_ai_fallback_line_has_no_names`: a run with a scripted failure; the `ai_fallback` lines contain none of "Berlin", "Munich", "Amsterdam", "Kopps".

## A12.SNAP End-to-end snapshot (T8)

New `tests/test_plan_snapshot_cycle6.py`. Reuse from cycle 4/5: `Router4`, `run4`, `request_b1`, `request_b2_interests`, `app_log_text`, `all_items`, `A_LOG_NAMES`, `B_LOG_NAMES`, `osm4`, `flights_a`, `NOMINATIM_A5`, `NOMINATIM_B5`, `walk_strings`, `assert_pct_semantics`, `nhit` (`# noqa: F401`). Hand-written fixtures only. Helper `user_strings(r)`: every string of `r.model_dump(mode="json")` and `urllib.parse.unquote` of every URL string.

- **`LLM6(LLM4)`** overrides only these prompts for variant B (detected by the user content):
  - `<visa_facts>`: parse the JSON inside the tags; take the first three document ids with a 2-letter prefix; reply `{"summary": f"Prepare {i1}, {i2.replace('_', '')} and **{i3}** before you book the appointment.", "priority_ids": []}`.
  - `<plan_facts>` (SYNTH): `{"title": "Berlin and Munich", "summary": "A trip to Berlin and Munich with museums and history.", "highlights": ["Flight from BEY to BER with estimated price of USD 263.35 per person"]}`.
  - `Write days`: as `LLM4` B, but the AFTERNOON item of day 8 becomes `{"time": "AFTERNOON", "title": "Museum of Fine Arts", "place": "Mun或", "note": "A short visit."}`.
  - `food ideas`: two ideas for Berlin: "Biergarten Vegetarian" (generic) and "Kaiser Kellner".
  - `where-to-stay`: stay 1 Berlin area "Mitte"; stay 2 Munich area "Marienplatz".
- **`searx_6`** = `searx_4` plus: `"vegetarisches Restaurant Munich"` → `[{"url": "https://max-pett.example/", "title": "Vegetarisches Restaurant München | Max Pett", "content": "vegan und vegetarisch"}, {"url": "https://www.happycow.net/reviews/max-pett-munich-1", "title": "Max Pett - Munich Restaurant - HappyCow", "content": "vegan"}, {"url": "https://www.tripadvisor.de/Restaurant_Review-x", "title": "Max Pett, München - Bewertungen", "content": "vegetarisch"}]`. `run6` = `run4` with `searx_6` and `LLM6` (add `searx`/`llm_cls` keyword arguments to `run4` if simpler; keep defaults).
- **`flights_b6`**: `flights_b` with `figure_low = USD 263.35`.
- **`NOMINATIM_B6`** = `{**NOMINATIM_B5, "Max Pett": [nhit("Max Pett", 48.1351, 11.5650, "amenity", "restaurant", 604, extra={"diet:vegan": "only"})], "Marienplatz": [{**nhit("Marienplatz", 48.1374, 11.5755, "highway", "pedestrian", 603), "osm_type": "way"}]}`.

**Variant A, EG→NL** (`NOMINATIM_A5`, `flights_a`, `LLM4` unchanged):
- `ITINERARY_RULE_BASED` message ends with "Reason: the AI reply could not be read."; caplog has `ai_fallback step=ITINERARY code=UNREADABLE detail=INVALID_JSON`.
- No `ai_fallback step=DINING` line (the dining reply is valid).
- No CJK character in `user_strings(r)`; no `\b[a-z]{2,}\.[a-z0-9_]{2,}\b` token in `r.visa.explanation or ""` that is a sent id.
- No overview highlight contains "341" without "680".

**Variant B, LB→DE** (`NOMINATIM_B6`, `flights_b6`, `LLM6`):
- Visa: `r.visa.content_origin` is AI_DRAFT; no `(?i)\b[a-z]{2,}\.[a-z0-9_]{2,}\b` token in `r.visa.explanation`; the name of `i1` is in it.
- Overview: `OVERVIEW_RULE_BASED` present with "Reason: the AI text failed our checks."; caplog `ai_fallback step=SYNTH code=FAILED_CHECKS detail=LOW_END_ALONE`; no highlight contains "263" without "559".
- Itinerary: the day-8 item "Museum of Fine Arts" has `place is None`; no CJK in `user_strings(r)` (decoded URLs included).
- Dining: no row named "Biergarten Vegetarian"; a `web_r*` row "Max Pett" with website host `max-pett.example`, VERIFIED; no restaurant website host contains `happycow` or `tripadvisor`; Kopps still first and VERIFIED; caplog `veg_web cities=2 searches=4` (query count unchanged).
- Hotels: the Munich area "Marienplatz" has VERIFIED status, unless `PLACE_VERIFY_UNAVAILABLE_HOTELS` is in the codes (then it must be UNCHECKED, never NOT_FOUND).
- Budget: `minimum_note` (or `lean_plan.notes[0]`) starts with "Lowest plausible"; "before travel between cities" and the Deutschlandticket line still hold.

**Both:** no `\b[RO]\d{1,2}\b` in user strings; `assert_pct_semantics(r)`; none of `A_LOG_NAMES` / `B_LOG_NAMES` (plus "Max Pett", "Kaiser Kellner") in `app_log_text(caplog)`.

**Existing snapshots to update (behaviour changed on purpose):**
- `tests/test_plan_snapshot_cycle5.py` variant A: add the `ITINERARY_RULE_BASED` reason assertion and the `ai_fallback step=ITINERARY code=UNREADABLE` log assertion above. Variant B: assert no dining row named "Biergarten Vegetarier" (now generic) and that Kopps is still first and VERIFIED. If DINING becomes rule-based because its only idea was dropped, assert `DINING_RULE_BASED` with "Reason: the AI text failed our checks." instead of any `DINING_AI_WRITTEN` assumption.
- `tests/test_plan_snapshot_cycle4.py:367-369`: replace the `biergarten` assertions with `assert not any(x.name == "Biergarten Vegetarier" for x in rows)` and keep "every non-AI row is VERIFIED".

## A12.7 Logging and redaction
New lines carry only enums, counts and closed reason strings: `ai_fallback step code detail`. No new extras key outside `ALLOWED_EXTRA` (`event`, `step`, `reason`). The veg step keeps its count-only line. `test_logging_redaction` is extended (A12.6).

## A12.8 Outstanding data tasks (HUMAN MAINTAINER ONLY; unchanged by A12)
Each needs a named person, an opened official source, `last_checked`, `checked_by: maintainer:<initials>`, regenerated CHECKSUMS and `make check-visa-kb` where relevant. Until done, the app keeps its honest fallbacks. Do not fill any of them without a verified source.
- **H0** `req.eg.schengen`, **H1** `req.lb.schengen` (Annex I, Regulation (EU) 2018/1806). B2 stays "Draft, verify" until H1.
- **H2** `country_facts.yaml` plug types. **H3** emergency numbers (112/110). **H4** Schengen `border_note` (EES).
- **H5** `cost_levels.yaml` `intercity_rail_per_km` DE (B2's train is "not priced").
- **H6** diet phrase rows and country-facts aliases.
- **H7** each cycle, re-read every `seasonal_highlights.yaml` row (`weekday`, `in_city` only as the page supports).
- **H8** cost-level review of NL April and DE June dorm, cheap food and activities levels with current sourced figures (B1 lean USD 1,114 vs A1 ≈ 805; B2 lean USD 918 vs A2 dorm ≈ 1,670).
- **A12 data note:** the `generic_name_words` additions (A12.3d) are AI-drafted; a person may review them with H6.

## A12.9 Ordered tasks

Every Python task ends with `pytest -q` on its test files plus `ruff` and `mypy` on touched files. Tests are offline with hand-written fixtures.

**Wave 1 (parallel; disjoint files)**
- **T1 Visa ids** (A12.1): `orchestration/visa_explain.py`, `tests/test_visa_explain.py`.
- **T2 Claims, reason-coded checks, script helpers** (A12.2, A12.4a helpers): `orchestration/synthesizer.py`, `agents/prompts/synth_overview.md`, `agents/prompts/flights_summary.md`, `tests/test_overview.py`, the synthesizer part of `tests/test_text_hygiene_a12.py` (`test_clean_strips_cjk_unless_kept`, `test_other_scripts_untouched`, `test_overview_text_strips_cjk`).
- **T3 Vegetarian web** (A12.3): `tools/veg_candidates.py`, `tools/web.py` (`search_results`, `_search` only), `data/diet_terms.yaml`, `data/CHECKSUMS` (**only task that writes CHECKSUMS**), `tests/test_veg_candidates.py`, `tests/test_web.py`, `tests/test_tabs_dining.py`.
- **T4 Low end** (A12.5): `tools/flight_research.py`, `tests/test_flight_research_a8.py`.
- **T5 Area anchors** (A12.4b): `services/place_match.py`, `tests/test_place_match.py`.

**Wave 2 (after T2; T6 and T7 in parallel, disjoint files)**
- **T6 Tabs script wiring** (A12.4a tabs part): `orchestration/tabs.py`, the tabs tests of `tests/test_text_hygiene_a12.py`.
- **T7 Enrich wiring** (A12.6, `keep_cjk` for SYNTH / FLIGHTS_SUMMARY / VISA_EXPLAIN): `orchestration/enrich.py`, `orchestration/postprocess.py` (`_dedupe_warnings` only), `tests/test_enrich_fallback_a12.py`, `tests/test_logging_redaction.py`. Needs T1 for the `keep_cjk` argument of `visa_explain.validate`.

**Wave 3 (after all of the above)**
- **T8 Snapshots** (A12.SNAP), including the cycle-4 and cycle-5 updates.

**Wave 4 T9 Docs and verification**
- Update `README.md` "Current status" and the `CLAUDE.md` status line: A12 (cycle 6), contract still 1.8, no new host, no new config, test counts.
- Run `make lint`, `make test-py`, `make test-java`. If the user allows a rebuild: `make up` and both review briefs by hand (one rerun each; no review 7).
- **Acceptance (EG→NL, 12 to 19 Apr 2027):** the visa document-pack text has no internal id and no "X (X)" echo of a document name; the overview never states the teaser low end alone; any rule-based itinerary, food, hotels or overview notice ends with a "Reason: …" sentence when the AI step ran and failed (timeout, unreadable, failed checks, error), and the log has one `ai_fallback` line per fallback step; in "Price sources", the first observation of an option with a low end reads "Used for the low end: …"; no CJK character anywhere.
- **Acceptance (LB→DE, 14 to 22 Jun 2027):** no `de.…` token in the visa text; the overview does not cite 263 without 559 (or the run's equivalent pair); no "Biergarten Vegetarian"-type generic name; web vegetarian rows (0 to 3 per city is the realistic yield) never show a HappyCow, Tripadvisor or other guide host as "own website", and `veg_web … searches=4`; Marienplatz (when proposed as an area) is not "Could not be confirmed" when Nominatim returns it; no CJK character in itinerary rows or map links.
- Job p50 no worse than the A11 baseline + 2 s; LLM call count equal to the A11 baseline.

## A12.L Later (not in this cycle's acceptance)
- **L1** After a per-chunk `TimeoutError` in `_itinerary_chunked`, stop new chunks (`stopped_for_time = True; break`) instead of `continue` (R5 b). Do it only after one EG→NL log read shows `ai_fallback step=ITINERARY code=TIMEOUT`.
- **L2** The flight note "({n} sources)" counts observations beyond the 5 listed; reword to "({n} observations, up to 5 listed)".
- **L3** Day-6 / Day-4 filler lines beside a seasonal event; Pergamon on the Museum Island day (cosmetic, R7 table).
- **L4** "Most comfortable: AF, about 33952.00 EGP" without USD or thousands separator (cosmetic).
- **L5** A11.L leftovers (L1 itinerary time share, L3 lean activities, L4 second-city place-check share, L5 A10 leftovers).

## A12.10 Risks
- **More SYNTH / FLIGHTS_SUMMARY fallbacks** when the model quotes the low end alone. Correct; the rule-based highlight already shows the range.
- **Fewer place names** when a model emits a CJK character in a Latin-script plan: the item stays, without a place.
- **Right-segment names** could still pick a brand that is not a restaurant; every row still needs a Nominatim VERIFIED match as a restaurant, so the risk is a wrong label "own website" only when the host also carries the brand.
- **`tools/web.py` is a security-listed file:** the change touches only the result count of `search_results`; no fetch, redirect, SSRF or allowlist code. Review it as such.
- **Generic-word list growth** may drop a real restaurant named only with local words (e.g. "Gasthaus Berlin"); such names were never distinctive enough to place-check reliably.

## A12.ASK Decisions only the user can make (not done in A12)
1. **New hosts of any kind** (map, events, fare or restaurant services). None added.
2. **Other public Overpass instances** (name one) to restore the OSM vegetarian list and day trips.
3. **Self-hosted Overpass** compose profile (DE+NL extract, about 5 to 10 GB, one-time import, security review of one more internal container with no published port).
4. **Larger model:** `make up-gpu` (NVIDIA GPU) or `make up-hostllm` (7 to 14B instruct on the host). B1's AI itinerary failed two runs in a row on `qwen3:4b` CPU.
5. **Paid fare API** (for example Duffel or Kiwi Tequila, key from env, under their terms), or accept teaser-only ranges for good.
6. **Press/blog discovery of restaurant names** from the approved press fetch class (at most 2 pages, robots fail-closed, each name confirmed by Nominatim). A new purpose for an approved route.
7. **D2 policy** for checked-and-not-found AI names ("Kaiser Kellner"): keep and flag (today), move below, or hide.
8. **Owners for H0 to H8**, above all H1 (`req.lb.schengen`) and H8.
9. **Stop code cycles after A12** (R7 §7): confirm that the A12 rerun is the last code verification.
