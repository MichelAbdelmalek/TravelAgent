# PLAN_AMENDMENT_CYCLE9 (A15): visa required or not, per traveller, and which office to use

Status: plan only (2026-12-05). Nothing implemented. Overrides `PLAN.md` and earlier amendments where they conflict.
User request: "for visa make sure to search whether this country requires a visa for this nationality (from the input)
or not; which office should I go to, VFS or TLS or other? give more specific data."

**Contract:** additive bump **1.10 -> 1.11** (new enum values, one new model, two new optional fields; see T2). Deploy
the **agent before the web**. Production uses the lenient mapper (`AgentJson.lenient()`), so an old web ignores the new
fields; the strict test mapper needs the Java records in the same change.
**Fetch sources:** no new host. Every fetch stays on `official_domains.yaml` hosts through `VisaFetcher`
(`PoliteFetcher`: breaker, robots fail-closed, spacing, SSRF guard via `WebToolkit.fetch_raw`). Provider sites
(VFS/TLS/BLS) stay link-only. No passport-index data, no passportindex.org/Timatic scraping, no Wikipedia/Wikivoyage.

## 1. What the code does today (verified 2026-12-05 on `main`, 39091a9)

| Area | Finding | Where |
|---|---|---|
| Entry research trigger | Runs **only for pairs that are UNKNOWN** after curated rows and the dataset. A draft curated row (all rows are drafts) blocks research. EG->GR has draft `req.eg.schengen`, so it was never searched; only US->GR was. | `orchestration/hybrid.py` `unknown_pairs`, `research_entry_types` |
| Search budget bug | `entry_research_max_searches` (3) and `max_fetches` (3) are **per run, not per pair**. `search_queries` returns up to 3 queries for a Schengen pair (2 destination sites + EC), so the first pair uses the whole budget and a second pair ends `NOT_FOUND/NO_RESULTS` without any search. | `tools/entry_research.py` `_Run.search`, `page_text`; `config.py:176-179` |
| Failure reasons | `FetchOutcome.kind` is `ok/breaker_open/robots_disallow/deadline/challenge/http_error/error`, but the per-pair reason collapses all of them into `FETCH_FAILED`. The UI shows one section-level line ("Automatic check: official page could not be read"), with no link, and only for the first row that has a reason. | `entry_research.py` `pair()`; `models/sections.py` `EntryResearchReason`; `web/.../view/Fmt.java` `researchReasonLine` |
| Outcome cap | `entry_research` is capped at 3 rows (`_cap(3)`, `pairs[:3]`); a party can have up to 9 travellers x 3 nationalities. | `models/sections.py:555`, `entry_research.py` |
| Ladder | Official live read > fresh curated > RESEARCHED_OFFICIAL > draft/stale curated > dataset > UNKNOWN. Several nationalities: most favourable known type wins. Researched values are never HIGH and never set a channel. Correct, keep. | `services/visa_requirements.py` |
| Residence | Residence is **one per request** (`Residence.country/status/permit_*`), with no city. Non-citizen residents or holders of Schengen-area visas get the `W_RESIDENCE` warning only; the type never changes. `NOT_REQUIRED_RESIDENT` is only set for passport == destination. | `models/request.py:65`, `services/passport_index.py` `residence_may_change_rule` |
| Channel | One `VisaApplication` per section, keyed RESIDENCE>DESTINATION. Order: curated centre (no fetch) > cache > pages the entry research fetched > **at most one** fetch of a government search result. `channel_extract` knows only VFS/TLS/BLS and needs the residence country named within 300 chars. Embassy-direct and eVisa portals are never detected from a page. | `hybrid.py` `_channel_lookup`, `services/channel_extract.py`, `services/visa_centres.py` |
| Curated centres | 4 rows: `centre.lb.fr` (UNKNOWN, draft), `centre.lb.de`, `centre.lb.nl`, `centre.eg.nl` (VFS, `checked_by: agent_curation`, `last_checked` set). | `data/visa_centres.yaml` |
| **"Verified" leak** | `effective_state` ignores `checked_by`; a row with `last_checked` set is not a draft, so `resolve_centre` sets `channel_confirmed=True`. The three agent-curated rows render as **"Channel"** (not "Likely channel (not confirmed)") and get an `appointment_link`. This breaks "never verified without a person". | `services/visa_kb.py:147`, `visa_centres.py` `resolve_centre`, `templates/plan/visa.html:75` |
| GR data | `by_country.GR: [mfa.gr]` present (A14.ASK 2), no `visa_hints.countries.GR` portal, no `centre.eg.gr`, no `req.us.schengen` (only in a test fixture). H10 still pending. | `data/*.yaml` |
| Crete run (plan6.txt) | Traveller A (EG): "Embassy visa, up to 90 days, Draft, verify" (EUR-Lex source). Traveller B (US): "Not confirmed ... Ask the Greece (GR) embassy in Egypt". Channel: "Likely channel (not confirmed) VFS Global" from a search result, steps are Google searches. A passportindex.org checker **link** is shown per nationality (link only, no fetch). | scratchpad `plan6.txt` lines 55-170 |

What already fits the request: per-nationality rows (`by_nationality`), `TravelerVisa.fact` (source, `last_checked`,
quote), the official-page channel with quote and date, `VisaCenter`, `VisaFee.amount_kind=PROVIDER_SEE_LINK`.

## 2. Design

### 2.1 Entry check per traveller (goal 1)
- **Always check**: every distinct (nationality, destination) pair of every traveller, except own country, is
  researched unless it has a FETCHED value or a fresh curated row **confirmed by a person** (see 2.4). Order: UNKNOWN
  pairs first, then draft/stale curated pairs, then the rest. Default cap `ENTRY_RESEARCH_MAX_PAIRS` 3 -> **4** (le 6).
- **Per-pair budget**: `entry_research_max_searches_per_pair=2`, `entry_research_max_fetches_per_pair=2`, with run
  totals `max_searches` default 3 -> **8** (le 12) and `max_fetches` 3 -> **6** (le 8). Deadline stays 20 s; pairs run
  sequentially (one shared pacer), so a slow host cannot starve the others beyond the deadline: unreached pairs are
  `TIMEOUT`, not silent.
- **Queries** (country names only, no traveller data): the existing `"{dest} visa {nat} citizens"` on the destination's
  official sites (role order from `official_sites_by_role`), plus for Schengen members one EC query
  `"Schengen visa list {nat}"` on `home-affairs.ec.europa.eu`. Results must classify GOVERNMENT and pass `scope_of`.
- **Result state per traveller** (shown name -> `Requirement`): `VISA_FREE` (+ days) / `VISA_REQUIRED` /
  `ETA` (`ETA_REQUIRED`) / `EVISA` / `VISA_ON_ARRIVAL` / `NOT_CONFIRMED` (`UNKNOWN`). Each state shows source URL,
  date checked and, when not confirmed, the reason enum plus an official starting link (2.5). A research result that
  agrees with a draft row is shown as "Read today on the official page, verify" (MEDIUM) and the draft label stays on the
  curated row; a disagreement keeps the existing `_researched_conflicts` warning and the research value wins (ladder).
- **Multi-nationality**: each nationality is checked and shown on its own row (existing `NatRow`); the traveller's
  headline is the most favourable *known* type (existing `_better`). If one nationality is `NOT_CONFIRMED` and another is
  `VISA_REQUIRED`, the headline is `VISA_REQUIRED` with the line "Your {country} passport could not be checked; it may
  give an easier entry." Never pick an unknown passport as best.
- **Residence permits**: never change the type automatically. Keep `W_RESIDENCE`; add per traveller the fixed line
  "You live in {res} as a {status}. Some countries give easier entry to residents or visa holders: check this on the
  official page below." A Schengen residence-permit rule (`NOT_REQUIRED_RESIDENT` for other Schengen states) lands only
  as a curated row confirmed by a person (H15, A15.ASK 3).

### 2.2 Application office (goal 2)
- Applies only to travellers whose headline is `VISA_REQUIRED`, `NOT_CONFIRMED` ("if a visa is required"), or
  `EVISA`/`ETA` (portal only). The Java view lists who it applies to (no new field).
- **Sources allowed**: a curated, dated, sourced row in `visa_centres.yaml`, or text on a fetched GOVERNMENT page of the
  destination (embassy/consulate/ministry) scoped to the residence country. Search-only provider URLs stay
  "candidates (not confirmed)". Model memory is never a source (no LLM in the channel path, as today).
- **Channel detection** in `channel_extract` (deterministic, quote verbatim <= 240 chars, residence named within 300
  chars, MEDIUM, `channel_confirmed=False`): VFS/TLS/BLS as today, plus **EMBASSY/CONSULATE direct** (phrases such as
  "submit (your application) in person at the (consular section of the) Embassy/Consulate", "by appointment at the
  Embassy", without a provider name in the window) and **EVISA_PORTAL / ETA_PORTAL** when the entry type is EVISA/ETA
  and the destination has an `official_domains` application-portal role (link from data, labelled "Official portal").
  Two different channels named -> `UNKNOWN` with both shown as candidates (existing rule).
- **Targeted embassy lookup**: if no curated row and no hit from research pages, one extra search
  `"{dest} embassy {res} visa"` on the destination's `by_country` sites, MATCH scope first; fetch budget for the channel
  stays **1** (A10.2) plus at most **1** more only if the first fetch ended `robots_disallow`/`breaker_open`/`challenge`
  on a *different* host (no second try on the same host).
- **Specifics** (new `ApplicationFact` list, 2.3), each from the same official page window or a curated row, with its
  source and date: `CENTRE` (city/centre name as written), `BOOKING` (link on that page to an allowlisted provider or
  official booking host), `LEAD_TIME` (as written, e.g. "appointments ... weeks"), `VISA_FEE` / `SERVICE_FEE` (text
  only, never parsed to `Money`; existing rule "Provider service fees are never numbers"), `BIOMETRICS`
  ("fingerprints", "biometric"), `WALK_IN`. Kinds with nothing found are listed in `unknown_facts` and rendered as
  "Not stated on the official page: lead time, service fee, ...".
- **City of residence**: there is no residence city in the request. Default (no contract change for the request): the
  centre list is shown as written; when the request's `origin.city` matches a centre city it is marked "near your
  departure city". A real `residence.city` field is A15.ASK 1.

### 2.3 Contract 1.11 (all server-only, additive)
- `EntryResearchReason` += `ROBOTS_DISALLOWED`, `SOURCE_PAUSED` (breaker open), `BLOCKED` (challenge/401/403/429),
  `TIMEOUT` (deadline on a fetch), `NO_OFFICIAL_SITE` (no `by_country` row and not Schengen), `CONFIRMED_CURATED`
  (skipped because a person-confirmed row exists). `FETCH_FAILED` stays for `http_error/error`.
- `EntryResearchInfo` += `checked_on: date | null`, `source: Source | null` (the page read, when one was read),
  `start_link: Link | null` (2.5). Cap `entry_research` 3 -> 6 (Python `_cap`, openapi `maxItems`).
- `VisaApplication` += `facts: list[ApplicationFact]` (cap 8) and `unknown_facts: list[ApplicationFactKind]` (cap 7).
  `ApplicationFact {kind: CENTRE|BOOKING|LEAD_TIME|VISA_FEE|SERVICE_FEE|BIOMETRICS|WALK_IN, text <= 240, link: Link|null,
  source: Source, checked_on: date, origin: ChannelOrigin}`. `ChannelOrigin` unchanged.
- No new request field unless A15.ASK 1 is approved (then `Residence.city`, request contract stays "1.0" with an
  optional field, as for 1.9).

### 2.4 Curated data and "verified" (goal 3)
- `checked_by` gains meaning: only `checked_by: person` (new allowed value, set by a human) can make a row non-draft.
  `agent_curation`/`ai_review` rows with `last_checked` set are "read on the official page on {date}, verify":
  `channel_confirmed=False`, no `appointment_link`, label "Named on the official page (checked {date}), verify". This
  changes the three VFS rows' display from "Channel" to the unconfirmed label: intended (A15.ASK 2).
- The agent may add a sourced **draft** row only when, during implementation, it reads the page from an allowlisted
  host and records a verbatim quote (<= 240) in a `quote:` field; `last_checked: null`, `confidence: LOW`,
  `checked_by: agent_curation`. Otherwise the row is an H-task. `make check-visa-kb` gains: `quote` present for every
  `agent_curation` row, and `checked_by: person` required for any row with `confidence: HIGH`.

### 2.5 Failure behaviour (goal 5)
- Never silent: every researched pair yields one row with outcome, reason, date and `start_link`.
- `start_link` order (all from data, never guessed): `visa_hints.countries[dest].official_portal` -> first
  `by_country[dest]` host home page -> for Schengen `https://home-affairs.ec.europa.eu/` visa policy page from
  `visa_sources.yaml` if present -> else a web-search link labelled "Web search, not an official site" (existing
  pattern). No provider is ever named in a failure message.
- Bounded retry: none for `robots_disallow`, `challenge`, `breaker_open` (policy, final for the job; the process-wide
  breaker stays 3600 s). **One** retry after 1.5 s only for HTTP 502/504 or a connect timeout, only if >= 8 s remain,
  and only if T4 confirms in `PoliteFetcher.fetch`/`VisaFetcher._challenged` that these do not trip the breaker
  (503 does, so 503 is never retried). Instead of retrying a refused host, the next candidate host is tried within the
  per-pair fetch cap.
- Logs: add `fail_hosts=` with the allowlisted host and kind (`mfa.gr:robots_disallow`), enums and counts only; no
  query text, no traveller data.

### 2.6 UI and export wording (goal 4), fixed strings
Visa tab, "Entry at a glance" (`fragments/entry-glance.html`) per traveller and per nationality:
- `VISA_FREE`: "No visa needed for a stay of up to {n} days" (no days: "No visa needed (stay limit not stated)").
- `VISA_REQUIRED`: "Visa required" (+ visa type). `ETA_REQUIRED`: "Travel authorisation (ETA) required before travel".
  `EVISA`: "eVisa: apply online before travel". `VISA_ON_ARRIVAL`: "Visa on arrival".
- `UNKNOWN`: "Not confirmed" + reason line + "Start here: {start_link}".
- Provenance line: "Read on {host} on {date}, verify" (researched) / "From our reviewed list, checked {date}" (person) /
  "Draft, verify at the official source" (draft, unchanged).
- Reason lines (`Fmt.researchReasonLine`, now per row): ROBOTS_DISALLOWED "The official site does not allow automated
  reading, so we could not check it. Open it yourself."; SOURCE_PAUSED "The official site failed shortly before, so we
  did not try again. Open it yourself."; BLOCKED "The official site blocked automated access. Open it yourself.";
  TIMEOUT "The official site did not answer in time."; NO_OFFICIAL_SITE "We have no reviewed official site for {dest}
  yet."; NO_RESULTS/FETCH_FAILED/NO_MATCH/LLM_FAILED/CACHED keep today's words.
"Where and how to apply" (`plan/visa.html`): "Applies to: {names}"; channel label (unchanged rules); facts as a
definition list (Centre, Booking, Lead time, Visa fee, Service fee, Biometrics, Walk-in), each with "(official page,
{date}, verify)"; "Not stated on the official page: ..."; when no channel: "We could not confirm which office handles
{dest} visas in {res}. Start at the official page: {start_link}. Do not book with a provider until the official page
names it." Same blocks in `plan-print.html` and `MarkdownExporter.visa` (`### Entry check` table with a Reason and
Source column; `### Where and how to apply` with the fact list).

## 3. Tasks (ordered)

**T1 Verified-leak fix (data semantics).** `services/visa_kb.py` (`effective_state`: draft unless `checked_by ==
"person"` when `last_checked` is set; keep stale logic), `services/visa_centres.py` (no `channel_confirmed` for
non-person rows; walk-in and note stay), `scripts/probe_visa_sources.py --check` (new rules 2.4). Tests:
`agent/tests/test_visa_kb_c9.py::test_agent_curation_row_is_not_confirmed`, `::test_person_row_is_confirmed`,
`::test_high_confidence_requires_person`, `::test_agent_curation_requires_quote`;
`test_visa_centres.py::test_lb_de_shows_likely_channel` (update existing expectations that assert confirmed).
Accept: LB->DE renders "Likely channel (not confirmed)" with the embassy quote; no `appointment_link`.

**T2 Contract 1.11.** `contracts/openapi.yaml` (version, enums, `ApplicationFact`, caps), `contracts/examples/
plan_result_1_11.json`, `agent/app/models/sections.py` (+ `common.py` if the enum lives there), Java
`web/.../contract/PlanResult.java` (records `EntryResearchInfo`, `VisaApplication`, new `ApplicationFact`), HMAC
vectors unchanged (bodies only). Tests: `agent/tests/test_contract_c9.py::test_1_11_example_validates`,
`::test_server_only_fields_hidden_from_tool_schema`; Java `ContractExamplesTest` (strict mapper reads 1.11 and 1.10).

**T3 Per-pair budget and always-check trigger.** `orchestration/hybrid.py` (`unknown_pairs` -> `pairs_to_check` with
the order in 2.1; skip only FETCHED or person-confirmed), `tools/entry_research.py` (per-pair counters, outcome rows
for all checked pairs up to 6), `config.py` (new settings, new defaults and bounds), `.env.example`, README settings
table. Tests: `agent/tests/test_entry_research_c9.py::test_second_pair_gets_its_own_searches`,
`::test_draft_pair_is_researched`, `::test_person_confirmed_pair_is_skipped_with_reason`,
`::test_multi_nationality_unknown_never_best`, `::test_six_outcome_rows_cap`.

**T4 Failure reasons, start link, bounded retry.** `tools/entry_research.py` (map `FetchOutcome.kind` -> reason,
next-host fallback, retry rule 2.5 after reading `tools/flight_research.py:265-310` and `politeness.py`),
`services/link_policy.py` or a small `services/visa_start.py` (`start_link(dest, official, hints, sources)`).
Tests: `test_entry_research_c9.py::test_robots_disallow_reason_and_start_link`, `::test_breaker_open_no_retry`,
`::test_challenge_no_retry`, `::test_502_retried_once_when_time_left`, `::test_503_not_retried`,
`::test_next_host_tried_after_refusal`, `::test_log_has_hosts_and_no_query_text` (caplog: no country names in
free text beyond ISO2, no traveller refs).

**T5 Channel detection: embassy-direct and portals.** `services/channel_extract.py` (EMBASSY/CONSULATE phrases in
EN/FR/DE/NL/EL-in-English pages only, portal rule), `hybrid.py` (`_channel_lookup` targeted embassy search and the
second-host rule). Tests: `agent/tests/test_channel_extract_c9.py::test_embassy_direct_phrase_near_residence`,
`::test_embassy_phrase_without_residence_ignored`, `::test_provider_and_embassy_gives_unknown`,
`::test_evisa_portal_from_official_domains_role`, `::test_never_names_provider_from_search_only`.

**T6 Application facts.** `services/channel_extract.py` (`extract_facts(text, window, links, official)`: CENTRE,
BOOKING, LEAD_TIME, VISA_FEE, SERVICE_FEE, BIOMETRICS, WALK_IN, verbatim, links only to allowlisted hosts via
`make_link`), `visa_centres.py` (curated optional fields `centres`, `lead_time`, `service_fee`, `biometrics`, each
`{text, source}`), `hybrid.py` (fill `VisaApplication.facts/unknown_facts`; register every link in the trace).
Tests: `agent/tests/test_application_facts_c9.py::test_fee_text_never_money`, `::test_booking_link_must_be_allowlisted`,
`::test_unknown_kinds_listed`, `::test_quote_is_substring_of_page`, `::test_curated_fact_needs_source`.

**T7 Web view, template, print, Markdown.** `web/.../view/VisaView.java` (per-row reason, start link, "Applies to",
facts), `view/Fmt.java`, `templates/fragments/entry-glance.html`, `templates/plan/visa.html`, `templates/
plan-print.html`, `web/.../export/MarkdownExporter.java`. URL provenance and sanitizer unchanged (all links still pass
`LinkPolicy`). Tests: `VisaViewTest.robotsReasonShowsStartLink`, `VisaViewTest.appliesToListsOnlyVisaTravellers`,
`VisaViewTest.agentCuratedChannelIsLikely`, `VisaTemplateTest.factsRenderWithDateAndVerify`,
`VisaTemplateTest.noChannelShowsStartHereNotProvider`, `MarkdownExporterTest.entryCheckTableHasReasonAndSource`.

**T8 Snapshot scenarios.** `agent/tests/test_visa_c9_snapshots.py` with mocked search/fetch:
(a) EG+US resident in EG -> GR, mfa.gr `robots_disallow`, EC page `breaker_open`: A shows "Visa required, Draft,
verify" plus "Automatic check: ... does not allow automated reading" and the start link; B shows "Not confirmed" with
its own reason (not the section's); no provider named in a failure line. (b) LB->DE with the embassy page fixture:
VFS, Hamra centre, walk-in, service-fee text, "official page, {date}, verify". (c) Fixture embassy page with
"submit in person at the Consular Section" -> EMBASSY. (d) EVISA pair with a portal role -> EVISA_PORTAL link only.
Run on the classic orchestrator (graph branch not on main).

**T9 Data drafts (agent may do, 2.4 rules).** Only with a verbatim quote read from an allowlisted page during the
session: `req.us.schengen` (EC visa list page, VISA_FREE 90/180), `visa_hints.countries.GR.official_portal`. If the
page cannot be read (robots/403), do not add the row: it becomes H13/H10. Regenerate `data/CHECKSUMS`.

**T10 Docs.** README "Current status", `docs/STATUS.md`, `SECURITY.md` (no new host; retry rule; `checked_by:
person`), `CLAUDE.md` status line.

Commands (in order, after each of T1-T8 as relevant):
`make test-py AGENT_TEST_IMAGE=travelagent-agent:test-c9` ;
`make lint AGENT_TEST_IMAGE=travelagent-agent:test-c9` ; `make check-visa-kb` ; `make test-java` (T2, T7).
Acceptance for the cycle: all four green; the T8 snapshots pass; `grep -rn "Channel\b" ` in the LB->DE rendered
snapshot shows the unconfirmed label; no new entry in `official_domains.yaml`; no PII in new log lines (T4 test).
Not in scope: rebuild, `make up`, manual run (needs the user's go-ahead, as in earlier cycles).

## 4. Decisions only the user can make (A15.ASK)
1. Add an optional `residence.city` to the request (wizard field, contract request field) so the office can be matched
   to the traveller's city? Default without it: centres shown as written, matched against the departure city only.
2. Accept that the three agent-curated VFS rows (LB->DE, LB->NL, EG->NL) change from "Channel" to "Likely channel (not
   confirmed)" until a person sets `checked_by: person` (T1)? Recommended yes (hard rule "never verified without a person").
3. Allow a curated rule row "Schengen residence permit -> no visa for other Schengen states" once a person confirms it
   (H15)? Until then residents only see the warning.
4. Keep the passportindex.org checker **link** (indicative, "Not an official site") in "Entry at a glance", or remove it?
   It is a link only, never fetched; the dataset stays out (licence not approved).
5. New defaults: up to 4 pairs, 8 searches, 6 fetches per plan, 20 s deadline (more outbound requests to government
   hosts per plan). Accept, or keep 3/3/3?
6. Allow the one 502/504 retry (2.5), or no retry at all?

## 5. Human data tasks (never filled by the agent without a verified source)
| ID | Task | Source a person must read | Until done |
|---|---|---|---|
| H1 | Confirm `req.lb.schengen`, `req.eg.schengen` (Annex I) | EUR-Lex Reg. (EU) 2018/1806 | "Draft, verify" |
| H10 | `centre.eg.gr`, confirm `by_country.GR: [mfa.gr]`, `visa_hints.countries.GR` portal | Greek embassy in Cairo page on mfa.gr | VFS stays a search candidate |
| H13 | `req.us.schengen` (Annex II, 90/180) if T9 could not read the EC page | EC visa policy page / EUR-Lex Annex II | US->GR depends on live research |
| H14 | Set `checked_by: person` on `centre.lb.de`, `centre.lb.nl`, `centre.eg.nl` after re-reading the embassy pages; add `lead_time`/`service_fee`/`biometrics` text if stated | the listed `sources` | "Likely channel (not confirmed)" |
| H15 | Schengen residence-permit rule row (A15.ASK 3) | EC page on residence permits / Schengen Borders Code | warning only |
| H16 | `centre.lb.fr` channel | France-Visas end of form or the consulate | UNKNOWN with candidates |
No ETIAS or EES statement is added by this cycle (existing `test_no_etias_text_says_not_needed` stays).

## 6. Security notes
- No new fetch host; channel fetches per plan rise from 1 to at most 2, entry fetches from 3 to at most 6, all through
  `VisaFetcher` (robots fail-closed, breaker, spacing, SSRF guard, exact-host allowlist per fetch).
- Provider pages remain link-only; a provider is never named in a failure path.
- New text fields are verbatim official quotes (<= 240) and pass the web sanitizer; links pass `make_link` and the web
  `LinkPolicy`/URL provenance check (every shown URL is registered in the run trace).
- Logs: ISO2 codes, enums, counts, allowlisted hosts; no traveller names, DOB, nationality-per-person, or query text.
