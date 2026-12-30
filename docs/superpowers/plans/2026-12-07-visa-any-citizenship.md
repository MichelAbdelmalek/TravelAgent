# Visa entry requirement for any citizenship Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A traveller of any citizenship gets a person-confirmed entry requirement for Schengen (and later the other listed destinations) from one signed-off official list per destination, and an honest "not verified, check the official page" for every pair without one.

**Architecture:** One official list (for example Regulation (EU) 2018/1806 Annex I) becomes one `requirements` row with a `nationalities: [...]` list, produced as a DRAFT by a maintainer command from text a person pasted (same human-in-the-loop rules as `curate-visa`). The person confirms the row. A conflict rule in the KB checks keeps two rows from disagreeing about one nationality. Nothing is fetched and no list is guessed.

**Tech Stack:** Python 3.12 (agent), pycountry, YAML data, pytest in Docker (`travelagent-agent:test-c10`, `--network none`, `caffeinate -i`).

**Spec:** none written yet. Design calls made in the brainstorm of 2026-12-07 (assumption: Michel has not yet answered whether the long tail may stay "not verified"; this plan assumes it may, and says so on the page). Related: `docs/superpowers/specs/2026-12-07-human-pasted-sources-design.md`, `docs/superpowers/plans/2026-12-07-human-pasted-sources-visa.md`, `docs/process/PLAN_AMENDMENT_CYCLE8.md` (H9b ETIAS).

## Global Constraints

- Security first; secrets from env only; no PII in logs; no passport numbers.
- No tool writes `checked_by: person`; the maintainer sets it after reading the official page.
- No Wikipedia, Wikivoyage or passport-index dataset as a source. Official government domains only (`official_domains.yaml`).
- A nationality absent from every confirmed list is UNKNOWN, never guessed, never "visa free".
- The pasted text is a maintainer tool input only: no route, no web form, nothing stored.
- The agent never fetches the list; the person pastes it. Org browser policy blocks some official hosts for the agent; never bypass it.
- After editing any `agent/app/data/*.yaml`, regenerate its line in `agent/app/data/CHECKSUMS` (`shasum -a 256`); `make check-visa-kb` must be OK.
- Daily spend cap 25 USD; no subagents needed for the person-read tasks.

## Review Focus

1. A name the importer cannot map (Kosovo, Taiwan, Hong Kong, Macao, Palestinian Authority, "refugees and stateless persons", "Burma/Myanmar", "Cabo Verde") must be listed as unmatched, never dropped silently and never mapped to a wrong country (Task 1).
2. A nationality that ends up in both a VISA_REQUIRED list and a VISA_FREE list, or in a list row and a per-nationality row with a different answer, fails `make check-visa-kb` (Task 3).
3. An amended list: the three shipped Schengen rows cite the ORIGINAL 2018 text; a consolidated list that moved a country (for example Kosovo to Annex II) must replace the old answer, not sit beside it (Tasks 3 and 5).
4. A list row with conditions (Annex II: biometric passport only for some, ETIAS not yet in force) must carry the condition in its note and must not claim more than the list says (Task 2).
5. A nationality equal to the destination, or a Schengen national travelling to another Schengen state, must keep its existing own-country rule and not be classified by the list (Task 3).

## File structure

- Create `agent/app/services/list_import.py`: split pasted list text into items and map names to ISO2.
- Create `scripts/curate_list.py`; modify `Makefile` (`curate-list` target).
- Modify `agent/app/services/visa_kb.py` (`kb_rule_problems`: conflict rule) and, if needed, `agent/app/services/paste_extract.py` (expose the host check as `official_host_for(url, destination, official)`).
- Data (Task 5, by the person): `agent/app/data/visa_requirements.yaml`, `agent/app/data/CHECKSUMS`.
- Tests: `agent/tests/test_list_import.py`, `agent/tests/test_curate_list.py`, `agent/tests/test_visa_list_rows.py`, `agent/tests/test_shipped_visa_data.py` (extend).

### Task 1: Names to ISO2

**Files:** Create `agent/app/services/list_import.py`; Test `agent/tests/test_list_import.py`.

**Interfaces:**
- Produces: `@dataclass(frozen=True) ParsedList(iso2: tuple[str, ...], unmatched: tuple[str, ...])`; `split_items(text: str) -> list[str]`; `parse_country_list(text: str) -> ParsedList`.

- [ ] **Step 1: Write failing tests** with short excerpts: (a) one name per line, bullets ("—", "-", "•"), numbering ("12.") and semicolon lists all give the same items; (b) "Egypt\nLebanon\nCôte d'Ivoire\nCabo Verde\nBurma/Myanmar\nNorth Macedonia\nEswatini\nTimor-Leste\nRussian Federation" maps to EG, LB, CI, CV, MM, MK, SZ, TL, RU with nothing unmatched; (c) "Kosovo" maps to XK, "Hong Kong", "Macao", "Taiwan" map to HK, MO, TW (aliases in a small table with a comment naming the Regulation wording); (d) "Palestinian Authority", "Refugees and stateless persons" and "Kosovo*" footnote markers: the first two are in `unmatched` verbatim, the marker is stripped; (e) the result is sorted, unique, and a duplicate name appears once; (f) 20,000 characters of "x\n" returns within 1 second.
- [ ] **Step 2: Run** `pytest tests/test_list_import.py`; Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the three names above. Resolve with `pycountry.countries.lookup` after stripping footnote marks and parenthetical text, then an alias table for the special names; linear scan, cap input at 20,000 characters.
- [ ] **Step 4: Run** the file; Expected: PASS; `ruff check --no-cache .` and `mypy app` clean.
- [ ] **Step 5: Commit** `feat: map pasted country lists to ISO2`

### Task 2: Maintainer command for a list row

**Files:** Create `scripts/curate_list.py`; Modify `Makefile`, `agent/app/services/paste_extract.py`; Test `agent/tests/test_curate_list.py`.

**Interfaces:**
- Consumes: Task 1 `parse_country_list`; `paste_extract.normalize_paste`; the official-host check from `paste_extract`.
- Produces: `main(argv: list[str], stdin: str | None = None) -> int` with `--url`, `--destination` (`SCHENGEN` or ISO2), `--requirement` (`VISA_REQUIRED|VISA_FREE|EVISA|ETA_REQUIRED`), `--label` (for example "Annex I"), optional `--max-stay-days`, `--note`, `--file`; prints a draft `requirements` row with `nationalities: [...]`, `last_checked` today, `checked_by: agent_curation`, `quote` (first 200 characters of the normalized paste), `confidence: LOW`; then the unmatched names as comment lines; exit 0 draft, 2 rejection or rule failure. Writes nothing.

- [ ] **Step 1: Write failing tests**: a short Annex excerpt prints a row whose `nationalities` equals the expected ISO2 list and whose `quote` occurs in `normalize_paste(text)`; the output never contains `checked_by: person`; a non-official `--url` exits 2; unmatched names are printed as `# UNMATCHED: ...`; the row passes `visa_kb._entry` and `kb_rule_problems`; no file is written (cwd unchanged); an empty list exits 2 with a reason.
- [ ] **Step 2: Run**; Expected: FAIL.
- [ ] **Step 3: Implement** the command, expose the host check from `paste_extract` as a public function, and add the `curate-list` Makefile target modelled on `curate-visa` (`--network none`, stdin).
- [ ] **Step 4: Run** the tests and `make check-visa-kb`; Expected: PASS and OK.
- [ ] **Step 5: Commit** `feat: make curate-list prints a draft list row`

### Task 3: Conflict rule and list-row behaviour

**Files:** Modify `agent/app/services/visa_kb.py` (`kb_rule_problems`); Test `agent/tests/test_visa_list_rows.py`.

**Interfaces:**
- Consumes: existing `curated_entries`, `classify_traveller`, `_covers_destination`.
- Produces: `kb_rule_problems` returns a failure `"<id>: nationality XX is also in <id2> with a different requirement"` when two `requirements` rows that cover the same destination give one nationality different `requirement` values.

- [ ] **Step 1: Write failing tests** (synthetic KB entries, not the shipped file): (a) a `nationalities` list row with `checked_by: person` classifies each listed nationality as its requirement and a nationality not listed as UNKNOWN; (b) a nationality in a VISA_REQUIRED row and a VISA_FREE row for `SCHENGEN` gives one failure from `kb_rule_problems`; (c) the same nationality in a list row and a per-nationality row with the SAME answer gives no failure; (d) a Schengen national travelling to a Schengen state and a traveller whose nationality equals the destination keep `NOT_REQUIRED_RESIDENT` (own-country rule, Review Focus 5); (e) a draft list row (agent role) yields LOW confidence and `draft` true for every listed nationality.
- [ ] **Step 2: Run**; Expected: FAIL for (b) only if (a), (c), (d), (e) already pass; if any other fails, fix the lookup minimally and note it.
- [ ] **Step 3: Implement** the conflict rule in `kb_rule_problems` (group by destination coverage and nationality, compare `requirement`).
- [ ] **Step 4: Run** the new file, `tests/test_visa_kb.py` and `make check-visa-kb`; Expected: PASS and OK (the shipped data has no conflict).
- [ ] **Step 5: Commit** `feat: kb rule for conflicting requirement rows`

### Task 4: Pin the honest fallback

**Files:** Test `agent/tests/test_visa_list_rows.py` (additions); Modify only if a test fails.

**Interfaces:** Consumes the visa builder (`visa_builder` or the entry used by `tests/test_visa_c9_snapshots.py`) through its existing test helpers (`make_req`, `brief_for`).

- [ ] **Step 1: Write failing tests**: a Brazilian citizen (BR) resident in LB travelling to JP (no confirmed row) produces a visa section whose per-traveller requirement is UNKNOWN, confidence LOW, whose text says the rule was not verified and carries the destination's official start link; the same plan never contains "visa free" or "no visa" wording; a Japanese citizen to FR (not in any shipped list yet) behaves the same before Task 5 data lands.
- [ ] **Step 2: Run**; Expected: PASS if the app already behaves this way (then the tests are the pin), FAIL otherwise; on a FAIL fix the wording or the start link in the builder with the smallest change and say so in the commit.
- [ ] **Step 3: Commit** `test: pin the not-verified fallback for pairs without a confirmed list`

### Task 5: Person sign-off of the official lists (data)

**Every "Read" step is done by a person (Michel). The agent applies exactly the text pasted, never reads a source for the person.**

**Files:** Modify `agent/app/data/visa_requirements.yaml`, `agent/app/data/CHECKSUMS`; Test `agent/tests/test_shipped_visa_data.py`.

- [ ] **Step 1: Read (person), Schengen.** Open the CONSOLIDATED Regulation (EU) 2018/1806 on EUR-Lex in a browser (not the original 2018 text), copy Annex I and Annex II separately, note the consolidation date. Paste each into `make curate-list` with `--destination SCHENGEN --requirement VISA_REQUIRED --label "Annex I"` and `--requirement VISA_FREE --label "Annex II"`.
- [ ] **Step 2: Review the printed rows (person).** Read every unmatched line and decide it (a territory or travel-document category stays in the note, not in `nationalities`); copy the Annex II conditions into the note; set `checked_by: person`, `confidence: HIGH`, `last_checked` to today; replace the three per-nationality Schengen rows (`req.lb.schengen`, `req.eg.schengen`, `req.us.schengen`) with the two list rows (their facts are inside the lists).
- [ ] **Step 3: Regenerate** the `visa_requirements.yaml` checksum; run `make check-visa-kb`; Expected: OK, no conflict failures.
- [ ] **Step 4: Pin the data.** In `test_shipped_visa_data.py` add `test_schengen_lists_confirmed`: both rows are `person_confirmed` with `last_checked` set; `classify_traveller(["LB"], "FR")`, `["EG"]` give VISA_REQUIRED, `["US"]` gives VISA_FREE, and a fixed sample of ten nationalities taken from the pasted lists gives the listed answer; every ISO2 from `pycountry` that is neither a Schengen member nor in either list is reported in the test's failure message (a list of what the Annexes leave out, for the person to review, not a failing assertion).
- [ ] **Step 5 (repeat per destination, one commit each):** GB (visa national list and electronic travel authorisation list), US (Visa Waiver Program countries), CA (visa-exempt and eTA lists), AU, JP, TR, IN: the person reads the official list, pastes it with `--destination <ISO2>`, reviews and confirms; each adds a pin test with five sampled nationalities. Stop a destination when its list is not published as a country list (then it stays "not verified").
- [ ] **Step 6: Commit** `data: confirm Schengen entry lists (consolidated <date>)`, then one `data: confirm <ISO2> entry list` per destination.

### Task 6: Close out

**Files:** Modify `docs/STATUS.md`, `README.md`, `CLAUDE.md`.

- [ ] **Step 1:** Run the full Python suite, `make lint`, `make check-visa-kb`; record counts.
- [ ] **Step 2:** Update the three docs: what is signed off (which destinations, consolidation date), what stays "not verified" (application centres, document checklists, other destinations), H9b ETIAS still pending, that the stack was or was not rebuilt.
- [ ] **Step 3: Commit** `docs: record entry lists for any citizenship`
