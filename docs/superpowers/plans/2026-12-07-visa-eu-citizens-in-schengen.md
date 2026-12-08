# EU/EEA/Swiss citizens inside Schengen Implementation Plan

> **Amended 2026-12-08:** by the user's decision, IE and CY are now destinations of this rule too (`free_movement_destinations()`); the lines below that exclude them describe the first version.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A citizen of an EU, EEA or Swiss country who travels to a Schengen country gets "no visa needed" with the right wording, with no web research and no "could not confirm" answer.

**Architecture:** One pure rule `free_movement(nationality, destination)` next to the existing own-country rule. The classifier, the two research pair selectors and the summary text call it. The rule is data-driven (a nationality list in `visa_hints.yaml`; the destination list is the existing `schengen_members`). The entry type stays `NOT_REQUIRED_RESIDENT`, so the contract (1.13), the Java records and the web labels do not change.

**Tech Stack:** Python 3.12 (FastAPI agent, pytest, ruff, mypy), YAML data.

**Spec:** none written. The gap was found in the final review of `docs/superpowers/plans/2026-12-07-visa-any-citizenship.md` (a French citizen to Germany answers UNKNOWN today). Requirement from the user: it must not require a visa. Rulings made while planning are in "Decisions".

## Global Constraints

- Security first; no PII in logs; no passport numbers; no new fetch, host or dependency.
- Contract stays 1.13: no new `EntryType`, no new field. If a task seems to need one, stop and rule.
- A rule is not a sourced fact: no KB row, no `checked_by`, and nothing in this plan writes `checked_by: person`.
- Own-country rule (nationality == destination) stays first and keeps its wording.
- Test infra: `.superpowers/sdd/<plan-basename>/pt.sh <cmd>` runs the agent image with `--network none`; lint with `ruff check --no-cache`, `mypy --cache-dir=/tmp/mypy app`, `python /repo/scripts/probe_visa_sources.py --check`. `test_bench_tasks.py` takes about 130 s on its own.

## Decisions (mine; the maintainer can overrule)

1. **Who:** nationals of the 27 EU states plus IS, LI, NO (EEA) and CH (bilateral free movement). Cyprus and Ireland nationals are included as nationals, but CY and IE are not destinations of this rule because they are outside Schengen (their rules are a separate question).
2. **Where:** the destination must be in `schengen_members` (`visa_hints.yaml`; it already holds the 29 Schengen states: 25 EU states, IS, LI, NO and CH).
3. **Who is not covered:** UK nationals, Andorra, Monaco, San Marino, Vatican, and non-EU family members of EU citizens or residence-permit holders. They keep today's behaviour (list rows, research, or UNKNOWN). Family members are a non-goal.
4. **Entry type:** reuse `NOT_REQUIRED_RESIDENT` (Java shows "No visa needed (citizen or resident)", which is accurate for a citizen). Only the summary sentence changes, because "entering their own country" would be false.
5. **No stay limit and no passport-validity line:** free movement has no 90/180 rule and the 3-month validity rule is for visa and visa-free third-country nationals. The checklist already skips that rule for the `CITIZEN` kind.
6. **Dual nationals:** the classifier already picks the most favourable nationality, and `NOT_REQUIRED_RESIDENT` ranks first.

## Review Focus

1. A UK national to Germany must stay UNKNOWN/KB-driven (Brexit): test in Task 1 and Task 2.
2. Andorra, Monaco, San Marino and Vatican passports are not EU passports: test in Task 1.
3. A French citizen to Ireland or Cyprus (not Schengen): the rule must not fire: test in Task 1.
4. A Lebanese and French dual national to Germany: must read "no visa needed" and must not trigger a visa checklist: test in Task 2.
5. A `requirements` list row that puts an EU national under `SCHENGEN` must fail the data rule, so a mistyped row cannot contradict the rule: Task 4.
6. Lowercase or padded input (`" fr "`): normalised like the rest of the classifier: Task 1.

---

### Task 1: The rule and its data

**Files:**
- Create: `agent/app/services/free_movement.py`
- Modify: `agent/app/data/visa_hints.yaml` (add `free_movement_nationals`)
- Test: `agent/tests/test_free_movement.py`

**Interfaces:**
- Produces: `free_movement(nationality: str, destination: str) -> bool`; `free_movement_nationals() -> frozenset[str]` (cached; reads the YAML once).

- [ ] **Step 1: Write the failing tests** in `test_free_movement.py`:
  - `test_eu_eea_swiss_nationals_to_a_schengen_destination`: for `("FR","DE")`, `("DE","FR")`, `("CY","ES")`, `("IE","IT")`, `("NO","DE")`, `("IS","FR")`, `("LI","AT")`, `("CH","IT")`, `("BG","NL")` the result is True.
  - `test_not_covered`: False for `("GB","DE")`, `("AD","FR")`, `("MC","FR")`, `("SM","IT")`, `("VA","IT")`, `("EG","DE")`, `("US","FR")`, `("TR","DE")`.
  - `test_destination_must_be_schengen`: False for `("FR","IE")`, `("FR","CY")`, `("FR","GB")`, `("DE","TR")`.
  - `test_input_is_normalised`: `free_movement(" fr ", "de")` is True; empty strings give False.
  - `test_the_list_has_31_nationals_and_every_code_is_iso2`: `len(free_movement_nationals()) == 31` (27 EU + IS, LI, NO, CH) and each code is a valid `pycountry` alpha-2.
- [ ] **Step 2: Run** `pytest tests/test_free_movement.py -v`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement.** Add to `visa_hints.yaml`, with a comment that cites Directive 2004/38/EC, the EEA Agreement and the EU–Swiss Agreement on Free Movement and says a person must confirm it: `free_movement_nationals: [AT, BE, BG, HR, CY, CZ, DK, EE, FI, FR, DE, GR, HU, IE, IT, LV, LT, LU, MT, NL, PL, PT, RO, SK, SI, ES, SE, IS, LI, "NO", CH]` (quote `"NO"` as the file already does). In `free_movement.py` load it with `yaml.safe_load` the way `link_policy.load_official_domains` does (reuse its data-dir constant), cache with `functools.lru_cache`, and implement `free_movement` as: strip and upper both codes; True when the nationality is in the set and the destination is in `load_official_domains().schengen_members`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: free movement rule for EU/EEA/Swiss nationals inside Schengen`.

### Task 2: The classifier

**Files:**
- Modify: `agent/app/services/visa_requirements.py:226` (`classify_traveller`)
- Test: `agent/tests/test_visa_free_movement.py`

**Interfaces:**
- Consumes: `free_movement(nat, dest)` from Task 1.
- Produces: for a covered pair, `curated[(n, dest)] = EntryValue(NOT_REQUIRED_RESIDENT)` and `meta[n] = (_RULE, None)`, the same as the own-country rule.

- [ ] **Step 1: Write the failing tests** (use `visa_helpers.make_kb` and `classify_traveller(..., kb=make_kb(), index=None, today=date(2026,12,7))`):
  - `test_french_citizen_to_germany_needs_no_visa`: `entry_type` is `NOT_REQUIRED_RESIDENT`, `checklist_kind` is `CITIZEN`, no warning has code `ENTRY_DATA_UNAVAILABLE`.
  - `test_swiss_irish_and_norwegian_citizens_likewise` for `("CH","IT")`, `("IE","ES")`, `("NO","DE")`.
  - `test_rule_beats_a_wrong_kb_row`: a `list_row("req.x", ["FR"], "VISA_REQUIRED")` for SCHENGEN does not change the answer.
  - `test_uk_citizen_to_germany_is_not_covered`: entry type is `UNKNOWN` with an empty KB.
  - `test_french_citizen_to_ireland_is_not_covered`: entry type is `UNKNOWN`.
  - `test_dual_national_lebanese_and_french_to_germany`: nationalities `["LB","FR"]` give `NOT_REQUIRED_RESIDENT` and `CITIZEN`.
  - `test_lowercase_input_is_normalised`: `[" fr "]` to `"de"` gives `NOT_REQUIRED_RESIDENT`.
- [ ] **Step 2: Run** the file. Expected: FAIL (the French case gives UNKNOWN).
- [ ] **Step 3: Implement** in `classify_traveller`: right after the `if n == dest:` block add `if free_movement(n, dest):` with the same two assignments and `continue`. Keep the own-country block first.
- [ ] **Step 4: Run** the file, then `tests/test_visa_requirements.py tests/test_visa_list_rows.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: classify EU/EEA/Swiss citizens inside Schengen as no visa needed`.

### Task 3: No research for a rule

**Files:**
- Modify: `agent/app/tools/entry_research.py:138` (`pairs_needing_research`), `agent/app/orchestration/hybrid.py:725` (`pairs_to_check`)
- Test: `agent/tests/test_free_movement_no_research.py`

**Interfaces:**
- Consumes: `free_movement`. Produces: no pair `(nat, dest)` with `free_movement(nat, dest)` reaches either selector's output.

- [ ] **Step 1: Write the failing tests.** `test_pairs_needing_research_skips_free_movement`: `pairs_needing_research([("FR","DE"),("EG","DE")], lambda n, d: True, 5)` returns `[("EG","DE")]`. `test_pairs_to_check_skips_free_movement`: build a request the way the existing `pairs_to_check` tests in `tests/` do (find them with `grep -rn pairs_to_check agent/tests`), with a French traveller going to Germany, and assert the pair is absent from all three returned lists.
- [ ] **Step 2: Run.** Expected: FAIL (the pair is returned).
- [ ] **Step 3: Implement:** in both loops extend the existing own-country skip to `nat == dest or free_movement(nat, dest)`.
- [ ] **Step 4: Run** the new file plus `tests/test_visa_research_wiring.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: do not research or verify the free movement rule`.

### Task 4: Wording and the data guard

**Files:**
- Modify: `agent/app/services/visa_checklist.py` (summary branch for `NOT_REQUIRED_RESIDENT`, about line 1199, and the `rule.carry_id` item, about line 633), `agent/app/services/visa_kb.py` (`kb_rule_problems`)
- Test: `agent/tests/test_visa_free_movement_text.py`, additions to `agent/tests/test_visa_list_rows.py`

**Interfaces:**
- Consumes: `free_movement`, `_covers_destination` / `_req_destinations` / `_req_nationalities` in `visa_kb.py`, `load_official_domains().schengen_members`.
- Produces: a summary sentence for free movement and one rule failure message.

- [ ] **Step 1: Write the failing tests.**
  - Text: for a plan with a French traveller to Germany the visa summary contains "free movement" and "passport or national ID" and does not contain "own country" or "need a"; for a German traveller to Germany the summary still says "own country"; the documents list for the French traveller holds the `rule.carry_id` item and no visa form step.
  - Guard (in `test_visa_list_rows.py`): `kb_rule_problems` fails for a dated row `list_row("req.x", ["FR","EG"], "VISA_REQUIRED")` (SCHENGEN) with a message containing "free movement" and `FR`; fails for `dest="DE"` with `["FR"]`; passes for `dest="GB"` with `["FR"]`, for `dest="IE"` with `["FR"]` and for a SCHENGEN row with `["EG","LB"]`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** In the summary, branch on `free_movement(nat, dest)` before the own-country sentence: "Citizens of {country} can enter {dest} without a visa under EU/EEA/Swiss free movement: carry your passport or national ID." (use `_country_name(nat)`). Keep the own-country sentence for nat == dest. Keep the carry-ID checklist item for both. In `kb_rule_problems` add a failure per row and nationality: "<id>: nationality XX has free movement in <dest>; a list row cannot answer it" when a `requirements` row covers a Schengen member and lists a free-movement national.
- [ ] **Step 4: Run** the two files, then the whole suite with `pt.sh pytest -q --no-header -p no:cacheprovider --ignore=tests/test_bench_tasks.py`, then `tests/test_bench_tasks.py` on its own; then ruff, mypy and `probe_visa_sources.py --check`. Expected: all pass and clean (the shipped KB has no EU nationals in a list row).
- [ ] **Step 5: Commit** `feat: free movement wording and data guard`.

### Task 5: Docs, and the sign-off that is a person's job

**Files:**
- Modify: `docs/STATUS.md`, `CLAUDE.md` (one handoff line), `agent/app/data/visa_hints.yaml` comment (already added in Task 1)

- [ ] **Step 1:** Add the status line (rule, 31 nationals, Schengen destinations only, IE/CY and family members not covered, counts from the last run) and the handoff line in `CLAUDE.md`.
- [ ] **Step 2: Person's reading (not done by an agent; the links were not opened by me):** confirm the 31-country list and the exclusions against the official pages: the EU member states (https://european-union.europa.eu/principles-countries-history/eu-countries_en), the Schengen area list (https://home-affairs.ec.europa.eu/policies/schengen/schengen-area_en), the free movement rules for EU citizens (https://europa.eu/youreurope/citizens/travel/entry-exit/index_en.htm), and the EEA and Swiss arrangements on the same Your Europe pages. Edit `free_movement_nationals` if a country has moved. The list changes only on a new EU, EEA or Schengen accession.
- [ ] **Step 3: Commit** `docs: free movement rule status`.

## Self-review

- Coverage: classifier (Task 2), research (Task 3), wording and data guard (Task 4), data and rule (Task 1), docs and sign-off (Task 5). The Java label needs no change (Decision 4).
- Types: `free_movement(str, str) -> bool` is used identically in Tasks 2 to 4.
- Not covered on purpose: IE and CY as destinations, UK, microstates, third-country family members, stays over three months (registration rules), and temporary border controls.
