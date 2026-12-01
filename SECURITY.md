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

## Prompt-injection and hallucination are not fully solvable
Mitigations reduce risk but do not remove it. Users must verify visa information on the official sites linked.
