# PLAN amendment A13: cycle 7 (LangGraph work on top of main, then "ask only what is missing")

**Precedence:** this overrides `PLAN.md`, A1 to A12 and A3 (`PLAN_AMENDMENT_LANGGRAPH.md`) where they conflict. Part 1 replaces A3.9 tasks T33 to T38 *as implemented on the `langgraph` branch* with a port onto `main`; A3.1 to A3.8 and A3.10 still stand. Part 2 amends A3.1 "Non-goals" (human-in-the-loop) and A3.6 only as written in A13.P2.4.

**Hard rules from `CLAUDE.md` / `SECURITY.md` (unchanged):** the HMAC between web and agent; the SSRF guard (`services/netguard.py`, `tools/web.py`); the official-domain allowlist for visa fetches; URL provenance and output sanitisation in web; no PII in logs, prompts or graph state; no passport numbers; secrets from env only; only `web` is published, on 127.0.0.1; `contracts/` is the single source of truth (contract, Pydantic models and Java records change together, then both suites run); `JOB_TIMEOUT_SECONDS=900`; A2.2.2 status semantics; no model download without approval.

**Fetch sources:** no new host, no new query, no new fetch in either part. Part 2 reads only the request, bundled static data (visa KB, cost levels, official domains) and the already-cached FX rate.

**Scope binding:** Part 1 (A13.P1) first and alone: it must be merged (or at least green on its branch) before any Part 2 task starts. Part 2 (A13.P2) is behind a flag that defaults to off. Everything else is in A13.L (later) or A13.ASK (needs the user).

**A14 note (2026-12-04):** contract 1.9 is now taken by A14 (`PLAN_AMENDMENT_CYCLE8.md`: `dates.skip_dates`, `accommodation.arranged`). Part 2 therefore becomes **contract 1.10**, and its `gap_facts` must reuse `budget_tier.mid_daily_ground_usd` (hotel share only when ACCOMMODATION is covered and the stay is not arranged).

**Contract:** Part 1: **no contract change** (stays 1.8). Part 2: **contract 1.9, additive only** (A13.P2.5).

**Git rule for this whole plan:** never rewrite pushed history (no `rebase` of `langgraph`, no `push --force`, no `reset` of `main`/`langgraph`/`origin/*`). Never switch branches in the main working tree `/Users/michelwakim/Downloads/TravelAgent` (it stays on `main`). All Part 1 work happens in a new worktree.

---

## A13.0 Facts this plan relies on (checked 2026-12-03 with `git log`, `git diff --stat`, `git show <ref>:<path>`)

### Branch topology (corrects the brief)
1. `main` = `e412274`. `langgraph` = `origin/langgraph` = `5dff297`, checked out in the worktree `.claude/worktrees/agent-ac3a4beb8798c1cd2`.
2. **The merge base is `d23f69d`** ("Bump fastapi to 0.133.1 …"), **not `79f1549`**. `git log langgraph..main` lists **8** commits the branch lacks: `06671e8` (visa foundations, contract 1.3), `16918dc` (visa tab), `ff92525` (checklist engine, live-check hybrid, VISA_EXPLAIN), `9f3b84b` (UI redesign), `cd8aa01`, `79f1549`, `077c25f` (cycles 1 to 6, A7 to A12, contracts 1.4 to 1.8), `e412274` (README, CI, docs).
3. `git log d23f69d..langgraph` lists **12** commits, not 5: `2c4a3b3` T30 (hash lock), `1f2a412` T31 (deps), `150b738` T32 (telemetry), `f785187` T33 (refactor), `3fcb7df` T34 (graph phase A), `b04a6b6` T35 (parity), `ba5ed12` T36 (gate), `0242b34` T37 (agentic), `bd6af50` T38 (tests), `de093ea` T39 (routing), `66ed81d` T40 (bench), `5dff297` T41 (docs).
4. Size: `d23f69d..langgraph` 46 files (+6092/-193); `d23f69d..main` 296 files (+64325/-1257).

### Files both sides changed (the overlap, `comm -12` of both `--name-only` lists), with numstat (langgraph | main)
| # | File | langgraph +/- | main +/- | Class |
|---|---|---|---|---|
| 1 | `.env.example` | 15/0 | 93/2 | C2 config |
| 2 | `CLAUDE.md` | 2/2 | 5/1 | C1 docs |
| 3 | `Makefile` | 22/8 | 25/2 | C2 config |
| 4 | `README.md` | 62/1 | 95/29 | C1 docs |
| 5 | `SECURITY.md` | 16/0 | 16/0 | C1 docs |
| 6 | `agent/app/agents/base.py` | 28/12 | 1/0 | C3 wiring |
| 7 | `agent/app/config.py` | 27/0 | 170/2 | C2 config |
| 8 | `agent/app/main.py` | 12/0 | 3/0 | C3 wiring |
| 9 | `agent/app/orchestration/enrich.py` | 211/70 | 1016/31 | **C4 core** |
| 10 | `agent/app/orchestration/orchestrator.py` | 53/30 | 75/11 | **C4 core** |
| 11 | `agent/app/orchestration/synthesizer.py` | 12/9 | 200/24 | C4 core (small) |
| 12 | `agent/tests/conftest.py` | 23/0 | 56/0 | C5 tests |
| 13 | `agent/tests/test_enrich_tabs.py` | 5/5 | 17/12 | C5 tests |
| 14 | `agent/tests/test_logging_redaction.py` | 35/0 | 16/0 | C5 tests |
| 15 | `agent/tests/test_orchestrator_hybrid.py` | 12/12 | 20/6 | C5 tests |
| 16 | `docker-compose.yml` | 11/0 | 85/1 | C2 config |

Files only the branch changed (no textual conflict, but semantic checks in A13.P1.3): `PLAN_AMENDMENT_LANGGRAPH.md`, `agent/Dockerfile`, `agent/pyproject.toml`, `agent/requirements.txt`, `agent/lock-constraints.txt`, `agent/app/agents/runtime.py`, `agent/app/llm/client.py`, `agent/app/llm/routing.py`, `agent/app/logging_setup.py`, `agent/app/telemetry_guard.py`, `agent/app/orchestration/deadline.py`, `agent/app/orchestration/planner.py`, `agent/app/orchestration/graph/{__init__,build,context,nodes,orchestrator,state}.py`, `scripts/bench_tasks.py`, `scripts/pull-models.sh`, tests `test_bench_tasks.py`, `test_enrich_router.py`, `test_graph_parity.py`, `test_graph_runtime.py`, `test_graph_state_pii.py`, `test_graph_structure.py`, `test_licences.py`, `test_model_routing.py`, `test_no_telemetry.py`, `snapshots/plan_graph.mmd`. `main` changed neither `pyproject.toml` nor `requirements.txt` nor the `Dockerfile`, so the T30/T31 lock still describes main's dependencies.

### What main's orchestration looks like now (the graph must reproduce it)
5. `Orchestrator._run_deterministic_first` (main, `orchestrator.py:148-219`): the `DeadlineScheduler` is created **before** the brief and shared with `ctx.entry_llm = self._entry_llm(ctx, sched)` (hybrid only, A6.2); after `_budget` it calls `_visa_budget_info(job, budget)`; `Enricher(ctx, sched).run(...)` also gets `fx=self.svc.fx` and `refresh_budget=lambda: self._budget(job, req, quiet=True)`; afterwards `final_budget = enriched.budget or budget`, `_adopt_final_budget` when it differs, and `assemble(..., budget=final_budget)`. The agentic `run` also calls `_visa_budget_info` after `_budget`. `_run_deterministic_specialist` for VISA uses `build_visa_hybrid_with_warnings(..., entry_llm=ctx.entry_llm, cache=self.svc.cache)` and returns `SpecialistResult(..., warnings=warnings)`.
6. `Enricher.run` (main, `enrich.py:272-475`) is one method with: a **pre stage** (`_find_nearby`, `_seasonal`, run even when the LLM is off), a **loop** over `settings.enrich_steps` whose gate has eleven ordered rules (unknown; MENU_READ/REVIEW_SUMMARY = one dining-depth stage `_veg_osm` + `_dining_deep` + `_order_dining`, only once, not after unreachable/unreliable; tab not requested; unreachable; FLIGHTS_SUMMARY without text; VISA_EXPLAIN without docs; VISA_EXPLAIN when unreliable; LEAN_TEXT without lean plan or when unreliable; tab when unreliable; past cutoff; run), the outcome table **valid / invalid / rejected / skipped** (A10.3: rejected neither increments nor resets the streak) with A12.6 `_note_fallback` calls on every branch, and a **post stage** (NOT_RUN back-fill, one `ai_fallback` log line per step, `_veg_osm` again (no-op if done), `_order_dining`, `_place_meals` (LLM mode only), `_l0_nearby`, `_finalize_itinerary`, `res.budget = self._budget`, `_finalize_overview`, then all warnings). Default `LLM_ENRICH_STEPS` is `ITINERARY,VISA_EXPLAIN,DINING,FLIGHTS_SUMMARY,HOTELS,SYNTH,MENU_READ,REVIEW_SUMMARY`.
7. `Enricher.__init__` (main, `enrich.py:229-259`) holds about 30 job-scoped fields (`_budget`, `_refresh`, `_nearby`, `_seasonal_found`, `_place_spent`, `_osm_down`, `_moved`, `_invalid_reason`, …). `_synth` reads `self._budget` (the refreshed budget), not the first one. `_tab`, `_itinerary_chunked` and `_finalize_itinerary`/`_l0_nearby` call `_refresh_budget`.
8. LLM call sites on main: `Enricher._call` (`enrich.py:478-514`, every enrichment step including chunked itinerary, MENU_READ, REVIEW_SUMMARY, VISA_EXPLAIN, LEAN_TEXT), `Orchestrator._entry_llm` (`orchestrator.py:221-240`, `llm_model_specialist`, calls `sched.decide(tokens, 120)` with two arguments), `BaseSpecialist` (`agents/base.py:192`), `PlannerAgent` (`planner.py:99`), `SynthesizerAgent` (`synthesizer.py:491`), the agentic cache key (`orchestrator.py:374`).

### What the branch built (to be kept)
9. T33: `Enricher.begin/route/run_step/finalize_warnings` + pure `next_enrich_step(state, past_cutoff, *, enabled_tabs, has_flights_text) -> GateDecision` + `EnrichRun` (run-scoped objects) + `apply_decision`; orchestrator helpers `_det_brief`, `_selected`, `_use_llm`, `_overview_rule`, `_synth_status_start`, `_assemble_hybrid`, `_scheduler`.
10. Graph: `GraphOrchestrator(Orchestrator)` (only `run` differs), `GraphContext`/`RunHolder` in the LangGraph runtime context, control-only `PlanGraphState` (`STATE_KEYS` allowlist), `Send` fan-out in `SPECIALISTS` order, deferred `budget` join, `enrich_gate` router node, `timed()` wrapper with `graph_node` log lines, `RECURSION_LIMIT = 40`, `compile()` without checkpointer.
11. `test_graph_parity.py` (499 lines, 30 scenarios x 8 comparison points through the real `JobRunner`) filters a bogus Norway member (lines 53-57). **On main `visa_hints.yaml:2` already quotes `"NO"`**, so that filter must be removed in the port.
12. T39 `Enricher._call` resolves `router.primary(step)` and `router.call(step, attempt)`; `llm/routing.TASKS` lists only `PLANNER, SPECIALIST_*, SYNTH_AGENTIC, SYNTH, FLIGHTS_SUMMARY, ITINERARY, DINING, HOTELS`. Main's new steps (`VISA_EXPLAIN`, `MENU_READ`, `REVIEW_SUMMARY`, `LEAN_TEXT`) and the entry fallback are not in it.

### Runtime facts for Part 2
13. `JobRunner._run` (`jobs/runner.py`) holds the concurrency semaphore and `asyncio.wait_for(orchestrator.run(job), 900)` around one call. `JobStore` is in memory; `job_ttl_seconds=7200`; `_scrub` drops request, sections and brief when a job finishes; `active_count` counts QUEUED and RUNNING only.
14. All `/v1` routes carry `Depends(verify_hmac)` (`api/routes.py:20`); the canonical string is method, path+query, timestamp, nonce, sha256(body) (`security.py:18`). Shared vectors: `contracts/test-vectors/hmac.json`, read by `HmacSignerTest` (iterates all vectors).
15. Web: `PlanStatusController.JOB_STATUSES` maps any unknown job status to `RUNNING` (old web + new agent degrades to a spinner). `AgentJson.lenient()` ignores unknown properties; `strict()` (tests) fails on them. CSP `script-src 'self'`, CSRF on (Thymeleaf `th:action`). `JobOwnershipRegistry.OwnedJob.refToName` keeps traveller names **in the web session only** (the agent only sees refs `t1..t9`).
16. Request facts: `Dates` FLEXIBLE has `window_start`, `window_end`, `length_days`, `flex_days`; `fallbacks.deterministic_brief` always starts on `window_start` (`fallbacks.py:97`). `Traveler.nationalities` 1 to 3; the visa engine uses "the most favourable known" nationality (`visa_checklist.py:1114`). `Residence.status` includes `OTHER`. `Budget.scope` is a radio defaulting to `TOTAL` in the wizard (`wizard.html:211-215`). `Dietary.tags` may be `[OTHER]` with empty `notes`.

---

# PART 1: bring the LangGraph work up to date with main (A13.P1)

## A13.P1.1 Method: new branch from `main`, cherry-pick the independent commits, port the orchestration commits, record ancestry

**Chosen method:**
1. `langgraph-on-main` is created from `main` (`e412274`) in a new worktree.
2. T30, T31, T32, T40 are **cherry-picked** with `git cherry-pick -x` (small conflicts, all in config/docs classes C1 to C3).
3. T33 to T38 are **ported**: re-implemented on main's code, using `git show 5dff297:<path>` as the reference, with the graph package files taken verbatim first (`git checkout 5dff297 -- agent/app/orchestration/graph tests/...` inside the new worktree; this copies files, it does not switch branches) and then adapted. T39 is cherry-picked and then extended. T41 is rewritten.
4. When everything is green: one **ancestry-only merge** `git merge -s ours --no-ff langgraph -m "Record langgraph T30-T41 as ported onto main (A13.P1)"`. `-s ours` keeps the tree of `langgraph-on-main` byte for byte and only records `5dff297` as a parent, so `git branch --merged` shows `langgraph` as merged and nobody later merges it a second time by mistake. (**[ASK] A13.ASK-2**; if declined, skip this step and mark `langgraph` as superseded in README.)

**Why not a plain `git merge langgraph` into a branch from main:** it would put the whole resolution into one merge commit. `enrich.py` is the problem: the branch restructured `Enricher.run` into four methods (+211/-70) while main grew the same loop by +1016 lines with seven new gate rules, a new outcome (`rejected`), fallback bookkeeping on every branch and pre/post stages (A13.0 fact 6). A textual 3-way merge of that region produces a hand-written hybrid that is green only by luck, and the result cannot be bisected (one commit holds 16 conflict resolutions plus behaviour changes). **Why not cherry-pick T33 to T38 as they are:** each of those commits would conflict on the same hunks again (T33, T36, T39 all touch `Enricher.run`/`_call`), and the intermediate states (graph phase A, then B) are throw-away work on main. **Why not rebase `langgraph`:** it is pushed (`origin/langgraph`) and checked out in another worktree; rebasing rewrites published history.

**What the chosen method gives:** every commit on `langgraph-on-main` is green (bisectable); the risky part (T33') is a refactor with **zero test edits**, so main's 1735 tests prove it; the graph code is copied, not re-typed; `langgraph` and `origin/langgraph` are untouched; the original hashes are cited in every commit message (`-x` or "Ported from <hash>").

## A13.P1.2 Conflict classes and how each is resolved

| Class | Files | Rule |
|---|---|---|
| **C1 docs** | `CLAUDE.md`, `README.md`, `SECURITY.md` | Keep **main's** text. Add the branch's sections (orchestrator flag, graph diagram as text, routing, bench, telemetry statement, supply-chain rows, licence exceptions) under main's headings. Status lines are rewritten in T12, not merged. `SECURITY.md`: both sides added 16 lines: keep both blocks, de-duplicate identical rows. |
| **C2 config** | `.env.example`, `docker-compose.yml`, `Makefile`, `agent/app/config.py` | **Union.** Main's defaults win for every key main changed (above all `LLM_ENRICH_STEPS=ITINERARY,VISA_EXPLAIN,DINING,FLIGHTS_SUMMARY,HOTELS,SYNTH,MENU_READ,REVIEW_SUMMARY` in all three places). Add the branch's keys (`ORCHESTRATOR`, `LLM_APPROVED_MODELS`, `LLM_TASK_MODELS`, `LLM_MODEL_SWAP_S`, the four literal `LANGSMITH_*`/`LANGCHAIN_*` = `"false"` compose lines, the telemetry comment). `Makefile`: keep main's targets (`check-visa-kb`, …) and add `AGENT_TEST_IMAGE`, `audit-py`, `bench-tasks`, `lock -c lock-constraints.txt`; every `travelagent-agent:test` becomes `$(AGENT_TEST_IMAGE)`, including in targets main added. `config.py`: add `orchestrator`, routing fields, `_model_routing` validator and the two properties next to main's fields; no main field moves. |
| **C3 wiring** | `agent/app/main.py`, `agent/app/agents/base.py` | **Union.** `main.py`: `assert_no_tracing(os.environ)` first in `create_app`; `ModelRouter` built in the lifespan and passed as `Services(router=…)`; lazy `GraphOrchestrator` import when `settings.orchestrator == "graph"`; keep main's 3 added lines. `base.py`: keep main's `AgentContext.entry_llm` field **and** the branch's `router` field; the branch's router call in `BaseSpecialist.run` replaces `model=s.llm_model_specialist`. |
| **C4 core** | `orchestration/orchestrator.py`, `orchestration/enrich.py`, `orchestration/synthesizer.py` | **Main's code is the behaviour; the branch's structure is re-applied by hand** (T33', A13.P1.3). Never take a branch hunk that deletes or reorders a main line inside `Enricher.run`. `synthesizer.py`: keep main's file and re-apply only the T39 hunk (`SynthesizerAgent` calls `self.ctx.router.call("SYNTH_AGENTIC", attempt)`). |
| **C5 tests** | `conftest.py`, `test_enrich_tabs.py`, `test_orchestrator_hybrid.py`, `test_logging_redaction.py` | **Main's assertions win** (they encode A8 to A12 behaviour). Then add the branch's mechanics: `conftest.py` appends `ORCHESTRATOR_UNDER_TEST`, `orchestrator_class()`, the `orchestrator_cls` fixture after main's additions; `make_env` returns `orchestrator_class()(svc)`; the branch's `orchestrator_cls` parameter is added to the same five `test_enrich_tabs` and four `test_orchestrator_hybrid` tests; `test_logging_redaction.py` keeps main's new test and appends the branch's two-orchestrator test, with the needle list extended by main's snapshot names (`"Berlin"`, `"Munich"`, `"Amsterdam"`, `"Kopps"`) only where the scenario plants them. |

Semantic (non-textual) conflicts to fix in the port:
- `deadline.py` (branch) gives `decide/estimate/observe` an optional `model` argument; main's `_entry_llm` calls `decide(tokens, 120)`: keep that call valid and pass `ctx.router.primary("ENTRY_EXTRACT")` (A13.P1.6).
- `logging_setup.ALLOWED_EXTRA` (branch adds `variables`, `node`, `outcome`, `model`): take the branch list; main did not touch the file.
- `test_graph_parity.py`: remove the Norway filter (fact 11); use `load_official_domains()` directly.

## A13.P1.3 T33' refactor on main's code (no behaviour change, no test edits)

Files: `orchestration/enrich.py`, `orchestration/orchestrator.py`, new `tests/test_enrich_router.py` (ported and extended).

### `enrich.py`
- **`EnrichRun`** (dataclass, run-scoped, lives only in memory and in the graph run context): `req, brief, sections, job_warnings, on_section, usd_per_unit, mode_allows_llm, res: EnrichResult, queue: list[str], flights, has_flights_text, has_visa_docs, enabled_tabs, invalid_streak: int = 0, deep_done: bool = False`, plus `control() -> dict` returning only `enrich_queue, llm_unreachable, model_unreliable, steps_skipped, tab_reasons, fallback, deep_done, has_lean_plan` (the last is read live: `self._budget is not None and self._budget.lean_plan is not None`, passed in by `Enricher.route`).
- **`GateDecision`**: `step: str | None, kind: Literal["llm", "deep", "done"], queue, steps_skipped, tab_reasons, fallback: dict[str, tuple[str, str]], deep_done: bool`.
- **`next_enrich_step(state, past_cutoff, *, enabled_tabs, has_flights_text, has_visa_docs) -> GateDecision`** (pure; inputs not modified). Pops the queue head and applies **main's eleven rules in main's order** (fact 6), each rule writing exactly what main writes:
  1. unknown step: log `enrich_step_unknown`, continue;
  2. `MENU_READ`/`REVIEW_SUMMARY`: if not `deep_done` and not unreachable and not unreliable → return `kind="deep"`, `deep_done=True`; else continue (nothing recorded);
  3. tab not in `enabled_tabs`: continue;
  4. unreachable: append to `steps_skipped`, note `(AI_UNAVAILABLE, UNREACHABLE)`, continue;
  5. `FLIGHTS_SUMMARY` and not `has_flights_text`: continue;
  6. `VISA_EXPLAIN` and not `has_visa_docs`: continue;
  7. `VISA_EXPLAIN` and unreliable: continue;
  8. `LEAN_TEXT` and (not `has_lean_plan` or unreliable): continue;
  9. tab and unreliable: `tab_reasons[step] = "MODEL_UNRELIABLE"`, note `(MODEL_UNRELIABLE, MODEL_UNRELIABLE)`, continue;
  10. `past_cutoff()`: log `llm_step_skipped reason=phase_cutoff`, append to `steps_skipped`, note `(NO_TIME, PHASE_CUTOFF)`, continue;
  11. return `kind="llm"`.
  "Note" means the first-record-wins rule of `_note_fallback` applied to the copied `fallback` dict, only for `FALLBACK_STEPS`.
- **`Enricher.prepare(run)`**: `_find_nearby` + `_seasonal` (moved verbatim from the head of `run`). Also sets `self._diets`, `self._fx`, `self._budget`, `self._refresh`, `res.budget` exactly as main's lines 291-295 (done in `begin`, before `prepare`).
- **`Enricher.begin(req, brief, sections, budget, overview, job_warnings, *, mode_allows_llm, on_section, usd_per_unit, fx, refresh_budget) -> EnrichRun`**: no I/O.
- **`Enricher.route(run) -> GateDecision`** and **`apply_decision(run, decision)`** (writes queue, `steps_skipped`, `tab_reasons`, `fallback`, `deep_done` back into `run`/`run.res`).
- **`Enricher.run_deep(run)`**: `_veg_osm` + `_dining_deep` + `_order_dining` (main's lines 317-319 verbatim).
- **`Enricher.run_step(run, step) -> str`**: the body of main's `try`/`except` and outcome table verbatim (lines 345-394), including every `_note_fallback`, the `rejected` rule and the `model_unreliable` log with its reason. Returns `valid | invalid | rejected | skipped | failed` (`failed` = a swallowed exception, used only for the graph node status).
- **`Enricher.finalize(run) -> EnrichResult`**: main's lines 396-475 verbatim (NOT_RUN back-fill, `ai_fallback` lines, `_veg_osm`, `_order_dining`, `_place_meals`, `_l0_nearby`, `_finalize_itinerary`, `res.budget`, `_finalize_overview`, all warnings).
- **`Enricher.run(...)`** keeps its exact signature and becomes: `run = begin(...)`; `await prepare(run)`; if `mode_allows_llm`: loop `d = route(run)`; `deep` → `await run_deep(run)`; `llm` → `await run_step(run, d.step)`; `done` → break; then `return await finalize(run)`.
- The step functions (`_tab`, `_itinerary_chunked`, `_synth`, `_visa_explain`, `_flights_summary`, `_lean_text`, `_verify_places`, …) are **not touched**.

### `orchestrator.py`
Re-create the branch helpers on main's flow, keeping main's order of side effects:
- `_scheduler(deadline)`; `_selected(req)`; `_use_llm()`; `_det_brief(job, req)`; `_overview_rule(job, req, brief, budget)`; `_synth_status_start(job, use_llm)`.
- `_start_hybrid(job, ctx) -> DeadlineScheduler`: `deadline = now + job_timeout_seconds`; `sched = _scheduler(deadline)`; `ctx.entry_llm = self._entry_llm(ctx, sched) if pipeline_mode == HYBRID else None`; returns `sched`. Called first in `_run_deterministic_first` (same place as today).
- `_budget_and_visa(job, req) -> BudgetSection | None`: `budget = await _budget(job, req)`; `_visa_budget_info(job, budget)`; used by both flows.
- `_enrich_kwargs(job, req, budget) -> dict`: `on_section`, `fx=self.svc.fx`, `refresh_budget=(lambda: self._budget(job, req, quiet=True)) if budget is not None else None`.
- `_assemble_hybrid(job, req, brief, budget, enriched) -> PlanResult`: main's lines 192-219: `final_budget = enriched.budget or budget`; `_adopt_final_budget` when different; deterministic filter of `AI_SUMMARY_UNAVAILABLE`; synthesizer status; `assemble(..., budget=final_budget, extra_warnings=enriched.warnings)`.

### Tests (`tests/test_enrich_router.py`, pure; port the branch's cases and add)
- `test_gate_order_matches_main_loop`: one queue with every rule hit once, asserts the sequence of decisions and the resulting `steps_skipped`, `tab_reasons`, `fallback`.
- `test_gate_deep_stage_once`: queue `MENU_READ, REVIEW_SUMMARY` → first `kind="deep"`, then `done`; with `llm_unreachable=True` → `done` and nothing recorded.
- `test_gate_visa_explain_needs_docs_and_reliable_model` (both rules), `test_gate_lean_text_needs_lean_plan`.
- `test_gate_fallback_first_record_wins`: a step already in `fallback` keeps its first code.
- `test_gate_does_not_mutate_input`: deep-copy the state before, compare after.
- **Acceptance:** `pytest -q` green with **no edit to any pre-existing test file** (`git diff --stat main -- agent/tests` lists only the new file); ruff + mypy clean.

## A13.P1.4 Graph nodes on main's pipeline (T34'+T36'+T37')

Take the branch's `graph/` package verbatim, then apply exactly these changes. The principle (unchanged from A3.2.1): **nodes only sequence; every job-scoped object lives in the `Enricher` instance and `RunHolder` in the run context; the data plane stays in `Job`.** All A6 to A12 state (`_budget`, `_seasonal_found`, `_place_spent`, `_osm_down`, `_moved`, `_invalid_reason`, …) therefore lives in `holder.enricher` and is shared by every node with no extra code.

### Node list (final, Part 1)
`start, brief_det, brief_llm, spec_visa, spec_flights, spec_hotels, spec_itinerary, spec_dining, spec_essentials, budget (defer), synth_llm, assemble_agentic, overview_rule, usd_rate, enrich_prepare, enrich_gate, enrich_itinerary, enrich_visa_explain, enrich_dining, enrich_flights_summary, enrich_hotels, enrich_synth, enrich_lean_text, enrich_dining_deep, enrich_finalize, assemble_hybrid, finish`.

### Edges (changes against the branch in bold)
```
START -> start --(mode)--> brief_det | brief_llm
brief_* --(Send fan-out, SPECIALISTS order)--> spec_* --> budget (deferred join)
budget --(agentic)--> synth_llm -> assemble_agentic -> finish
budget --(else)--> overview_rule --(use_llm and a requested tab step queued)--> usd_rate --> **enrich_prepare**
                  overview_rule --(else)--> **enrich_prepare**
**enrich_prepare --(use_llm)--> enrich_gate ; enrich_prepare --(else)--> enrich_finalize**
enrich_gate --(decision.kind == "llm")--> enrich_<step> --> enrich_gate
**enrich_gate --(decision.kind == "deep")--> enrich_dining_deep --> enrich_gate**
enrich_gate --(done)--> **enrich_finalize** --> assemble_hybrid --> finish --> END
```
`RECURSION_LIMIT` = **60** (about 14 fixed nodes plus at most 9 queued steps x 2 visits plus one deep visit; the test asserts a full default-steps run stays below it).

### Node-by-node mapping of the post-79f1549 behaviour
| Cycle | Behaviour | Where it runs in the graph (same function as classic) |
|---|---|---|
| A6 | Entry-type research LLM fallback with the shared scheduler | `start`: `holder.scheduler = orch._start_hybrid(job, ctx)` (hybrid) or `_scheduler(deadline)`; the closure is read in `spec_visa` |
| A6 | Official-page research, verbatim quote, visa warnings | `spec_visa` → `_run_deterministic_specialist(VisaAgent)` (`build_visa_hybrid_with_warnings`, `SpecialistResult.warnings`) |
| A6 | Place verification (Nominatim/Overpass/own site), NOT_FOUND kept | inside `enrich_itinerary/dining/hotels` (`_tab` → `_verify_places`) |
| A6 | Menus and review snippets | `enrich_dining_deep` (`run_deep` → `_dining_deep`) |
| A7 | Lean plan | `budget` (`_budget_and_visa`: `BudgetCalculator(lean=LeanParams…)`) |
| A7 | Budget refresh after tabs, final budget adopted | inside step nodes (`_refresh_budget`); `assemble_hybrid` (`_adopt_final_budget`) |
| A7 | Visa funds check from the budget | `budget` (`_visa_budget_info`) |
| A7 | Nearby day trips | `enrich_prepare` (`_find_nearby`); `enrich_finalize` (`_l0_nearby`, `_finalize_itinerary`) |
| A7 | `LEAN_TEXT` (off by default) | `enrich_lean_text` (gate rule 8) |
| A8 | Transfers, rail-operator links, "Between cities" line | `enrich_finalize` (`_finalize_itinerary`) |
| A8 | Vegetarian OSM list | `enrich_dining_deep` (first `_veg_osm`); `enrich_finalize` (second call, no-op when done) |
| A8 | Per-city hotels, "elsewhere" drop | `enrich_hotels` |
| A8 | Server-built title | `overview_rule` and `enrich_finalize` (`_finalize_overview`) |
| A9 | Wrong-city relocation | `enrich_itinerary` (`_verify_places`) and `enrich_finalize` (`_finalize_itinerary`); notice from `osm_and_wrong_city_warnings()` in `enrich_finalize` |
| A9/A10 | Overpass retry, breaker, outage memo, place-check budgets | process-wide services and the per-job `Enricher` counters: no graph code |
| A10 | Seasonal events | `enrich_prepare` (`_seasonal`), placement in `enrich_finalize` |
| A10 | Visa channel lookup (cache, one fetch) | `spec_visa` |
| A10 | `rejected` outcome (no streak change) | `run_step` table; node status `FALLBACK` |
| A11 | Chunk retry, partial AI itinerary, `ITINERARY_PARTIAL_AI` | `enrich_itinerary` (`_itinerary_chunked`); warning in `enrich_finalize` |
| A11 | Seasonal per-row logs, `VEG_WEB_NONE` | `enrich_prepare` / `enrich_dining_deep` (unchanged functions) |
| A12 | Fallback codes and `ai_fallback` lines | gate decisions (`fallback`), `run_step`, `enrich_finalize` back-fill and logs |
| A12 | Doc-id, low-end, CJK checks | inside the step functions (`_visa_explain`, `_synth`, `_flights_summary`, tabs) |

### State changes (`graph/state.py`; update `STATE_KEYS` and the allowlist test)
Add `deep_done: bool`, `fallback: dict[str, list[str]]` (step → `[code, detail]`, closed enums or an exception class name), `ai_visa_explain: bool`, `ai_lean_text: bool`, `has_visa_docs: bool`, `enrich_kind: str | None` (`llm|deep|done`). Nothing else. `_project(run, last_model)` copies them.

### Node bodies that change
- `start`: as the branch, plus `holder.scheduler` from `_start_hybrid` (hybrid) so `ctx.entry_llm` exists before `spec_visa`; `enrich_queue` = `settings.enrich_steps` when `use_llm`.
- `budget`: `holder.budget = await orch._budget_and_visa(job, req)` (both modes).
- `enrich_prepare` (new): `run = _run_for(state, g)` (calls `begin` with `**orch._enrich_kwargs(...)`), `await enricher.prepare(run)`; returns `_project`.
- `enrich_gate`: `decision = next_enrich_step(gate_control(state), enricher._past_cutoff, enabled_tabs=run.enabled_tabs, has_flights_text=run.has_flights_text, has_visa_docs=run.has_visa_docs)` where `gate_control` adds `has_lean_plan` read live from `enricher._budget`; `apply_decision`; returns `enrich_current`, `enrich_kind` and the bookkeeping.
- `make_enrich_step_node(step)` for `ITINERARY, VISA_EXPLAIN, DINING, FLIGHTS_SUMMARY, HOTELS, SYNTH, LEAN_TEXT`; `_OUTCOME_STATUS` gains `rejected → FALLBACK`.
- `enrich_dining_deep` (new): `await enricher.run_deep(run)`.
- `enrich_finalize` (replaces `enrich_warnings`): `holder.enriched = await enricher.finalize(run)`.
- `assemble_hybrid`: `orch._assemble_hybrid(job, req, brief, holder.budget, holder.enriched)` (now includes the final-budget adoption).
- `route_after_overview` returns `USD_RATE` or `ENRICH_PREPARE`; new `route_after_prepare` returns `ENRICH_GATE` if `use_llm` else `ENRICH_FINALIZE`; `route_gate` maps `deep` → `enrich_dining_deep`.

### Flags and rollback
- `ORCHESTRATOR=classic|graph` (`config.py`, compose, `.env.example`), **default `classic`**. Lazy import (classic never imports LangGraph).
- **Runtime rollback:** `ORCHESTRATOR=classic` in `.env` and `make up` (no rebuild).
- **Code rollback before merge:** nothing to do; `main` is untouched until the PR is merged.
- **Code rollback after merge:** `git revert -m 1 <merge-commit-of-the-PR>` on a new branch, PR, CI. Never reset `main`.
- **Dependency rollback:** revert the cherry-picked T31 commit (`pyproject.toml`, `requirements.txt`, `lock-constraints.txt`) together with the graph package; classic needs neither.

## A13.P1.5 Parity (T35'+T38'): both orchestrators, every cycle snapshot

- **Fixture:** `conftest.orchestrator_cls` (params `classic`, `graph`) as on the branch.
- **Cycle snapshots run on both orchestrators.** In `tests/test_plan_snapshot_cycle2.py:171`, `test_plan_snapshot_cycle3.py:282` and `test_plan_snapshot_cycle4.py:266` (`run4`, reused by cycles 5 and 6) replace `Orchestrator(svc)` with `orchestrator_class()(svc)`, and add at module top `pytestmark = pytest.mark.usefixtures("orchestrator_cls")` in **all five** files `test_plan_snapshot_cycle2.py` to `test_plan_snapshot_cycle6.py`. No assertion changes: every existing snapshot assertion must hold on `graph` as written. The same in `tests/test_a7_wiring.py:210`.
- **New `tests/test_plan_snapshot_parity_a13.py`:** for the cycle-6 variants A (EG→NL) and B (LB→DE) via `run4`, run classic then graph with identical fixtures and assert: (1) normalised `PlanResult` JSON equal (drop `job_id`, `generated_at`, `usage.duration*`); (2) ordered `(code, message)` warning list equal; (3) the ordered list of `ai_fallback`, `veg_web`, `seasonal_row`, `model_unreliable`, `llm_step_skipped` log messages equal (filter `graph_node` lines out); (4) the LLM call sequence (`model`, `max_tokens`, sha256 of system+user, schema name) equal; (5) the `_publish_tab` order equal.
- **`test_graph_parity.py` matrix additions** (each also asserts it exercised what its name says): `hybrid_visa_explain_ok`, `hybrid_visa_explain_no_docs`, `hybrid_dining_deep_runs_once` (both MENU_READ and REVIEW_SUMMARY queued), `hybrid_rejected_does_not_break_streak` (invalid, rejected, invalid → `MODEL_UNRELIABLE` set, as classic), `hybrid_lean_text_enabled_with_lean_plan`, `hybrid_lean_text_no_lean_plan`, `hybrid_entry_llm_fallback_used`, `hybrid_budget_refreshed_after_hotels` (final budget differs from first; `W_FUNDS` warning replaced once), `hybrid_fallback_reasons_timeout_and_error`, `deterministic_prepare_and_finalize_run` (seasonal and nearby still placed with the LLM off, zero LLM calls). Comparison points: the branch's 8 plus **(9)** the ordered `ai_fallback` lines and **(10)** `result.budget` equality. Gate: identical on all points; a difference is a graph bug, never a golden update.
- **Structure/PII/runtime (T38'):** update `test_graph_structure.py` (node set above, edges, `RECURSION_LIMIT = 60`, a full default-steps hybrid run visits fewer than 60 steps, regenerate `snapshots/plan_graph.mmd` from `draw_mermaid()` text), `test_graph_state_pii.py` (new keys in the allowlist; sentinel scan unchanged and extended with a planted city name in `destination.cities` and a planted `residence.permit_type`), `test_graph_runtime.py` (timeout during `enrich_dining_deep` keeps tabs published before; cancellation during `enrich_prepare` leaves no task).

## A13.P1.6 Routing on main's call sites (T39')

Cherry-pick `de093ea` (resolve per C3/C4), then:
- `llm/routing.TASKS` gains `VISA_EXPLAIN`, `MENU_READ`, `REVIEW_SUMMARY`, `LEAN_TEXT` (role: synth) and `ENTRY_EXTRACT` (role: specialist; `role_model` maps it like `SPECIALIST_*`).
- `Orchestrator._entry_llm`: `model = ctx.router.primary("ENTRY_EXTRACT")`; `sched.decide(tokens, 120, model)`; the call goes through `ctx.router.call("ENTRY_EXTRACT", attempt)`.
- Agentic cache key uses `ctx.router.primary(spec.task)` (main's line 374).
- Tests (`test_model_routing.py`): `test_new_steps_resolve_to_synth_model_by_default`, `test_entry_extract_resolves_to_specialist_model`, `test_unknown_task_in_map_rejected_still`, and the existing default-config byte-identical check run over the whole parity suite.

## A13.P1.7 Part 1 tasks in waves

Every task: `make test-py` (or `cd agent && pytest -q`), `make lint`; from T2 on also `make audit-py`. Work in the new worktree only.

**Wave 0 (serial)**
- **T1 Branch and worktree.** `cd /Users/michelwakim/Downloads/TravelAgent && git fetch origin && git worktree add ../TravelAgent-lgmain -b langgraph-on-main main`. Record `git log --oneline d23f69d..5dff297` and the overlap list in the PR description draft. Acceptance: the main working tree still reports `main`; `git -C ../TravelAgent-lgmain status` clean.

**Wave 1 (serial)**
- **T2 Infra cherry-picks.** `git cherry-pick -x 2c4a3b3 1f2a412 150b738`; resolve C1 to C3 per A13.P1.2 (C2 for `Makefile`, `.env.example`, compose; C3 for `main.py`). Rebuild the test image (`make test-py`). Acceptance: main's 1735 tests plus `test_no_telemetry.py`, `test_licences.py` green; image builds with `--require-hashes --no-deps`; `pip-audit` clean.

**Wave 2 (serial)**
- **T3 Refactor (T33').** A13.P1.3. Acceptance as stated there (no pre-existing test edited).

**Wave 3 (serial)**
- **T4 Graph package (T34'/T36'/T37').** `git checkout 5dff297 -- agent/app/orchestration/graph agent/tests/snapshots/plan_graph.mmd`; apply A13.P1.4; `config.orchestrator`, lazy import in `main.py`, compose and `.env.example` already came with T2/C2 or are added here. Acceptance: hybrid, deterministic and agentic jobs run end to end on `graph`; `ORCHESTRATOR=classic` unchanged (all tests green).
- **T5 Parity (T35').** `git checkout 5dff297 -- agent/tests/test_graph_parity.py`; C5 edits; A13.P1.5 parity, snapshot parametrisation and matrix additions. Acceptance: every scenario identical on all 10 points; all five cycle snapshot files green on both orchestrators.
- **T6 Structure, PII, runtime tests (T38').** `git checkout 5dff297 -- agent/tests/test_graph_structure.py agent/tests/test_graph_state_pii.py agent/tests/test_graph_runtime.py`; update per A13.P1.5. A mutation check: temporarily make `next_enrich_step` ignore rule 7 (VISA_EXPLAIN when unreliable) and confirm at least one parity scenario fails; revert.

**Wave 4 (parallel; disjoint files)**
- **T7 Routing (T39').** A13.P1.6.
- **T8 Bench (T40).** `git cherry-pick -x 66ed81d`; add the new tasks to `--tasks` choices; `test_bench_tasks.py` green. Never pulls.

**Wave 5 (serial)**
- **T9 Docs (T41').** README (orchestrator flag, graph diagram as text from `plan_graph.mmd`, routing, bench), SECURITY (telemetry statement, supply-chain rows, licence exceptions `pycountry`, `regex`), `docs/STATUS.md` (new bullet "A13 Part 1"), `CLAUDE.md` status line, `PLAN_AMENDMENT_LANGGRAPH.md` A3.11 note "ported to `langgraph-on-main` by A13; T33 to T38 re-implemented on main's pipeline".
- **T10 Verification.** `make lint`, `make test-py`, `make test-java`, `make check-visa-kb`, `make audit-py`. If the user allows a rebuild (A13.ASK-8): `make up` with `ORCHESTRATOR=classic`, then `graph`, one EG→NL plan each: same status, warning codes and sections; graph wall time within ±5 %; no connection to `*.langchain.com`.
- **T11 Ancestry merge and PR.** Only after T10: `git merge -s ours --no-ff langgraph` (A13.ASK-2), push `langgraph-on-main` (new branch, no force), open a PR to `main` (A13.ASK-1). Do not delete `langgraph` or `origin/langgraph`.

---

# PART 2: ask only what is missing (A13.P2, graph orchestrator only, flag off by default)

## A13.P2.1 Pattern and decision

Borrowed from `HarimxChoi/langgraph-travel-agent` as described in the brief: a `collecting_info` state routes the graph to END, the UI shows a form, and the next call injects the stored answer. In TravelAgent:
- The six-step wizard stays as it is. No free text goes to the LLM; answers are **fixed choices**.
- The question is decided **deterministically** (a pure function) right after `brief_det` and **before any specialist, network research or LLM call**. That is the key design decision: because nothing expensive has happened yet, "resume" is simply a second graph run with the answer applied to the request. **No checkpointer, no `interrupt()`** (A3.6 stands). See A13.P2.4.
- **At most one question per job.** Several gaps → only the highest priority one is asked; the others keep today's behaviour.
- **The default answer of every question equals today's behaviour.** A timeout therefore yields exactly today's plan plus one INFO notice.

## A13.P2.2 Gap detection (pure, unit-testable)

New module `agent/app/orchestration/gaps.py`. No I/O, no settings import, no logging inside the pure functions.

```python
class GapCode(StrEnum):
    PASSPORT_CHOICE = "PASSPORT_CHOICE"
    RESIDENCE_STATUS = "RESIDENCE_STATUS"
    DATES_START = "DATES_START"
    BUDGET_SCOPE = "BUDGET_SCOPE"
    DIET_OTHER = "DIET_OTHER"

GAP_PRIORITY = (PASSPORT_CHOICE, RESIDENCE_STATUS, DATES_START, BUDGET_SCOPE, DIET_OTHER)

@dataclass(frozen=True)
class GapFacts:                       # computed by gap_facts() (impure adapter), never user free text
    entry_by_nat: Mapping[str, Mapping[str, str]]   # traveller ref -> {ISO2 -> EntryType value}, offline lookup only
    residence_may_change: bool
    mid_ground_usd_pppn: float | None  # budget_tier.mid_daily_ground_usd(req, brief)
    usd_per_unit: float | None         # cached FX, None if unknown within HITL_FX_TIMEOUT_S
    flight_usd_total: float | None     # budget_tier.flight_usd_for_tier(req, brief, None, usd_per_unit)
    nights: int                        # brief nights

@dataclass(frozen=True)
class Gap:
    code: GapCode
    traveler_ref: str | None          # "t1".."t9" for PASSPORT_CHOICE, else None
    choices: tuple[Choice, ...]       # Choice(id: str, country: str | None)
    default_choice: str

def detect_gaps(req: PlanRequest, facts: GapFacts, *, enabled: frozenset[GapCode],
                dates_min_slack_days: int, tier_ratio: float) -> list[Gap]   # in GAP_PRIORITY order
def apply_answer(req: PlanRequest, gap: Gap, choice_id: str) -> PlanRequest       # pure; returns a re-validated copy
```

### Detection rules (each is skipped unless its code is in `enabled`)
| Code | Fires when (all hold) | Choices (`id`) | Default | `apply_answer` |
|---|---|---|---|---|
| `PASSPORT_CHOICE` | `VISA` in sections; the **first** traveller (by ref) with ≥2 nationalities, none equal to `destination.country`, whose `entry_by_nat` values are **not all equal** | `nat_1`..`nat_3` (in the traveller's order, `country` = ISO2), `best` | `best` | `nat_k`: that traveller's `nationalities = [the k-th]`; `best`: unchanged |
| `RESIDENCE_STATUS` | `VISA` in sections; `residence.status == OTHER`; `residence.country` not among any traveller's nationalities; `facts.residence_may_change` | `PERMANENT_RESIDENT`, `RESIDENCE_PERMIT`, `STUDENT_PERMIT`, `WORK_PERMIT`, `visitor` | `visitor` | enum id: `residence.status = id`; `visitor`: unchanged (`OTHER`) |
| `DATES_START` | `dates.mode == FLEXIBLE`; `slack = window_len + (flex_days or 0) - length_days >= dates_min_slack_days` where `window_len = (window_end - window_start).days + 1` | `start`, `middle`, `end` | `start` | chosen start `s = window_start + {0, slack // 2, slack}` days; `window_start = s`; `window_end = max(window_end, s)`; re-validate `Dates` (always valid by construction; a `ValidationError` → return `req` unchanged) |
| `BUDGET_SCOPE` | `BUDGET` in sections; `len(travelers) >= 2`; `budget.scope == TOTAL`; `mid_ground_usd_pppn`, `usd_per_unit`, `nights > 0` known; with `A = amount * usd_per_unit`, `F = flight_usd_total or 0`, `n = len(travelers)`: `r_total = (A - F) / (n * nights) / mid` and `r_pp = (A * n - F) / (n * nights) / mid`; fires when `r_total < tier_ratio <= r_pp` (the two readings give different tiers) | `TOTAL`, `PER_PERSON` | `TOTAL` | `budget.scope = id` |
| `DIET_OTHER` | `DINING` in sections; `dietary.tags == [OTHER]`; `notes` empty; `allergies` empty | `VEGETARIAN`, `VEGAN`, `HALAL`, `KOSHER`, `GLUTEN_FREE`, `none` | `none` | enum id: `tags = [id]`; `none`: unchanged |

`gap_facts(req, brief, official, fx) -> GapFacts` (impure adapter, same module): `entry_by_nat` from `visa_requirements.classify_traveller([nat], dest, fetched=None, researched=None)` per nationality (bundled KB and index only, no network); `residence_may_change` from `passport_index.residence_may_change_rule(...)`; `usd_per_unit` via `asyncio.wait_for(fx.rate(currency, "USD"), HITL_FX_TIMEOUT_S)` (module constant `HITL_FX_TIMEOUT_S = 5.0`), any exception → None (the FX service already caches).

### Tests (`tests/test_gaps_a13.py`, pure; requests built with `tests/tabs_fixtures.make_req` or `contracts/examples/plan-request.json`)
- `test_no_gap_for_example_request`: the contract example → `[]`.
- `test_passport_choice_when_types_differ`: t1 `["LB", "CA"]` to DE, facts `entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}}` → one gap, `traveler_ref == "t1"`, choice ids `["nat_1", "nat_2", "best"]`, countries `["LB", "CA", None]`, default `best`. With `"UNKNOWN"` for CA it also fires (values differ).
- `test_passport_choice_skipped_when_types_equal` and `test_passport_choice_skipped_when_destination_is_a_nationality`.
- `test_residence_other_asks`, `test_residence_citizen_never_asks`.
- `test_dates_slack_threshold`: window 1 to 30 Apr 2027, `length_days=8`, flex 0 → slack 22 → fires with `min_slack=7`; with `length_days=28` (slack 2) → none.
- `test_apply_dates_middle_and_end`: middle → `window_start == 2027-04-12`; end → `2027-04-23`; `deterministic_brief` of the result starts on that date; `PlanRequest.model_validate(result.model_dump(mode="json"))` succeeds.
- `test_apply_dates_end_with_flex_beyond_window`: window 1 to 3 Apr, length 3, flex 7 → end = 8 Apr, `window_end == 2027-04-08`, valid.
- `test_budget_scope_fires_only_when_tiers_differ`: n=2, nights=7, mid=100, usd=1, F=0: amount 1000 (`r_total` 0.71, `r_pp` 1.43) → fires; amount 3000 (both ≥ 1) → none; amount 500 (both < 1) → none; PER_PERSON request → none.
- `test_diet_other_only`: `[OTHER]` no notes → fires; `[OTHER, VEGAN]` → none; `[OTHER]` with notes → none; DINING not requested → none.
- `test_priority_and_single_question`: a request triggering PASSPORT_CHOICE and DATES_START → list order is GAP_PRIORITY; the caller asks only `[0]`.
- `test_disabled_codes_skipped`: `enabled=frozenset({DATES_START})` hides the others.
- `test_apply_unknown_choice_raises`: `apply_answer(..., "nope")` raises `ValueError`.
- `test_detect_is_pure`: `req.model_dump()` equal before and after; no socket opened (patch `socket.socket.connect` to raise).

## A13.P2.3 Question catalogue (web text, fixed, never from the model)

Text lives in the **web** message bundle (`web/src/main/resources/messages.properties`), keyed by code and choice id. The agent sends only codes, ids and ISO2 codes.

| Key | English text |
|---|---|
| `question.PASSPORT_CHOICE.title` | Which passport will {0} travel on? ({0} = the traveller's name from the web session, or "Traveller 1") |
| `question.PASSPORT_CHOICE.help` | The visa rules depend on the passport you show at the border. |
| `question.PASSPORT_CHOICE.choice.nat` | {country name from `ReferenceData`} passport |
| `question.PASSPORT_CHOICE.choice.best` | Not sure: use the one with the easiest entry rules |
| `question.RESIDENCE_STATUS.title` | Which residence document do you hold in {country}? |
| `…choice.PERMANENT_RESIDENT` / `RESIDENCE_PERMIT` / `STUDENT_PERMIT` / `WORK_PERMIT` / `visitor` | Permanent residence / Residence permit / Student permit / Work permit / None of these (visitor) |
| `question.DATES_START.title` | When in your date window should the trip start? |
| `…choice.start` / `middle` / `end` | As early as possible ({date}) / In the middle ({date}) / As late as possible ({date}) (dates computed by the web from the request it already holds, using the same offsets) |
| `question.BUDGET_SCOPE.title` | Is your budget of {amount} for the whole group or for each person? |
| `…choice.TOTAL` / `PER_PERSON` | For the whole group / For each person |
| `question.DIET_OTHER.title` | Which is closest to your diet, for the restaurant list? |
| `…choice.VEGETARIAN` / `VEGAN` / `HALAL` / `KOSHER` / `GLUTEN_FREE` / `none` | Vegetarian / Vegan / Halal / Kosher / Gluten-free / No restriction for restaurants |
| `question.footer` | If you do not answer within {minutes} minutes, we continue with the first choice that matches what you entered. |

Agent-side fixed notices (`Warning_`, INFO, existing field, no contract change):
- `HITL_ANSWER_APPLIED`: "This plan uses your answer to the extra question ({fixed short label per code and choice from a dict in `gaps.py`, e.g. 'trip starts in the middle of your window'})."
- `HITL_DEFAULT_USED`: "No answer was given to the extra question in time, so the plan uses what you entered on the form." The `PASSPORT_CHOICE` labels say "the passport you chose for traveller {ref}" and never name a country.

## A13.P2.4 Pause and resume without a checkpointer (consistent with A3.6)

**Graph (built only when `HITL_ENABLED=true`: `build_graph(hitl: bool)`; with `false` the graph is exactly Part 1's):**
```
brief_det --> ask_gate --(gap found, not yet asked)--> ask_pause --> END
             ask_gate --(else)--> fan_out (as Part 1)
```
- `ask_gate` (async): if `job.hitl_asked` → pass through. Else `facts = await gap_facts(...)`; `gaps = detect_gaps(...)`; log `hitl_gaps` with `extra={"event": "hitl_gaps", "reason": ",".join(g.code for g in gaps) or "NONE"}` (codes only). State update `hitl_code: str | None`.
- `ask_pause`: `store.set_awaiting(job, question)` (below); `job.hitl_asked = True`; returns. The graph reaches END; `GraphOrchestrator.run` returns normally.
- Only for `PIPELINE_MODE` hybrid and deterministic (agentic plans with an LLM brief; out of scope, A13.L3).

**Why not `interrupt()` + checkpointer:** `interrupt()` needs a checkpointer; A3.6 decided none (no copy of state per superstep, no serializer attack surface). Because the pause sits before any specialist, a second run costs one deterministic brief (milliseconds) and loses nothing. An `InMemorySaver` per job is the documented alternative (**[ASK] A13.ASK-3**); if approved later, the state is already PII-free and the saver would be dropped in `_scrub`.

**Job store (`jobs/store.py`):**
- `Job` gains: `question: PendingQuestion | None = None`, `answer: tuple[str, str] | None = None` (question_id, choice_id), `answer_event: asyncio.Event = field(default_factory=asyncio.Event)`, `hitl_asked: bool = False`, `hitl_gap: Gap | None = None` (in memory only; scrubbed).
- `set_awaiting(job, gap) -> None`: under the lock, `status = AWAITING_INPUT`, `question = PendingQuestion(question_id=uuid4(), code, traveler_ref, choices, default_choice, expires_at=now + HITL_ANSWER_TIMEOUT_S)`.
- `submit_answer(job, question_id, choice_id) -> bool`: under the lock; True only if `status == AWAITING_INPUT`, ids match, choice in the list; then `answer = (…)`, `status = RUNNING`, `question = None`, `answer_event.set()`. A second call returns False (idempotent, first wins).
- `active_count` also counts `AWAITING_INPUT` (a client cannot park unlimited jobs; `MAX_QUEUED_JOBS` applies).
- `_scrub` also clears `question`, `answer`, `hitl_gap`.
- `to_status()` adds `question=self.question`.

**Runner (`jobs/runner.py`, `_run`):**
```
async with sem: await wait_for(orch.run(job), job_timeout_seconds)
if job.status == AWAITING_INPUT:                          # semaphore released while waiting
    try: await wait_for(job.answer_event.wait(), hitl_answer_timeout_s)
    except TimeoutError: store.expire_question(job)       # status RUNNING, answer None, logs hitl_timeout
    orch.apply_hitl(job)                                  # job.request = apply_answer(...) or unchanged; adds the INFO notice
    async with sem: await wait_for(orch.run(job), job_timeout_seconds)   # fresh 900 s window
```
The existing `TimeoutError`/`CancelledError`/`Exception` handlers wrap both phases unchanged. `DELETE /v1/plans/{id}` cancels the task while waiting (the `CancelledError` path sets `CANCELLED`). Each compute phase stays within `JOB_TIMEOUT_SECONDS`; the first phase takes well under a second.

**Expiry bounds:** `HITL_ANSWER_TIMEOUT_S` default 600 (`ge=60, le=1800`); settings validator `hitl_answer_timeout_s + job_timeout_seconds + 300 <= job_ttl_seconds` (7200 default: 1800 + 900 + 300 = 3000 ✓). A restart loses the job like any other (unchanged SECURITY.md statement).

## A13.P2.5 Contract 1.9 (additive; `contracts/`, Pydantic, Java together)

`contracts/openapi.yaml` `info.version: "1.9"`; `PlanResult.contract_version` default `"1.9"`; new example `contracts/examples/plan-status-awaiting.json` and `plan_result_1_9.json` (copy of 1.8 with the version bumped).
- `JobStatus` enum: add `AWAITING_INPUT`.
- `ErrorCode` enum: add `NOT_AWAITING_INPUT`.
- `PlanStatus.question`: `$ref PendingQuestion`, nullable, present only when `status == AWAITING_INPUT`.
- `PendingQuestion` (all required except `traveler_ref`): `question_id` uuid; `code` enum `[PASSPORT_CHOICE, RESIDENCE_STATUS, DATES_START, BUDGET_SCOPE, DIET_OTHER]`; `traveler_ref` string `^t[1-9]$` nullable; `choices` array 2..6 of `QuestionChoice`; `default_choice` string; `expires_at` date-time.
- `QuestionChoice`: `id` string `^[A-Za-z0-9_]{1,24}$`; `country` ISO2 nullable.
- `PlanAnswer` (request body, `additionalProperties: false`): `question_id` uuid, `choice_id` string `^[A-Za-z0-9_]{1,24}$`.
- New path `POST /v1/plans/{job_id}/answer` (HMAC like every `/v1` route): `202` → `PlanStatus`; `400 VALIDATION_ERROR` (schema or choice not offered); `404 NOT_FOUND`; `409 NOT_AWAITING_INPUT` (not awaiting, question id mismatch, already answered or expired).
- `Capabilities.hitl_enabled: boolean` (default false).
- `contracts/test-vectors/hmac.json`: add vector `"POST answer"` (path `/v1/plans/3f2a8e0c-6a43-4f6e-9a1d-0b7c2d9a1e55/answer`, body `{"question_id":"…","choice_id":"middle"}`), generated with `make hmac-vectors` or the existing generator.

Agent: `models/common.JobStatus.AWAITING_INPUT`; `models/status.PendingQuestion`, `QuestionChoice`, `PlanStatus.question`, `Capabilities.hitl_enabled`; `models/request.PlanAnswer` (`extra="forbid"`); route in `api/routes.py`:
```python
@v1.post("/plans/{job_id}/answer", status_code=202)
async def answer(request, job_id):  # body parsed as PlanAnswer like submit_plan; VALIDATION_ERROR on failure
    job = _job_or_404(request, job_id)
    if not settings.hitl_enabled or not store.submit_answer(job, a.question_id, a.choice_id): raise ApiError(409, "NOT_AWAITING_INPUT", "No question is waiting")
    return _json(job.to_status(), 202)
```
A choice id not in the offered list → `400 VALIDATION_ERROR` (checked before `submit_answer` under the same lock helper).

Java: `contract/PlanStatus` gains `Question question` with nested records `Question(String questionId, String code, String travelerRef, List<Choice> choices, String defaultChoice, String expiresAt)` and `Choice(String id, String country)`; `PlanAnswer(String questionId, String choiceId)`; `Capabilities.hitlEnabled`; `PlanStatusController.JOB_STATUSES` gains `AWAITING_INPUT`; `AgentServiceClient.answer(UUID, PlanAnswer)` (POST, **never retried**, 409 → `AgentServiceException.Conflict`).

## A13.P2.6 Web (controller, view, CSRF, CSP)

- **`PlanStatusController.json`:** when `status == AWAITING_INPUT` add `"question_url": "/plans/" + jobId + "/question"` (built server-side from the owned job id, never from agent data); `done` false.
- **`status.html` / `status.js`:** a hidden box `#status-question` with a plain link whose `href` comes from a `th:attr="data-question-url=…"` on `#status-root`; `status.js` un-hides the box and stops showing "slow" notes while the status is `AWAITING_INPUT`. No inline script, no `innerHTML`, text via `textContent`.
- **New `PlanQuestionController`:**
  - `GET /plans/{id}/question`: `access.require(id, session)`; `client.status(jobId)`; if not `AWAITING_INPUT` or the code is unknown to the web → redirect `/plans/{id}/status`. Model: title/help/choice labels from the message bundle; traveller label from `OwnedJob.refToName().getOrDefault(ref, "Traveller N")`; country names from `ReferenceData`; dates for `DATES_START` computed from the session's stored form (if absent, labels without dates); budget amount formatted with `Fmt`. Renders `question.html` (uses `layout`).
  - `POST /plans/{id}/question` (`@RequestParam questionId`, `choiceId`): CSRF via Spring Security (form uses `th:action`, token added automatically); validate `choiceId` against `^[A-Za-z0-9_]{1,24}$` **and** against the choices of a fresh `client.status(jobId)`; call `client.answer`; redirect (PRG) to `/plans/{id}/status`. Conflict/NotFound → redirect to status with a flash attribute `questionClosed`. The rate limit filter applies as for every POST.
- **`question.html`:** one `<form method="post" th:action="@{/plans/{id}/question(id=${jobId})}">`, hidden `questionId`, a radio group (`fieldset`/`legend`), the default choice pre-checked, one submit button, the footer text. Everything escaped by Thymeleaf (`th:text`), no `th:utext`, no script.
- CSP header unchanged (`script-src 'self'`); `SecurityHeadersTest` covers the new page.

## A13.P2.7 Privacy and logging

- The request never enters graph state; `hitl_code` (enum) is the only new state key. `test_graph_state_pii.py` adds the key to the allowlist.
- Answers are choice ids from a closed list; a `PASSPORT_CHOICE` choice carries an ISO2 code **between web and agent only** (both already hold the nationalities); names never leave the web session.
- Log lines (codes and counts only, existing `ALLOWED_EXTRA` keys `event`, `reason`, `status`): `hitl_gaps reason=<codes|NONE>`, `hitl_asked reason=<code>`, `hitl_answered reason=<code> status=CHOSEN|DEFAULT`, `hitl_timeout reason=<code>`. Never the choice id, the country, the date, the amount or the job id in the message text.
- `_scrub` clears question, answer and gap with the request.

## A13.P2.8 Behaviour when the setting is off (default)

- `HITL_ENABLED=false` (default): `build_graph(hitl=False)` is Part 1's graph; `Capabilities.hitl_enabled=false`; the answer endpoint returns `409 NOT_AWAITING_INPUT`; `AWAITING_INPUT` is never produced; the parity suite and all snapshots are unchanged.
- Settings validator: `HITL_ENABLED=true` requires `ORCHESTRATOR=graph` and `PIPELINE_MODE` in `{hybrid, deterministic}`; otherwise the agent refuses to start with "HITL_ENABLED needs ORCHESTRATOR=graph and a hybrid or deterministic pipeline".
- Rollback: `HITL_ENABLED=false` and `make up` (no rebuild). Jobs awaiting an answer at that moment are lost with the restart, like any in-progress job.
- Deploy order: web first (understands 1.9), then the agent flag. Old web with a new agent and the flag on: the status shows as RUNNING (fact 15) and the job continues with defaults after the timeout: same plan as today, delayed.

## A13.P2.9 Config (all in `config.py`, compose, `.env.example`)

| Variable | Default | Bounds / validation |
|---|---|---|
| `ORCHESTRATOR` | `classic` | `classic|graph` (Part 1) |
| `HITL_ENABLED` | `false` | needs `graph` and hybrid/deterministic |
| `HITL_ANSWER_TIMEOUT_S` | `600` | `ge=60, le=1800`; `+ JOB_TIMEOUT_SECONDS + 300 <= JOB_TTL_SECONDS` |
| `HITL_GAPS` | `PASSPORT_CHOICE,RESIDENCE_STATUS,DATES_START,BUDGET_SCOPE,DIET_OTHER` | comma list; unknown code → startup error |
| `HITL_DATES_MIN_SLACK_DAYS` | `7` | `ge=3, le=30` |
Module constants: `HITL_FX_TIMEOUT_S = 5.0`, `MAX_CHOICES = 6`. `BUDGET_SCOPE` uses the existing `BUDGET_TIER_MID_MIN_RATIO`.

## A13.P2.10 Tests (named, with assertions)

Agent:
- `tests/test_gaps_a13.py`: A13.P2.2.
- `tests/test_hitl_store_a13.py`: `test_set_awaiting_sets_status_and_question`; `test_submit_answer_first_wins` (second call False, status RUNNING, event set once); `test_submit_wrong_question_id_rejected`; `test_awaiting_counts_as_active` (`active_count` includes it; `QUEUE_FULL` at the limit); `test_scrub_clears_question_and_answer`.
- `tests/test_hitl_runner_a13.py` (fake orchestrator): `test_semaphore_released_while_waiting` (a second job runs while the first awaits); `test_answer_resumes_with_fresh_deadline` (second `run` call receives the applied request); `test_timeout_uses_default_and_notice` (`HITL_ANSWER_TIMEOUT_S` patched to 0.05 → second run, `HITL_DEFAULT_USED` present, request unchanged); `test_cancel_while_waiting_sets_cancelled`.
- `tests/test_hitl_api_a13.py` (signed client from `conftest.api`): `test_answer_requires_hmac` (unsigned → 401); `test_answer_validation` (extra field, bad pattern → 400 `VALIDATION_ERROR`; choice not offered → 400); `test_answer_not_awaiting_409`; `test_answer_flag_off_409`; `test_status_carries_question_only_when_awaiting`; `test_hmac_vector_post_answer` (the new shared vector verifies).
- `tests/test_graph_hitl_a13.py`: `test_graph_without_flag_has_no_ask_nodes` (node set equals Part 1); `test_ask_pause_ends_graph_before_specialists` (zero LLM calls, zero calls to search/fetch transports, no `spec_*` outcome, `job.status == AWAITING_INPUT`); `test_second_run_skips_ask_gate` (`hitl_asked` True → straight to fan-out); `test_settings_reject_hitl_with_classic` and `…_with_agentic`.
- `tests/test_logging_redaction.py`: `test_hitl_logs_codes_only`: a PASSPORT_CHOICE flow with nationalities `["LB", "FR"]`, answer `nat_2`; app log text contains none of `"LB"`, `"FR"`, `"Lebanon"`, `"France"`, `"nat_2"`, the job id, the window dates; contains `hitl_asked`.
- **End-to-end snapshot `tests/test_plan_snapshot_hitl_a13.py`** (reuses `run4` helpers from cycle 4, `Router4`, `LLM4`, `osm4`, `NOMINATIM_A5`, `flights_a`, `app_log_text`, `A_LOG_NAMES`; settings `ORCHESTRATOR=graph`, `HITL_ENABLED=true`; drives the real `JobRunner` and the HTTP route through the signed client):
  - **Variant A1, EG→NL, FLEXIBLE 1 to 30 Apr 2027, `length_days=8`:** first status `AWAITING_INPUT`, `question.code == "DATES_START"`, choice ids `["start", "middle", "end"]`, `default_choice == "start"`, and the LLM fake recorded **0** calls; POST answer `middle` → 202; final status `SUCCEEDED`; `result.overview.resolved_dates.start_date == date(2027, 4, 12)`; a `HITL_ANSWER_APPLIED` INFO warning; every assertion of `test_plan_snapshot_cycle6` variant A that does not depend on dates still holds (fallback reason, no CJK, no internal id); no `A_LOG_NAMES` in the log.
  - **Variant A2, same request, no answer, timeout 0.05 s:** `start_date == date(2027, 4, 1)`; `HITL_DEFAULT_USED` present; result equal (normalised, ignoring that one warning) to a run of the same request with `HITL_ENABLED=false`.
  - **Variant A3, `HITL_ENABLED=false`:** no `AWAITING_INPUT` ever observed by polling; result equal to the classic orchestrator's result (normalised).
  - **Variant B1, LB→DE exact dates, one traveller with nationalities `["LB", "CA"]`:** monkeypatch `gaps.gap_facts` to return `entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}}` (do not depend on KB contents); question `PASSPORT_CHOICE`, `traveler_ref == "t1"`; answer `nat_1` → the request seen by the second run has `travelers[0].nationalities == ["LB"]` (capture it in the fake orchestrator hook or read `result.visa.per_traveler[0]` nationality field) and the visa section is the LB→DE checklist of `test_plan_snapshot_cycle6` variant B; no country name in the `HITL_ANSWER_APPLIED` message.

Web (`make test-java`):
- `PlanQuestionControllerTest`: `get_redirects_when_not_awaiting`; `get_renders_choices_with_traveller_name_from_session` (name from `refToName`, never from the agent); `get_unknown_code_redirects`; `post_without_csrf_is_403`; `post_choice_not_offered_is_rejected_without_agent_call`; `post_valid_calls_agent_once_and_redirects_to_status`; `post_conflict_redirects_with_flash`.
- `PlanStatusControllerTest.awaitingInputExposesQuestionUrlOnly` (JSON has `question_url`, no agent `question` object leaks to the browser).
- `AgentServiceClientTest.answerIsNeverRetried` and `answerMaps409ToConflict`.
- `ContractExamplesTest`: `plan-status-awaiting.json` and `plan_result_1_9.json` parse with `AgentJson.strict()`.
- `HmacSignerTest`: passes over the new vector (automatic).
- `SecurityHeadersTest`: `/plans/{id}/question` has the strict CSP; `MarkupSafetyTest`: `question.html` has no inline script or `th:utext`.
- `status.js` pure-function test (existing JS test harness, `PlanJsTest` style): awaiting status shows the question box, hides slow notes.

## A13.P2.11 Part 2 tasks in waves (start only after Part 1 is green; on a branch `hitl-a13` from `langgraph-on-main` or from `main` after the merge)

**Wave 1 (parallel; disjoint files)**
- **T12 Contract 1.9** (A13.P2.5): `contracts/openapi.yaml`, examples, `hmac.json`, `agent/app/models/{common,status,request,result}.py`, Java `contract/*`, `tests/test_contract_19.py` (enum and schema parity like `test_contract_18.py`), `ContractExamplesTest`. Both suites run.
- **T13 Gap detector** (A13.P2.2, P2.3 agent notices): `orchestration/gaps.py`, `tests/test_gaps_a13.py`.

**Wave 2 (after T12; parallel)**
- **T14 Store, runner, route, settings** (A13.P2.4, P2.5 route, P2.9): `jobs/store.py`, `jobs/runner.py`, `api/routes.py`, `config.py`, compose, `.env.example`, the store/runner/API tests.
- **T15 Web** (A13.P2.6): `PlanQuestionController`, `PlanStatusController`, `AgentServiceClient`, `templates/question.html`, `templates/status.html`, `static/js/status.js`, `messages.properties`, Java tests.

**Wave 3 (after T13, T14)**
- **T16 Graph nodes** (A13.P2.4 graph): `graph/build.py` (`build_graph(hitl)`), `graph/nodes.py` (`ask_gate`, `ask_pause`), `graph/state.py` (`hitl_code`), `graph/orchestrator.py` (`apply_hitl`), `tests/test_graph_hitl_a13.py`, redaction test.

**Wave 4**
- **T17 End-to-end snapshot** (A13.P2.10 snapshot file).
- **T18 Docs and verification:** README and `docs/STATUS.md` (A13 bullet: contract 1.9, flag off, no new host), `SECURITY.md` (new endpoint, HMAC, CSRF, data held while waiting, no checkpointer), `CLAUDE.md` status line. `make lint`, `make test-py`, `make test-java`, `make check-visa-kb`. If a rebuild is allowed: `make up` with `ORCHESTRATOR=graph HITL_ENABLED=true`, a flexible-date EG→NL plan answered by hand, then one left to time out.

---

## A13.L Later (not in this cycle)
- **L1** Flip `ORCHESTRATOR` default to `graph` (A3 T43) after T10 and 20 clean graph jobs; remove classic (A3 T44) later. Each needs approval.
- **L2** Live `make bench-tasks` run and a measured `LLM_MODEL_SWAP_S` (still the 15 s seed).
- **L3** HITL for `PIPELINE_MODE=agentic` (needs the question before `brief_llm`).
- **L4** More gaps (prior visa refused without country, accessibility vs pace) only with a rule that provably changes the plan.
- **L5** A11.L and A12.L leftovers.

## A13.R Risks
| Severity | Risk | Mitigation |
|---|---|---|
| HIGH | The T33' refactor silently changes main's enrichment (order of gate rules, a lost `_note_fallback`, `rejected` counted as invalid) | Verbatim moves; zero pre-existing test edits; router unit tests per rule; parity points 9 and 10; mutation check in T6 |
| HIGH | Supply chain: merging brings 20 new distributions to `main` | Already hash-locked, pip-audited and licence-tested on the branch; re-run `make audit-py` on the new branch; A13.ASK-1 |
| MEDIUM | Graph drifts from classic on A6 to A12 stages (pre/post stages, deep stage, final budget) | Node map A13.P1.4 calls the same methods; five cycle snapshots on both orchestrators; parity file for variants A and B |
| MEDIUM | Parked HITL jobs used to exhaust memory | `AWAITING_INPUT` counts towards `MAX_QUEUED_JOBS`; TTL; timeout ≤ 1800 s |
| MEDIUM | A question appears for a gap that does not change the plan (noise) | Each rule requires a provable difference (different entry types, different tiers, slack ≥ 7 days); per-gap switch `HITL_GAPS`; default off |
| MEDIUM | Answer replay or CSRF | HMAC on the agent route; CSRF on the web POST; first answer wins; question id per pause |
| LOW | Longer wall time when the user ignores the question | Timeout continues with today's behaviour; status page says so |
| LOW | Old web with new agent | Unknown status maps to RUNNING; deploy web first |
| LOW | Doubled snapshot test time (both orchestrators) | Accept; CI timeout is 30 min; measure in T10 |

## A13.ASK Decisions only the user can make
1. **Merge `langgraph-on-main` into `main`** (brings `langgraph==1.2.22`, `langchain-core==1.8.2` and 18 transitive distributions, including `langsmith` that is never enabled, to `main`; A3.10 #1 re-confirmed for main). Default classic either way.
2. **Ancestry-only merge** `git merge -s ours langgraph` to mark the old branch as merged (recommended), or leave it unrelated and mark it superseded in README. Neither deletes or rewrites `langgraph`/`origin/langgraph`.
3. **Checkpointer:** keep **none** (recommended, re-entry before any work) or allow an `InMemorySaver` per job with `interrupt()` (reverses A3.6 #3; adds the checkpoint serializer to the attack surface).
4. **HITL flag:** stays off until A3 T43 (graph default) is approved; then whether to turn it on.
5. **Timeout behaviour:** continue with today's behaviour (recommended) or expire the job as FAILED.
6. **Which gaps** to enable; in particular `PASSPORT_CHOICE` (country names on the question page) and `BUDGET_SCOPE` (uses the cached FX rate before the specialists run).
7. **Licence exceptions** `pycountry` (LGPL-2.1) and `regex` (Apache-2.0 AND CNRI-Python) carried to `main` by the licence test.
8. **Rebuild and live runs** (`make up`, T10 and T18) in the user's environment.
