# Orchestrator and per-task model routing

Moved from the README. Text is unchanged.

## Orchestrator: classic or LangGraph (`ORCHESTRATOR`)

The pipeline can be sequenced by the hand-written orchestrator (`classic`, the default) or by the same steps expressed as a
LangGraph `StateGraph` (`graph`). Behaviour is meant to be identical (same sections, warnings, statuses, LLM calls); `graph`
only makes the flow explicit and testable. LangGraph does **not** make a job faster. Design and decisions:
`docs/process/PLAN_AMENDMENT_LANGGRAPH.md` (A3) and `docs/process/PLAN_AMENDMENT_CYCLE7.md` (A13 Part 1, the port onto the cycle 1 to 6 pipeline).

Run with the graph orchestrator:

```bash
# 1. in .env (never commit it):
ORCHESTRATOR=graph
# 2. recreate the agent container so it picks the variable up:
make up                      # or: docker compose up -d --build agent
# 3. check it: the agent log shows one "graph_node" line per finished node (node name, outcome, seconds, no values)
make logs                    # look for "graph_node"
```

Rollback takes seconds and needs no rebuild: set `ORCHESTRATOR=classic` (or remove the line) and `make up`. With `classic`
LangGraph is never imported. The graph is not used when `AGENT_STUB_MODE` is on.

What is in the graph (text rendering of `compiled.get_graph().draw_mermaid()`, kept as a test snapshot in
`agent/tests/snapshots/plan_graph.mmd`; a dotted arrow is a conditional edge):

```
START -> start --(mode)--> brief_det   (hybrid, deterministic)
                      \--> brief_llm   (agentic)
brief_* -> spec_visa | spec_flights | spec_hotels | spec_itinerary | spec_dining | spec_essentials   (one parallel step,
           only the requested sections; none requested -> straight to budget)
spec_* -> budget (deferred join: budget + visa funds check)  --(mode)-->  overview_rule   (hybrid, deterministic)
                                                        \-->  synth_llm -> assemble_agentic -> finish   (agentic)
overview_rule -> usd_rate? -> enrich_prepare   (nearby day trips and seasonal rows; runs even with the LLM off)
enrich_prepare --(LLM on)--> enrich_gate <-> enrich_itinerary | enrich_visa_explain | enrich_dining | enrich_flights_summary
                                             | enrich_hotels | enrich_synth | enrich_lean_text | enrich_dining_deep (once)
enrich_prepare --(no LLM)--> enrich_finalize   (zero LLM calls)
enrich_gate (queue empty) -> enrich_finalize -> assemble_hybrid -> finish -> END
```

`enrich_gate` is the pure function `next_enrich_step`, which applies the eleven gate rules in the order the classic loop uses
(unknown step, dining depth once, tab not requested, LLM unreachable, no flights text, no visa documents, unreliable model, no lean
plan, phase cutoff); the classic `Enricher.run` calls the very same function, so the two orchestrators cannot drift apart in the gate.

Properties worth knowing:
- **No checkpointer at all** (not even in memory): jobs live in memory for 15 minutes, a restart loses them, and request data is never copied into a saver.
- **State holds control data only** (enums, booleans, step names, model tags, closed fallback codes). The request, brief, sections, URLs, prompts and model text live in the run context and in the `Job` workspace; a test serializes every intermediate state looking for planted sentinel strings (including a planted city name).
- **Telemetry is off, and the agent refuses to start otherwise.** `langchain-core` pulls in `langsmith` (never enabled). The image and compose set `LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2`, `LANGCHAIN_TRACING` and `LANGSMITH_OTEL_ENABLED` to `false`; startup raises if any of these is truthy or any `LANGSMITH_*`/`LANGCHAIN_*` key, endpoint or project variable is set (values are never printed). Ruff bans the risky imports; a test records and refuses every socket during a full job.
- Dependencies are hash-locked (`make lock`, installed with `--require-hashes --no-deps`); `make audit-py` runs pip-audit on them.
- **Parity is tested, not assumed:** 41 scenarios run through both orchestrators with the same scripted model and clock and are compared on 10 points (result JSON, status, ordered warnings, section status, agent status log, provenance, LLM call sequence, publish order, ordered fallback log lines, final budget); the five cycle snapshot suites and the orchestrator suites run on both.

### Per-task model routing

Defaults: every task uses the single tested model `qwen3:4b-instruct-2507-q4_K_M`, nothing is routed and nothing extra is listed or pulled.
`LLM_TASK_MODELS` (JSON, e.g. `{"DINING": ["small-model:1b", "qwen3:4b-instruct-2507-q4_K_M"]}`) maps a task to a ladder of tags. Tasks:
`PLANNER`, `SPECIALIST_VISA|FLIGHTS|HOTELS|ITINERARY|DINING|ESSENTIALS`, `SYNTH_AGENTIC`, `SYNTH`, `FLIGHTS_SUMMARY`, `ITINERARY`, `DINING`, `HOTELS`,
`VISA_EXPLAIN`, `MENU_READ`, `REVIEW_SUMMARY`, `LEAN_TEXT` (these four follow `LLM_MODEL_SYNTH`) and `ENTRY_EXTRACT` (the entry-rule fallback; follows `LLM_MODEL_SPECIALIST`).
Every tag must also be in `LLM_APPROVED_MODELS` or the agent refuses to start, and `make pull-models` pulls exactly `LLM_APPROVED_MODELS`
(empty = the three `LLM_MODEL_*` values). Adding a tag is a deliberate step: about 2.5 GB, and `make probe-llm MODEL=<tag>` must pass first.
A call moves to the next rung only when the model is missing, never on an invalid output or a timeout. Ollama keeps one model loaded, so a
second model costs a swap (`LLM_MODEL_SWAP_S`, seed 15 s) plus re-reading the prompt; the deadline scheduler adds that to its estimate.
Rule of thumb from the plan: add a second model only for a task where it gains at least 15 points of validity and the end-to-end p95 stays under 600 s.

`make bench-tasks MODELS="a b" TASKS="ITINERARY DINING"` (needs the stack running) measures validity, reject reasons, tokens, tok/s and the
real swap time with **installed models only**; it refuses to pull and exits naming a missing tag. Tasks: `ITINERARY DINING HOTELS SYNTH FLIGHTS_SUMMARY VISA_EXPLAIN LEAN_TEXT`
(`MENU_READ`, `REVIEW_SUMMARY` and `ENTRY_EXTRACT` read fetched page text and cannot be benchmarked offline). It prints no model text unless
`BENCH_ARGS="--show-samples 3"` (for the manual rubric). Results by tag: *not measured yet* (the benchmark has not been run).
