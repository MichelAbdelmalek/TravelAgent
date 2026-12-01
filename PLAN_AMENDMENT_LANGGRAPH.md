# PLAN amendment A3: LangGraph orchestration and per-task model routing

**Precedence:** this amendment overrides `PLAN.md`, `PLAN_AMENDMENT_OSS.md` (A1) and `PLAN_AMENDMENT_FLIGHTS.md` (A2, incl. A2.11) only where they describe *how the orchestration is sequenced* and *which model a step calls*. Everything else stands. These hard constraints are unchanged and must hold after every task: HMAC web<->agent, the SSRF guard (`services/netguard.py`, `tools/web.py`), the visa official-domain allowlist, URL provenance (agent and web), output sanitization, no PII in logs, prompts or graph state, `contracts/` as the single source of truth, only `web` publishes `127.0.0.1:8080`, `JOB_TIMEOUT_SECONDS=900`, the A2.2.2 status semantics (a job is `SUCCEEDED` when only the AI text is missing), and no model download without user approval.

**Facts this amendment is built on:**
- The stack runs only in Docker on an Apple M2 CPU: about 9.7 GiB RAM and no GPU. The `agent` container has `mem_limit: 1g` and `ollama` has 6g.
- Ollama keeps **one** model loaded (`OLLAMA_MAX_LOADED_MODELS=1`). Switching models means an unload, a load from the volume (seconds; T40 measures it) and the loss of the cached KV prefix that A2.11.1 relies on. Each extra Q4 4B model costs about 2.5 GB of disk.
- The default model is `qwen3:4b-instruct-2507-q4_K_M`. It is non-thinking and runs at about 9 tok/s generation and 25 tok/s prompt evaluation.
- The current orchestrator (`orchestration/orchestrator.py`) is mostly deterministic. It has three modes: `hybrid` (default), `agentic` and `deterministic`. The pieces are:
  - a deadline scheduler (`deadline.py`) and an enrichment phase (`enrich.py`) with the steps ITINERARY, DINING, SYNTH, FLIGHTS_SUMMARY and HOTELS;
  - the phase cutoff (`LLM_PHASE_CUTOFF_S=720`), `MODEL_UNRELIABLE` after 2 invalid outputs in a row, and the `LLMUnreachable` short-circuit;
  - publishing each section right after it validates (`_publish_tab`), provenance merging into `job.provenance`, and timeout recovery (`finalize_after_timeout`) that reads the `Job` workspace.
- About 710 Python tests mock the LLM through a fake `LLMClient.chat`.
- `agent/requirements.txt` today is **not yet hash-locked**: it holds 11 top-level pins, and `make lock` has not been run.

Items marked **[APPROVAL]** are collected in A3.10.

---

## A3.1 Goals, non-goals, honest assessment

**Goals**
1. Express the existing pipeline as an explicit LangGraph `StateGraph`. Every current step becomes a named node, and modes and gates become conditional edges. Behaviour stays the same (byte-identical `PlanResult` modulo ids and timestamps).
2. Keep the classic orchestrator working behind `ORCHESTRATOR=classic|graph` until parity tests and a Docker end-to-end run pass, with rollback by one env var.
3. Add a config-level **task -> model** map with a fallback ladder. By default every task uses the single tested model.
4. Add a minimal, hash-pinned dependency set with no telemetry. Tracing off must be provable by a test.

**Non-goals**
- LangChain chat-model wrappers (`langchain-openai`, `ChatOllama`), LangChain tools or agents, and `create_react_agent`. The existing `LLMClient`, `AgentRuntime`, tool registry, SSRF guard and validators stay. LangGraph only sequences them.
- LangSmith, LangGraph Platform/Server/Studio, `langgraph-cli` and `langgraph dev`.
- Persistent checkpoints, human-in-the-loop interrupts and resuming after restart.
- New output fields, SSE/streaming to the browser, and contract changes.
- Speed. LangGraph does not make a job faster on this hardware (see below).

**What LangGraph gives here**

| Capability | Value on this hardware |
|---|---|
| Explicit state graph with named nodes | **Real.** The flow in `run()` / `_run_deterministic_first()` and the 60-line loop in `Enricher.run` becomes a reviewable graph. A text-only `draw_mermaid()` diagram can go into the docs. |
| Conditional edges (mode, deadline, cutoff, `MODEL_UNRELIABLE`, unreachable) | **Real.** Today these are `if`/`continue` chains. They become one pure, unit-testable router function. |
| Parallel fan-out and join | **Neutral.** It is already `asyncio.gather`, and one Ollama slot plus `AGENT_CONCURRENCY=1` serialize the LLM anyway. |
| Retries (`RetryPolicy`) | **Not used.** `LLMClient` already retries connection errors and 5xx/429 (tenacity), and timeouts must never be retried (A2.2.5). A second retry layer would break the deadline maths. |
| Checkpointing and resume | **Not used** (A3.6). Jobs are in-memory, live for 15 minutes and are scrubbed on finish. |
| Streaming (`stream_mode="updates"`) | **Small.** It feeds node-transition logs (node name, seconds, enum outcome). Progress to the user stays `store.update_agent` (the web polls status). |
| Per-task model routing | Does not need LangGraph. It is a config change in `AgentRuntime`/`Enricher` (A3.5) and benefits both orchestrators. |

**What it costs**

| Cost | Size |
|---|---|
| Dependencies | It adds about 12-16 distributions, see A3.4. `langchain-core` hard-depends on `langsmith`, so tracing **code** ships even though it is never enabled. That is the main supply-chain cost. |
| Image and RAM | An estimated +25-50 MB in the image and +40-80 MB RSS at import. T31 measures both. The agent limit is 1 GiB. |
| API churn | LangGraph moved fast in 0.x and reached 1.0 in late 2025. Pin exact versions and upgrade deliberately. |
| Learning curve and debugging | Pregel supersteps, reducers and stack traces through the LangGraph runtime. |
| Migration risk | Two orchestrators for a while, plus a large parity matrix to keep green. |

**Verdict:** this is worth it for maintainability and to make the gate logic explicit and testable. It brings no performance benefit. If the user later decides the supply-chain cost outweighs readability, the T33 refactor (Enricher steps and a router function) keeps most of the clarity without LangGraph, and the plan stops after T33 at no loss.

---

## A3.2 Target graph design

### A3.2.1 State, context and data plane

Three layers, chosen so that nothing user-derived ever lives in serializable graph state:

| Layer | What | Where |
|---|---|---|
| **Graph state** (`PlanGraphState`, `TypedDict`) | Control data only: enums, counters, booleans and step names | `orchestration/graph/state.py` |
| **Run context** (`GraphContext`, a frozen dataclass passed via LangGraph `context=` (1.x runtime context), never in state) | `job`, `req`, `ctx: AgentContext`, `svc: Services`, `scheduler: DeadlineScheduler`, `enricher: Enricher`, `overview: Overview` holder | `orchestration/graph/context.py` |
| **Data plane** (unchanged) | `job.brief`, `job.sections`, `job.section_status`, `job.warnings`, `job.provenance`, `job.agents` | `jobs/store.py` `Job` |

Keeping the data plane in `Job` is deliberate. `finalize_after_timeout`, `_publish_tab`, `JobStore._scrub` and the status endpoint already read it, so timeout recovery and per-section publishing work unchanged and parity comes by construction.

`PlanGraphState` fields (the allowlist is fixed and checked by a test):
```
mode: Literal["hybrid","agentic","deterministic"]
selected: list[str]                          # Section enum values requested
outcomes: Annotated[list[NodeOutcome], add]  # {node, status: AgentStatus, error_code: AgentErrorCode|None, seconds: float}
use_llm: bool
enrich_queue: list[str]                      # remaining steps, from settings.enrich_steps
enrich_current: str | None
invalid_streak: int
llm_unreachable: bool
model_unreliable: bool
steps_run: list[str]; steps_skipped: list[str]
tab_reasons: dict[str, str]                  # step -> enum reason strings only (as today)
ai_tabs: list[str]; ai_overview: bool; ai_flights_summary: bool
last_model: str | None                       # model tag of the previous LLM call (swap estimate, A3.5)
```
**Never in state:** the `PlanRequest` or any field of it (travellers, nationality, residence, diet notes, accessibility, `user_notes`), the brief, section models, URLs, prompts, LLM input or output text, tokens of text, exception messages, job id. Model tags and step names are not PII.

### A3.2.2 Nodes (1:1 onto existing functions)

| Node | Wraps (existing) | Writes |
|---|---|---|
| `start` | `store.set_status(RUNNING)`, deadline = now + `job_timeout_seconds` | `mode`, `selected`, `use_llm`, `enrich_queue` |
| `brief_det` | `fallbacks.deterministic_brief` + PLANNER agent status | `job.brief` |
| `brief_llm` (agentic) | `Orchestrator._plan` (LLM planner, deterministic fallback inside) | `job.brief`, warnings, provenance |
| `spec_visa`, `spec_flights`, `spec_hotels`, `spec_itinerary`, `spec_dining`, `spec_essentials` | hybrid/deterministic: `_run_deterministic_specialist(cls)`, where `spec_flights` = `FlightAgent.build_deterministic` (flight research) and `spec_visa` = `build_visa_hybrid`; agentic: `_run_specialist(cls)` (cache, tool loop, fallback) | `job.sections[s]`, status, provenance, warnings |
| `budget` (`defer=True`, join) | `Orchestrator._budget` | budget held in context |
| `overview_rule` | `deterministic_overview` + `deterministic_highlights` | `ctx.overview` |
| `usd_rate` | `_usd_rate` (only if `use_llm` and a tab step is selected) | context |
| `enrich_gate` | **router only**, a pure function `next_enrich_step(state, scheduler, settings)` extracted from the `Enricher.run` loop | `enrich_current` or done |
| `enrich_itinerary`, `enrich_dining`, `enrich_hotels` | `Enricher._tab(step)` (`_call` -> `complete_text` -> validator -> `on_section` = `_publish_tab`) | section published immediately; streak/flags |
| `enrich_synth` | `Enricher._synth` | overview |
| `enrich_flights_summary` | `Enricher._flights_summary` | `flights.picks_summary` |
| `enrich_warnings` | extracted tail of `Enricher.run` (skip, unavailable, `MODEL_UNRELIABLE`, AI-written / rule-based warnings; deterministic mode drops `AI_SUMMARY_UNAVAILABLE`) | warnings |
| `synth_llm` (agentic) | `Orchestrator._synthesize` | draft |
| `assemble` | `postprocess.assemble` (hybrid: `SynthesisDraft` from overview + `deterministic_checklist`; agentic: `_assemble`) | result |
| `finish` | `Orchestrator._finish` (link check 60 s, best effort, then `set_result`) | job result |

### A3.2.3 Edges

```
start --(mode)--> brief_det                         [hybrid, deterministic]
start --(mode)--> brief_llm                         [agentic]
brief_* --(fan-out: list of spec_* for selected sections)--> spec_* (one superstep, parallel)
spec_* --> budget (deferred join: runs once, after all selected specialists)
budget --(mode)--> overview_rule                    [hybrid, deterministic]
budget --(mode)--> synth_llm --> assemble           [agentic]
overview_rule --(use_llm and tab selected)--> usd_rate --> enrich_gate
overview_rule --(else)--> enrich_gate
enrich_gate --(next_enrich_step)--> enrich_<step> --> enrich_gate   (loop)
enrich_gate --(queue empty)--> enrich_warnings --> assemble --> finish --> END
```
`next_enrich_step` reproduces the current checks **in today's order**. It pops the queue head and:
- skips an unknown step;
- skips a tab the user did not request;
- if `llm_unreachable`, marks the step skipped;
- skips FLIGHTS_SUMMARY when there is no flights text;
- if `model_unreliable` and the step is a tab, sets `tab_reasons[step]="MODEL_UNRELIABLE"`;
- if `_past_cutoff()`, marks the step skipped;
- otherwise routes to the node.

The deadline-scheduler decision (`sched.decide`) stays **inside** `Enricher._call`, exactly as today, because it needs the real prompt token estimate. A step that `decide` rejects returns `OUTCOME_SKIPPED`. In deterministic mode `use_llm=False`, so the gate goes straight to `enrich_warnings`. That gives zero LLM calls, and a test asserts it. `recursion_limit = 40` (about 12 fixed nodes plus at most 5 loop rounds times 2).

### A3.2.4 How the cross-cutting rules map

| Rule | Mapping |
|---|---|
| Per-node timeouts | Unchanged and **inside** the nodes: `asyncio.wait_for(..., deterministic_stage_timeout_s / agent_timeout_seconds)` and `_call`'s `min(budget_s, 2*est+15, llm_timeout_s)`. The graph-level `step_timeout` is not used, because one value cannot express these. |
| LLM phase cutoff | In `next_enrich_step` via `Enricher._past_cutoff()` (same clock, same scheduler instance). |
| Deadline scheduler and EWMA | One `DeadlineScheduler` per job in the context. `observe()` keeps its current place in `_call`. |
| `MODEL_UNRELIABLE` | The step node returns its outcome. A reducer-free update sets `invalid_streak` (reset on valid, +1 on invalid, unchanged on timeout or skip) and sets `model_unreliable` at 2. This is the same table as `Enricher.run`. |
| `LLMUnreachable` | Caught in the step node and sets `llm_unreachable=True`. The gate marks all later steps skipped. The warning is emitted in `enrich_warnings`. |
| Provenance merge | Unchanged. `job.provenance.merge(trace.seen_urls)` in the specialist nodes, `_publish_tab` registers server-built URLs, and `assemble` runs the provenance check. URLs never go through graph state. |
| Section publishing | Unchanged. `on_section=_publish_tab` writes `job.sections` and `section_status` and appends the AI-written warning **inside** the step node, before the node returns. So a timeout in the next node keeps it. |
| Progress and agent status | Unchanged. Nodes call `store.update_agent` with the same fixed strings, and the status endpoint is unchanged. `astream(stream_mode="updates")` is consumed only to log `{"event":"graph_node","node":..,"seconds":..,"outcome":..}`, never values. |
| Job timeout | Unchanged. `JobRunner` wraps `graph.ainvoke` in `asyncio.wait_for(900)`. Cancellation propagates into the running node(s). Then `GraphOrchestrator.finalize_after_timeout` = the classic implementation (it reads `Job`, not graph state). |
| Cancellation and shutdown | `job.task.cancel()` raises `CancelledError` in `ainvoke`. LangGraph cancels the in-flight parallel tasks and the runner sets `CANCELLED`. A test asserts no node keeps running after cancel. |
| Error codes | `error_code_for()` unchanged. Node functions catch exactly what the classic methods catch. Anything else propagates and the runner logs only the class name as `INTERNAL`. |
| Callbacks and tracing | `ainvoke(..., config={"callbacks": [], "recursion_limit": 40})`. No `RunnableConfig` tags or metadata carry data. |

---

## A3.3 Strangler migration, parity and rollback

**Flag:** `ORCHESTRATOR=classic|graph` (`config.py`, compose, `.env.example`). The default is `classic` until T42 passes and the user approves the flip **[APPROVAL]**. `main.py` picks `GraphOrchestrator(svc)` or `Orchestrator(svc)`. `AGENT_STUB_MODE` still wins. `app.orchestration.graph` is imported **lazily**, only when `ORCHESTRATOR=graph`, so an import-time problem in LangGraph cannot affect `classic`.

**Phases**
1. **Refactor without behaviour change (T33).** Split `Enricher.run` into `next_enrich_step()` (pure router), `run_step(step)` and `finalize_warnings()`, with `Enricher.run` composing them. Make the `Orchestrator` step methods callable independently. The classic path then runs the *same* functions the graph nodes call. All ~710 tests must stay green with no test edits.
2. **Phase A (T34).** Graph with the enrichment as **one** node calling `Enricher.run`. This gives parity of everything around it.
3. **Phase B (T36).** Split into the gate and per-step nodes (A3.2.3).
4. **Phase C (T37).** Agentic branch.

**Parity strategy**
- `conftest.py` gets a fixture `orchestrator_cls` parametrized over `["classic", "graph"]`. `make_env`/`run_job` in `test_orchestrator_hybrid.py`, `test_enrich_tabs.py` (orchestrator tests) and `test_orchestrator.py` use it, so each existing scenario runs on both.
- New `tests/test_graph_parity.py` runs a scenario matrix through both with the same `FakeLLM` script, the same fake clock (injected into `DeadlineScheduler`) and the same mock transports. The matrix covers:
  - mode {hybrid, deterministic, agentic};
  - LLM {ok, down, invalid twice, invalid-valid-invalid, slow -> deadline skip, past cutoff, token budget};
  - sections {all, no ITINERARY/DINING, FLIGHTS only};
  - builder failure;
  - job timeout during step 3 of the enrichment;
  - cancellation.
- It compares:
  1. the normalized `PlanResult` JSON (drop `job_id`, `generated_at`, durations);
  2. `job.status`;
  3. the **ordered** list of warning codes and messages;
  4. `section_status`;
  5. the sequence of `(agent, status, message, error_code)` from a recording `JobStore`;
  6. the `job.provenance` set;
  7. the LLM call sequence (model, max_tokens, sha256 of system+user, response_format name);
  8. the order and sections of the `_publish_tab` calls.
- Gate: 100 % identical on the whole matrix and on the parametrized suites. A difference is a bug in the graph, never a reason to update a golden file.

**Rollback:** set `ORCHESTRATOR=classic` in `.env` and `make up`. That takes seconds and needs no rebuild. If the dependency itself must go (an audit finding with no fix), revert the T31 commit (`pyproject.toml`, `requirements.txt`). The graph package is lazy, so `classic` has no import of it. `classic` is deleted only in T44, after a separate approval.

---

## A3.4 Dependency plan

**Direct runtime pins (add to `pyproject.toml`):**
- `langgraph==<X>`
- `langchain-core==<Y>`, pinned explicitly so it cannot float.

`<X>`/`<Y>` = the newest 1.x releases that are at least 14 days old on the day of T31, recorded in this section by T31. Floor: `langgraph-checkpoint>=3.0`, because the 2025 advisory on the checkpoint serializer was fixed in 3.0 (pip-audit must confirm). **Nothing else from LangChain:** no `langchain`, `langchain-community`, `langchain-openai`, `langchain-ollama`, `langgraph-checkpoint-sqlite/postgres`, `langgraph-cli` or `langgraph-api`.

**Expected transitive set** (verify against the lock; the T31 licence test is authoritative):

| Package | Pulled by | Licence |
|---|---|---|
| langgraph, langgraph-checkpoint, langgraph-prebuilt, langgraph-sdk | langgraph | MIT |
| langchain-core | langgraph | MIT |
| langsmith | langchain-core (hard dependency; **never enabled**) | MIT |
| jsonpatch, jsonpointer | langchain-core | BSD-3-Clause |
| packaging | langchain-core, langsmith | Apache-2.0 / BSD-2-Clause |
| tenacity (already pinned 9.0.0; langchain-core needs `>=8.1,!=8.4.0,<10`) | langchain-core | Apache-2.0 |
| PyYAML (already 6.0.2), pydantic (already 2.10.4; needs >=2.7.4), typing-extensions, httpx (already) | several | MIT / BSD |
| ormsgpack | langgraph-checkpoint | Apache-2.0 OR MIT |
| xxhash | langgraph | BSD-2-Clause |
| orjson | langsmith, langgraph-sdk | Apache-2.0 OR MIT |
| requests, requests-toolbelt, urllib3, idna, charset-normalizer, certifi | langsmith | Apache-2.0 / MIT / BSD / MPL-2.0 (certifi, already present via httpx) |
| zstandard | langsmith | BSD-3-Clause |

If the resolver moves an existing pin (pydantic, tenacity, httpx), that is a finding to report, not something to accept silently. A new licence outside {MIT, BSD-2/3, Apache-2.0, ISC, PSF, MPL-2.0} blocks T31.

**Locking and installing**
1. T30 first runs `make lock` on the **current** deps and commits the hashed `requirements.txt` as the baseline.
2. T31 adds the two pins and runs `make lock` again. Review the diff package by package.
3. The Dockerfile `base` stage changes to `pip install --require-hashes --no-deps -r requirements.txt`. The lock is complete, so `--no-deps` stops any unlocked transitive dependency.
4. `make audit` (`pip-audit -r requirements.txt`) must be clean, with no ignores.

The dev dependencies in the `test` stage are still installed unhashed. That is a pre-existing LOW gap and out of scope.

**Telemetry off, proven**
1. **Env, defence in depth.** The Dockerfile `base` stage and compose `agent.environment` set `LANGSMITH_TRACING=false`, `LANGCHAIN_TRACING_V2=false`, `LANGCHAIN_TRACING=false` and `LANGSMITH_OTEL_ENABLED=false`. API keys are not set.
2. **Fail closed at startup.** `create_app` calls `assert_no_tracing(os.environ)`. It raises `RuntimeError("LangSmith/LangChain tracing must stay disabled")` if any of these is truthy or non-empty: `LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2`, `LANGCHAIN_TRACING`, `LANGSMITH_API_KEY`, `LANGCHAIN_API_KEY`, `LANGSMITH_ENDPOINT`, `LANGCHAIN_ENDPOINT`, `LANGSMITH_PROJECT`, `LANGCHAIN_PROJECT`, `LANGSMITH_OTEL_ENABLED`. Values are never echoed.
3. **Imports banned in code.** Ruff `TID251` (banned-api) bans `langsmith`, `langchain`, `langchain_community`, `langchain_openai`, `langchain_ollama`, `langgraph_sdk` and `langgraph.checkpoint.*` savers other than in-memory. Add `"TID"` to `select`. `draw_mermaid_png` is also banned, because it calls a remote renderer. Only text `draw_mermaid()` is allowed, in tests and docs.
4. **Tests (T32).**
   - `test_no_telemetry.py` runs a full graph job with the env from (1). It patches `socket.socket.connect` / `socket.create_connection` / `getaddrinfo` to **record and refuse** every destination that is not one of the test's mock transports, and asserts zero attempts.
   - It asserts `langsmith.utils.tracing_is_enabled()` is `False` (the only place `langsmith` may be imported is this test).
   - It asserts that `create_app` raises for each variable in (2) set to a truthy or non-empty value.
   - It asserts that no `langsmith` background thread exists after the job (`threading.enumerate()` names).
   - `make test-py` already runs with `--network none`, and the socket recorder makes the check meaningful there.
   - Note that the `agent` container sits on the `egress` network (web_fetch needs it), so network isolation alone is **not** proof. The proof is (2) plus (4).

**Disk, image and RAM:** T31 records `docker image inspect travelagent-agent:local --format '{{.Size}}'` before and after, plus the agent's idle RSS (`docker stats`). Acceptance: at most +60 MB image and at most +100 MB RSS, with the agent still under its 1 GiB limit during the E2E job.

---

## A3.5 Per-task model routing

**Config (`config.py`, compose, `.env.example`):**
- `LLM_TASK_MODELS`: a JSON object `{task: [model, fallback, ...]}`. The default is `{}`.
  - Tasks are `PLANNER`, `SPECIALIST_VISA|FLIGHTS|HOTELS|ITINERARY|DINING|ESSENTIALS` (agentic), `SYNTH_AGENTIC`, `SYNTH`, `FLIGHTS_SUMMARY`, `ITINERARY`, `DINING` and `HOTELS`.
  - A task that is not in the map resolves to the existing role variable: `LLM_MODEL_PLANNER`, `LLM_MODEL_SPECIALIST`, or `LLM_MODEL_SYNTH` for the enrichment steps.
  - All three default to `qwen3:4b-instruct-2507-q4_K_M`, so **every task uses the single tested model by default**.
- `LLM_APPROVED_MODELS`: comma-separated. The default is the union of the three role variables. Startup validation rejects any tag in `LLM_TASK_MODELS` that is not approved or does not match `^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$`.
- `scripts/pull-models.sh` pulls exactly `LLM_APPROVED_MODELS`, and only that. **No model is downloaded unless the user adds it to `LLM_APPROVED_MODELS`.** Each addition is its own approval (A3.10) and costs about 2.5 GB.
- `LLM_MODEL_SWAP_S`: the measured load time (seed 15 s until T40 measures it).

**Resolution (`llm/routing.py`, used by `Enricher._call`, `PlannerAgent`, `BaseSpecialist.run` and `SynthesizerAgent`):**
- `resolve(task) -> list[str]`, in ladder order.
- At startup, and at most every 10 minutes, the agent lists the locally available models (`GET {LLM_BASE_URL}/models` on the internal `llm` network; it never pulls). Rungs that are missing are dropped and logged by tag only.
- The call goes to the first available rung. It moves to the next rung **only** on "model not found / not loaded" (HTTP 404/400 with a model error). It does not move on an invalid output or a timeout, because a swap mid-deadline costs more than the rule-based fallback. When no rung is left, it raises `LLMUnreachable` semantics for that task only (a new `ModelUnavailable` subclass). The step keeps its deterministic content.
- The cache key in `_run_specialist` uses the resolved model, not `llm_model_specialist`.

**Swap-aware scheduling:**
- `DeadlineScheduler.decide(prompt_tokens, max_tokens, model)` adds `LLM_MODEL_SWAP_S + prompt_tokens/prompt_tps` (the prefix cache is lost) when `model != state.last_model`.
- The EWMA `gen_tps` and seeds are kept **per model** (`LLM_EXPECTED_GEN_TPS` is the default for unknown models).
- The step order stays `LLM_ENRICH_STEPS`, because order is priority under the deadline. Steps are not reordered to group models, since that would silently change which tabs survive a short deadline.

**Probe per model:** `make probe-llm MODEL=<tag>` (A2.11.1 P1-P3) must pass on the user's machine before a tag goes into `LLM_APPROVED_MODELS`. README records the probe result and tok/s per tag.

**Decision rule: when is a second model worth it?** Add model M for task T only if **all** of these hold on the benchmark below:
1. M passes P1-P3.
2. The validity rate on T improves by **≥ 15 points absolute** (for example 75 % to 90 %), **or** the rubric score improves by ≥ 1.0 on a 5-point scale with validity not worse.
3. The **end-to-end** p95 job time with the swap included is ≤ 600 s, and the enrichment phase fits before `LLM_PHASE_CUTOFF_S` in ≥ 95 % of runs.
4. The extra disk (about 2.5 GB) is acceptable to the user.

Rough cost at today's figures, for estimation only until T40 measures it: each swap costs `LLM_MODEL_SWAP_S` (about 10-20 s) plus re-evaluating about 1,000 shared-prefix tokens at 25 tok/s (about 40 s). That is roughly **50-60 s per swap**. One model for one tab in the middle of the order means 2 swaps, about 2 minutes of the 12-minute LLM window. Below the 15-point threshold this almost never pays off. **If the single model meets the targets, keep one model.** That is the user's stated preference and the default.

**Benchmark method (`scripts/bench_tasks.py`, `make bench-tasks MODELS="a b" TASKS="ITINERARY DINING ..."`):**
- It runs inside the agent container against the internal Ollama and uses **only models already present**. It refuses to pull and exits with a message naming the missing tag.
- Inputs: the synthetic request fixtures from `tests/tabs_fixtures.py` and `contracts/examples` (no real user data), 5 trip shapes × 4 repeats × temperature 0 and 0.2, through the production `complete_text` path (same schema mode and extra_body).
- Metrics per (model, task): validity under the production validators (`validate_itinerary/dining/hotels`, `parse_overview_json`, `validate_flights_summary`), the distribution of reject reasons, completion tokens, wall time, tok/s, and `finish_reason`.
- Swap time is measured by alternating models and timing the first call after a switch against a warm call.
- Rubric (manual, 5-point, by the user on 10 sampled outputs per cell): usefulness, diet compliance and no invented prices.
- Output is a Markdown table on stdout (no prompt or output text unless `--show-samples`, which is local only). Results go into README.

---

## A3.6 Checkpointing decision

**Decision: no checkpointer** (`graph.compile()` without `checkpointer=`). This is not `InMemorySaver` either.
- No requirement needs resume. Jobs are in-memory, a restart already loses them (SECURITY.md: "jobs and results are in memory only"), and the 900 s timeout recovery uses the `Job` workspace.
- A checkpointer stores a copy of the state after every superstep. Even with a PII-free state, that duplicates memory and adds a serializer (the subject of a 2025 advisory) to the attack surface.
- Persistent savers (sqlite/postgres) would write travel data to disk, which goes against "request data dropped when a job finishes". They are banned (A3.4) and need an explicit **[APPROVAL]** to revisit.
- Tests assert `compiled.checkpointer is None` and that no `langgraph.checkpoint.sqlite|postgres` module is importable in the image.

---

## A3.7 Tests to add

| File | Covers |
|---|---|
| `tests/test_graph_parity.py` | The A3.3 matrix, classic vs graph, 8 comparison points |
| `conftest.py` (`orchestrator_cls` param) | The existing hybrid, enrich-tabs and orchestrator suites run on both orchestrators |
| `tests/test_graph_structure.py` | Node set equals A3.2.2; edges for each mode; agentic does not reach `enrich_*`; deterministic makes zero LLM calls; `recursion_limit`; `checkpointer is None`; `draw_mermaid()` text snapshot |
| `tests/test_enrich_router.py` | `next_enrich_step` as a pure function: every branch of today's loop (unknown, unrequested, unreachable, no flights text, unreliable -> reason, cutoff) and the order |
| `tests/test_graph_state_pii.py` | State keys equal the allowlist. Serializing every intermediate state (via `astream(stream_mode="values")`) contains none of the sentinel strings planted in the request (nationality "ZZ-SENTINEL", notes, diet free text, accessibility notes) |
| `tests/test_graph_runtime.py` | Job timeout mid-enrichment keeps tabs published before the cut (graph); cancellation stops all nodes and sets `CANCELLED`; an unexpected node exception becomes `INTERNAL` with the class name only in logs; `graph_node` log lines carry no values |
| `tests/test_no_telemetry.py` | A3.4 telemetry proofs (socket recorder, env guard for each variable, `tracing_is_enabled() is False`, no langsmith thread) |
| `tests/test_licences.py` | `importlib.metadata` for every installed distribution: licence is in the allowlist; fails on unknown |
| `tests/test_model_routing.py` | Default resolves every task to the single model; the map overrides; unapproved or invalid tag rejected at startup; ladder moves only on model-not-found, not on invalid or timeout; per-model EWMA; swap penalty in `decide`; cache key uses the resolved model; `pull-models.sh` list equals the approved list (shell-free parse test) |
| `tests/test_logging_redaction.py` (extend) | Graph run logs contain no prompt, output, URL or request field |

---

## A3.8 Risks

| Severity | Risk | Mitigation |
|---|---|---|
| HIGH | **Telemetry or tracing leaking trip data** through `langsmith` (a hard transitive dependency) if an env var is set | Fail-closed startup guard, env defaults off, banned imports, socket-recorder test, no callbacks passed, PII-free state |
| HIGH | **Supply chain**: about 15 new distributions, fast-moving upstream | Exact pins plus hashes, `--require-hashes --no-deps`, pip-audit clean, licence test, 14-day release age, upgrades only as reviewed lock diffs |
| MEDIUM | Behaviour drift between orchestrators (status, warnings, publishing order) | T33 shared functions, 100 % parity gate, default `classic` until T42 |
| MEDIUM | Timeout or cancellation semantics differ inside the LangGraph runtime (a node keeps running after cancel; a lost published tab) | Data plane stays in `Job`; publishing inside the node; explicit cancel and timeout tests |
| MEDIUM | Model swaps silently eat the deadline once routing is used | Swap-aware `decide`, single model by default, measured decision rule, ladder does not swap on invalid output |
| MEDIUM | PII reaching graph state or a future checkpointer | State allowlist test, sentinel test, no checkpointer, request only in context |
| LOW | Image and RAM growth pushes the agent over 1 GiB | T31 measurement and acceptance limits |
| LOW | Upstream API change (`context=`, `defer=`) on upgrade | Pinned; `test_graph_structure.py` catches it; fall back to `config["configurable"]` |
| LOW | Learning curve and harder stack traces | Thin nodes that call existing functions; node-transition logs |
| INFO | Unexpected new model download | `pull-models.sh` limited to `LLM_APPROVED_MODELS`; bench refuses to pull |

---

## A3.9 Ordered task list

Each task ends with `make test-py` green and `make lint` clean, plus `make audit` from T30 on. No contract change is planned: `contracts/`, the Pydantic models and the Java records stay untouched, and `/v1/capabilities` `models` keeps its three keys.

| # | Task | Files | Acceptance criteria |
|---|---|---|---|
| T30 | Hash-lock the baseline | `agent/requirements.txt` (`make lock`), `agent/Dockerfile` (`--require-hashes --no-deps`) | Every line hashed; image builds; `make audit` clean; all existing tests green |
| T31 | Add LangGraph deps **[APPROVAL]** | `agent/pyproject.toml`, `agent/requirements.txt`, `tests/test_licences.py`, this file (record versions, sizes) | Only `langgraph` + `langchain-core` direct; lock diff reviewed; no existing pin moved (or reported); pip-audit clean; licences in allowlist; image ≤ +60 MB, RSS ≤ +100 MB |
| T32 | Telemetry off, proven | `app/main.py` (`assert_no_tracing`), `app/telemetry_guard.py`, `agent/Dockerfile`, `docker-compose.yml`, `.env.example`, `pyproject.toml` (ruff `TID`, banned-api), `tests/test_no_telemetry.py` | A3.4 tests pass; the app refuses to start with any tracing variable set |
| T33 | Refactor without behaviour change | `orchestration/enrich.py` (`next_enrich_step`, `run_step`, `finalize_warnings`), `orchestration/orchestrator.py` (independently callable steps), `tests/test_enrich_router.py` | All existing tests green **without edits**; router tests pass |
| T34 | Graph Phase A plus flag | new `orchestration/graph/{__init__,state,context,nodes,build}.py`, `GraphOrchestrator` (run, `finalize_after_timeout` = classic), `config.py` (`orchestrator: Literal["classic","graph"]="classic"`), `main.py` (lazy import), compose, `.env.example` | Hybrid and deterministic run end to end on the graph with the enrichment as one node; `ORCHESTRATOR=classic` unchanged |
| T35 | Parity harness | `tests/conftest.py`, `tests/test_graph_parity.py`, the parametrized existing suites | 100 % parity on hybrid and deterministic scenarios |
| T36 | Graph Phase B (enrich gate) | `orchestration/graph/nodes.py`, `build.py` | Per-step nodes and the router; the full parity matrix is green, including timeout mid-enrichment and `MODEL_UNRELIABLE` |
| T37 | Graph Phase C (agentic) | `orchestration/graph/build.py`, `nodes.py` | The agentic parity scenarios are green |
| T38 | Structure, PII and runtime tests | `tests/test_graph_structure.py`, `test_graph_state_pii.py`, `test_graph_runtime.py`, `test_logging_redaction.py` | All pass; `checkpointer is None`; no values in `graph_node` logs |
| T39 | Per-task model routing | new `llm/routing.py`, `config.py` (`LLM_TASK_MODELS`, `LLM_APPROVED_MODELS`, `LLM_MODEL_SWAP_S`), `orchestration/deadline.py` (per-model EWMA, swap), `orchestration/enrich.py`, `orchestration/planner.py`, `orchestration/synthesizer.py`, `agents/base.py`, `orchestration/orchestrator.py` (cache key), `agents/runtime.py` (`ModelUnavailable`), `scripts/pull-models.sh`, compose, `.env.example`, `tests/test_model_routing.py` | The default config is byte-identical in behaviour (the parity suite still green on both orchestrators); routing tests pass; nothing new is pulled |
| T40 | Task benchmark | new `scripts/bench_tasks.py`, `Makefile` (`bench-tasks`), README | It runs with the installed model only and refuses to pull; records validity, tok/s and the measured `LLM_MODEL_SWAP_S` |
| T41 | Docs | `README.md` (flag, graph diagram as text, routing, bench), `SECURITY.md` (A3.8 HIGH rows, telemetry statement, licences), `CLAUDE.md` status | Docs match behaviour |
| T42 | End-to-end in Docker (manual) | none | The A2.11 T29 job run with `ORCHESTRATOR=classic` and then `graph`: same status, same warning codes, same sections; graph wall time within ±5 %; no outbound connection to `*.langchain.com` / `*.smith.langchain.com` (check `docker compose logs` and the socket test); no prompt or output text in the logs |
| T43 | Flip default to `graph` **[APPROVAL]** | `config.py`, compose, `.env.example`, README | After T42 and user approval |
| T44 | Remove classic (later) **[APPROVAL]** | `orchestration/orchestrator.py` (keep `Services`, `StubOrchestrator`, `finalize_after_timeout` helpers), the parity fixture | After 2 weeks or 20 clean graph jobs with no rollback |

---

## A3.10 Decisions needing user approval (architecture and security only)

1. **New dependencies:** `langgraph` and `langchain-core`, plus about 12-16 transitive packages (A3.4), including `langsmith` (a hard dependency, never enabled). All are MIT/BSD/Apache-class licences, hash-pinned and pip-audited. The alternative is to stop after T33 (a router refactor without LangGraph).
2. **Telemetry policy:** LangSmith and LangChain tracing are permanently off. The app **refuses to start** if any tracing or LangSmith variable is set. No LangGraph Platform, Studio or CLI, and no remote Mermaid rendering.
3. **No checkpoint persistence:** no checkpointer at all (not even in-memory), so no resume after restart. Any persistent saver would need a new decision.
4. **Flag default:** `ORCHESTRATOR=classic` until parity (T35-T37) and the Docker E2E (T42) pass. Then flip to `graph` (T43), and later remove classic (T44). Each step needs its own approval.
5. **Model downloads:** only tags in `LLM_APPROVED_MODELS` are ever pulled. Each new tag (about 2.5 GB, its licence, its probe result) is approved per model. The default stays one model for every task.

---

## A3.11 Implementation notes (branch `langgraph`; measured, not estimated)

### T31 acceptance notes (2026-12-01)

**Pins.** Direct: `langgraph==1.2.22` (released 2026-11-14) and `langchain-core==1.8.2` (2026-11-17). Both are the newest 1.x releases that are at least 14 days old on 2026-12-01. `langgraph-checkpoint==4.3.2` (floor `>=3.0` met) is installed only as a LangGraph dependency and is never used: there is no checkpointer.

**Release-age policy for transitives.** `make lock` passes `-c agent/lock-constraints.txt`, which holds the new transitive packages at the newest release that is at least 14 days old (`langsmith==0.15.0`, `httpx2==2.16.2`, `httpcore2==2.16.2`, `jsonpatch==1.47`, `langchain-protocol==0.0.21`, `packaging==26.3`, `uuid-utils==0.19.0`, `langgraph-prebuilt==1.1.2`). Pre-existing pins are not constrained.

**Lock diff against the T30 baseline: 20 new distributions (2 direct, 18 transitive), and no existing pin moved.**
New: `httpcore2, httpx2, jsonpatch, jsonpointer, langchain-core, langchain-protocol, langgraph, langgraph-checkpoint, langgraph-prebuilt, langgraph-sdk, langsmith, orjson, ormsgpack, packaging, requests, requests-toolbelt, truststore, uuid-utils, xxhash, zstandard`. That is more than the 12-16 estimated in A3.4. Not in the A3.4 expectation: `httpx2` and `httpcore2` (a second HTTP client pulled by `langsmith`), `langchain-protocol`, `truststore` and `uuid-utils`. `urllib3`, `idna`, `charset-normalizer`, `certifi`, `pyyaml`, `tenacity`, `pydantic` and `httpx` were already locked and kept their versions.

**pip-audit** (`make audit-py`): "No known vulnerabilities found", no ignores.

**Image size** (`docker build --target runtime`): baseline 240,786,597 bytes; with LangGraph 287,789,315 bytes. That is **+47,002,718 bytes (+47.0 MB; limit 60 MB)**.

**RSS at import.** A Python process with `app.main` imported has 75,920 KiB RSS. After also importing `langgraph.graph` and `langchain_core` it has 107,544 KiB, which is **+31.6 MB** (limit 100 MB). Under `ORCHESTRATOR=classic` LangGraph is never imported (lazy), so classic RSS is unchanged. The graph-mode figure during a job is recorded under T34 below.

**Licences as found by `tests/test_licences.py`** (read from `importlib.metadata` in the image, for every distribution in the lock):

| Distribution | Version | Licence as declared | In allowlist |
|---|---|---|---|
| annotated-doc | 0.0.7 | MIT | yes |
| annotated-types | 0.8.0 | MIT | yes |
| anyio | 4.16.0 | MIT | yes |
| cachetools | 5.5.0 | MIT License | yes |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) | yes |
| charset-normalizer | 3.5.3 | MIT | yes |
| click | 8.5.1 | BSD-3-Clause | yes |
| courlan | 1.5.0 | Apache-2.0 | yes |
| dateparser | 1.5.1 | BSD-3-Clause | yes |
| distro | 1.9.0 | Apache Software License | yes |
| fastapi | 0.133.1 | MIT | yes |
| h11 | 0.16.0 | MIT License | yes |
| htmldate | 1.11.0 | Apache-2.0 | yes |
| httpcore | 1.0.9 | BSD-3-Clause | yes |
| httpcore2 | 2.16.2 | BSD-3-Clause | yes |
| httptools | 0.9.0 | MIT | yes |
| httpx | 0.28.1 | BSD License | yes |
| httpx2 | 2.16.2 | BSD-3-Clause | yes |
| idna | 3.20 | BSD-3-Clause | yes |
| jiter | 0.19.0 | MIT | yes |
| jsonpatch | 1.47 | BSD-3-Clause | yes |
| jsonpointer | 3.12 | BSD-3-Clause | yes |
| justext | 3.0.2 | BSD License | yes |
| langchain-core | 1.8.2 | MIT License | yes |
| langchain-protocol | 0.0.21 | MIT License | yes |
| langgraph | 1.2.22 | MIT | yes |
| langgraph-checkpoint | 4.3.2 | MIT | yes |
| langgraph-prebuilt | 1.1.2 | MIT | yes |
| langgraph-sdk | 0.4.14 | MIT | yes |
| langsmith | 0.15.0 | MIT | yes |
| lxml | 6.2.1 | BSD-3-Clause | yes |
| lxml-html-clean | 0.4.7 | BSD-3-Clause | yes |
| openai | 1.58.1 | Apache-2.0 | yes |
| orjson | 3.13.0 | MPL-2.0 AND (Apache-2.0 OR MIT) | yes |
| ormsgpack | 1.13.1 | Apache-2.0 OR MIT | yes |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause | yes |
| pycountry | 24.6.1 | GNU Lesser General Public License v2 (LGPLv2) | EXCEPTION |
| pydantic | 2.10.4 | MIT | yes |
| pydantic-core | 2.27.2 | MIT License | yes |
| pydantic-settings | 2.7.1 | MIT | yes |
| python-dateutil | 4.0.0 | BSD-3-Clause | yes |
| python-dotenv | 1.2.4 | BSD-3-Clause | yes |
| pytz | 2026.6 | MIT License | yes |
| pyyaml | 6.0.2 | MIT License | yes |
| regex | 2026.11.30 | Apache-2.0 AND CNRI-Python | EXCEPTION |
| requests | 2.34.2 | Apache Software License | yes |
| requests-toolbelt | 1.0.0 | Apache Software License | yes |
| sniffio | 1.3.1 | MIT License + Apache Software License | yes |
| starlette | 1.10.0 | BSD-3-Clause | yes |
| tenacity | 9.0.0 | Apache Software License | yes |
| tqdm | 4.70.1 | MPL-2.0 AND MIT | yes |
| trafilatura | 2.0.0 | Apache Software License | yes |
| truststore | 0.10.5 | MIT | yes |
| typing-extensions | 4.16.0 | PSF-2.0 | yes |
| typing-inspection | 0.4.5 | MIT | yes |
| tzdata | 2026.6 | Apache-2.0 | yes |
| tzlocal | 5.4.5 | MIT | yes |
| urllib3 | 2.8.0 | MIT | yes |
| uuid-utils | 0.19.0 | BSD-3-Clause | yes |
| uvicorn | 0.34.0 | BSD License | yes |
| uvloop | 0.23.0 | Apache Software License + MIT License | yes |
| watchfiles | 1.3.0 | MIT License | yes |
| websockets | 17.4 | BSD-3-Clause | yes |
| xxhash | 4.1.0 | BSD-2-Clause | yes |
| zstandard | 0.25.0 | BSD-3-Clause | yes |

Allowlist: MIT, BSD-2-Clause, BSD-3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0. Two **pre-existing** distributions (not added by this migration) are outside it and are pinned as exceptions in the test, matched on the exact declared licence so a change fails the test: `pycountry` (LGPL-2.1, used unmodified as a library) and `regex` (Apache-2.0 AND CNRI-Python, a permissive Python-style licence). The project owner should decide whether those two stay. No distribution added by this migration is outside the allowlist. Dev-only packages (pytest, ruff, mypy, pip-audit and their dependencies) are checked by the same test and pass.

### T34 measurements: graph mode (2026-12-01, runtime image built from the branch)

| Measure | classic | graph | delta |
|---|---|---|---|
| Image size (`--target runtime`) | 287,835,226 bytes (branch, with the dependencies) | same image | +47,048,629 bytes over the T30 baseline of 240,786,597 (limit +60 MB: met) |
| Idle RSS of PID 1 (uvicorn, `docker run --memory 1g`) | 84,772 KiB | 117,512 KiB | +32,740 KiB (limit +100 MB: met); `docker stats` showed 67.84 MiB and 99.04 MiB |
| Peak RSS of one full hybrid job, in process (mock transports, scripted LLM) | 89,092 KiB | 121,716 KiB | +32,624 KiB |

Not measured: the agent's RSS during a real end-to-end job on the stack (T42, needs the running stack and Ollama). The agent limit is 1 GiB; the figures above leave a large margin, but the E2E criterion ("still under 1 GiB during the E2E job") is **unverified**.

### Implementation notes T33-T40 (what was built, and where it differs from the text above)

- **T33 refactor.** `Enricher.run` is now `begin` / `route` / `run_step` / `finalize_warnings`, with the gate as the pure function `next_enrich_step(state, past_cutoff, *, enabled_tabs, has_flights_text)` returning a `GateDecision`. The deterministic-first flow of the orchestrator is split into `_det_brief`, `_overview_rule`, `_synth_status_start`, `_assemble_hybrid` and `_scheduler`. No existing test was edited in this commit (all 725 existing tests stayed green).
- **Graph shape.** `assemble` is two nodes, `assemble_hybrid` and `assemble_agentic`. `GraphOrchestrator` subclasses `Orchestrator`, so every step method and `finalize_after_timeout` are literally the classic ones. `overview_rule` also performs the "Writing/Building the summary" status update that precedes the enrichment in classic, so the recorded status sequence is identical. Specialists fan out with `Send` packets, because plain node names are scheduled alphabetically and would start the specialists in a different order than classic (that order shows in the progress log).
- **State is a projection.** The `EnrichRun` (request-derived objects) and the scheduler live in the run context; after each enrichment node the control-only fields are projected into `PlanGraphState`; the gate node decides from state alone (`next_enrich_step`) and writes the decision back into the run (`Enricher.apply_decision`).
- **T35-T37 parity.** `tests/test_graph_parity.py` runs 30 scenarios (hybrid x 20, agentic x 7, deterministic x 3; LLM ok, down, invalid twice, invalid-valid-invalid, slow with deadline skip, past cutoff, token budget, unexpected error, timeout, unreachable midway, section subsets, builder failure, config edge cases, two-model routing, swap-penalty skip, job timeout mid-enrichment, cancellation, agentic planner and synthesizer success) through both orchestrators and the real `JobRunner`, and asserts the 8 comparison points one by one; each scenario also asserts that it really exercised what its name says. Result: **30 of 30 identical on all 8 points.** A mutation check (a gate that ignores the cutoff) made `hybrid_past_cutoff` fail, so the harness is sensitive. The existing orchestrator suites run on both orchestrators through the `orchestrator_cls` fixture (16 tests x 2).
- **T38 tests.** `test_graph_structure.py` (node set, edges, `checkpointer is None`, no sqlite/postgres saver importable, mermaid text snapshot `tests/snapshots/plan_graph.mmd`, mode paths, recursion limit 40, config carries no callbacks/tags/metadata), `test_graph_state_pii.py` (key allowlist, sentinel scan of every intermediate `values` state), `test_graph_runtime.py` (timeout keeps published tabs, cancellation leaves no task and no further LLM call, unexpected node exception becomes `INTERNAL` with the class name only, `graph_node` lines carry no values), `test_logging_redaction.py` (both orchestrators), and the socket-recorder test in `test_no_telemetry.py` runs for both orchestrators.
- **T39 routing.** `llm/routing.py` (`ModelRouter`, `parse_task_models`, `validate_routing`), `ModelNotFound` / `ModelUnavailable` in `agents/runtime.py` (`ModelUnavailable` is deliberately not an `LLMUnreachable`, so it only affects its own task), per-model EWMA and swap penalty in `DeadlineScheduler`, router calls in the enricher, planner, specialists and agentic synthesizer, the agentic cache key uses the resolved model, `pull-models.sh` pulls exactly `LLM_APPROVED_MODELS`. With the default config there is no model listing at all and behaviour is unchanged (the whole parity suite is green). `LLM_TASK_MODELS` and `LLM_APPROVED_MODELS` are read as strings and parsed (an empty value is valid; a JSON field would make pydantic-settings fail on an empty compose default). **No model was added, listed for pull or downloaded.**
- **T40 bench.** `scripts/bench_tasks.py`, `make bench-tasks` (a one-off `docker compose run --no-deps` container with the repo's `contracts/` and the script mounted read-only; it does not touch running containers). Tested offline with a fake client (refuses to pull and names the tag, validity through the production step, no text printed by default, swap measurement). **The live run and the measured `LLM_MODEL_SWAP_S` do not exist yet**: the seed 15 s is still an estimate.

### Findings outside the migration (reported, not changed)

1. **Norway is not a Schengen member in the data, and the agentic planner always falls back.** `agent/app/data/visa_hints.yaml` lists `NO` unquoted, which YAML 1.1 reads as `False`. `sorted(official.schengen_members)` in `PlannerAgent.run` then raises `TypeError` (str vs bool), so in `PIPELINE_MODE=agentic` the planner always fails into its deterministic fallback; and a trip to Norway is not treated as Schengen in `fallbacks.deterministic_brief`. The fix is quoting `"NO"` (and checking the `CHECKSUMS` file). The parity harness filters the bogus member so the agentic planner path is really tested.
2. **`make bench-llm` (older target) runs `ollama pull` on every model it is given**, which conflicts with "no model is downloaded without approval". `make bench-tasks` never pulls. Consider removing the pull from `bench-llm`.
3. **`make test-py` / `make lint` tag the image `travelagent-agent:test` globally**, so two checkouts running them at the same time overwrite each other's image (this produced a spurious `No module named 'langgraph'` while testing). The Makefile now has `AGENT_TEST_IMAGE` to override the tag.
4. **`make audit` also runs the Java OWASP check (about 2.5 hours without an NVD key)**; `make audit-py` was added for the Python part only.
5. **Two older dependencies are outside the licence allowlist** (`pycountry` LGPL-2.1, `regex` Apache-2.0 AND CNRI-Python); see the licence table above.
