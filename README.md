# TravelAgent

An agentic travel planner. A Java Spring Boot web UI collects the trip request; a Python FastAPI
agent service runs a planner, six parallel specialists (visa, flights, hotels, itinerary, dining,
essentials), a deterministic budget calculator and a synthesizer. The LLM is **open source and
self-hosted** (Ollama, OpenAI-compatible API); web search is a self-hosted SearXNG. Everything runs in Docker.

> Informational only. Not legal or immigration advice. Visa rules, fees, prices and availability change;
> always verify on the official sites linked in the plan.

```mermaid
flowchart LR
  U[Browser] -- HTTP 127.0.0.1:8080 --> W[web: Spring Boot]
  W -- HMAC-signed REST, backend net --> A[agent: FastAPI]
  A -- llm net --> O[(ollama: qwen3:14b)]
  A -- backend net --> S[(searxng)]
  A -- egress net --> N[(web_fetch, Amadeus, Places, FX)]
  S -- egress net --> E[(search engines)]
```

Repository layout: `web/` (Java UI, built by the other half of the team), `agent/` (Python service),
`contracts/` (OpenAPI + example JSON, the single source of truth between both), `searxng/`, `scripts/`,
`docker-compose*.yml`. The full design is in `PLAN.md`; `PLAN_AMENDMENT_OSS.md` overrides its LLM, search and Docker parts.

## Quick start

**Everything runs inside Docker.** The only host requirements are Docker Desktop / Docker Engine with Compose v2.20+ (for `depends_on.required`) and `make`. You do not need Java, Maven or Python on the host: builds, tests, lint, secret generation and the LLM all run in containers. Give Docker 16 GB RAM, or use a GPU (see hardware below).

```bash
make init        # creates .env with random secrets, generated in a throwaway container
make up          # builds web + agent images, starts Ollama, SearXNG, pulls models on first start (several GB)
make ps          # wait until everything is healthy
open http://127.0.0.1:8080
```

No make? Use `bash scripts/init-env.sh` and then `docker compose up --build -d`.

| Profile | Command | When |
|---|---|---|
| default (CPU Ollama in Docker) | `make up` | works everywhere, fully containerized, slow on CPU |
| NVIDIA GPU (Ollama in Docker) | `make up-gpu` | Linux/Windows with NVIDIA Container Toolkit |
| host Ollama (optional) | `make up-hostllm` | the one non-Docker option: faster on Apple Silicon because Docker Desktop has no GPU passthrough |

On macOS with the default profile, raise Docker Desktop's memory limit (Settings → Resources) to at least 16 GB, or set `LLM_MODEL_*=qwen3:8b` in `.env` for a lighter model.

Host Ollama: `OLLAMA_HOST=0.0.0.0:11434 ollama serve` and `ollama pull qwen3:14b` on the Mac. Binding to `0.0.0.0`
exposes Ollama on your LAN, so use the host firewall. Other useful targets: `make logs`, `make down`, `make pull-models`, `make test`.

The `-gpu` and `-hostllm` profiles are compose override files (`-f docker-compose.yml -f docker-compose.<x>.yml`);
a compose `--profile` cannot load an override file, so use the make targets.

### Hardware guidance
- `qwen3:14b` (default): about 10-12 GB VRAM, or 16 GB RAM on CPU (slow: several minutes per plan).
- Laptop: `LLM_MODEL_*=qwen3:8b`. Big GPU: `qwen3:32b` or `llama3.3:70b`.
- Models MUST support tool calling. Any OpenAI-compatible server (vLLM, LM Studio, llama.cpp server) works via `LLM_BASE_URL`.
- Models: Qwen3 is Apache-2.0. Llama 3.x uses the Llama Community License, which you must accept yourself.


## Model ladder and probe (hybrid, Docker CPU)

Hybrid mode needs a non-thinking model. Ladder, official Ollama library only: `qwen3:4b-instruct-2507-q4_K_M` (default), `phi4-mini`, `llama3.2:3b` (Llama licence, you must accept it), `granite3.3:2b`, then rule-based only (`LLM_ENRICH_STEPS=`). Test a candidate with `make probe-llm MODEL=<tag>` (add `PROBE_ARGS=--quick` for P1 only). It prints only pass/fail and numbers.

Measured on Docker CPU (Apple M2, Ollama 0.9.6):

| Tag | Result |
|---|---|
| `qwen3:4b-instruct-2507-q4_K_M` | P1 passes (3/3 clean JSON, `finish=stop`, 6 tokens, about 1 s). Generation about 9 tok/s. A summary takes about 5 s. `json_schema` response format works. |
| `qwen3:4b` (thinking) | Ignores `/no_think` and `think=false` on Ollama 0.9.6, so it spends its whole token budget on reasoning. Do not use it in hybrid mode. |

The other rungs are not measured yet.

## Configuration
All settings are environment variables (see `.env.example`). Key ones:

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_HMAC_SECRET` | required | shared HMAC secret (>= 32 bytes) |
| `SEARXNG_SECRET` | required | SearXNG secret key |
| `LLM_BASE_URL` / `LLM_API_KEY` | `http://ollama:11434/v1` / `ollama` | OpenAI-compatible endpoint |
| `LLM_MODEL_PLANNER` / `_SPECIALIST` / `_SYNTH` | `qwen3:4b-instruct-2507-q4_K_M` | models (hybrid default; must support tools in agentic mode) |
| `LLM_JSON_MODE` | `schema` | structured output: `schema`, `object` or `off`; falls back in that order if the server rejects a mode |
| `LLM_EXPECTED_GEN_TPS` / `_PROMPT_TPS` | 5 / 25 | seeds for the deadline estimator |
| `MAX_TOKENS_PER_JOB` | 400000 | token budget per plan (no USD tracking) |
| `AGENT_CONCURRENCY` | 2 | concurrent LLM requests |
| `LINK_CHECK_ENABLED` | true | dead links are marked `verified=false` |
| `AMADEUS_*`, `GOOGLE_PLACES_API_KEY` | empty | optional; without them the app uses links and estimates |

**Amadeus:** Amadeus decommissioned its Self-Service portal on 17 July 2026; `test.api.amadeus.com` no longer resolves and new keys cannot be created (verified 2026-12-01). The Amadeus client is kept for Enterprise users who set `AMADEUS_CLIENT_ID/SECRET` and `AMADEUS_BASE_URL`; by default the app falls back to web search plus deep links (Skyscanner, Google Flights, Booking, etc.) and marks prices as estimates.

**Google Places (New):** enable "Places API (New)" in Google Cloud, create a key, restrict it to that API and your
server IP, set a billing alert, put it in `GOOGLE_PLACES_API_KEY`. Google attribution is shown when Places data is used.

## Current status

Last verified 2026-12-01 on an Apple M2 Mac, Docker Desktop (about 9.7 GiB RAM, CPU only).

- **Tests:** 710 Python tests and 148 Java tests pass; ruff and mypy are clean (`make test-py`, `make test-java`, `make lint`).
- **Stack:** `make up` builds and runs web, agent, ollama, searxng and the one-shot model puller. Only `web` publishes a port, on `127.0.0.1:8080`.
- **Pipeline:** `PIPELINE_MODE=hybrid` (default). Rule-based sections are built first, then the LLM adds short AI-written text. A typical Lebanon to France trip finishes `SUCCEEDED` in about 8-10 minutes on CPU.
- **Model:** `qwen3:4b-instruct-2507-q4_K_M` (non-thinking). `qwen3:4b` ignores "no think" on Ollama 0.9.6 and is not used. No 14B/8B model is practical on Docker CPU.
- **Flights:** seven search-engine links plus a Roame (award miles) link. Prices found through free web search are shown as *unverified* ranges with source and time, never as quotes. Airline sites are often blocked by robots.txt, so there may be no price at all.
- **Amadeus:** Self-Service was shut down on 17 July 2026 (`test.api.amadeus.com` no longer resolves). The client is kept but disabled; the app falls back to web search plus deep links.
- **FX:** `FX_API_BASE_URL=https://api.frankfurter.dev/v1` (the old `.app` host now redirects).
- **Search:** SearXNG uses Brave, Bing, Yahoo and Wikipedia. DuckDuckGo and Google answer CAPTCHA or access denied to scripted use and are disabled; we never try to bypass that.
- **Known limits:** AI-written itinerary, restaurants and hotels can name places that do not exist (each is badged and has verify links). The diet check is best-effort. Cost tables are rough. Mobile layout has not been checked by eye.
- **Security audit (2026-12-01):** the 7 starlette advisories are fixed by `fastapi==0.133.1` + `starlette==1.10.0` (pydantic unchanged); `pip-audit -r requirements.txt` reports no known vulnerabilities, 725 Python tests pass, ruff and mypy are clean. The Java OWASP dependency-check (`mvn -Paudit verify`) compiles and passes its 148 tests, but the NVD database download without an API key is very slow (about 2.5 hours); set an NVD API key and rerun `make audit` to get the Java report.
- **Plans live in the agent's memory:** restarting or recreating the `agent` container loses plans in progress (the page then says the plan expired). Plans are kept for `JOB_TTL_SECONDS`.
- **Not done yet:** LangGraph orchestration (see `PLAN_AMENDMENT_LANGGRAPH.md`; planned on a separate branch), hash-locked Python dependencies (`make lock`), and a clean `make audit` report.

## Tests
```bash
make test-py     # agent: pytest in a container (LLM mocked with respx, --network none)
make test-java   # web: mvn test in a maven:3.9-temurin-21 container
make hmac-vectors  # optional: shared HMAC test vectors used by both test suites
make lint
```

## Security and privacy
See `SECURITY.md`. In short: traveler names and dates of birth never leave the Java app; requests carry pseudonymous
refs. Data lives in memory with a TTL and is purged. The LLM and search run locally, so no trip data goes to an
LLM vendor. Never expose the app to the internet without `APP_AUTH_ENABLED=true`.
Known HIGH risk: open models hallucinate visa rules, fees and links more than frontier models. Mitigations: URL
provenance check, link checker, code-enforced official-domain allowlist for the visa agent, and a disclaimer on
every visa section.

## Troubleshooting
- First start is slow: `ollama-init` is downloading models. Watch with `make logs`.
- `agent` unhealthy: check `docker compose logs agent` (missing `AGENT_HMAC_SECRET` fails fast).
- Plans time out on CPU: use a smaller model or the host-llm profile.
