# Security model and disclosures

Treat this app as handling sensitive travel and immigration data. Report vulnerabilities privately to the maintainers.

## Findings to know before deploying

| Severity | Risk | Mitigations in this repo |
|---|---|---|
| HIGH | **Hallucinated visa rules, fees and links from open models** can harm users | URL provenance check (every output URL must come from a search/fetch result, a link builder or Amadeus/Places; unknown URLs are dropped and logged by domain only); link checker (dead links get `verified=false`); visa `web_fetch` allowed only on official, provider or discovered embassy domains (enforced in code); trust is classified by the server, never by the LLM; confidence levels, `UNKNOWN` allowed; disclaimer on every visa section |
| HIGH | **Prompt injection via fetched pages** (phishing visa links, instruction hijack) | fetched text wrapped in `<untrusted_web_content>` and treated as data in the preamble; per-agent allowlists in code; iteration cap and token budget; only read-only tools; closing-tag injection neutralised; user notes only inside `<user_notes>` in the user message, never in system prompts; unofficial application/appointment links raise a HIGH warning |
| HIGH | **SSRF through `web_fetch` / link checker** | only http/https; no userinfo or IP-literal hosts; internal names (compose services, `localhost`, `*.internal`) rejected; DNS resolved by the agent and every address must be public (private, loopback, link-local incl. 169.254.169.254, multicast, reserved, CGNAT blocked; IPv4-mapped IPv6 unwrapped); the connection is pinned to the validated IP (Host + SNI keep the hostname) to close DNS rebinding; manual redirects, max 3, re-validated per hop; 15 s timeout, 2 MB cap, content-type allowlist; network isolation: `llm` and `backend` networks are `internal: true` |
| HIGH | **Denial of resources** (every plan burns GPU time and bandwidth) | web rate limits per IP/session, queue limit (`MAX_QUEUED_JOBS`), `MAX_CONCURRENT_JOBS`, `AGENT_CONCURRENCY`, `MAX_TOKENS_PER_JOB`, job and agent timeouts, optional login (`APP_AUTH_ENABLED`). **Do not expose without auth.** |
| HIGH | **Wrong immigration information** | mandatory disclaimers, official-source citation, per-traveler confidence, "verify on official site" CTA |
| MEDIUM | PII handling | names/DOB never sent to the agent; no passport numbers collected; no PII in logs (JSON logger with an allowlist of fields, exception class names only, request bodies and LLM text never logged); jobs and results are in memory only and purged after `JOB_TTL_SECONDS`; request data dropped when a job finishes |
| MEDIUM | IDOR on job ids | UUIDv4 ids, ownership enforced in the web app (404 for others), agent reachable only on the internal `backend` network |
| MEDIUM | Ollama image runs as root | no published port, `cap_drop: ALL`, `no-new-privileges`, only on the internal `llm` network (plus `egress` for model pulls; remove `egress` after the models are pulled if you want it fully offline) |
| LOW | Residual DNS TOCTOU outside the pinned path | connection pinning covers `web_fetch` and the link checker |
| INFO | SearXNG/Ollama image tags | pin tags/digests in `.env` for production; run `make audit` regularly |
| HIGH | **Telemetry or tracing leaking trip data** through `langsmith`, a hard dependency of `langchain-core` (branch `langgraph`) | tracing is permanently off: image and compose set `LANGSMITH_TRACING`, `LANGCHAIN_TRACING_V2`, `LANGCHAIN_TRACING`, `LANGSMITH_OTEL_ENABLED` to `false`; the agent **refuses to start** if any of them is truthy or any `LANGSMITH_*`/`LANGCHAIN_*` key, endpoint or project variable is set (values never echoed); ruff `TID251` bans `langsmith`, `langchain`, `langchain_openai`/`_ollama`/`_community`, `langgraph_sdk`, `langgraph.checkpoint`, `langgraph.prebuilt`, tracers; no callbacks are passed to LangGraph; the graph state is PII-free; `draw_mermaid_png` (remote renderer) is banned; `tests/test_no_telemetry.py` records and refuses every socket during a full job and asserts no LangSmith thread and `tracing_is_enabled() is False`. The `agent` container is on the `egress` network (web_fetch needs it), so network isolation alone is not the proof: the guard plus the tests are |
| HIGH | **Supply chain of the LangGraph dependencies** (20 added distributions, fast-moving upstream) | exact pins and hashes (`make lock`, `pip install --require-hashes --no-deps`), release-age floor of 14 days for new packages (`agent/lock-constraints.txt`), `make audit-py` clean, `tests/test_licences.py` fails on a licence outside MIT/BSD/Apache/ISC/PSF/MPL-2.0 (two older packages are pinned exceptions: `pycountry` LGPL-2.1, `regex` Apache-2.0 + CNRI-Python), upgrades only as reviewed lock diffs |
| MEDIUM | Orchestrator drift or lost data in the LangGraph runtime (timeout, cancellation) | the data plane stays in `Job`; tabs are published inside the node before it returns; no checkpointer (no serializer, no copy of state, nothing persisted); `ORCHESTRATOR=classic` is the default and the one-variable rollback; 30 parity scenarios, a timeout and a cancellation test |
| MEDIUM | PII reaching graph state or a future checkpointer | fixed state-key allowlist test; sentinel strings from the request and from model output are searched in every intermediate state; the request lives in the run context only |
| LOW | Model swaps silently eat the deadline once per-task routing is used | single model by default; swap-aware deadline estimates; the ladder never moves on invalid output or timeout; a model is pulled only if listed in `LLM_APPROVED_MODELS` |
| INFO | Amadeus Self-Service decommissioning (2026) and Google Places terms | providers are pluggable and optional; Places data is cached only within a job and shown with attribution |

## Authentication between services
HMAC-SHA256 over `METHOD\nPATH?QUERY\nTIMESTAMP\nNONCE\nsha256(body)` with `X-TA-*` headers; timestamp skew limit,
nonce replay cache, constant-time comparison, key rotation via `AGENT_HMAC_SECRET_PREVIOUS`. Failures return a generic
401 and log only a reason code.

## Container hardening
`web` is the only service with a published port (`127.0.0.1:8080`). All containers drop all capabilities and set
`no-new-privileges`; `web` and `agent` run non-root with a read-only root filesystem and tmpfs `/tmp`; memory and pid
limits are set; healthchecks everywhere. Networks: `frontend`, `backend` (internal), `llm` (internal), `egress`.

## Secrets
Only via environment (`.env`, git-ignored). `SecretStr` everywhere in the agent; the HMAC secret length is validated at
startup without echoing it. `LLM_API_KEY` is optional (ignored by Ollama). There is no Anthropic key in this project.

## Model licences
Qwen3: Apache-2.0. Llama 3.x: Llama Community License (accept it yourself before use).

## Python dependency licences
The licence of every installed distribution is checked by `agent/tests/test_licences.py` (read from the image's package metadata,
not from a list). The measured table for the LangGraph change is in `PLAN_AMENDMENT_LANGGRAPH.md` (A3.11). Everything is MIT, BSD-2/3,
Apache-2.0, ISC, PSF-2.0 or MPL-2.0 except two pre-existing packages that predate the migration and are named explicitly in the
test: `pycountry` (LGPL-2.1, used unmodified as a library) and `regex` (Apache-2.0 AND CNRI-Python).

## No checkpoint persistence
The LangGraph orchestrator is compiled without a checkpointer, store or cache. Jobs and results stay in memory only (see above), so
a restart loses plans in progress and nothing about a trip is written to disk or copied into a saver. Persistent savers
(sqlite/postgres) are banned by ruff and not installed; adding one needs a new decision.

## Prompt-injection and hallucination are not fully solvable
Mitigations reduce risk but do not remove it. Users must verify visa information on the official sites linked.
