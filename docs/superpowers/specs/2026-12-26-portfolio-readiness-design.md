# Portfolio readiness: eval, README, cleanup, audit (design)

Date: 2026-12-26. Branch: `portfolio-readiness` (from `main`, never merged by this work).

## Intent

Make the quality of TravelAgent measurable and visible in 30 seconds for hiring managers (Forward Deployed Engineer roles),
without changing app behaviour and without weakening any security control.

## Non-goals and anti-goals

- No behaviour change in `web/` or `agent/app/`. No contract change.
- Never disable, skip or loosen a test, CSP rule, SSRF guard, allowlist or checksum check to make something pass. If a fix seems to need that, stop and ask.
- The eval never calls Google Places, never spends the Places quota and never reaches a live official site by default.
- Do not merge to `main`. Do not push. Do not act on the licence or LangGraph decisions.

## Decisions taken (user approved the plan, 2026-12-26)

1. AI-text metrics and latency: run the real default model once (qwen3:4b-instruct on Ollama), record its outputs as fixtures, and replay them offline through the real validators. Latency is the recorded figure, labelled "recorded". The stack must be started by the user for the recording run.
2. Pinned data files (`visa_kb.yaml`, `diet_terms.yaml`) mention `PLAN_AMENDMENT_*` in comments: update the comments and regenerate `agent/app/data/CHECKSUMS` in a separate commit whose diff is comments only.
3. No NVD API key: Java scan uses OSV-Scanner and Trivy; OWASP Dependency-Check is attempted and its limits are stated. No key goes in the repo or CI.
4. Scanner images and vulnerability databases may be pulled (Trivy, gitleaks, OSV-Scanner, Dependency-Check). Nothing is pushed.

## Approaches considered

- Eval inside pytest only: simple, but yields no table or doc. Rejected.
- Eval as a separate package `agent/eval/` driving the real hybrid pipeline in-process with the stubbed web/fetch/FX/OSM/Places layers the snapshot tests already use: picked. Same code path as production, deterministic, reuses proven fixtures.
- Live-only metrics: rejected for CI; kept as opt-in `make eval-live` using the existing fetchers (robots.txt, pacing, caps).

## Findings from exploration that shape the work

- `langgraph-on-main` (572ea90) is already an ancestor of `main`; the README and CLAUDE.md say "not merged", which is stale. The older `langgraph` branch is 12 commits ahead and not merged.
- No `LICENSE` file exists.
- Moving the 7 `CYCLE_REVIEW_*.md` and 19 `PLAN_AMENDMENT_*.md` files touches about 60 files (docstrings, CSS and Java comments, `pyproject.toml`, `lock-constraints.txt`, tests, `.env.example`, CLAUDE.md). Two of them are SHA-256 pinned data files.
- Java audit profile exists in `web/pom.xml` (Dependency-Check 10.0.4, off by default).

## Work, in order

### C. Cleanup
`git mv` the 26 files to `docs/process/`; fix every reference; a link-check script greps the repo; add `docs/process/README.md` (loop description and cycle index). Pinned-file comment edits and CHECKSUMS regeneration in their own commit.

### A. Eval (`agent/eval/`)
- 25 briefs in `eval/briefs/*.yaml`, each with an `expected` block and `basis: confirmed|unconfirmed`. Confirmed rows only: `req.lb.schengen`, `req.eg.schengen`, `req.us.schengen` and the four person-confirmed centres. All other expectations are scored in a separate "unconfirmed" column.
- Coverage: nationality/destination pairs, over and under budget (lean version), diets, flexible and fixed dates, passport expiring near travel, missing data, unsupported routes.
- Metrics: visa facts (entry rule, deadlines, document list), label correctness, link provenance (target 100%, dropped-URL count), honesty cases, AI-text validator pass rate and correct fallback rate (from recorded outputs), latency (recorded).
- `make eval` runs in Docker, prints a table, writes `docs/EVAL_RESULTS.md` (date, model tag, commit). `make eval-live` is opt-in.
- CI: new job for the deterministic metrics (visa facts, labels, provenance) that fails on regression. AI-text and latency metrics stay out of CI because they depend on the model.

### B. README
Order: description and disclaimer, problem, results table, screenshots, architecture, safety summary, quick start, limitations. Detail moves to `docs/MODELS.md`, `docs/CONFIGURATION.md`, `docs/HITL_AND_FLIGHT_SCAN.md`, `docs/ORCHESTRATOR.md` and `docs/STATUS.md`. Nothing deleted; stale claims corrected.

### D. Audit (`docs/SECURITY_AUDIT.md`)
OSV-Scanner, Trivy (dependency files, built images, base images), pip-audit on `agent/requirements.txt`, Dependency-Check attempt, gitleaks over full history, pinning review, `.env` checks. Each finding: severity, package and version, reachability, fixed version. Apply only patch/minor upgrades that pass all suites; list majors for the user.

### E. Decisions to report, not act on
Licence (MIT vs Apache-2.0 vs AGPL-3.0) and LangGraph (already merged on `main`; compare the unmerged `langgraph` branch).

## Finish
Run the full Python and Java suites, ruff, mypy and `make eval`; report real numbers, audit findings by severity, other security concerns, and the two decisions.

## Left to the builder
Exact brief set, fixture recording mechanics, README wording, and scanner choice details, within the constraints above.
