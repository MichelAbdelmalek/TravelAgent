# PLAN amendment A3: visa document checklists, application centres and "complete file" guidance

**Precedence:** this amendment overrides `PLAN.md`, `PLAN_AMENDMENT_OSS.md` (A1) and `PLAN_AMENDMENT_FLIGHTS.md` (A2, including A2.2.7 "Visa" and A2.11.3c) wherever they conflict. Everything else stands. The hard constraints in `CLAUDE.md` and `SECURITY.md` are unchanged: HMAC web<->agent, the SSRF guard (`services/netguard.py`, `tools/web.py`), the visa official-domain allowlist, URL provenance (agent and web), output sanitization, no PII in logs or prompts, no passport numbers, only `web` publishes `127.0.0.1:8080`, and `contracts/` as the single source of truth. `JOB_TIMEOUT_SECONDS=900` is unchanged.

**Facts this amendment is built on:**
1. Real hybrid run (residence LB, nationality LB, destination FR, 10 days, VEGETARIAN): the visa section held only links (`france-visas.gouv.fr`, `visa.vfsglobal.com/lbn/...`, `visas-fr.tlscontact.com/.../lbBEY2fr`, a Google search link). `requirement` was `UNKNOWN` for every traveller. `documents`, `fees` and `processing_time` were empty. The summary said "not interpreted automatically". Step titles were raw SearXNG titles such as `Official source: Schengen visa | vfsglobal | vfsglobal`.
2. Cause: `build_visa_hybrid` (`orchestration/hybrid.py`) only searches and lists results. `visa_hints.yaml` holds the Schengen member list and portals, nothing else. Nothing in the code holds document knowledge.
3. CPU budget: `qwen3:4b-instruct-2507`, about 5-9 tok/s generation and about 25 tok/s prompt evaluation, one model loaded. The other AI tabs already use about 8 of the 15 minutes. **Visa work must be deterministic and finish in about 25 s or less, running in L0 in parallel with the other deterministic builders.**
4. `PlanRequest` already carries everything the checklist needs: `nationalities`, `residence.country/status/permit_expiry`, `trip_purpose`, `age_at_departure/age_group`, `passport_expiry` (a date, not a number), `prior_visas[].refused`, dates and budget. **No new input field and no new PII is needed.**
5. User requirement added during design: use the **Passport Index dataset** (`github.com/ilyankou/passport-index-dataset`, MIT licence, derived from passportindex.org, about 199 passports, tidy CSV `passport, destination, requirement`) to show, per traveller and nationality, whether entry is visa-free, visa on arrival, eTA/eVisa, visa required or no admission. It is shown first on the visa tab and in the overview, and it selects the type of checklist. A third-party page says the repo is archived and continued at `imorte/passport-index-data`. **That is unconfirmed**, so the repo status and freshness must be checked before pinning (V2b).
6. Existing reusable parts: `services/visa_scope.py` (`scope_of`, `filter_by_scope`, VFS/TLS/embassy URL patterns), `services/robots.py` (fail-closed robots cache), `services/politeness.py` (`CircuitBreaker`, `HostPacer`), `WebToolkit.fetch_raw` (SSRF-guarded raw fetch), the `data/CHECKSUMS` fail-closed pattern (`flight_data.py`, `cost_levels.py`), and the honest `FLIGHT_RESEARCH_USER_AGENT`.

Items that need user approval are marked **[APPROVAL]** and collected in A3.11.

---

## A3.1 Goals, non-goals and an honest feasibility table

**Goals**
0. **Entry type first:** for every traveller, the visa tab and the overview open with "Entry at a glance": visa-free (with the day limit only if the data has one), visa on arrival, eTA/eVisa, visa required, no admission, or "not found, verify at the official source". It is computed per nationality, and the most favourable one is highlighted. The source is labelled: a curated official entry, or "Indicative: Passport Index dataset (MIT), last updated {date}". The checklist that follows depends on this type (A3.4.7).
1. For every job, the visa tab shows **a per-traveller document checklist**, grouped into "what to prepare", with a status per item (`REQUIRED`, `LIKELY`, `OPTIONAL`, `VERIFY`), a source link and a "last checked" date on every item.
2. Show the **right place to apply** (official portal, VFS Global, TLScontact, BLS or the embassy) for the residence and destination pair, resolved deterministically. When the code cannot be sure, it says so and shows the candidates that were found on official domains.
3. Show **fees, processing time and a dated timeline** (earliest application date, recommended appointment date, latest safe date) only from curated, dated, sourced entries or from fetched official text.
4. Give **"complete and consistent file" guidance**: curated text plus checks computed from the plan itself (dates, cities, budget, passport and permit validity, prior refusals).
5. Every requirement shown traces to a curated KB entry (`source_id`, official URL, `last_checked`, confidence) or to fetched official text. Everything else is labelled "Verify with the official source".
6. Deterministic and fast: 0 LLM calls by default, 25 s or less wall time, and correct output when SearXNG, the network and the LLM are all down.

**Non-goals**
- No promise or score of "approval chances". The app helps the traveller build a complete, consistent file. The decision belongs to the consulate.
- No legal or immigration advice. No advice that could mislead a consulate. The app never suggests hiding a previous refusal.
- No appointment-slot checking, no login to VFS, TLScontact or BLS, no form filling, no booking.
- No headless browser, no CAPTCHA solving, no bot-detection bypass, no browser User-Agent spoofing, no proxies, no undocumented provider APIs.
- No passport numbers, names or DOB. No new request field.
- No LLM-written requirement, fee, number or URL.

**Feasibility for free (Docker, CPU, no paid API)**

| Source or technique | What it can give | Feasible for free? | Decision |
|---|---|---|---|
| EU Visa Code (Regulation (EC) No 810/2009, as amended by (EU) 2019/1155) and Regulation (EU) 2018/1806 on EUR-Lex | Schengen common core: passport validity, photo, form, insurance minimum, supporting documents, fee bands, decision times, application window, fingerprint rules, the visa-required nationality list | Yes. Static HTML on `eur-lex.europa.eu` (already allowed through `europa.eu`) | **Curated KB, authored by hand**. Not fetched at runtime (the text is long and stable) |
| `france-visas.gouv.fr` and other destination portals (`gov.uk`, `canada.ca`, `travel.state.gov`, `vistoperitalia.esteri.it`...) | Information pages: documents by visa type, fees, where to apply | Partly. Static information pages are usually server-rendered. Interactive wizards (France-Visas "visa wizard", gov.uk "check if you need a visa") need JS or form posts | **Runtime fetch of curated URLs only** (A3.3.3), if the V3 probe shows the page is fetchable and robots allows it. Wizards are linked, never driven |
| GOV.UK Content API (`www.gov.uk/api/content/<path>`) | The same guidance pages as JSON | Likely (public, documented, official) | Candidate source for UK pages, subject to the V3 probe |
| Embassy pages (`lb.ambafrance.org`, `lb.usembassy.gov`, `diplo.de` missions) | Local specifics: which provider, local fee currency, extra local documents | Often server-rendered, but the layout varies per mission | Curated URL per residence/destination pair, fetched only when probed fetchable |
| `visa.vfsglobal.com` | Per-country checklists, service fees, centre addresses | **No, in practice.** The site is a JS single-page app behind a bot-protection layer. A plain GET returns a shell or a challenge page. The provider's terms restrict automated access | **Link only.** Never fetched by default (`VISA_PROVIDER_FETCH=false`) |
| `*.tlscontact.com` | Same | **No, in practice.** Same reasons | **Link only** |
| `blsinternational.com` and `bls*` hosts | Same | Varies; often protected | **Link only** |
| Appointment availability | Free slots | **No.** It needs a login, often a CAPTCHA, and its terms forbid automation | Never. The UI tells the user to check slots early |
| Passport Index dataset (ilyankou, MIT, CSV on GitHub) | Entry type per (passport, destination) for about 199 passports, sometimes with a day count | Yes. One manual download, bundled and checksum-pinned. **Nationality only** (it ignores residence, permits and prior visas) and it can lag behind rule changes | **Bundled indicative lookup** (A3.2.8). Never fetched at runtime. Official curated entries always override it |
| `passportindex.org` itself | The upstream data | **No.** A check on 2026-12-01 got HTTP 403 for every page except `robots.txt` (homepage, terms of use, about, compare pages). Its `robots.txt` carries `Content-Signal: search=yes,ai-train=no,use=reference`, cites EU Directive 2019/790 Art. 4 as an express reservation of rights, and disallows named AI crawlers. Its terms, any official download or API, and its update dates could not be read | **Never fetched or scraped, at runtime or in tooling.** No attempt to get around the 403. The UI only has a plain outbound "Compare on Passport Index" link |
| Wikipedia "Visa requirements for X citizens" (CC BY-SA) | Cross-check of the dataset; fallback source | Yes, but it is not a primary source | **Fallback rank 2** (A3.2.8): only through a one-time, curated, attributed import approved by the user. Never scraped live, never shown as an official source |
| SearXNG with `site:` on official domains | Discovery of the right provider page and embassy page | Yes (already in use) | **Discovery only.** A search result is never a fact, only a link |
| LLM (`qwen3:4b-instruct`) | Plain-language summary of facts already found | Yes, but slow (about 30-40 s for one short call) and it can hallucinate | **Optional, off by default** (A3.5). It never adds requirements, numbers or URLs |

---

## A3.2 Curated knowledge base (YAML under `agent/app/data/`) **[APPROVAL]**

### A3.2.1 Files

| File | Purpose |
|---|---|
| `visa_kb.yaml` | Document catalogue, rule sets (Schengen core, per-destination deltas, visa-type deltas), fee and processing facts, timeline rules |
| `visa_requirements.yaml` | Requirement classification by nationality, plus residence-based deltas. A pair appears only with a source and a date. A missing pair means `UNKNOWN` |
| `visa_centres.yaml` | Where to apply, per (residence ISO2, destination ISO2): channel, provider, exact provider/embassy URLs, notes |
| `visa_sources.yaml` | Official URLs the extractor may fetch at runtime, with extraction profiles and the content hash seen at the last manual check |
| `visa_guidance.yaml` | Curated "complete and consistent file" tips, with sources where an official one exists |

Optional sixth set (A3.2.8, only if approved): `passport_index.csv`, `passport_index.LICENSE`, `passport_index.meta.yaml`, the indicative entry-type lookup.

All five (and the optional set) are added to `data/CHECKSUMS` and verified on first load. **Fail closed:** a mismatch or a schema error disables the KB for the process. The visa tab then falls back to today's behaviour (links only), with the MEDIUM warning `VISA_KB_UNAVAILABLE`. Each file carries the header "Curated. Every fact needs an official source URL and a last_checked date. Verify before editing. Regenerate CHECKSUMS after any change."

### A3.2.2 Common entry fields (every fact, document, fee, rule and tip)

```yaml
id: schengen.insurance            # ^[a-z0-9_.-]{1,64}$, unique across files
sources:                          # at least 1; each URL must classify GOVERNMENT or AUTHORIZED_PROVIDER (checked at load and by make check-visa-kb)
  - url: https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:02009R0810-20200202
    ref: "Art. 15"                # article or page section; free text, 80 chars max
last_checked: 2026-12-10          # date a human compared the entry with the source; null = draft
checked_by: maintainer            # role, never a personal name
confidence: HIGH                  # HIGH = read on the official legal text or destination portal; MEDIUM = provider or embassy page; LOW = indirect
status_default: REQUIRED          # REQUIRED | LIKELY | OPTIONAL | VERIFY
```

**Load-time rules (in code, `services/visa_kb.py`):**
- An entry with `last_checked: null` is a **draft**. Its status is forced to `VERIFY` and its confidence to `LOW`.
- An entry older than `VISA_KB_STALE_DAYS` (default 180) keeps its text, but its status is downgraded to `VERIFY` and the UI shows "Last checked {date}, may be out of date". One INFO warning `VISA_KB_STALE` per job lists the counts.
- Any numeric field (`amount`, `days`, `months`, `min_cover`) **must** have a `sources` entry. Otherwise the loader rejects the file (fail closed). This is how "do not invent numbers" is enforced in code.
- Text fields: 300 chars max, plain text, no URLs (the loader rejects `http`, `www.` and bare domains in text).

### A3.2.3 Document catalogue (`visa_kb.yaml: documents`)

Groups (new enum `DocGroup`): `IDENTITY`, `APPLICATION`, `TRAVEL`, `ACCOMMODATION`, `FINANCES`, `INSURANCE`, `TIES`, `PURPOSE`, `MINORS`, `PREVIOUS_TRAVEL`, `OTHER`.

Each document has `id`, `group`, `name`, `detail`, `aliases` (EN and FR, used to match fetched list items, A3.3.4), `prepare_tips` (curated), `applies_when` (a condition over the inputs in A3.4.1) and the common fields.

### A3.2.4 Schengen short-stay (type C) common core: seed content

**Seed values to confirm in V2.** The figures below come from the Visa Code as amended. V2 must re-read each article on EUR-Lex, set `ref`, `last_checked` and `checked_by`, and correct anything that differs. Until then the loader treats them as drafts (`VERIFY`).

| id | Group | Item | Seed rule (to confirm) | Default status |
|---|---|---|---|---|
| `schengen.form` | APPLICATION | Completed and signed application form (France: online on France-Visas, printed and signed) | Visa Code Art. 10-11 | REQUIRED |
| `schengen.photo` | APPLICATION | One recent photo meeting ICAO standards | Art. 10(3)(c) | REQUIRED |
| `schengen.passport` | IDENTITY | Passport issued within the last 10 years, valid at least 3 months after the planned exit from the Schengen area, with at least 2 blank pages | Art. 12 | REQUIRED |
| `schengen.passport_copies` | IDENTITY | Copies of the passport data page and previous visas | Common practice; consulate lists | LIKELY |
| `schengen.biometrics` | APPLICATION | Personal appearance for fingerprints. Children under 12 exempt. Fingerprints taken in the last 59 months can be reused | Art. 13 | REQUIRED (age 12 or more) |
| `schengen.fee` | APPLICATION | Visa fee: EUR 90 adult, EUR 45 child aged 6 to under 12, free under 6 (fee revision applicable since 11 June 2024; confirm the act) | Art. 16 and the 2024 revision | REQUIRED |
| `schengen.insurance` | INSURANCE | Travel medical insurance, minimum cover EUR 30,000, valid in the whole Schengen area for the whole stay, covering repatriation, urgent care and emergency hospital treatment | Art. 15 | REQUIRED |
| `schengen.itinerary` | TRAVEL | Round-trip flight reservation or itinerary (a reservation, not a paid ticket) | Art. 14(1)(a) and consulate lists | REQUIRED |
| `schengen.accommodation` | ACCOMMODATION | Proof of accommodation for all nights: hotel reservation, or an invitation or attestation from the host | Art. 14(1)(b) | REQUIRED |
| `schengen.host_attestation` | ACCOMMODATION | France: "attestation d'accueil" when staying with a private host | France-Visas page | REQUIRED when `FAMILY_VISIT` or `FRIENDS_VISIT` |
| `schengen.funds` | FINANCES | Proof of means of subsistence: recent bank statements, payslips, sponsor letter with the sponsor's proof of funds | Art. 14(1)(c). **The daily reference amount is set by each member state. No number is shown unless the KB holds a sourced figure** | REQUIRED |
| `schengen.employment` | TIES | Employment certificate or employer letter with leave approval; business registration if self-employed; pension proof if retired | Art. 14(1)(d) and consulate lists | LIKELY |
| `schengen.student` | TIES | Enrolment certificate and school or university authorisation for absence | Consulate lists | LIKELY when age 18-25 or `STUDENT_PERMIT` |
| `schengen.residence_permit` | IDENTITY | Residence permit of the country of application, valid beyond the return date (the exact margin varies by consulate: verify) | Art. 6 (competence) and consulate lists | REQUIRED when `residence.status != CITIZEN` |
| `schengen.civil_status` | TIES | Civil-status documents (marriage certificate, family record book) when relevant | Consulate lists | OPTIONAL |
| `schengen.purpose_business` | PURPOSE | Invitation letter from the host company and employer mission letter | Annex II | REQUIRED when `BUSINESS` |
| `schengen.purpose_medical` | PURPOSE | Hospital confirmation and proof of payment ability | Annex II | REQUIRED when `MEDICAL` |
| `schengen.previous_visas` | PREVIOUS_TRAVEL | Copies of previous Schengen, UK, US or Canada visas | Art. 24 (visa history counts toward multiple-entry visas) | LIKELY when `prior_visas` is non-empty |
| `schengen.minor_birth` | MINORS | Birth certificate showing both parents | Consulate lists | REQUIRED when age under 18 |
| `schengen.minor_consent` | MINORS | Parental consent signed by both parents or the legal guardian, with copies of their IDs; the form is signed by a parent or guardian | Art. 10-11 and consulate lists | REQUIRED when age under 18 |
| `schengen.minor_custody` | MINORS | Custody or guardianship judgement when only one parent has authority | Consulate lists | OPTIONAL (VERIFY) |
| `schengen.translations` | OTHER | Certified translations of documents not in a language the consulate accepts | Consulate lists (languages vary) | VERIFY |

Processing facts (seed, Art. 23 and Art. 9): decision usually within 15 calendar days, which can be extended to 45; apply no earlier than 6 months before travel and, as a rule, no later than 15 calendar days before. Provider service fees are **never** in the KB as numbers (they change and are set in local currency on JS-only pages). They appear as "Provider service fee: see the provider page" with the provider link.

### A3.2.5 Destination and visa-type deltas (priority order)

Each delta lists `adds`, `removes` and `overrides` against a base rule set, plus its own sources. The ones marked "seed" have text in V2. The others ship as **link-only stubs** (official portal, form link, "verify the document list") until a maintainer curates them.

| Order | Destination | Base | Delta content (to curate and date in V2) | Official sources (allowlisted) |
|---|---|---|---|---|
| 1 | **FR** | Schengen core | France-Visas online form, then the provider named at the end of the form; `attestation d'accueil` for private stays; document list per purpose from France-Visas | `france-visas.gouv.fr`, `lb.ambafrance.org` (for LB) |
| 2 | DE | Schengen core | Form through the Consular Services Portal or VIDEX (verify per mission); mission-specific lists | `auswaertiges-amt.de`, `digital.diplo.de`, mission `diplo.de` pages |
| 3 | IT | Schengen core | Lists on Visto per l'Italia | `vistoperitalia.esteri.it` |
| 4 | ES | Schengen core | Lists from the consulate in the residence country | `exteriores.gob.es` |
| 5 | GB | `uk_visitor` | Standard Visitor visa applied online; biometrics at the provider centre; UK ETA for visa-exempt nationals; document guidance from the "Visiting the UK: guide to supporting documents" page | `gov.uk` |
| 6 | US | `us_b` / `us_esta` | ESTA only for Visa Waiver Program nationals; otherwise B-1/B-2 with DS-160 and an embassy interview; passport validity rule (verify, country exemptions exist) | `travel.state.gov`, `ceac.state.gov`, `esta.cbp.dhs.gov`, `usembassy.gov` |
| 7 | CA | `ca_trv` / `ca_eta` | Visitor visa (online, biometrics) or eTA for visa-exempt nationals | `canada.ca` |
| 8 | TR | `tr_evisa` | e-Visa for eligible nationals; residence or third-country-visa conditions (verify) | `evisa.gov.tr`, `mfa.gov.tr` |
| 9 | AE | `ae_visit` | Visit visa routes (verify per nationality) | `icp.gov.ae`, `u.ae` |
| 10 | EG | `eg_evisa` | e-Visa or visa on arrival (verify per nationality) | `visa2egypt.gov.eg` |
| 11 | JP | `jp_short` | Embassy short-stay visa or JAPAN eVISA where offered (verify per residence) | `mofa.go.jp` |
| 12 | TH | `th_evisa` | Thai e-Visa portal; exemption scheme (verify per nationality) | `thaievisa.go.th` (**new domain**, add to `by_country.TH` in V2) |

### A3.2.6 Requirement classification (`visa_requirements.yaml`)

**Precedence for the entry type of one (nationality, destination) pair**, highest first:
1. A fresh curated official entry in `visa_requirements.yaml` (or a fetched official confirmation). Origin `CURATED` or `FETCHED`.
2. A stale or draft curated entry. Origin `CURATED`, confidence LOW, "verify".
3. The bundled indicative dataset (A3.2.8). Origin `DATASET`, confidence MEDIUM at most, never HIGH.
4. Nothing: `UNKNOWN`, shown as "Not found, verify at the official source".

When rank 1 or 2 disagrees with the dataset, the curated value is shown and the INFO warning `VISA_DATA_CONFLICT` says "The indicative dataset says {X}; the official source says {Y}. The official source applies."

Rules:
- Key: (nationality ISO2, destination ISO2, purpose class `SHORT_STAY`). An entry gives `requirement` (existing `Requirement` enum), `visa_type`, `max_stay`, the common fields and optional `residence_deltas` (for example "holders of a valid US, UK or Schengen visa may apply for an e-Visa", each with its own source).
- **A missing entry means `UNKNOWN`**, exactly as today. The checklist is still shown, with the header "If a visa is required, prepare the following" and all statuses capped at `VERIFY`.
- Schengen destinations reference one shared entry per nationality, sourced from Annex I or II of Regulation (EU) 2018/1806.
- Multiple nationalities: the engine evaluates each one and picks the most favourable known requirement (order: `NOT_REQUIRED_RESIDENT` < `VISA_FREE` < `ETA_REQUIRED` < `VISA_ON_ARRIVAL` < `EVISA` < `VISA_REQUIRED`). If any nationality is `UNKNOWN` and none of the known ones is better, the result is `UNKNOWN`. `basis` names the passport used (ISO2 code only, rendered by the web app).

Seed proposal for V2 (each must be confirmed on the source and dated before it leaves draft):

| Nationality → destination | Seed requirement | Source to confirm |
|---|---|---|
| LB → Schengen (FR, DE, IT, ES...) | VISA_REQUIRED, Schengen C, 90 days in any 180 | Reg. (EU) 2018/1806 Annex I (EUR-Lex) |
| LB → GB | VISA_REQUIRED, Standard Visitor | `gov.uk/check-uk-visa` result page |
| LB → US | VISA_REQUIRED, B-1/B-2 (not a Visa Waiver Program country) | `travel.state.gov` VWP country list |
| LB → CA | VISA_REQUIRED, visitor visa | `canada.ca` entry requirements by country |
| LB → TR, AE, EG, JP, TH | **UNKNOWN until curated** (these rules change often and depend on residence and prior visas) | the destination portal |

The table is expanded later by nationality frequency of the user base. No pair is added without a source and a date.

### A3.2.7 Application centres (`visa_centres.yaml`)

```yaml
- id: centre.lb.fr
  residence: LB
  destination: FR
  channel: UNKNOWN            # VFS_GLOBAL | TLSCONTACT | BLS_INTERNATIONAL | EMBASSY | EVISA_PORTAL | UNKNOWN
  provider_urls: []           # exact URLs, each must pass scope_of(...) == MATCH and classify == AUTHORIZED_PROVIDER/GOVERNMENT
  form_url: https://france-visas.gouv.fr/
  note: "France-Visas names the centre to use at the end of the online form."
  sources: [...]
  last_checked: null
  confidence: LOW
```

**The LB→FR entry ships as `channel: UNKNOWN`**, because the real run found both a VFS page and a TLScontact page. A maintainer must read France-Visas or the embassy page in Beirut in V2 and set the channel. Until then both pages are shown as "Application centre candidates found on official provider sites. France-Visas confirms which one applies to you at the end of the form."

### A3.2.8 Indicative entry-type dataset (`data/passport_index.csv`) **[APPROVAL]**

**Source ranking** (the first one the user approves and V2b validates is bundled; only one is active at a time):
1. **User-approved bundled dataset:** `ilyankou/passport-index-dataset` (MIT), or its continuation if V2b confirms the repo is archived and a continuation exists (`imorte/passport-index-data` is named by a third-party page, unconfirmed; it needs the same checks and its own approval).
2. **Wikipedia "Visa requirements for X citizens"** (CC BY-SA): only as a one-time, curated import of the passports the user base needs, with attribution and the share-alike notice kept next to the file. Never scraped live.
3. **Official portals only:** no dataset. The entry type comes from curated entries alone, and missing pairs show "Not determined, verify at the official source".

**Upstream caveat (must be stated in the README and the UI attribution):** the GitHub dataset is derived from passportindex.org. The repo licence is MIT, but **the terms of the upstream site could not be verified** (403 to automated requests; robots.txt reserves rights and signals `use=reference`). The user decides whether to bundle it (A3.11), after reading the site's terms in a browser or asking the operator.

**Download (one time, manual, by the maintainer, after approval):**
- Never from passportindex.org. Only from GitHub, pinned to a commit SHA: `https://raw.githubusercontent.com/ilyankou/passport-index-dataset/<commit-sha>/passport-index-tidy-iso2.csv` and `https://raw.githubusercontent.com/ilyankou/passport-index-dataset/<commit-sha>/LICENSE`. V2b confirms the exact file names and the default branch at that commit before recording them.
- Before pinning, V2b records: repo archived or not, last commit date, the dataset's own "last updated" note, row count, and the set of distinct `requirement` values.
- Stored as `agent/app/data/passport_index.csv`, `passport_index.LICENSE` (copyright notice kept, as MIT requires) and `passport_index.meta.yaml` (`source_repo`, `commit_sha`, `file_url`, `data_date` (the dataset's own update date, or the commit date if none), `downloaded_on`, `rows`, `licence: MIT`, `upstream: passportindex.org`, `upstream_terms_verified: false`). All three go into `data/CHECKSUMS`.
- `scripts/import_passport_index.py` (dev only, run by hand, never in the image build or at runtime) validates and normalises the file. The agent has **no runtime egress to GitHub or passportindex.org** for this feature.

**Loader (`services/passport_index.py`, pure, `lru_cache`):**
- Verify the checksums. If the files are missing, fail the checksum, or fail validation (ISO2 codes, known values), the lookup is **disabled**: every pair returns `None`, the entry type falls back to curated entries or `UNKNOWN`, and one INFO warning `ENTRY_DATA_UNAVAILABLE` is added. **Nothing else in the visa tab depends on the dataset.**
- About 39k rows, loaded once into a `dict[(passport, destination)] -> raw value`.
- Value mapping (V2b confirms the exact strings in the pinned file; unknown strings map to `UNKNOWN`):

| Raw value | `Requirement` | `max_stay_days` |
|---|---|---|
| a number N (for example `90`) | `VISA_FREE` | N |
| `visa free` | `VISA_FREE` | null ("verify the length of stay") |
| `visa on arrival` | `VISA_ON_ARRIVAL` | null |
| `e-visa` | `EVISA` | null |
| `eta` | `ETA_REQUIRED` | null |
| `visa required` | `VISA_REQUIRED` | null |
| `no admission` | `NO_ADMISSION` (new enum value) | null |
| `-1` (same country) | `NOT_REQUIRED_RESIDENT` shown as "Citizen" | null |
| anything else (for example `covid ban`) or missing pair | `UNKNOWN`, "Not found, verify at the official source" | null |

- **Staleness:** if `data_date` is older than `PASSPORT_INDEX_STALE_MONTHS` (default 6), every dataset-derived item gets "may be out of date" and the INFO warning `ENTRY_DATA_STALE`.
- **Residence warning:** the dataset is nationality-only. The MEDIUM warning `RESIDENCE_MAY_CHANGE_RULE` ("Your residence permit or the visas you hold may change this rule; check the official source") is added for a traveller when `residence.status != CITIZEN`, or the residence country is a Schengen member, GB, US, CA, AE, SA, QA, KW, BH or OM, or the traveller holds a non-refused prior visa from one of those (from `prior_visas`).
- **Multiple nationalities:** each nationality is looked up; the most favourable result (order in A3.2.6) is highlighted and its nationality becomes `best_nationality`. Ties prefer a curated origin, then the longer `max_stay_days`.

**Passport Index visa checker link (link only):** next to every entry-type result the server adds one plain outbound link, `https://www.passportindex.org/travel-visa-checker/`, label "Check on Passport Index visa checker (indicative, not official)", `kind=INFO`. It is built by a link builder through `make_link()` and added to the trace (provenance). **No query parameters**: none are known for prefilling, so none are invented. The UI shows the traveller's nationality and destination beside the link so they can enter them. The app never fetches this host. `passportindex.org` is added to the `commercial` lists (A3.10 V2c), so it classifies `COMMERCIAL`, never `GOVERNMENT` or `AUTHORIZED_PROVIDER`, is rejected by every visa fetch policy, and shows the "Not an official site" badge in the visa tab.

---

## A3.3 Provider layer: resolve, fetch, extract, fall back

### A3.3.1 Centre resolution (`services/visa_centres.py`, pure, no network)

Resolution order (the first rule that applies wins):
1. A curated `visa_centres.yaml` entry with `last_checked` set and not stale: use its channel and URLs. Confidence comes from the entry.
2. A curated entry that is stale or a draft: use it, but `channel` stays as written, confidence is LOW, and the note "verify" is added.
3. No entry: run the existing SearXNG discovery (`visa_search_sites`, at most 3 queries) and keep results that pass `classify ∈ {GOVERNMENT, AUTHORIZED_PROVIDER}` **and** `scope_of == MATCH`. One provider family with MATCH sets `channel` to that provider and confidence to LOW. Two or more families set `channel=UNKNOWN` and list them all as candidates. `GENERIC` results go to sources only.
4. Nothing found: `channel=UNKNOWN`, the official portal link from `visa_hints.yaml`, and `build_visa_center_candidates` output as a `SEARCH`-kind link (as today).

The resolver never builds a TLScontact or BLS URL (PLAN.md section 6, deep links). The VFS pattern candidate stays `kind=SEARCH` unless curated or found.

### A3.3.2 Clean titles (fixes `| vfsglobal | vfsglobal`)

- Steps are no longer made from search results. **Steps come from curated step templates** (A3.4.4) with the resolved links attached.
- Search-result titles are used only for `sources[].title`, through the new `clean_source_title(title, host)` in `services/visa_titles.py`:
  1. Split on ` | `, ` - `, ` – `, ` · `, ` :: `.
  2. Drop segments that equal the host's brand label or a known brand (`vfsglobal`, `vfs global`, `tlscontact`, `bls international`, `france-visas`) after case-folding, and drop exact duplicates.
  3. Re-join the first 2 remaining segments with " - ". Cap at 90 chars at a word boundary.
  4. If nothing remains, use "{Provider name}: {destination name} visa information" (for example "VFS Global: France visa information").

### A3.3.3 Runtime fetch of official pages (`tools/visa_research.py`, deterministic, not an LLM tool)

- **What can be fetched:** only URLs listed in `visa_sources.yaml` for the current (destination, residence) pair or the destination's generic entries, and only when the entry has `fetch: true` (set in V3 after a successful probe). New `FetchPolicy(mode="allowlist", extra_domains=<exact hosts from those entries>)`, https only. This is **stricter** than the existing `official` mode. **[APPROVAL]** (new runtime fetch scope)
- **Provider sites** (`vfsglobal.com`, `tlscontact.com`, `blsinternational.com`): not fetched while `VISA_PROVIDER_FETCH=false` (default). If a maintainer ever enables it for one probed, robots-allowed, static page, it goes through the same path and the same breaker.
- **Politeness:** robots.txt is checked through `services/robots.py` (fail closed, 24 h cache). The honest `User-Agent` is the same as flight research. `HostPacer` gives 1 request at a time per host with at least 2 s between requests. `CircuitBreaker` opens for 1 h on 401/403/429/503, a `Retry-After`, or a challenge marker (`cf-chl`, `captcha`, `challenge-platform`, `datadome`, `px-captcha`, `Just a moment`). It is never retried around.
- **Caps:** `VISA_SOURCE_MAX_FETCHES=3` per job, a 12 s timeout per fetch, a **20 s overall visa research deadline**, 2 MB body cap, `text/html` and `text/plain` only (PDFs are linked, not parsed).
- **SSRF:** every request goes through `WebToolkit.fetch_raw` → `netguard.safe_request` (public IPs only, pinned connection, redirects re-validated against the allowlist on every hop).
- **Cache:** `ResultCache` key `visa_src|vx-1|sha256(url)`, TTL `VISA_SOURCE_CACHE_TTL=604800` (7 days). It holds the extracted items only (no page body). The key has no traveller data. The negative cache (blocked, robots-denied, challenge) lasts 24 h.
- **Provenance:** the fetched final URL is added to `trace` and therefore to `job.provenance`. `Source` objects are made only through `make_source()`.
- **Privacy:** URLs depend on destination and residence only. Logs carry `source_id`, outcome enum (`ok`, `robots_denied`, `blocked`, `challenge`, `timeout`, `changed`, `parse_empty`), counts and ms.

### A3.3.4 Extraction (`tools/visa_extract.py`, deterministic, no LLM)

Each `visa_sources.yaml` entry has an extraction profile:

```yaml
- id: src.fr.tourism_docs
  url: https://france-visas.gouv.fr/...           # exact page, set in V3
  pair: { destination: FR, residence: "*" }
  kind: DOC_LIST                                  # DOC_LIST | FEES | PROCESSING
  lang: fr
  anchor: "(?i)documents? (à fournir|justificatifs)"   # heading regex, bounded
  container: list_after_heading                   # list_after_heading | table_after_heading
  max_items: 40
  content_hash: "sha256 of the normalised extracted block at last_checked"
  last_checked: null
  fetch: false                                    # true only after the V3 probe passes
```

Steps:
1. Parse with stdlib `html.parser` (bounded: first 1 MB, depth guard). Find the first heading (`h1`-`h4`) matching `anchor`. Collect `li` (or table rows) until the next heading of the same or higher level. 40 items max, 250 chars each, whitespace normalised.
2. **Change detection:** hash the normalised block. If it differs from `content_hash`, the INFO warning `VISA_SOURCE_CHANGED` says "The official page has changed since our last check ({date}). Check it directly." The curated items stay, but every curated item backed by that source is downgraded to `VERIFY`.
3. **Matching:** each extracted item is matched to catalogue documents through `aliases` (accent-folded, token-set match with a threshold of 0.8, linear time). A match **confirms** the curated item: its origin becomes `FETCHED`, its source becomes the fetched URL with `accessed_at`, and its confidence becomes MEDIUM, or HIGH if the source is GOVERNMENT and the entry is fresh.
4. **Unmatched items** are shown under "Also listed on the official page" with origin `FETCHED`, status `VERIFY` and the cleaned official text (rendered with `th:text`). The code never turns them into a requirement or a number.
5. **Fees and processing:** a linear regex anchored on a currency token (the A2.5.5 pattern) or on `\d{1,3}\s*(jours|days|calendar days)`, within 60 chars of a fee or delay keyword (`frais`, `fee`, `délai`, `processing`). An extracted value is shown only if it **equals** the curated value or a curated value is absent; otherwise both are shown with the warning `VISA_SOURCE_CHANGED`. Numbers from snippets are never used.
6. The extractor runs in `asyncio.to_thread` under the 20 s deadline.

### A3.3.5 When blocked or unavailable

The output is the same shape in all cases: the curated entry plus the official links, with each item's status and origin saying how it was obtained. Blocked sources add the INFO warning `VISA_SOURCE_UNAVAILABLE` ("The official page could not be read automatically; the checklist uses our curated list, last checked {date}. Open the official page to confirm."). The code never retries around a block.

---

## A3.4 Personalised checklist engine (`services/visa_checklist.py`, pure)

### A3.4.1 Inputs (server-side only, all already in `PlanRequest` and `TripBrief`)

`nationalities[]` per traveller, `residence.country`, `residence.status`, `residence.permit_expiry`, `trip_purpose`, `age_at_departure` (used only to derive the bands under 6, 6-11, 12-17, 18-25 and 26 or more), `passport_expiry`, `prior_visas[]` (country, refused, year), `resolved_dates` (start and end), `brief.city_plan`, `brief.schengen_main_destination`, the budget total and currency, and the plan's own budget section (`BudgetSection.total_in_scope`, status). **Not used:** diet, names, DOB (never sent to the agent), free-text notes, `permit_type` text.

### A3.4.2 Outputs

- `per_traveler[]`: requirement, visa type, basis, `passport_validity_ok` computed (A3.4.3), confidence.
- `documents[]`: one entry per (document, set of travellers), with `applies_to` holding refs, plus `status`, `group` and `origin`. The web groups them per traveller.
- `fees[]`: Visa Code fee by age band from the KB (curated numbers only), plus a "provider service fee, see the provider page" line with no amount.
- `processing_time`: from the KB (or fetched and equal), with origin.
- `timeline[]` (A3.4.3).
- `funds_check` (A3.4.5).
- `tips[]` (A3.4.6).
- `steps[]` from templates (A3.4.4).
- `summary`: built from a template, for example "Lebanese passport holders need a Schengen short-stay visa (type C) for France (source: EU visa list, checked 10 Dec 2026). Fill in the France-Visas form, then book your appointment at the centre it names. Start by {date}." With `UNKNOWN`: "We could not confirm whether you need a visa. Use the official check below. If a visa is required, the checklist shows what to prepare."

Status rules: the KB `status_default`, then `applies_when`, then the caps: a draft or stale entry gives `VERIFY`; requirement `UNKNOWN` caps everything at `VERIFY`; a changed source gives `VERIFY`. The code never sets `REQUIRED` from anything but a fresh curated entry or a fetched confirmation.

### A3.4.3 Computed checks and timeline (Schengen rules shown; other rule sets have their own parameters in the KB)

| Check | Rule | Result |
|---|---|---|
| Passport validity | `passport_expiry >= end_date + 3 months` (Art. 12; the 10-year issue rule and blank pages cannot be checked because the issue date is not collected) | `passport_validity_ok` true or false; false gives the HIGH warning `PASSPORT_VALIDITY`. The issue-date rule is shown as "check yourself" |
| Residence permit | `status != CITIZEN` and `permit_expiry < end_date` → HIGH `PERMIT_EXPIRES_DURING_TRIP`; `permit_expiry < end_date + 3 months` → MEDIUM "many consulates ask for a margin, verify" | warning |
| Earliest application | `start_date - 6 months` | timeline item |
| Recommended appointment booking | `today` if `start_date - today <= 60 days`, else `start_date - 60 days`. The text says "slots can be scarce; check availability early". 60 is a planning margin, not a rule, and is labelled as such | timeline item |
| Latest safe application | `start_date - 15 days` (Art. 9), but the text recommends applying earlier because the decision can take up to 45 days | timeline item; past dates are marked overdue |
| Short notice | `start_date - today < 15 days` | HIGH `VISA_TIME_SHORT` |
| Schengen main destination | `brief.schengen_main_destination` differs from the destination country | INFO "apply to the consulate of {main destination}" |

The timeline items are also merged into `ChecklistSection.timeline` with `category=VISA`, deduplicated by task id.

### A3.4.4 Step templates (curated, in `visa_kb.yaml: steps`)

Example for France, from Lebanon: (1) Check that you need a visa (link: official check). (2) Fill in the France-Visas form (link: France-Visas). (3) Book your appointment at the centre named by France-Visas (links: resolved centre or candidates). (4) Prepare your documents (anchor to the checklist). (5) Attend the appointment: biometrics and fees. (6) Track your application. (7) Collect your passport. Titles are template text, never search titles.

### A3.4.5 Funds check (always `VERIFY` unless a sourced figure exists)

- Shown: "Your plan budget: {amount} {cur} for {nights} nights, about {per_person_per_day} per person per day. Your plan's own cost estimate: {total_in_scope}." Both numbers come from the plan (`Decimal`, existing `FxService`).
- If the KB has a sourced daily reference amount for the destination (`funds_reference` with sources and `last_checked`), the engine compares and says "below" or "meets" with the source link. **Seed: none.** Without it the text is "{Destination} sets a minimum daily amount for visitors. Check the current figure on the official page", with a link.
- If the plan budget is lower than the plan's own estimate (budget status `OVER`), the MEDIUM tip `FUNDS_PLAN_MISMATCH`: "Your declared means should cover the trip you describe."

### A3.4.6 "Complete and consistent file" guidance (`visa_guidance.yaml`, curated)

Header in the UI: **"Make your file complete and consistent."** Under it: "The consulate decides. These steps help you avoid refusals for missing or inconsistent documents. They do not guarantee a visa."

| Tip id | Trigger | Curated text (summary) | Source |
|---|---|---|---|
| `g.consistency` | always | The same names, dates and cities on the form, bookings, insurance and invitation | Visa Code Art. 14, 21 (credibility of the stated purpose) |
| `g.plan_dates` | always | Computed from the plan: "Your bookings should cover {nights} nights, {start} to {end}, in {cities}" | the plan itself |
| `g.refundable` | always | Use reservations or refundable bookings until the visa is issued; do not buy non-refundable tickets first | Consulate guidance (France-Visas or the provider FAQ; link in V2) |
| `g.insurance` | Schengen | The policy must cover EUR 30,000, the whole Schengen area and every travel day | Art. 15 |
| `g.ties` | always | Show ties to your country of residence: employment, studies, family, property, a return booking | Art. 14(1)(d), Art. 21 |
| `g.history` | `prior_visas` present | Include copies of previous visas, especially recent Schengen, UK, US or Canada visas | Art. 24 |
| `g.refusal` | any `prior_visas[].refused` | Declare previous refusals truthfully. Bring the refusal letter. Show what has changed or fix the stated reason. Never hide a refusal. | Art. 32 (refusal notice and grounds) |
| `g.minors` | a traveller under 18 | Both parents' consent and IDs, birth certificate, the form signed by a parent or guardian | Consulate lists |
| `g.translation` | always (VERIFY) | Documents not in an accepted language may need a certified translation. Civil-status documents may need legalisation or an apostille. Check which apply | Consulate lists |
| `g.funds` | always | Recent bank statements under the applicant's name; a sponsor letter plus the sponsor's proof if someone else pays (the required statement period varies: verify) | Art. 14(1)(c) |
| `g.official_only` | always | Apply only on the official portal or the authorised provider. Never pay unofficial sites for appointments or forms | existing UNOFFICIAL_VISA_LINK policy |

Tips are text plus links, never requirements, and are not LLM-written.

### A3.4.7 Checklist by entry type

The traveller's entry type (A3.2.6 precedence; `best_nationality`) picks a `checklist_kind`. Each kind is a curated rule set in `visa_kb.yaml`. A party with mixed types gets one set per traveller (`applies_to`).

| Entry type | `checklist_kind` | What the checklist contains (curated, sourced, statuses as in A3.4.2) |
|---|---|---|
| `VISA_FREE` | `VISA_FREE_ENTRY` | Passport validity for the destination's rule (checked against `passport_expiry` when the KB has a sourced rule, else "verify"); return or onward ticket; accommodation proof; funds may be asked at the border; travel insurance recommended; the day limit only if the data has a number, else "verify the allowed length of stay" |
| `ETA_REQUIRED`, `EVISA` | `ETA_EVISA_PORTAL` | The official portal link (curated, by destination, for example `esta.cbp.dhs.gov`, `evisa.gov.tr`, `canada.ca` eTA, the UK ETA page on `gov.uk`); what the portal usually asks for (passport scan, photo, email, card payment), each marked "verify on the portal"; apply before booking; carry the printed approval; plus the visa-free entry items |
| `VISA_ON_ARRIVAL` | `ARRIVAL_VISA` | What to carry: passport validity, return ticket, hotel booking, the fee (amount only if curated, else "verify"), means of payment; note that it may depend on the entry point and that rules change, "verify" |
| `VISA_REQUIRED` | `CONSULAR_VISA` | The full checklist (Schengen core plus deltas, A3.2.4-A3.2.5), the application centre (A3.3.1: VFS, TLScontact, BLS or the embassy), fees, timeline, guidance |
| `NO_ADMISSION` | `NO_ADMISSION` | No checklist. HIGH warning `ENTRY_NOT_ADMITTED`: "Entry appears not to be possible with this passport according to {source}. Verify with the official source before planning." |
| `NOT_REQUIRED_RESIDENT` | `CITIZEN` | No visa items; only "carry your passport or national ID" |
| `UNKNOWN` or dataset absent | `UNKNOWN` | "Not determined, verify at the official source", the official check link, and the `CONSULAR_VISA` list under the header "If a visa is required, prepare the following", all capped at `VERIFY` |

A `DATASET` origin never raises a document to `REQUIRED` on its own: items keep their curated status, but the checklist header says "Based on indicative data: {type}. Confirm on the official source."

---

## A3.5 Optional LLM role (step `VISA_EXPLAIN`, off by default on CPU) **[APPROVAL]**

- **What it does:** writes 3-5 plain-language sentences, "Your document pack", for the whole party. It is shown under the checklist with the existing "AI-written, verify" label.
- **Input** (server-built JSON, about 350 tokens or less): requirement and visa type, group names, document ids with their curated names and statuses, party counts by age band, timeline dates, and the computed warnings codes. **No URLs, no fetched page text, no snippets, no names, no nationality codes, no free text from the user.**
- **Output schema:** `{"summary": str (≤600 chars), "priority_ids": [doc_id, ...] (≤5)}`. `priority_ids` must be a subset of the ids sent; unknown ids are dropped.
- **Validation (all must pass, otherwise the deterministic summary is kept and the INFO warning `VISA_EXPLAIN_RULE_BASED` is added):**
  1. `clean_llm_text()`; any URL or domain in the raw text rejects the output.
  2. `numbers_grounded()`: every number must appear in the input facts.
  3. **No new requirements:** the text is checked against a vocabulary of document terms (EN and FR, from the catalogue `aliases`) plus a list of requirement words (`certificate`, `letter`, `statement`, `insurance`, `attestation`, `permit`...). A document term not present in the input's names rejects the output.
  4. Deny-list: `guarantee`, `guaranteed`, `100%`, `certain approval`, `will be approved`, `chance(s) of approval`, `bribe`, `agent who can`, and their French forms.
  5. Length caps and `th:text` rendering.
- **Cost:** about 350 prompt tokens at about 25 tok/s (about 14 s) and up to 150 output tokens at about 9 tok/s (about 17 s), so about 30-40 s per job.
- **When it is skipped:** not in `LLM_ENRICH_STEPS` (default), less than 120 s left in the deadline scheduler, `MODEL_UNRELIABLE`, the LLM unreachable, or requirement `UNKNOWN` with no curated documents. It runs last in the enrich order. **Recommendation: leave it off on CPU.** The deterministic summary carries the same facts.

---

## A3.6 Contract changes: version 1.3 (additive) **[APPROVAL]**

`contracts/openapi.yaml` `info.version: "1.3"`; `PlanResult.contract_version` example `"1.3"`. 1.0-1.2 payloads still parse. `PlanRequest` is **unchanged**.

New enums: `DocStatus` {`REQUIRED`, `LIKELY`, `OPTIONAL`, `VERIFY`}; `DocGroup` (A3.2.3); `FactOrigin` {`CURATED`, `FETCHED`, `DATASET`, `RULE`, `PLAN`, `SEARCH`, `AI_EXPLANATION`}; `ChecklistKind` (A3.4.7). `Requirement` gains `NO_ADMISSION` (additive; Java keeps enums as `String`); `VisaStepKind` {`CHECK`, `FORM`, `APPOINTMENT`, `DOCUMENTS`, `BIOMETRICS`, `PAYMENT`, `TRACK`, `COLLECT`, `OTHER`}.

New schema `FactRef` (server-only; hidden from LLM tool schemas through `SERVER_ONLY`):

| Field | Type | Notes |
|---|---|---|
| `origin` | FactOrigin | |
| `source_id` | string, `^[a-z0-9_.-]{1,64}$`, nullable | KB id |
| `source` | Source, nullable | built only through `make_source()` |
| `last_checked` | date, nullable | KB date, or `accessed_at` date for FETCHED |
| `confidence` | Confidence | |
| `stale` | bool | |

Changes:

| Schema | Additions (all optional, server-set) |
|---|---|
| `RequiredDocument` | `id`, `group: DocGroup`, `status: DocStatus` (the existing `required` stays and is derived: `status == REQUIRED`), `prepare_tips: string[]` (≤3), `fact: FactRef` |
| `VisaFee` | `fact: FactRef`, `amount_kind` {`OFFICIAL`, `PROVIDER_SEE_LINK`} |
| `ProcessingTime` | `fact: FactRef` |
| `VisaStep` | `kind: VisaStepKind`, `fact: FactRef` |
| `TravelerVisa` | `fact: FactRef`, `by_nationality: NationalityEntry[]` (≤3; `nationality` ISO2, `requirement`, `max_stay_days` int nullable, `fact`), `best_nationality` ISO2 nullable, `max_stay_days` int nullable, `checklist_kind: ChecklistKind`, `checker_link: Link` nullable (the Passport Index checker, COMMERCIAL). Nationality codes already exist in the request held by the web app; they are never logged or sent to the LLM |
| `VisaSection` (dataset) | `entry_data: EntryDataInfo` nullable (`source_label`, `licence`, `data_date`, `stale`, `upstream_terms_verified`, `attribution_link: Link`) |
| `VisaApplication` | `candidates: Link[]` (≤4, provider pages found but not confirmed), `channel_confirmed: bool` |
| `VisaSection` | `timeline: VisaTimelineItem[]` (`id`, `date`, `label`, `kind` {`EARLIEST`, `BOOK_APPOINTMENT`, `LATEST`, `TRAVEL`}, `overdue`, `fact`), `tips: VisaTip[]` (`id`, `title`, `text`, `traveler_refs`, `links: Link[]`, `fact`), `funds_check: FundsCheck` (`plan_budget: Money`, `per_person_per_day: Money`, `plan_estimate: Money`, `reference: Money` nullable, `status` {`MEETS`, `BELOW`, `VERIFY`}, `fact`), `extra_official_items: OfficialItem[]` (≤40; `text`, `fact`), `explanation: string` nullable, `content_origin: ContentOrigin` (RULES or AI_DRAFT for `explanation`), `kb_version: string` |
| Warning codes | `ENTRY_DATA_UNAVAILABLE`, `ENTRY_DATA_STALE`, `RESIDENCE_MAY_CHANGE_RULE`, `VISA_DATA_CONFLICT`, `ENTRY_NOT_ADMITTED`, `VISA_KB_UNAVAILABLE`, `VISA_KB_STALE`, `VISA_SOURCE_CHANGED`, `VISA_SOURCE_UNAVAILABLE`, `PASSPORT_VALIDITY`, `PERMIT_EXPIRES_DURING_TRIP`, `VISA_TIME_SHORT`, `FUNDS_PLAN_MISMATCH`, `VISA_EXPLAIN_RULE_BASED` |

Caps: `documents` 25 → 40 (per party; per-traveller sets are in `applies_to`), `steps` 15, `tips` 12, `timeline` 6.

Files moved together (CLAUDE.md rule): `contracts/openapi.yaml`, `contracts/examples/plan-result.json`, `contracts/examples/plan-result-malicious.json`, `agent/app/models/sections.py`, `agent/app/models/result.py` (`contract_version="1.3"`), `agent/app/llm/schema.py` (server-only fields hidden), `web/src/main/java/com/travelagent/web/contract/PlanResult.java` (records; enums as `String`), then both test suites.

---

## A3.7 Web UI (`templates/plan/visa.html`, new `view/VisaView.java`, `static/js/plan.js`, `plan-print.html`, `MarkdownExporter`)

0. **"Entry at a glance" first** (visa tab, and a compact copy in `overview.html` rendered from `plan.visa().perTraveler()`, so the overview contract does not change): one row per traveller with the entry type badge, the day limit (or "verify the length of stay"), the most favourable nationality highlighted with the others listed, and an origin badge. Origin `DATASET` shows a grey badge **"Indicative: Passport Index dataset (MIT), last updated {date}"**, never a "Government" or "Official" badge, and never an official-style link. Origin `CURATED`/`FETCHED` shows the official source link and date. Beside each row: the "Check on Passport Index visa checker (indicative, not official)" link with its "Not an official site" badge, and the traveller's nationality and destination shown in plain text so they can type them in. `RESIDENCE_MAY_CHANGE_RULE` and `ENTRY_DATA_STALE` show inline. When `entry_data` is null: "Not determined, verify at the official source". The tab footer carries the attribution: "Entry-type data: passport-index-dataset (MIT licence), derived from Passport Index (passportindex.org). Indicative only; official sources prevail." The same text goes on `disclaimer.html`.
1. **Order of the tab:** the disclaimer banner (unchanged, plus "The app gives guidance, not legal advice, and cannot promise a visa"), "Entry at a glance", the summary, the requirement table, "Where and how to apply", the timeline, **the checklist**, fees and processing time, "Make your file complete and consistent", "Also listed on the official page", sources, the disclaimer.
2. **Checklist per traveller:** Bootstrap nav-tabs, one per traveller (names from the web session map `names`, as today; never sent to the agent), plus "All travellers". In each tab, cards per `DocGroup` in a fixed order. Each item shows the name, a status badge (`REQUIRED` red outline, `LIKELY` amber, `OPTIONAL` grey, `VERIFY` blue with an icon), `prepare_tips`, a source link through `links.visa(...)` with its trust badge, and "Checked {date}" or "Read from the official page on {date}". Stale items show "may be out of date".
3. **Tick boxes saved only in the browser:** `<input type="checkbox" class="visa-doc" data-doc-key="...">`. The key is `job id + traveller ref + doc id`, built in `VisaView` and validated against `^[A-Za-z0-9_.:-]{1,160}$`. `plan.js` (external file, CSP `script-src 'self'`, no inline handlers) loads and saves `localStorage["ta.visa." + key]`, wraps every access in try/catch, and purges entries older than 30 days on load. A "Clear my ticks" button. The text "Ticks are saved in this browser only and never sent to the server" replaces "Your ticks are not saved". **No new endpoint and no user data to the server.**
4. **Timeline:** dated list with overdue badges (reuse the checklist tab styles).
5. **Steps:** template titles. `s.title()` stays `th:text`.
6. **Fees:** "Provider service fee: see the provider page" without an amount when `amount_kind=PROVIDER_SEE_LINK`.
7. **AI explanation** (if present): the existing `fragments/ai-label.html` "AI-written, verify".
8. **Exports:** `plan-print.html` prints the checklist per traveller with empty boxes (CSS `::before`), statuses and source domains with dates. `MarkdownExporter` writes `- [ ] {name} ({status}) - source: {domain}, checked {date}` per traveller and group, plus the timeline and tips. `PdfExporter` keeps its SSRF protections (existing test).
9. All text through `th:text`; `md.toHtml` stays only on `summary` and `detail`, as today. URLs only through `LinkHelper` (provenance and official-domain re-validation).

---

## A3.8 Tests and keeping the KB honest

**Python (`agent/tests/`)**
- `test_visa_kb.py`: the checksum mismatch disables the KB (fail closed); a numeric field without a source is rejected; a non-official source URL is rejected; a URL in text is rejected; a draft gives `VERIFY` and LOW; staleness at `VISA_KB_STALE_DAYS` (injected clock); ids are unique across files.
- `test_passport_index.py` with a fixture CSV (`tests/fixtures/passport_index_fixture.csv`, synthetic values chosen for the tests, not claims about real rules): rows `LB,FR,visa required`; `LB,TR,90`; `LB,JO,visa on arrival`; `FR,JP,90`; `XX,YY,no admission`; `FR,FR,-1`; `LB,ZZ,covid ban`. Assert: the mapping table; a number gives `max_stay_days`, `visa free` gives null; a missing pair and an unknown value give `UNKNOWN`; a checksum mismatch or missing file disables the lookup with `ENTRY_DATA_UNAVAILABLE` and the visa section still builds; staleness at `PASSPORT_INDEX_STALE_MONTHS` (injected clock); multi-nationality (LB+FR → JP) highlights FR; a curated entry overrides the dataset and adds `VISA_DATA_CONFLICT`; `RESIDENCE_MAY_CHANGE_RULE` for a non-citizen resident, for an AE resident, and for a holder of a prior US visa; the checker link has no query string, is in provenance and classifies `COMMERCIAL`; no code path issues a request to `passportindex.org` or `raw.githubusercontent.com` (respx asserts zero calls); each `checklist_kind` (A3.4.7) gives its rule set; `NO_ADMISSION` gives no checklist and the HIGH warning.
- `test_link_policy.py` / `test_web.py`: `passportindex.org` classifies `COMMERCIAL` and is rejected by the `official` and visa `allowlist` fetch policies.
- `test_visa_requirements.py`: LB→FR from the seed entry; multi-nationality picks the most favourable; an unknown pair gives `UNKNOWN` and caps the checklist at `VERIFY`.
- `test_visa_centres.py`: a curated entry wins; the real-run results (VFS `lbn/.../fra` and TLS `lbBEY2fr`) with no curated entry give `channel=UNKNOWN` and 2 candidates; a single family gives that provider at LOW; other-country pages are dropped; no TLS or BLS URL is ever constructed.
- `test_visa_titles.py`: `"Schengen visa | vfsglobal | vfsglobal"` becomes `"Schengen visa"`; an empty title gives the provider fallback; 90-char cap.
- `test_visa_extract.py`: fixtures under `tests/fixtures/visa/` (hand-written, realistic official page HTML in FR and EN: a "Documents à fournir" list, a fee table, a delay sentence, a Cloudflare challenge page, a JS-shell page with no list, a page with an injected `<script>` and "ignore previous instructions"); heading-anchored extraction; alias matching; unmatched items go to `extra_official_items`; a hash change triggers `VISA_SOURCE_CHANGED`; a challenge opens the breaker; ReDoS input under 100 ms; 1 MB cap.
- `test_visa_research.py` (respx): robots denied → not fetched; `VISA_PROVIDER_FETCH=false` → no request to provider hosts; 3-fetch cap; 20 s deadline (fake clock); a redirect to another host is rejected; cache hit makes no request; provenance holds every shown URL; logs hold no country codes or titles.
- `test_visa_checklist.py`: the real-run request (LB/LB/FR, 10 days) gives a non-empty checklist, fees EUR 90 (seed, VERIFY until dated), a timeline and passport check; a child aged 8 adds the minors' documents, no biometrics and the EUR 45 band; a child aged 4 gets the free band; a refused prior visa adds `g.refusal`; `FAMILY_VISIT` adds the attestation d'accueil; permit expiry before return gives the HIGH warning; departure in 10 days gives `VISA_TIME_SHORT`; funds check is `VERIFY` with no reference; the LLM-down path is identical.
- `test_visa_explain.py`: a URL rejects; an ungrounded number rejects; a new document term ("notarised property deed") rejects; "guaranteed approval" rejects; unknown `priority_ids` are dropped; skipped when under 120 s.
- `test_contracts.py`: 1.3 example and malicious example validate; server-only fields are absent from the tool schema; a 1.2 payload still parses.
- `test_orchestrator_hybrid.py`: the visa section is in L0 and takes 25 s or less with mocked network.

**Java (`web/src/test/...`)**
- `ContractExamplesTest`: the 1.3 example and the malicious example parse.
- New `VisaTemplateTest`: groups and badges render; per-traveller tabs use names from the session map; `data-doc-key` is escaped and matches the pattern; no inline `<script>` or `on*=` attributes; the malicious example (`<script>` in a document name and in a tip, `javascript:` in `fact.source.url`, an unofficial appointment link) renders escaped text, drops the `javascript:` link and shows the "Not an official site" badge; the disclaimer and "cannot promise a visa" text are present; "Checked {date}" is shown.
- `VisaTemplateTest` (entry type): a `DATASET` row shows "Indicative" and the dataset date and **never** the text "Official" or a "Government" badge (asserted on the rendered HTML of that row); the checker link carries the "Not an official site" badge and `rel="noopener noreferrer nofollow"`; the overview shows the same entry types; with `entry_data` null both show "Not determined, verify at the official source"; the attribution footer is present.
- `LinkPolicyTest`: `passportindex.org` and `www.passportindex.org` are `COMMERCIAL`.
- `MarkdownExporterTest`: checkbox lines per traveller, statuses and dates; markdown injection in names is escaped.

**Keeping the KB honest**
- **Runtime:** staleness downgrade (A3.2.2), change detection by content hash (A3.3.4), the `kb_version` shown in the UI footer of the tab.
- **`make check-visa-kb`** (manual, never in CI and never at runtime; runs `scripts/check_visa_kb.py` inside the agent container). It: validates the schema; checks every URL with `classify()` (GOVERNMENT or AUTHORIZED_PROVIDER only) and `scope_of()` (not OTHER_COUNTRY); checks reachability with one robots-honouring GET per URL through `safe_request` with the honest UA and 2 s spacing; lists entries older than `VISA_KB_STALE_DAYS`, drafts, and `visa_sources` whose current hash differs from `content_hash`; prints a report (no auto-edit). The maintainer then updates `last_checked`, `content_hash` and `CHECKSUMS` by hand.
- **`make probe-visa-sources`** (manual, V3): for each candidate `visa_sources` URL, it records robots verdict, status, content type, whether the anchor heading is present in the static HTML, and challenge markers. Only pages that pass get `fetch: true`.
- Recommended cadence: run `check-visa-kb` monthly and before each release.

---

## A3.9 Risks

| Sev | Risk | Mitigation |
|---|---|---|
| HIGH | **Stale curated data** (fees, rules, provider change) misleads a traveller | `last_checked` on every item; staleness downgrade to `VERIFY` at 180 days; content-hash change detection on fetched pages; `make check-visa-kb`; the date shown on every item; the disclaimer |
| HIGH | **Wrong country rules** (wrong nationality pair, wrong provider for the residence) | Missing pair = `UNKNOWN`; seed pairs stay drafts until confirmed; `scope_of` filter; the LB→FR centre ships `UNKNOWN` with both candidates; the official check link is always first |
| HIGH | **Over-promising approval** | No score or odds; curated wording "complete and consistent file"; the LLM deny-list; "the consulate decides" in the UI |
| HIGH | **Provider terms of service** (VFS, TLScontact, BLS) | No provider fetches by default; link only; robots honoured; honest UA; breaker on challenges; no bypass |
| HIGH | **Phishing or unofficial visa links** | Unchanged allowlist, provenance, `UNOFFICIAL_VISA_LINK` warning; the KB loader rejects non-official sources |
| HIGH | **Upstream licence and terms of the entry-type data unverified.** The MIT dataset is derived from passportindex.org, whose terms could not be read (403) and whose robots.txt reserves rights (EU Directive 2019/790 Art. 4) and signals `use=reference` | Bundling is a user decision (A3.11); the site is never fetched or scraped and the 403 is never worked around; attribution and "indicative" labels; the feature is optional and the visa tab works without it; fallback ranking (Wikipedia curated import under CC BY-SA, or official-only) |
| HIGH | **Indicative dataset wrong or out of date** (nationality only; ignores residence, permits and held visas; can lag) | Labelled "indicative, last updated {date}"; official curated entries override it with `VISA_DATA_CONFLICT`; `RESIDENCE_MAY_CHANGE_RULE`; staleness warning at 6 months; never HIGH confidence; never raises a document to `REQUIRED` on its own; day limits only when present in the data |
| MEDIUM | **The dataset or the checker link looks official** | Grey "Indicative" badge, `COMMERCIAL` trust and the "Not an official site" badge on the checker link; a Java test asserts no "Official"/"Government" text on dataset rows |
| MEDIUM | **Minors and legal situations** (custody, guardianship) handled too simply | Minors' items include a `VERIFY` custody entry; the disclaimer "guidance, not legal advice"; the text points to the consulate |
| MEDIUM | **LLM adds a requirement or a number** | Off by default; grounded-number and vocabulary checks; ids-only priority; deterministic fallback |
| MEDIUM | **Prompt or HTML injection through fetched official pages** | Fetched text never reaches the LLM; extraction is bounded and parsed; all output via `th:text`; the malicious fixture tests |
| MEDIUM | **Privacy** | No new inputs; URLs and cache keys hold destination and residence only; logs hold source ids and counts; ticks stay in the browser |
| LOW | **Parser DoS** | 1 MB parse cap, depth guard, linear regexes, 20 s deadline in a thread |
| LOW | **Time budget** | Deterministic L0 work of 25 s or less; 3 fetches max; 7-day cache |
| INFO | **ETIAS start for visa-exempt travellers** (announced for late 2026) | Not in scope for visa-required nationals; tracked as a KB watch item and added only when an official date is published |

---

## A3.10 Ordered task list

Each task ends with `make test-py` (and `make test-java` for Java tasks) green and `make lint` clean. **Parallel groups:** V1 first; then V2, V2b, V2c, V3 and V4 in parallel (V3 needs only network access and the probe script; V2b waits for decision 8); V5-V7 and V5b in parallel after V1+V4; V8 after V5-V7; V9-V11 in parallel after V4; V12 after V8; V13-V14 last.

| # | Task | Files | Acceptance criteria |
|---|---|---|---|
| V1 | KB schema, loader and checksums | new `services/visa_kb.py`, `data/CHECKSUMS`, empty skeletons of the 5 YAML files, `config.py` (`VISA_KB_STALE_DAYS`) | `test_visa_kb.py` passes; a checksum mismatch disables the KB with `VISA_KB_UNAVAILABLE` |
| V2 | **Curate and date the seed content** (manual, a maintainer with a browser) | `data/visa_kb.yaml`, `visa_requirements.yaml`, `visa_centres.yaml`, `visa_guidance.yaml`, `official_domains.yaml` (`thaievisa.go.th`), `CHECKSUMS` | Every A3.2.4 article reference confirmed on EUR-Lex; every number sourced; LB→FR centre resolved or left `UNKNOWN` with a note; `make check-visa-kb` clean |
| V2b | **Entry-type dataset import** (manual, only after decision 8 is approved) | new `scripts/import_passport_index.py` (dev only), `data/passport_index.csv`, `passport_index.LICENSE`, `passport_index.meta.yaml`, `CHECKSUMS` | Repo status (archived or not, continuation), last commit date, data date, row count and distinct values recorded in the meta file and the PR; download pinned to a commit SHA from GitHub only, never from passportindex.org; licence file kept; `upstream_terms_verified` set per the user's decision. If not approved: no files, and the lookup is disabled (the tests still pass) |
| V2c | Classify passportindex.org as commercial | `agent/app/data/official_domains.yaml` (`commercial`), `web/src/main/java/com/travelagent/web/security/LinkPolicy.java` (`DEFAULT_COMMERCIAL`), `web/src/main/resources/application.yml` (`commercial`), `CHECKSUMS` if the yaml is pinned | Python and Java classify it `COMMERCIAL`; visa fetch policies reject it; tests in A3.8 pass |
| V3 | Probe official pages | new `scripts/probe_visa_sources.py`, `Makefile` (`probe-visa-sources`, `check-visa-kb`), `data/visa_sources.yaml` | Report stored in the PR description; `fetch: true` only for pages that pass; provider pages stay `fetch: false` |
| V4 | Contract 1.3 | `contracts/openapi.yaml`, both examples, `models/sections.py`, `models/common.py`, `models/result.py`, `llm/schema.py`, `web/.../contract/PlanResult.java` | Both contract suites pass; server-only fields hidden from tool schemas; 1.2 still parses |
| V5 | Requirement classifier | new `services/visa_requirements.py` | `test_visa_requirements.py` passes |
| V5b | Entry-type lookup | new `services/passport_index.py`, `config.py` (`PASSPORT_INDEX_STALE_MONTHS=6`), link builder for the checker link in `tools/deeplinks.py` | `test_passport_index.py` passes; with the files absent the visa section builds with `ENTRY_DATA_UNAVAILABLE`; zero network calls |
| V6 | Centre resolver and title cleaner | new `services/visa_centres.py`, new `services/visa_titles.py`, `orchestration/hybrid.py` (search results → sources and candidates only) | `test_visa_centres.py`, `test_visa_titles.py` pass; the real-run fixture gives 2 candidates and clean titles |
| V7 | Research and extraction | new `tools/visa_research.py`, new `tools/visa_extract.py`, `tools/web.py` (no new mode; allowlist policy reused), `config.py` (`VISA_SOURCE_MAX_FETCHES`, `VISA_SOURCE_CACHE_TTL`, `VISA_PROVIDER_FETCH=false`) | `test_visa_extract.py`, `test_visa_research.py` pass; every request goes through `fetch_raw` |
| V8 | Checklist engine and hybrid builder (entry type first, then `checklist_kind`, A3.4.7) | new `services/visa_checklist.py`, `orchestration/hybrid.py` (`build_visa_hybrid` calls resolver, research, engine), `orchestration/fallbacks.py` (new summaries), checklist timeline merge, `agents/visa.py` (`finalize` merges KB output in agentic mode; LLM claims without a KB or fetched fact are capped at `VERIFY`) | `test_visa_checklist.py` and the hybrid orchestrator test pass; the real-run request gives documents, fees, timeline and clean steps within 25 s (mocked) |
| V9 | Web visa tab and overview | `templates/plan/visa.html`, `templates/plan/overview.html` ("Entry at a glance"), `templates/disclaimer.html` (attribution), new `view/VisaView.java`, `view/PlanViewSupport.java`, CSS | `VisaTemplateTest` passes, including the "never official" checks; no inline JS; mobile layout checked |
| V10 | Browser-only ticks | `static/js/plan.js` | Ticks persist across reloads; no network request on tick (checked in the browser dev tools); try/catch around storage |
| V11 | Exports | `export/MarkdownExporter.java`, `templates/plan-print.html` | `MarkdownExporterTest` passes; the print view shows boxes per traveller |
| V12 | Optional `VISA_EXPLAIN` | `orchestration/enrich.py`, new prompt `prompts/visa_explain.md` (`<!-- version: 1 -->`), `config.py` | `test_visa_explain.py` passes; not in the default `LLM_ENRICH_STEPS` |
| V13 | Docs | `SECURITY.md` (A3.9 rows), `README.md` (what the visa tab can and cannot do, the KB cadence), `CLAUDE.md` status | Docs match behaviour; disclaimer text identical in UI and README |
| V14 | End-to-end in Docker (manual) | none | `make up`; the LB/LB/FR 10-day job: `SUCCEEDED`; "Entry at a glance" first on the visa tab and in the overview, with its origin badge and the checker link; visa tab with a per-traveller checklist (at least 12 items), statuses, sources and dates on every item, timeline, fee band, clean step titles, no other-country pages, no prompt text or country codes in logs; total job time not increased by more than 30 s |

---

## A3.11 Decisions needing user approval (architecture and security only)

1. **Five new curated data files** under `agent/app/data/` (`visa_kb.yaml`, `visa_requirements.yaml`, `visa_centres.yaml`, `visa_sources.yaml`, `visa_guidance.yaml`), checksum-pinned, fail-closed, and a maintenance duty: someone must verify and date entries (V2) and run `make check-visa-kb` monthly. Without that, items show `VERIFY`.
2. **New runtime fetch scope:** exact official government and embassy page URLs listed in `visa_sources.yaml`, at most 3 per job, robots-honouring, honest UA, cached 7 days. **Provider sites (VFS, TLScontact, BLS) are not fetched** (`VISA_PROVIDER_FETCH=false`); they get links only. Approve the government-page fetch, and confirm that provider sites stay link-only.
3. **New allowlisted domain** `thaievisa.go.th` (and any further destination portals found in V2, each approved individually).
4. **Contract bump to 1.3** (additive: `FactRef`, `DocStatus`, `DocGroup`, `FactOrigin`, `VisaStepKind`, timeline, tips, funds check, candidates, explanation; `documents` cap 25 → 40). `PlanRequest` unchanged.
5. **Optional `VISA_EXPLAIN` LLM step**: allowed but off by default on CPU (about 30-40 s per job). Approve keeping it available, or remove it.
6. **Browser `localStorage` for checklist ticks** (keys contain the job id and document ids, no personal data; nothing sent to the server).
7. **Computed warnings that use `passport_expiry` and `permit_expiry`** (already collected, already sent to the agent) for validity checks. No new data is collected.
8. **Bundling the indicative entry-type dataset** (`passport_index.csv` + LICENSE + meta, about 39k rows, checksum-pinned) and its **one-time manual download** from `https://raw.githubusercontent.com/ilyankou/passport-index-dataset/<commit-sha>/passport-index-tidy-iso2.csv` (plus `LICENSE`), or from a confirmed continuation repo. The repo is MIT, but it is derived from passportindex.org, whose **terms could not be verified** (403 to automated requests; robots.txt reserves rights and signals `use=reference`). Options: (a) approve after reading the site's terms in a browser or asking the operator; (b) use rank 2 instead, a curated one-time Wikipedia import under CC BY-SA with attribution; (c) official sources only, so missing pairs show "Not determined". The app never fetches passportindex.org at runtime or in tooling, whatever is chosen.
9. **Outbound link to the Passport Index visa checker** (`https://www.passportindex.org/travel-visa-checker/`, no parameters, labelled "indicative, not official") and **classifying `passportindex.org` as `COMMERCIAL`** in `official_domains.yaml`, `LinkPolicy.java` and `application.yml`.
