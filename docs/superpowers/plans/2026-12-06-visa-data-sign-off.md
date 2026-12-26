# Visa and flight data sign-off Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax. **Every "Read" step is done by a person (Michel).** An agent never reads a source for the person, never fills a fact it has not been given, and never writes `checked_by: person`.

**Goal:** Turn the draft visa and flight data rows that real users rely on into person-confirmed rows, or leave them clearly labelled as drafts.

**Architecture:** No code change except data files. The agent applies exactly the facts the person pastes from the named official source, then runs the offline checks. A row is confirmed only when it carries `checked_by: person`, a `last_checked` date and a source URL (rule A15.T1 in `agent/app/services/visa_kb.py`).

**Tech Stack:** YAML data in `agent/app/data/`, `make check-visa-kb`, `make test-py`, `caffeinate -i` around test runs.

**Spec:** `docs/process/PLAN_AMENDMENT_CYCLE9.md` section 6 (H1, H10, H13 to H16), `docs/process/PLAN_AMENDMENT_CYCLE10.md` section 6 (H-F1 to H-F4), `docs/process/PLAN_AMENDMENT_CYCLE8.md` (H0, H9, H9b).

## Global Constraints

- Secrets and `.env` are never read, printed or committed.
- Do not add a fact without a source URL the person actually read, and the date they read it.
- Official domains only. Never fetch provider (VFS, TLS, BLS) pages automatically; the person may read them by hand for link text only.
- No Wikipedia or Wikivoyage as a source. The passport-index dataset stays unapproved.
- After editing any `agent/app/data/*.yaml` file, regenerate its line in `agent/app/data/CHECKSUMS` (`shasum -a 256 <file>`), or `make check-visa-kb` fails.
- Commit and push only when Michel asks. Daily spend cap 25 USD applies; this plan needs almost no model work.

## Review Focus

- A row confirmed on the wrong date range: `last_checked` older than the stale limit makes it draft again, so use today's date.
- `checked_by: person` set while `confidence: LOW` or `note` still says "DRAFT": the note must be rewritten, or the page shows contradictory text.
- A country listed visa-free by mistake would tell a traveller they need no visa: after each Schengen row change, the LB, EG and US pages must still say "visa required" where the Annex says so.
- A source URL that returns 403 or empty text to automated access still counts, because the person read it in a browser; record that in `ref`.
- A confirmed centre channel that differs from the embassy page text: the channel and `walk_in` text must come from the same page.

---

### Task 1: Schengen entry rows for Lebanon and Egypt (H1, H0)

**Files:**
- Modify: `agent/app/data/visa_requirements.yaml` (rows `req.lb.schengen`, `req.eg.schengen`, lines 12 to 35)
- Modify: `agent/app/data/CHECKSUMS`
- Test: `agent/tests/test_shipped_visa_data.py` (new; loads the shipped KB, never a fixture)

**Interfaces:**
- Consumes: `get_kb()` from `app.services.visa_kb`, `person_confirmed(entry)`, `classify_traveller(nats, dest, *, kb, today, stale_days)` from `app.services.visa_requirements`.
- Produces: two non-draft rows that Tasks 2 to 5 do not depend on.

- [ ] **Step 1: Read (person).** Open Regulation (EU) 2018/1806 on EUR-Lex in a browser (`https://eur-lex.europa.eu/eli/reg/2018/1806/oj`), find Annex I (visa required), and note whether Lebanon and Egypt are listed. Paste to the agent: the two answers, the consolidated-version date, and the article/annex wording you saw.
- [ ] **Step 2: Edit the two rows.** If listed: keep `requirement: VISA_REQUIRED`, set `last_checked: <today>`, `checked_by: person`, `confidence: HIGH`, rewrite `note` to one sentence naming Annex I and the version date, set `ref: "Annex I (consolidated <date>)"`. If a country is **not** listed, stop and tell Michel: the row's requirement and the pages that depend on it must change, which is a separate decision.
- [ ] **Step 3: Update the checksum line** for `visa_requirements.yaml`.
- [ ] **Step 4b: Pin the shipped rows.** In `agent/tests/test_shipped_visa_data.py` add `test_lb_and_eg_schengen_rows_confirmed`: `kb = get_kb()`; for ids `req.lb.schengen` and `req.eg.schengen` assert `person_confirmed(entry)` and `entry.last_checked is not None`, and `classify_traveller(["LB"], "FR", kb=kb, today=date.today(), stale_days=180).entry_type is EntryType.VISA_REQUIRED` (same for `EG`). Run it before Step 2 to see it fail, after Step 3 to see it pass.
- [ ] **Step 4: Verify.** Run `make check-visa-kb` (expect OK, draft count lower by 2) and `caffeinate -i make test-py AGENT_TEST_IMAGE=<own tag>` (expect 0 failures). The existing `test_visa_requirements.py` uses fixtures, so the shipped rows are pinned by the new test file in Step 4b..
- [ ] **Step 5: Commit** `git add agent/app/data/visa_requirements.yaml agent/app/data/CHECKSUMS && git commit -m "data: confirm Lebanon and Egypt Schengen rows (H1)"`

### Task 2: United States Schengen row (H13, H9)

**Files:**
- Modify: `agent/app/data/visa_requirements.yaml` (new row `req.us.schengen`, same shape as `req.eg.schengen`)
- Modify: `agent/app/data/CHECKSUMS`
- Test: `agent/tests/test_shipped_visa_data.py` (new `test_us_schengen_visa_free_90_180`)

**Interfaces:**
- Consumes: the row shape from Task 1.
- Produces: `req.us.schengen` with `requirement: VISA_FREE`, `max_stay: {days: 90, period_days: 180}`, destination group `SCHENGEN`.

- [ ] **Step 1: Read (person).** Annex II of Regulation (EU) 2018/1806 (United States listed, short stays up to 90 days in any 180) and the European Commission visa policy page. Note the ETIAS status on `travel-europe.europa.eu` as of today for H9b (a tip only; no text is written unless you paste it).
- [ ] **Step 2: Write the failing test** `test_us_schengen_visa_free_90_180`: `classify_traveller(["US"], "GR", kb=get_kb(), today=date.today(), stale_days=180)` has `entry_type is EntryType.VISA_FREE`, `max_stay_days == 90`, `entry_id == "req.us.schengen"`, and `person_confirmed` is true for that entry.
- [ ] **Step 3: Run it** (`pytest tests/test_shipped_visa_data.py::test_us_schengen_visa_free_90_180 -v`); expected FAIL (row missing).
- [ ] **Step 4: Add the row** with the person's source, date and `checked_by: person`; update `CHECKSUMS`.
- [ ] **Step 5: Verify** the test passes, then `make check-visa-kb` and the full suite.
- [ ] **Step 6: Commit** `data: add confirmed US Schengen row (H13)`

### Task 3: Three application centres (H14)

**Files:**
- Modify: `agent/app/data/visa_centres.yaml` (`centre.lb.de` line 27, `centre.lb.nl`, `centre.eg.nl`)
- Modify: `agent/app/data/CHECKSUMS` if the file is listed there
- Test: `agent/tests/test_shipped_visa_data.py` (`test_centres_confirmed_by_person`)

**Interfaces:**
- Consumes: `person_confirmed(entry)` from `agent/app/services/visa_kb.py`.
- Produces: three centres for which the visa tab drops "Likely channel (not confirmed)".

- [ ] **Step 1: Read (person).** Re-read each embassy page already listed under `sources` for that centre. Confirm the channel (VFS Global), the `walk_in` text for LB to DE, and whether the page states lead time, service fee and biometrics. Paste what each page says, or "not stated".
- [ ] **Step 2: Write the failing test** `test_centres_confirmed_by_person`: for the three ids, `kb = get_kb()`, find each centre entry by id, `person_confirmed(entry)` is true and `entry.confidence` is not LOW.
- [ ] **Step 3: Run it**; expected FAIL.
- [ ] **Step 4: Edit.** For each centre set `last_checked: <today>`, `checked_by: person`, `confidence: HIGH`, and add `lead_time`, `service_fee`, `biometrics` text only where the page states it.
- [ ] **Step 5: Verify** the test, `make check-visa-kb` and the full suite; open the LB to DE plan page once after a rebuild and check the channel line reads as confirmed.
- [ ] **Step 6: Commit** `data: person-confirm LB to DE, LB to NL, EG to NL centres (H14)`

### Task 4: Lebanon to France channel (H16)

**Files:**
- Modify: `agent/app/data/visa_centres.yaml` (`centre.lb.fr`, line 12)
- Test: `agent/tests/test_shipped_visa_data.py` (`test_lb_fr_channel_named`)

**Interfaces:**
- Consumes: Task 3 conventions.
- Produces: `centre.lb.fr` with a stated `channel` instead of `UNKNOWN`.

- [ ] **Step 1: Read (person).** `https://lb.diplomatie.gouv.fr/fr/demander-un-visa` and the France-Visas end-of-form instruction. Decide: does the consulate name one provider for Lebanon residents? If it says only "the centre shown at the end of the form", keep `UNKNOWN` and stop; that is a valid result.
- [ ] **Step 2: If a provider is named:** write `test_lb_fr_channel_named` (channel equals the named provider, `person_confirmed` true), see it fail, then edit the row with source, date, `checked_by: person`.
- [ ] **Step 3: Verify** with `make check-visa-kb` and the full suite.
- [ ] **Step 4: Commit** `data: Lebanon to France channel (H16)` (or no commit if it stays `UNKNOWN`).

### Task 5: Egypt to Greece centre, domain and portal (H10)

**Files:**
- Modify: `agent/app/data/visa_centres.yaml` (new `centre.eg.gr`)
- Modify: `agent/app/data/visa_hints.yaml` (`countries.GR` portal)
- Verify only: `agent/app/data/official_domains.yaml` already has `GR: [mfa.gr]`
- Test: `agent/tests/test_shipped_visa_data.py` (`test_eg_gr_centre`)

**Interfaces:**
- Consumes: the centre row shape from Task 3.
- Produces: an EG to GR centre (the Crete case) and the GR application portal hint.

- [ ] **Step 1: Read (person).** The Greek Embassy in Cairo visa page on `mfa.gr` (automated access is blocked by robots.txt, so this must be by hand) and the Greek national visa portal. Paste: how Egyptian residents apply (embassy, VFS, other), the portal URL, the page URLs, and the date.
- [ ] **Step 2: Write the failing test** `test_eg_gr_centre`: `resolve_centre("EG", "GR", entry=<the centre.eg.gr entry from get_kb()>)` carries the pasted channel and URL, and `person_confirmed` is true.
- [ ] **Step 3: Run it**; expected FAIL. **Step 4:** Add the row and the portal hint with only the pasted facts; update `CHECKSUMS` for each changed file.
- [ ] **Step 5: Verify** the test, `make check-visa-kb`, the full suite; rebuild and re-run the Crete plan (EG and US to GR) and check the visa tab names the centre.
- [ ] **Step 6: Commit** `data: Egypt to Greece centre and portal (H10)`

### Task 6: Residence-permit rule (H15)

**Files:**
- Modify: `agent/app/data/visa_requirements.yaml` (new row) or `agent/app/data/visa_guidance.yaml`; the current warning text is built from `req.residence` fields in `agent/app/agents/visa.py:50-55`, so read A15.ASK 3 in `docs/process/PLAN_AMENDMENT_CYCLE9.md` before choosing the file
- Test: `agent/tests/test_shipped_visa_data.py` (`test_residence_permit_rule_not_a_warning_only`)

**Interfaces:**
- Consumes: the A15.ASK 3 wording in `docs/process/PLAN_AMENDMENT_CYCLE9.md`.
- Produces: a sourced rule that a Schengen residence permit lets the holder enter without a visa, replacing the warning-only text.

- [ ] **Step 1: Read (person).** The EC page on residence permits and the Schengen Borders Code article on residence permits. Paste the rule and the URLs, or "keep the warning".
- [ ] **Step 2:** If a rule is pasted, write the failing test, add the row with `checked_by: person`, update `CHECKSUMS`, verify, commit `data: residence-permit rule (H15)`. If not, skip.

### Task 7: Flight data notes (H-F2, H-F3, H-F4)

**Files:**
- Modify: `agent/app/data/airlines.yaml` (only `A3 -> ATH` and `SEARCH_ONLY_HOME` entries Michel confirms)
- Modify: `agent/app/data/CHECKSUMS`
- Modify: `docs/process/PLAN_AMENDMENT_CYCLE10.md` (record the robots verdicts under H-F3)

**Interfaces:**
- Consumes: nothing.
- Produces: confirmed home-airline entries; H-F1 (airport hosts) is deliberately **not** done, so T13 stays skipped.

- [ ] **Step 1: Read (person).** Aegean's own site for `A3 -> ATH`; each `SEARCH_ONLY_HOME` entry's official carrier page; `robots.txt` of `egyptair.com` and `aegeanair.com` (expected: disallow, as the run showed).
- [ ] **Step 2: H-F4 (person).** For Cairo to Rethymno, compare the plan's flight card with Google Flights for the same dates. Report each mismatch (price, airline, stops). Every stated stop and airline must appear in its source text.
- [ ] **Step 3: Edit** only confirmed entries, update `CHECKSUMS`, run `make check-visa-kb` and the full suite.
- [ ] **Step 4: Commit** `data: home-airline entries and robots notes (H-F2, H-F3)`

### Task 8: Close out

**Files:**
- Modify: `docs/STATUS.md`, `README.md` ("Limitations and next steps"), `CLAUDE.md` (status lines)

- [ ] **Step 1:** Run `make check-visa-kb`; record the new draft count.
- [ ] **Step 2:** Update the three docs: which H tasks are done, which remain, and the draft count.
- [ ] **Step 3: Commit** `docs: record data sign-off`
