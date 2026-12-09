# Visa: paste the page when the agent is blocked, entry rule included (option B) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When the agent cannot read an official page (bot policy, robots, timeout), the visa tab gives the user the link to open, the user pastes the page text, and the agent reads the entry rule from it, uses it as the answer for this plan only, or says exactly what is missing.

**Architecture:** A new stateless-for-the-text agent route `POST /v1/plans/{job_id}/visa/paste` reads the entry rule from the paste with the existing deterministic parser (`entry_parse.parse_official_text`, ordinary passports only), turns it into a `ResearchedEntry` (origin RESEARCHED, official, confidence capped at MEDIUM, `via_paste`) and rebuilds the visa section synchronously from the inputs the job kept (`build_kb_section`, no network, no LLM). The existing classification ladder already makes a researched official fact beat draft/stale/dataset/UNKNOWN and lose to a fresh person-confirmed row (then a MEDIUM "may have changed" warning). The reading is kept only in the in-memory job (scrubbed with it), never in the KB, the `ResultCache` or the logs. The web adds a paste form beside each "Start here" link and evicts its cached result after a successful paste.

**Tech Stack:** Python 3.12 FastAPI agent (pydantic, pytest), Java 21 Spring Boot web (Thymeleaf, JUnit), `contracts/openapi.yaml` (contract 1.13 to 1.14, additive).

**Spec:** no spec file. The decisions are the user's three requirements of 2026-12-09 and their choice of "plan B", quoted here: (1) the agent tries to read all the data from official links; (2) if a bot policy blocks it, give the user the links to open, copy and paste into the app; (3) the agent reads what the user pasted and gives accurate data or asks for more. Plan B: a paste may change the answer for that one plan, labelled, confidence capped at MEDIUM, never saved to the KB; a disagreement with a person-confirmed row keeps our row and shows a MEDIUM warning; text that does not name the nationality or the rule gets a request for what is missing. Context: `docs/superpowers/plans/2026-12-07-human-pasted-sources-visa.md` (the channel-only paste, which stays) and `docs/superpowers/plans/2026-12-08-visa-live-check-confirmed-rows.md`.

## Global Constraints

- Contract change rule (CLAUDE.md): change `contracts/openapi.yaml`, the Pydantic models and the Java records together, then run both suites. Wire format is snake_case; this change is additive and the version becomes `1.14` (grep the repo for `1.13` and update every place that states the contract version).
- Security first: secrets from env only; keep the HMAC on `/v1/**`; keep the official-domain allowlist (`paste_extract.official_host_for`) and the web output sanitisation; no passport numbers; **no pasted text, no pasted URL and no nationality in any log line**; the text never reaches the KB, `ResultCache`, the channel cache or a link (a paste builds no link).
- The pasted reading is never "confirmed": `checked_by: person` stays a maintainer-only value in the data.
- A paste is read with `ordinary_only=True` (a sentence about diplomatic, service, official, special or consular passports is never read as the ordinary rule).
- Confidence of a pasted fact is at most MEDIUM and `FactRef.via_paste` is true; origin stays `RESEARCHED`, `source_kind` `OFFICIAL`, `source` is `None` (no link is built from a paste).
- Closed wording only: the route returns enum codes and fixed sentences, never text echoed from the paste except the verbatim `quote` (shown as text, never as a link, at most 300 characters).
- A pair answered by a rule (own country, EU/EEA/Swiss free movement) is never pasted for and costs nothing.
- At most 6 accepted pastes per job.
- Python tests and lint: `make test-py AGENT_TEST_IMAGE=<own tag> && make lint AGENT_TEST_IMAGE=<own tag>`; run `tests/test_bench_tasks.py` alone (about 80 to 130 s). Java: `make test-java`. Commit messages end with the attribution line the session gives.

## Review Focus

1. A paste that says the opposite of a person-confirmed row (for example "Lebanese citizens do not need a visa" against the confirmed LB to DE row): our confirmed answer stays, the traveller sees a MEDIUM "may have changed" warning, nothing is overwritten. Pinned in Task 4.
2. A text that mentions the nationality only in a diplomatic or service passport sentence: not read as the rule; the user is asked for more. Pinned in Task 1.
3. A text with two different rules for the same nationality (visa free for 30 days, visa required beyond): ambiguous, so no change and a request for the right page section. Pinned in Task 1.
4. A paste for a pair that a rule answers (FR to DE), for a nationality nobody in the party holds, or from a host that is not official for this destination: rejected with a fixed reason, plan unchanged. Pinned in Tasks 4 and 5.
5. A second paste for the same pair replaces the first, a seventh distinct pair per job is refused (cap 6; a re-paste of a pair never counts), and the text appears in no log line and no cache. Pinned in Tasks 4 and 5.
6. After a paste the overview text and highlights were written before it: a fixed INFO notice says so. Pinned in Task 4.

---

### Task 1: Read the entry rule from a paste (pure)

**Files:**
- Create: `agent/app/services/paste_entry.py`
- Test: `agent/tests/test_paste_entry.py`

**Interfaces:**
- Consumes: `paste_extract.normalize_paste(text: str) -> str`; `entry_parse.parse_official_text(text, nat_iso2, *, ordinary_only=False) -> EntryParse | None` (`EntryParse(entry_type: Requirement, max_stay_days: int | None, quote: str, conflict: bool)`); `entry_parse.nationality_terms(iso2) -> list[str]`.
- Produces:
  - `class PasteMissing(StrEnum)`: `NATIONALITY_NOT_NAMED`, `RULE_NOT_CLEAR`, `CONFLICTING_SENTENCES`.
  - `@dataclass(frozen=True) class EntryRead`: `found: bool`, `entry_type: Requirement | None`, `max_stay_days: int | None`, `quote: str | None` (verbatim substring of the normalised paste, at most 300 characters), `missing: tuple[PasteMissing, ...]`.
  - `def read_entry(text: str, nationality: str) -> EntryRead` (pure: no network, no LLM, no I/O).

- [ ] **Step 1: Write the failing tests** in `agent/tests/test_paste_entry.py`, using sentences the existing parser accepts (copy the shapes from `tests/test_entry_parse.py`):
  - `test_visa_required_sentence_is_found`: Lebanese holders "need a visa" text gives `found`, `entry_type is Requirement.VISA_REQUIRED`, and `quote in normalize_paste(text)`.
  - `test_visa_free_with_days_is_found`: a "visa-free for up to 90 days" sentence gives `VISA_FREE` and `max_stay_days == 90`.
  - `test_html_is_stripped_before_reading`: the same sentence inside `<p>` tags is read the same way.
  - `test_nationality_not_named`: a text about another country gives `found is False` and `missing == (PasteMissing.NATIONALITY_NOT_NAMED,)`.
  - `test_named_but_no_rule`: the nationality named with no rule words gives `RULE_NOT_CLEAR`.
  - `test_two_different_rules_are_ambiguous`: gives `CONFLICTING_SENTENCES` and `found is False`.
  - `test_diplomatic_passport_sentence_is_not_the_rule` (Review Focus 2): "Lebanese diplomatic passport holders do not need a visa" alone gives `found is False`.
  - `test_quote_is_capped_and_verbatim`: a very long matching sentence gives `len(quote) <= 300` and `quote in normalize_paste(text)`.
- [ ] **Step 2: Run them to see them fail.** Run: `pytest tests/test_paste_entry.py -q` (through the test image). Expected: FAIL, module not found.
- [ ] **Step 3: Implement `read_entry`** in `agent/app/services/paste_entry.py`: normalise, then call `parse_official_text(norm, nat, ordinary_only=True)`. `None` gives `NATIONALITY_NOT_NAMED` when no `nationality_terms(nat)` term occurs case-insensitively in `norm`, else `RULE_NOT_CLEAR`; `conflict=True` gives `CONFLICTING_SENTENCES`; otherwise `found` with the quote cut to 300 characters on a word boundary and still a substring of `norm`.
- [ ] **Step 4: Run the tests, ruff and mypy.** Expected: all pass, no lint errors.
- [ ] **Step 5: Commit** `feat: read the entry rule from pasted official text`.

### Task 2: Contract 1.14, Pydantic models and Java records

**Files:**
- Modify: `contracts/openapi.yaml`, `agent/app/models/paste.py`, `agent/app/models/common.py` (`FactRef`), `web/src/main/java/com/travelagent/web/contract/` (`FactRef` record, new `PasteEntryRequest.java`, `PasteEntryResult.java`)
- Create: `contracts/examples/paste-entry-result.json`
- Test: `agent/tests/test_contract_paste_entry.py`, a Java contract parse test next to the existing contract tests

**Interfaces:**
- Produces (Python, `app/models/paste.py`):
  - `class PasteEntryRequest(BaseModel)` (`extra="forbid"`, `str_strip_whitespace=True`): `nationality: _Iso2`, `source_url: str (1..500)`, `text: str (1..MAX_PASTE_CHARS)`.
  - `class PasteEntryResult(BaseModel)`: `status: Literal["APPLIED", "NEEDS_MORE", "REJECTED"]`, `reason: str | None`, `missing: list[str] = []` (the `PasteMissing` values), `entry: str | None` (a `Requirement` value), `max_stay_days: int | None`, `quote: str | None`, `source_host: str | None`, `comparison: str | None` (`CONFIRMED_ROW_KEPT`, `NO_CONFLICT`, `REPLACED_DRAFT`, `NO_ROW`).
  - `FactRef.via_paste: bool = False` (server-only, additive).
- Produces (Java): records with the same fields in camel case (`PasteEntryRequest(String nationality, String sourceUrl, String text)` with the same 20,000 and 500 caps as `PasteVisaRequest`; `PasteEntryResult(status, reason, missing, entry, maxStayDays, quote, sourceHost, comparison)`; `FactRef` gains `Boolean viaPaste`).
- Route in the contract: `POST /v1/plans/{job_id}/visa/paste`, operationId `pasteVisaEntry`, 200 with `PasteEntryResult`, 400, 401, 404 (unknown job), 409 (job not finished).

- [ ] **Step 1: Write the failing tests:** a Python test that validates `contracts/examples/paste-entry-result.json` against `PasteEntryResult`, that `PasteEntryRequest` rejects an unknown field, a 3-letter nationality and a text over 20,000 characters, and that `FactRef().via_paste is False`; a Java test that parses the example JSON into `PasteEntryResult` and that a `FactRef` JSON without `via_paste` still parses.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the models, the Java records, the openapi path and schemas (snake_case, `via_paste` described as server-only), the example file, and bump the contract version string to `1.14` everywhere it is stated, adding one sentence to its description.
- [ ] **Step 4: Run both suites.** Expected: all pass (`make test-py`, `make test-java`).
- [ ] **Step 5: Commit** `feat: contract 1.14, entry-rule paste route and via_paste fact flag`.

### Task 3: Keep the visa build inputs and rebuild the section without network

**Files:**
- Modify: `agent/app/orchestration/hybrid.py`, `agent/app/orchestration/orchestrator.py`, `agent/app/jobs/store.py`
- Test: `agent/tests/test_visa_rebuild.py`

**Interfaces:**
- Produces in `hybrid.py`:
  - `@dataclass class VisaBuildInputs`: `found: list[tuple[str, str]]`, `research: VisaResearchResult | None`, `researched: EntryResearchResult | None`, `hit: channel_extract.ChannelHit | None`, `warnings: list[Warning_]` (the warnings the section's first build returned).
  - `build_visa_hybrid_with_warnings(..., on_inputs: Callable[[VisaBuildInputs], None] | None = None)`: calls `on_inputs` once with the exact arguments of its final `build_kb_section` call.
  - `def rebuild_visa_section(req: PlanRequest, brief: TripBrief, official: OfficialDomains, inputs: VisaBuildInputs, pasted: Mapping[str, ResearchedEntry], *, settings: Settings | None = None, today: date | None = None) -> tuple[VisaSection, list[Warning_]]`: merges `pasted` (keys `"NAT>DEST"`, a paste wins over an automatic reading of the same pair) into a copy of `inputs.researched` (an empty `EntryResearchResult` when it is `None`) and calls `build_kb_section(...)` with the stored `found`, `research`, `hit`. No search, fetch or LLM.
- Produces in `store.py`: `Job.visa_inputs: VisaBuildInputs | None = None` and `Job.pasted: dict[str, ResearchedEntry]` (default empty), both in memory only; make sure the code that scrubs a job's request on delete or expiry also clears these two.
- Consumes: both orchestrators reach the visa step through `Orchestrator._build_deterministic` (`orchestrator.py` around line 394); pass `on_inputs=lambda i: setattr(job, "visa_inputs", i)` there (find how the job is available in that method and thread it through if needed). The graph orchestrator must record the same inputs: use the existing helper in the tests that runs a scenario on both orchestrators.

- [ ] **Step 1: Write the failing tests:** `test_inputs_are_kept_after_a_plan_runs` (both orchestrators: `job.visa_inputs` is set and its `warnings` equal the visa warnings in `job.warnings`); `test_rebuild_without_paste_equals_the_original_section` (same travellers, same summary and per-traveller entry types as the stored `VisaSection`); `test_rebuild_with_a_pasted_entry_changes_only_that_pair` (a draft or unknown pair becomes `requirement` from the paste, origin RESEARCHED; the other traveller is unchanged); `test_rebuild_makes_no_network_call` (the web toolkit and LLM fakes raise if touched); `test_scrub_clears_inputs_and_pasted`.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the dataclass, the callback, `rebuild_visa_section` and the job fields.
- [ ] **Step 4: Run the new tests, then the full Python suite (without the bench file), ruff and mypy.** Expected: pass.
- [ ] **Step 5: Commit** `feat: keep the visa build inputs in the job and rebuild the section offline`.

### Task 4: Apply a paste to the plan (service)

**Files:**
- Create: `agent/app/services/visa_paste_apply.py`
- Modify: `agent/app/services/visa_requirements.py` only if the ladder needs a `via_paste` pass-through (it should not; check first)
- Test: `agent/tests/test_visa_paste_apply.py`

**Interfaces:**
- Consumes: `paste_extract.official_host_for`, `paste_entry.read_entry`, `hybrid.rebuild_visa_section`, `free_movement.free_movement`, `Job` fields from Task 3, `PasteEntryResult` from Task 2.
- Produces: `def apply_entry_paste(job: Job, nationality: str, source_url: str, text: str, *, official: OfficialDomains, settings: Settings, today: date | None = None) -> PasteEntryResult`. It never raises for bad input and never logs the text or URL.
  Order of checks, each with a fixed reason: job has `request`, `brief`, `visa_inputs` and a finished `result` (else the route maps to 409); the nationality is held by at least one traveller; the pair is not answered by a rule (`nat == destination` or `free_movement(nat, dest)`) — status `REJECTED`; more than 6 accepted pastes — `REJECTED`; `official_host_for(source_url, destination, official)` is `None` — `REJECTED`; `read_entry` not found — `NEEDS_MORE` with `missing` and a fixed sentence per code; found — build `ResearchedEntry(nationality, destination, entry_type, max_stay_days, fact=FactRef(origin=RESEARCHED, source_kind=OFFICIAL, source=None, last_checked=today, confidence=MEDIUM, via_paste=True))`, store it in `job.pasted[pair_key]`, rebuild, then replace `job.sections[Section.VISA]`, the visa in `job.result` and the visa warnings in `job.warnings` and `job.result.warnings` (remove the previous visa warnings by identity, add the new ones plus one INFO `VISA_PASTE_APPLIED`: "A page you pasted changed the entry answer for this plan only. The overview above was written before your paste."), and return `APPLIED` with `comparison` set from the rebuilt classification of that pair: `CONFIRMED_ROW_KEPT` when the final fact of a traveller holding that nationality is not the paste, `REPLACED_DRAFT` when a draft or unknown row was replaced, `NO_ROW` when there was none, `NO_CONFLICT` otherwise.

- [ ] **Step 1: Write the failing tests** (build the job through the same helpers the orchestrator tests use, with a real `VisaKb`): `test_unknown_pair_is_answered_by_the_paste` (EG to a destination whose EG row is removed with `kb_without`: requirement from the paste, `fact.via_paste`, confidence not above MEDIUM, `source is None`, result visa and `job.sections` both updated); `test_draft_row_is_replaced_by_the_paste` (`REPLACED_DRAFT`); `test_confirmed_row_wins_over_a_disagreeing_paste` (Review Focus 1: the LB to DE confirmed row stays VISA_REQUIRED, a MEDIUM `VISA_DATA_CONFLICT` warning exists, `comparison == "CONFIRMED_ROW_KEPT"`); `test_confirmed_row_and_agreeing_paste_add_no_warning`; `test_rule_pair_is_rejected_and_nothing_changes` (FR to DE; DE to DE); `test_nationality_not_in_the_party_is_rejected`; `test_other_country_host_is_rejected`; `test_needs_more_leaves_the_plan_unchanged` (summary and warnings equal before and after); `test_second_paste_replaces_the_first`; `test_sixth_accepted_paste_is_refused`; `test_overview_notice_is_added_once`; `test_text_and_url_are_in_no_log_line` (caplog); `test_nothing_reaches_the_result_cache_or_kb` (the KB object and the `ResultCache` are unchanged).
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement `apply_entry_paste`** as described.
- [ ] **Step 4: Run the new tests, the full suite without the bench file, ruff, mypy.** Expected: pass.
- [ ] **Step 5: Commit** `feat: apply a pasted entry rule to one plan`.

### Task 5: The agent route

**Files:**
- Modify: `agent/app/api/routes.py`
- Test: `agent/tests/test_routes_paste_entry.py`

**Interfaces:**
- Produces: `POST /v1/plans/{job_id}/visa/paste` on the existing `v1` router (HMAC applies). Body is `PasteEntryRequest` (cap the raw body at 200,000 bytes like `/paste/visa`; invalid body gives the same 400 `VALIDATION_ERROR` shape); unknown job gives 404; a job without a finished result gives 409 `NOT_READY`; otherwise `await run_in_threadpool(apply_entry_paste, ...)` and `_json(result)`.

- [ ] **Step 1: Write the failing tests** (use the existing route test client with signing): 200 `APPLIED` for a good paste and the plan result fetched afterwards shows the new entry; 200 `NEEDS_MORE` and `REJECTED` bodies; 400 for a bad body and an oversized body; 401 without the HMAC; 404 unknown job; 409 for a job still running; `test_route_logs_no_text` (caplog contains no part of the pasted text or URL).
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement the route.**
- [ ] **Step 4: Run the new tests, then the full Python suite, ruff and mypy.**
- [ ] **Step 5: Commit** `feat: agent route for the pasted entry rule`.

### Task 6: Web: the form beside "Start here", the result and the label

**Files:**
- Modify: `web/src/main/java/com/travelagent/web/client/AgentServiceClient.java` (and its implementation), `web/src/main/java/com/travelagent/web/controller/PlanPasteController.java`, `web/src/main/java/com/travelagent/web/session/JobOwnershipRegistry.java` (an `evictResult(UUID)` if absent), `web/src/main/java/com/travelagent/web/view/VisaView.java`, `web/src/main/resources/templates/plan/visa.html`, `web/src/main/resources/templates/fragments/entry-glance.html`
- Test: `web/src/test/java/com/travelagent/web/controller/PlanPasteEntryControllerTest.java`, additions to `VisaTemplateTest`

**Interfaces:**
- Consumes: `PasteEntryRequest`, `PasteEntryResult`, `FactRef.viaPaste` (Task 2); the agent route (Task 5); existing `EntryResearchInfo` lines with `startLink` in the visa model.
- Produces:
  - `AgentServiceClient.pasteEntry(UUID jobId, PasteEntryRequest request) -> PasteEntryResult` (HMAC-signed like `pasteVisa`; map 404 and 409 to the existing not-found and not-ready handling).
  - `POST /plans/{id}/paste/entry` with `nationality`, `sourceUrl`, `text` (CSRF enforced by Spring Security; normalise line breaks and enforce the 20,000 and 500 caps before any call as the channel paste does; the nationality must be one of the plan's traveller nationalities or the response is 400). After the call it evicts the cached result, reloads the plan through `PlanLoader` and renders `plan` with a `pasteEntryResult` model attribute. Nothing is stored or logged here.
  - Visa tab: next to each "Start here" line and for every traveller row that is UNKNOWN or whose fact is a draft, a card "Open the page, copy what it says about who needs a visa, paste it here" with a passport select (the nationalities that need it), the address field and the text area. A result banner: `APPLIED` ("Used for this plan only: <entry> <stay>. We cannot check that the text comes from the page you opened. Confirmed information of ours is not replaced."), `NEEDS_MORE` (one fixed sentence per `missing` code plus the "Start here" link again), `REJECTED` (the reason). The entry card origin text for a fact with `viaPaste` is "From the page you pasted, not verified" (new origin kind `PASTED`, `text-bg-warning`), never "Found on official page".
  - The channel-only paste box stays as it is.

- [ ] **Step 1: Write the failing tests:** the controller test (mock the client) for APPLIED, NEEDS_MORE, REJECTED, a non-party nationality (400), an over-long text (400, no agent call), a missing CSRF token (403), and that the cached result is evicted; template tests that the form appears next to a "Start here" line and for an UNKNOWN row, does not appear for a rule row (CITIZEN), and that a `viaPaste` fact renders "From the page you pasted, not verified" and not "Found on official page".
- [ ] **Step 2: Run them to see them fail.** Run: `make test-java` (or one class through the Maven container).
- [ ] **Step 3: Implement** the client method, the controller action, the registry eviction, the view origin kind and the template changes.
- [ ] **Step 4: Run the full Java suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat: paste the page into the visa tab when the agent is blocked`.

### Task 7: Real run and handoff

**Files:**
- Modify: `docs/STATUS.md`, `CLAUDE.md`

- [ ] **Step 1: Rebuild and run:** `make up` from the main checkout once the work is merged there (or the same `make up` from the worktree with the `.env` copied), wait for web to report healthy.
- [ ] **Step 2: Run a plan for a pair that is not person-confirmed** (a test traveller with a nationality whose row is still a draft or unknown to a Schengen destination) and, on the visa tab, paste a test sentence you write yourself (state in the handoff that it is a test sentence, not a real page text) with an address on an official host of the destination, for example `https://www.auswaertiges-amt.de/en/visa-service`. Check by reading the page: the entry card says "From the page you pasted, not verified", the summary and documents follow the pasted rule, the INFO notice about the overview is shown, and a second paste of an unrelated text gets the "what is missing" sentences and leaves the plan as it was.
- [ ] **Step 3: Check the logs** of the agent and web containers for the test sentence and the address; neither may appear.
- [ ] **Step 4: Update `docs/STATUS.md` (new first bullet, what was run, what was not) and the `CLAUDE.md` handoff line;** commit `docs: handoff for the pasted entry rule`.
