# Portfolio Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an offline, deterministic eval with a README results table, restructure the README, move process documents to `docs/process/`, and produce a dependency and secrets audit, with no app behaviour change.

**Architecture:** A new `agent/eval/` package drives the real hybrid pipeline in-process with stubbed network layers (same pattern as `agent/tests/test_plan_snapshot_cycle4.py`: `Services(...)`, `JobStore`, `orchestrator_class()`), scores `PlanResult` against hand-written expectations, and renders a Markdown table. Real-model LLM outputs are recorded once and replayed. Docs work and the audit are separate, mostly mechanical tasks.

**Tech Stack:** Python 3.12, pytest, httpx MockTransport, PyYAML, Docker via Makefile; Trivy, OSV-Scanner, gitleaks, pip-audit in containers.

**Spec:** `docs/superpowers/specs/2026-12-26-portfolio-readiness-design.md`

## Global Constraints

- Branch `portfolio-readiness`; never merge to `main`, never push.
- No change to `web/src/main`, `agent/app` behaviour, `contracts/`, CSP, SSRF guard, allowlists, HMAC. If a fix seems to need that, stop and ask.
- Eval never calls Google Places, never touches the Places counter file, never reaches a live site by default. Offline runs use `--network none`.
- Expectations come from person-confirmed data only (`checked_by: person`: `req.lb.schengen`, `req.eg.schengen`, `req.us.schengen`, `centre.eg.nl`, `centre.lb.nl`, `centre.lb.de`, `centre.lb.fr`); anything else is tagged `basis: unconfirmed` and reported separately.
- Expected values are written by hand in YAML from the official rule, never computed by calling the code under test.
- Apply only patch/minor dependency upgrades that keep all suites green; majors go on a list.
- Commit messages end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`. One logical change per commit.
- Daily spend cap 25 USD (baseline 642.79 on 2026-12-26; stop at 667.79). Check `get_usage` before and after any subagent or long run.
- Run tests with `make test-py AGENT_TEST_IMAGE=travelagent-agent:portfolio` (own tag).

## Review Focus

- Traveller with two nationalities (one visa-free, one not): the eval must score per traveller, not per brief.
- Passport expiring inside the validity window: expected warning present, not just no crash.
- Recorded LLM fixture stale after a prompt change: replay must fail loudly (named brief and call), never silently fall back and inflate the score.
- Metric with an empty denominator (a run with no AI text): report "n/a", never divide by zero or print 100%.
- Eval accidentally using the network: a socket-refusing guard test must fail the run.
- Docs move: any remaining reference to an old path fails the link checker.

---

### Task 1: Move process documents

**Files:** Move: `CYCLE_REVIEW_*.md` (7), `PLAN_AMENDMENT_*.md` (19) to `docs/process/` with `git mv`.

**Interfaces:** Produces: all 26 files under `docs/process/`; nothing else moved (`PLAN.md`, `CLAUDE.md`, `CLAUDE_CODE_HANDOFF.md`, `SECURITY.md`, `README.md` stay).

- [ ] **Step 1:** Baseline: `make test-py AGENT_TEST_IMAGE=travelagent-agent:portfolio` and `make test-java`; record counts in the scratchpad.
- [ ] **Step 2:** `mkdir -p docs/process && git mv` the 26 files; `git status` shows 26 renames, 0 deletes.
- [ ] **Step 3:** Commit `chore: move cycle reviews and plan amendments to docs/process`.

### Task 2: Fix references and add a link checker

**Files:** Create: `scripts/check_links.py`, `agent/tests/test_repo_links.py`. Modify: every file from `grep -rIlE "CYCLE_REVIEW_|PLAN_AMENDMENT_"` outside the two pinned data files (`agent/app/data/visa_kb.yaml`, `agent/app/data/diet_terms.yaml`), plus `.env.example`, `CLAUDE.md`, `README.md`, `SECURITY.md`, `docs/STATUS.md`, Python docstrings, `web/src/main/resources/static/css/*.css`, `status.js`, three Java test comments, `agent/pyproject.toml`, `agent/lock-constraints.txt`, `scripts/*.py`, `docs/superpowers/plans/*.md`, the moved files themselves (cross-references).

**Interfaces:** Produces: `scripts/check_links.py` exposing `find_broken(root: Path) -> list[tuple[str, int, str]]` (file, line, target) for relative Markdown links and bare `PLAN_AMENDMENT_*.md` / `CYCLE_REVIEW_*.md` mentions that do not resolve to an existing file. Exit code 1 if any.

- [ ] **Step 1:** Write `test_repo_links.py::test_no_broken_process_references` asserting `find_broken(repo_root) == []`, and `test_detects_old_path` using a tmp tree with a root-level mention of `PLAN_AMENDMENT_X.md` that expects one hit.
- [ ] **Step 2:** Run it; expect FAIL listing the stale references.
- [ ] **Step 3:** Implement `find_broken`; resolve bare names against `docs/process/`. Comments that name a file without a path get `docs/process/` prefixed.
- [ ] **Step 4:** Edit all references except the two pinned data files. Skip `agent/app/data/*.yaml` here (Task 3).
- [ ] **Step 5:** Run `test_repo_links.py`; the only failures left are the two pinned files. Mark those two as an explicit, temporary allowlist in the test with a comment naming Task 3 (removed in Task 3).
- [ ] **Step 6:** `make test-py` and `make test-java` still pass (comment-only edits; Java snapshot tests read CSS, so a pass proves no break). Commit `docs: point references at docs/process`.

### Task 3: Pinned data-file comments and checksums (own commit)

**Files:** Modify: `agent/app/data/visa_kb.yaml`, `agent/app/data/diet_terms.yaml`, `agent/app/data/CHECKSUMS`; Modify: `agent/tests/test_repo_links.py` (remove the allowlist).

- [ ] **Step 1:** Edit only comment lines (starting `#` or trailing after `#`) in the two files to use `docs/process/` paths.
- [ ] **Step 2:** Verify comment-only: `git diff -U0 -- agent/app/data/visa_kb.yaml agent/app/data/diet_terms.yaml | grep '^[+-]' | grep -v '^[+-]\s*#' | grep -v '^+++\|^---'` prints nothing. If it prints anything, stop.
- [ ] **Step 3:** Regenerate only those two lines of `CHECKSUMS` with `shasum -a 256`; `git diff agent/app/data/CHECKSUMS` shows exactly two changed lines.
- [ ] **Step 4:** `make check-visa-kb` prints OK; `test_repo_links.py` passes without the allowlist; `make test-py` passes. Commit `chore(data): update comment paths in pinned visa and diet files, regenerate two checksums`.

### Task 4: Process README

**Files:** Create: `docs/process/README.md`.

- [ ] **Step 1:** Write a few paragraphs on the improvement loop (researcher with web access writes a reference plan; project produces its plan; reviewer compares and finds root causes; architect writes the amendment; engineer implements; both test suites, ruff and mypy run) and an index table: cycle, review file, amendment file, contract version (read from each file's heading, not guessed). Include the non-cycle amendments (FLIGHTS, LANGGRAPH, OSS, RESEARCH, UI, VISA).
- [ ] **Step 2:** `check_links.py` passes. Commit `docs: explain the improvement loop and index the cycles`.

### Task 5: Eval schema and loader

**Files:** Create: `agent/eval/__init__.py`, `agent/eval/schema.py`, `agent/eval/thresholds.yaml`, `agent/tests/test_eval_schema.py`.

**Interfaces:** Produces:
- `class Expected(BaseModel)`: `basis: Literal["confirmed","unconfirmed"]`; `per_traveler: dict[str, ExpectedTraveler]` (`requirement: str`, `apply_by: date | None`, `documents: list[str]` of document ids from the KB); `cost_tier: str | None`; `lean_expected: bool | None`; `must_say: list[str]` (warning or label codes that must appear, for honesty cases); `labels: dict[str, str]` (figure id to expected origin: `OFFICIAL|ESTIMATED|DRAFTED|AI_WRITTEN`).
- `class Brief(BaseModel)`: `id: str`, `title: str`, `request: dict` (a `PlanRequest` payload), `expected: Expected`, `notes: str`.
- `load_briefs(dir: Path) -> list[Brief]` (sorted by id; raises on duplicate id or invalid request).
- `load_thresholds(path: Path) -> dict[str, float]`.

- [ ] **Step 1:** Tests: `test_load_briefs_rejects_duplicate_ids`, `test_request_validates_as_planrequest`, `test_unconfirmed_brief_may_not_claim_confirmed_basis_for_unconfirmed_row` (the loader cross-checks `basis: confirmed` against the confirmed-row list in Global Constraints and raises otherwise).
- [ ] **Step 2:** Run, expect FAIL. Step 3: implement. Step 4: run, expect PASS. Step 5: commit `feat(eval): brief schema and loader`.

### Task 6: Offline harness

**Files:** Create: `agent/eval/harness.py`, `agent/tests/test_eval_harness.py`.

**Interfaces:** Consumes: `Brief`. Produces: `async def run_brief(brief: Brief, *, llm: LlmLike) -> RunRecord` where `RunRecord` has `result: PlanResult`, `provenance_urls: set[str]`, `dropped_urls: int`, `seconds: float`, `llm_calls: list[dict]` (task, ok flag, fallback code). Also `class NoNetwork` socket guard context manager raising on any connect.

Approach: copy the construction in `tests/test_plan_snapshot_cycle4.py::run4` (Settings from `conftest.settings` shape, `JobStore`, `ResultCache`, `FxService` against an httpx `MockTransport`, `orchestrator_class()` from `tests/conftest.py`). Stub SearXNG, fetch, FX, OSM and Places with recorded JSON under `agent/eval/fixtures/net/` (copy the needed fixtures from `agent/tests/fixtures/`; Places fixtures only through the existing `PLACES_ENABLED=false` default; assert it stays false). Freeze time with `time_machine` at 2026-11-30 like `conftest.frozen_time`. Count dropped URLs from the existing provenance drop log line, not by editing app code.

- [ ] **Step 1:** Tests: `test_run_brief_returns_result_offline` (run the Beirut to Berlin request from `contracts/examples/plan-request.json` with a scripted LLM; assert `result.visa is not None`), `test_network_guard_raises` (open a socket inside `NoNetwork`, expect error), `test_places_never_enabled` (settings used by the harness have `places_enabled is False`).
- [ ] **Step 2:** Run, FAIL. Step 3: implement. Step 4: PASS. Step 5: commit `feat(eval): offline harness running the hybrid pipeline`.

### Task 7: Briefs and expectations

**Files:** Create: 25 files `agent/eval/briefs/b01_*.yaml` to `b25_*.yaml`; Test: `agent/tests/test_eval_briefs.py`.

Required coverage (one line each, with `basis`):
- confirmed: LB to Schengen (FR, DE, NL) visa required; EG to NL and GR visa required; US to Schengen visa-free; mixed party EG+US (per-traveller); LB resident with EU passport (free movement).
- budget: under budget, over budget (lean version expected), exactly at the cut-off ratio.
- diets: vegetarian, vegan, other diet text; fixed vs flexible dates; arranged accommodation.
- edge: passport expiring within 6 months of return; no origin airport; destination country with no curated row (UNKNOWN expected, must_say `ENTRY_UNKNOWN`-type warning, read the real code names from `agent/app/orchestration/postprocess.py`); unsupported route; empty optional fields; two nationalities on one traveller.
- Remaining briefs fill other nationality/destination pairs as `basis: unconfirmed`.

Expected deadlines and document ids are written by hand from `agent/app/data/visa_kb.yaml` and the rule in `agent/app/services/visa_deadlines.py` (read the rule, compute on paper, write the literal date).

- [ ] **Step 1:** Test `test_briefs_load_and_cover_axes` asserting: 20 to 30 briefs; all confirmed rows appear; at least one brief per axis above (tag each brief with `axes: [...]` in YAML); every `apply_by` is a literal date.
- [ ] **Step 2:** Run, FAIL. Step 3: write the briefs. Step 4: PASS. Step 5: commit `feat(eval): 25 labeled trip briefs`.

### Task 8: Deterministic metrics

**Files:** Create: `agent/eval/metrics.py`, `agent/tests/test_eval_metrics.py`.

**Interfaces:** Consumes: `Brief`, `RunRecord`. Produces: `@dataclass class Score: num: int; den: int; @property pct -> float | None` (None when `den == 0`), and functions each returning `dict[str, Score]` split by basis (`confirmed`, `unconfirmed`):
- `score_visa(brief, rec) -> dict[str, Score]` keys `entry_rule`, `deadline`, `documents` (per traveller; document score = expected ids all present and no extra REQUIRED id).
- `score_labels(brief, rec) -> Score`: each expected figure's server label (`FactOrigin`, `ContentOrigin`, `ai_generated`) maps to the expected origin class.
- `score_provenance(brief, rec) -> tuple[Score, int]`: every URL in the result is in `provenance_urls`; second value is `rec.dropped_urls`.
- `score_honesty(brief, rec) -> Score`: every `must_say` code is among warnings or labels.
- `score_budget(brief, rec) -> Score`: `cost_tier` and lean presence.

- [ ] **Step 1:** Tests with hand-built `PlanResult` fixtures (load `contracts/examples/plan-result.json`): `test_visa_entry_rule_match`, `test_visa_entry_rule_mismatch_scores_zero`, `test_provenance_flags_unknown_url`, `test_empty_denominator_is_none_not_100`, `test_two_nationality_traveller_scored_per_traveller`.
- [ ] **Step 2:** FAIL. Step 3: implement. Step 4: PASS. Step 5: commit `feat(eval): deterministic metrics`.

### Task 9: LLM record and replay, AI-text metrics

**Files:** Create: `agent/eval/llm_replay.py`, `agent/eval/record.py`, `agent/eval/fixtures/llm/` (recorded JSON), `agent/tests/test_eval_replay.py`.

**Interfaces:** Produces: `class ReplayLLM` implementing the same interface the orchestrator expects (read `agent/app/llm/client.py` and the `ScriptedLLM` in `tests/`), keyed by `(brief_id, call_index, task)`; raises `ReplayMismatch(brief_id, call_index, expected_task, got_task)` on any difference or on an unrecorded call. `class RecordingLLM` wraps the real client and writes `fixtures/llm/<brief_id>.json` (task, request hash, raw text, seconds). `score_ai_text(rec) -> dict[str, Score]` keys `validator_pass`, `correct_fallback`: from `rec.llm_calls`, a call passes when its output survived the validator; a failed validation must end in the rule-based fallback text (check the `ai_fallback` log line and the section's `ai_generated is False`).

- [ ] **Step 1:** Tests: `test_replay_mismatch_raises_loudly`, `test_replay_unrecorded_call_raises`, `test_score_ai_text_counts_fallbacks`.
- [ ] **Step 2:** FAIL. Step 3: implement. Step 4: PASS.
- [ ] **Step 5 (needs the user):** ask the user to start the stack (`make up`), then run `record.py` for the briefs through `docker compose exec agent`; each plan takes about 10 minutes on CPU, so record a subset of 6 briefs (3 confirmed, 3 other) and say so in the results. Briefs without a recording report AI metrics as "not recorded".
- [ ] **Step 6:** Commit `feat(eval): record and replay real model outputs`.

### Task 10: Runner, report and make targets

**Files:** Create: `agent/eval/run.py`, `agent/eval/report.py`, `agent/tests/test_eval_report.py`. Modify: `Makefile` (`eval`, `eval-ci`, `eval-live` targets, `.PHONY`), `docs/EVAL_RESULTS.md` (generated).

**Interfaces:** `python -m eval.run --out docs/EVAL_RESULTS.md --commit <sha> --date <iso> --model <tag> [--ci] [--live]`. `render_markdown(scores, meta) -> str` includes: metric rows with `num/den` and percent, a separate "unconfirmed data" table, latency (labelled "recorded, N plans"), meta header. `--ci` runs only visa, labels, provenance, honesty, budget and exits 1 if any value is below `thresholds.yaml`. `--live` is refused unless `EVAL_LIVE=1`, and uses the existing fetchers with their robots and pacing.
Make: `eval` mounts the repo read-only and `docs/` read-write, `--network none`, passes `$(git rev-parse --short HEAD)` and `$(date +%F)` as args.

- [ ] **Step 1:** Tests: `test_render_markdown_has_all_metric_rows`, `test_ci_mode_exits_nonzero_below_threshold`, `test_live_requires_env_flag`.
- [ ] **Step 2:** FAIL. Step 3: implement. Step 4: PASS.
- [ ] **Step 5:** `make eval AGENT_TEST_IMAGE=travelagent-agent:portfolio`; expected: table printed, `docs/EVAL_RESULTS.md` written. Run it twice; `diff` of the two outputs (apart from date) is empty, proving determinism.
- [ ] **Step 6:** Commit `feat(eval): make eval, report and CI mode`.

### Task 11: CI job

**Files:** Modify: `.github/workflows/ci.yml`.

- [ ] **Step 1:** Add job `eval` (same pinned checkout action) running `make eval-ci`. Comment in the file: AI-text and latency metrics are excluded because they depend on a model; they are reported by `make eval` only.
- [ ] **Step 2:** Locally break one expectation in a brief copy, confirm `make eval-ci` exits 1, revert. Commit `ci: run deterministic eval and fail on regression`.

### Task 12: README restructure

**Files:** Modify: `README.md`. Create: `docs/MODELS.md`, `docs/CONFIGURATION.md`, `docs/HITL_AND_FLIGHT_SCAN.md`, `docs/ORCHESTRATOR.md`; extend `docs/STATUS.md`.

- [ ] **Step 1:** Move text verbatim first, then tighten: model ladder, probe, hardware to `MODELS.md`; configuration table, Amadeus and Places setup to `CONFIGURATION.md`; HITL, flight scan, fares, hubs, nearby dates, replan, Duffel to `HITL_AND_FLIGHT_SCAN.md`; orchestrator and per-task routing to `ORCHESTRATOR.md`; "Current status" paragraphs to `STATUS.md`.
- [ ] **Step 2:** New README order: description + disclaimer; problem (2 to 3 sentences); results table pasted from `docs/EVAL_RESULTS.md`; existing four screenshots; architecture diagram and per-service lines; safety and privacy key points linking `SECURITY.md`; quick start; limitations (refresh: LangGraph is merged on `main` with `ORCHESTRATOR=classic` default, update test counts from the final run, replace "How it was evaluated" with a pointer to `docs/process/README.md`; the "not yet done" dependency-audit item is updated in Task 15).
- [ ] **Step 3:** Verify nothing lost: for each removed README heading, `grep` its distinctive sentences in the new docs; `scripts/check_links.py` passes. Commit per moved doc plus one `docs: restructure README`.

### Task 13: Security scans

**Files:** Create: `docs/SECURITY_AUDIT.md` (draft).

- [ ] **Step 1:** Run in containers (pull images with pinned tags; note each tag in the report): `ghcr.io/google/osv-scanner` on `web/pom.xml`; `aquasec/trivy fs` on `agent/requirements.txt` and `web/`; `pip-audit` via `make audit-py`; Dependency-Check via `make audit` (record the NVD rate-limit outcome); `zricethezav/gitleaks detect` over full git history; `trivy image` on `python:3.12.8-slim-bookworm`, `maven:3.9.11-eclipse-temurin-21`, `eclipse-temurin:21.0.8_9-jre`, `ollama/ollama:0.9.6`, `searxng/searxng:2026.11.30-ac80ddb03`.
- [ ] **Step 2:** For each finding record severity, package, version, fixed version, and reachability (grep the import or call path; say "unknown" when not determined).
- [ ] **Step 3:** Pinning check: list every unpinned dependency, base image, GitHub Action and `latest` tag. Confirm `.env` is ignored (`git check-ignore -v .env`), not in history (`git log --all -- .env`), and `.env.example` has placeholders only.
- [ ] **Step 4:** Commit `docs: security audit findings`.

### Task 14: Safe upgrades

- [ ] **Step 1:** From the findings, select patch and minor fixes only. For Python, change `agent/pyproject.toml` and run `make lock` (keep the 14-day release floor in `lock-constraints.txt`). For Java, bump versions in `web/pom.xml`.
- [ ] **Step 2:** After each upgrade run `make test-py`, `make lint`, `make test-java`; keep it only if all pass, else revert and list it with the reason. Never edit a test or guard to pass.
- [ ] **Step 3:** One commit per upgrade group. Majors go to the audit's "needs your decision" list.

### Task 15: Finish the audit and README item

- [ ] **Step 1:** Complete `docs/SECURITY_AUDIT.md` (date, tool versions, findings table, applied upgrades, deferred majors, pinning report, secrets result). Update the README "not yet done" item to point at it.
- [ ] **Step 2:** Collect other security concerns noticed during the work, rated critical/high/medium/low, with `path:line`.
- [ ] **Step 3:** Commit `docs: complete audit and update README limitations`.

### Task 16: Decisions report and final verification

- [ ] **Step 1:** Licence summary (MIT, Apache-2.0, AGPL-3.0 against Apache-2.0 Qwen and the Llama Community License) written for the final message only; no `LICENSE` file added.
- [ ] **Step 2:** LangGraph: `git log main..langgraph` (12 commits) and `git diff --stat main langgraph`; summarise against the fact that `langgraph-on-main` is already an ancestor of `main`; recommend, do not merge.
- [ ] **Step 3:** Run `make test-py`, `make test-java`, `make lint`, `make check-visa-kb`, `make audit-py`, `make eval`; paste real counts.
- [ ] **Step 4:** Final summary: changes, eval numbers, audit findings by severity, other security concerns, the two decisions.

## Self-review notes

- Spec coverage: C is Tasks 1 to 4, A is 5 to 11, B is 12, D is 13 to 15, E is 16. CI gating is Task 11. Pinned-file checksums are Task 3.
- Types: `Brief`, `Expected`, `RunRecord`, `Score` are defined once (Tasks 5, 6, 8) and reused by name.
- Known risk: Task 9 step 5 needs the user to start the stack; if declined, AI metrics show "not recorded" and the README table says so.
