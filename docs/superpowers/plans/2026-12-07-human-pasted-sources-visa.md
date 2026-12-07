# Human-pasted official sources, visa phases Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the maintainer turn pasted official page text into a draft visa centre row, and let a traveller paste the same text to see an unverified result for their own plan.

**Architecture:** One pure extractor (`paste_extract.py`) wraps the existing `channel_extract.extract` and `extract_facts`, adds text normalization, an official-host check and a comparison with the reviewed data. Phase 1 is a maintainer command that prints a draft row. Phase 2 is a stateless agent route plus a paste form on the visa tab; nothing is stored, cached or logged.

**Tech Stack:** Python 3.12, FastAPI, Pydantic (agent); Java 21, Spring Boot 3.5, Thymeleaf (web); YAML data; pytest and Maven in Docker.

**Spec:** `docs/superpowers/specs/2026-12-07-human-pasted-sources-design.md` (phases 1 and 2; phase 3, flights, gets its own plan later).

## Global Constraints

- Security first; secrets from env; HMAC between web and agent; CSRF on the paste form; official-domain allowlist and URL provenance check stay.
- A traveller paste never reaches shared data: not the KB, not `VISA_CHANNEL_CACHE`, not any cross-plan cache.
- No tool writes `checked_by: person`; the maintainer sets it after reading the page.
- The pasted text is never logged and never stored beyond the single response.
- No LLM in the extraction; no fetching in the extractor (pure, no network).
- Every returned fact carries a quote that occurs word for word in the normalized paste.
- Source URL host must be on `official_domains.yaml` (government); otherwise rejected with a reason.
- Input capped at 20,000 characters (web and agent both enforce it).
- No passport numbers; no PII in logs.
- Contract change: `contracts/openapi.yaml`, Pydantic models and Java records together (contract 1.13, additive), then both test suites; deploy the agent before web.

## Review Focus

1. Browser copy-paste with non-breaking spaces, smart quotes and collapsed whitespace still yields a verbatim quote (Task 1).
2. A hostile paste (script tags, "ignore previous instructions", 1 MB of text, pathological repeats) is rejected or inert and returns fast (Task 1).
3. A page in Arabic or French that names the provider but whose residence country is not matched returns "provider named, residence not matched" and never a confirmed channel (Task 1).
4. A page naming two provider families gives UNKNOWN with both listed, not a pick (Task 1).
5. A traveller paste leaves the KB, the channel cache and the logs unchanged, and no link is built from pasted content (Tasks 4 and 5).

## File structure

- Create `agent/app/services/paste_extract.py`: normalization, `PastedFacts`, `extract_pasted`, `compare_with_reviewed`.
- Create `agent/tests/test_paste_extract.py`, `agent/tests/test_curate_visa.py`, `agent/tests/test_paste_route.py`.
- Create `scripts/curate_visa.py`; modify `Makefile` (`curate-visa` target).
- Create `agent/app/models/paste.py`; modify `agent/app/api/routes.py`, `contracts/openapi.yaml`.
- Web: modify `AgentServiceClient.java`; create contract records, `PlanPasteController.java`; modify `templates/plan/visa.html`; tests beside existing ones.

### Task 1: The extractor

**Files:**
- Create: `agent/app/services/paste_extract.py`
- Modify: `agent/app/services/channel_extract.py` (`residence_names`: add local-language names for LB and EG: Arabic, French, German)
- Test: `agent/tests/test_paste_extract.py`

**Interfaces:**
- Consumes: `channel_extract.extract(text, url, residence_iso2, *, links=(), dest_iso2=None, official=None) -> ChannelHit | None`, `extract_facts(...)`, `link_policy.classify(url, official) -> Trust`, `load_official_domains()`.
- Produces: `normalize_paste(text: str) -> str`; `@dataclass(frozen=True) PastedFacts(channel: str, providers: tuple[str, ...], quote: str, source_host: str, facts: tuple[ApplicationFact, ...], residence_matched: bool, reason: str | None)`; `PasteRejected(reason: str)`; `extract_pasted(text: str, source_url: str, residence: str, destination: str, *, official: OfficialDomains | None = None, today: date | None = None) -> PastedFacts | PasteRejected`.

- [ ] **Step 1: Write failing tests** in `test_paste_extract.py` (short anchored excerpts, never whole pages): (a) EG to NL excerpt "To apply for a Schengen visa in Egypt go to the VFS Global application centre in Cairo" from `https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt` gives channel `VFS_GLOBAL` and a quote found in `normalize_paste(text)`; (b) same text with ` `, curly quotes and doubled whitespace still gives that quote; (c) host `https://example.com/x` returns `PasteRejected`; (d) text longer than 20,000 characters returns `PasteRejected`; (e) a Lebanon-to-Germany excerpt in Arabic naming VFS Global but not matched to the residence gives `residence_matched is False` and a draft-only reason; (f) a text naming both VFS Global and TLScontact next to Lebanon gives channel `UNKNOWN` with both providers; (g) `<script>`, "ignore previous instructions" and a 1 MB repeated string return within 1 second and no field contains the instruction text.
- [ ] **Step 2: Run** `make test-py AGENT_TEST_IMAGE=<own tag>` filtered to the new file. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the signatures above. `normalize_paste`: strip HTML tags, NFKC, map non-breaking spaces and smart quotes to plain ones, collapse whitespace, cut at 20,000. `extract_pasted`: reject non-government host (`classify` is not `Trust.GOVERNMENT`), then call `extract` on the normalized text, then verify the quote is a substring of it, otherwise drop. Linear scans only; no nested quantifiers.
- [ ] **Step 4: Run** the new file; Expected: PASS. Run `ruff check` and `mypy`; Expected: clean.
- [ ] **Step 5: Commit** `feat: paste extractor for official page text`

### Task 2: Comparison with reviewed data

**Files:** Modify `agent/app/services/paste_extract.py`; Test `agent/tests/test_paste_extract.py`.

**Interfaces:**
- Consumes: Task 1 `PastedFacts`; `get_kb().centre(residence, destination)`; `person_confirmed(entry)`.
- Produces: `compare_with_reviewed(facts: PastedFacts, residence: str, destination: str, kb: VisaKb | None) -> Literal["MATCHES", "DIFFERS", "NO_REVIEWED_ROW", "REVIEWED_IS_DRAFT"]`.

- [ ] **Step 1: Write failing tests**: EG to NL pasted VFS vs the shipped `centre.eg.nl` gives `MATCHES`; a pasted TLScontact gives `DIFFERS`; a pair with no centre row gives `NO_REVIEWED_ROW`; a draft row (use `draft_real_kb("req.eg.schengen")`-style helper to draft `centre.lb.nl`) gives `REVIEWED_IS_DRAFT` and is never `DIFFERS`.
- [ ] **Step 2: Run** them; Expected: FAIL.
- [ ] **Step 3: Implement** comparing channel family only (city when both present); only a person-confirmed row can produce `DIFFERS`.
- [ ] **Step 4: Run**; Expected: PASS; ruff and mypy clean.
- [ ] **Step 5: Commit** `feat: compare a paste with the reviewed centre row`

### Task 3: Maintainer command (phase 1)

**Files:** Create `scripts/curate_visa.py`; Modify `Makefile`; Test `agent/tests/test_curate_visa.py`.

**Interfaces:**
- Consumes: Task 1 `extract_pasted`, `visa_kb` entry validation (`_entry`).
- Produces: `main(argv: list[str], stdin: str | None = None) -> int` with `--url`, `--residence`, `--destination`, optional `--file`; prints a draft `centres` row; exit 0 on a draft, 2 on a rejection.

- [ ] **Step 1: Write failing tests**: replaying short excerpts for EG to NL, LB to NL, LB to DE and LB to FR (the four pages pasted on 2026-12-06/07) prints rows whose `channel` equals the committed rows (`VFS_GLOBAL`, `VFS_GLOBAL`, `VFS_GLOBAL`, `TLSCONTACT`); output never contains `checked_by: person`; `last_checked` equals today; a non-official URL exits 2; the working directory is unchanged afterwards (no file written).
- [ ] **Step 2: Run**; Expected: FAIL.
- [ ] **Step 3: Implement** the command and a `curate-visa` Makefile target that runs it in the test image with `--network none`, reading stdin. The row is validated with the KB loader's entry rules before printing; a rule failure prints the problem.
- [ ] **Step 4: Run** the tests and `make check-visa-kb`; Expected: PASS and OK.
- [ ] **Step 5: Commit** `feat: make curate-visa prints a draft centre row`

### Task 4: Stateless agent route and contract 1.13 (phase 2, agent)

**Files:** Create `agent/app/models/paste.py`; Modify `agent/app/api/routes.py`, `contracts/openapi.yaml`; Test `agent/tests/test_paste_route.py`.

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `POST /v1/paste/visa` (HMAC): request `PasteVisaRequest(residence: str, destination: str, source_url: str, text: str)` (`text` max_length 20000), response `PasteVisaResult(status: Literal["OK","REJECTED"], reason: str | None, channel: str | None, providers: list[str], quote: str | None, source_host: str | None, residence_matched: bool, comparison: str | None)`.

- [ ] **Step 1: Write failing tests**: a valid signed request returns `OK` with the VFS channel; an unsigned request is 401; a text over 20,000 characters is 422; a non-official host returns `REJECTED`; after a call the channel cache and the KB object are unchanged (compare snapshots); `caplog` contains none of a unique marker placed in the pasted text.
- [ ] **Step 2: Run**; Expected: FAIL.
- [ ] **Step 3: Implement** the models, route and openapi 1.13 entries (additive; bump `contract_version` description). The route builds no links and writes nothing.
- [ ] **Step 4: Run** the new tests, `make lint`, and the full agent suite; Expected: PASS, clean.
- [ ] **Step 5: Commit** `feat: stateless paste route, contract 1.13`

### Task 5: Web form and result card (phase 2, web)

**Files:** Modify `AgentServiceClient.java`; Create Java records `PasteVisaRequest`, `PasteVisaResult` in the contract package and `controller/PlanPasteController.java`; Modify `templates/plan/visa.html`; Test: `PlanPasteControllerTest`, `VisaTemplateTest` additions, `AgentServiceClientTest` addition.

**Interfaces:**
- Consumes: Task 4 route; `PlanLoader.load(OwnedJob)`; the visa pairs of the loaded `PlanResult`.
- Produces: `AgentServiceClient.pasteVisa(PasteVisaRequest): PasteVisaResult` (signed like the other calls); `POST /plans/{id}/paste/visa` with fields `residence`, `destination`, `sourceUrl`, `text`.

- [ ] **Step 1: Write failing tests**: POST without CSRF is 403; a pair not in the loaded plan is 400; text over 20,000 characters is 400 before any agent call; a valid post renders the visa tab with the card "From your paste, not verified", the source host beside the quote and the line "we cannot check that this text comes from that page"; no `href` in the card comes from the pasted text; the existing rate limit applies to the route (add the path to `RateLimitFilterTest` if it is path-scoped).
- [ ] **Step 2: Run** `make test-java`; Expected: FAIL.
- [ ] **Step 3: Implement** the client method, records, controller (validate pair from `PlanLoader`, cap, call, re-render the visa view with the result as a model attribute) and the form per visa pair next to its start link. Escape all output; show the quote as text.
- [ ] **Step 4: Run** the new tests and the full Java suite; Expected: PASS.
- [ ] **Step 5: Commit** `feat: paste what the official page says (visa tab)`

### Task 6: Close out

**Files:** Modify `docs/STATUS.md`, `README.md`, `CLAUDE.md`, memory note.

- [ ] **Step 1:** Run the full Python and Java suites and `make check-visa-kb`; record the counts.
- [ ] **Step 2:** Update the three docs with what shipped (phases 1 and 2), what stays pending (phase 3, flights), and that the stack was or was not rebuilt.
- [ ] **Step 3: Commit** `docs: record human-pasted sources, visa phases`
