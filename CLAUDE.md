# TravelAgent: Claude Code project guide

An agentic travel planner. The user enters travelers, countries, dates, budget and diet. The app returns a plan with links covering visa (VFS/TLS/BLS/eVisa forms and document checklists), flights, hotels, a day-by-day itinerary, diet-aware restaurants, budget and essentials.

## Layout
- `web/`: Java 21, Spring Boot 3.5, Thymeleaf, Bootstrap 5 (WebJars). This is the UI, and it is the only service exposed to the browser.
- `agent/`: Python 3.12 FastAPI multi-agent service. It uses a planner, six specialists in parallel (visa, flights, hotels, itinerary, dining, essentials), a deterministic budget step and a synthesizer.
- `contracts/`: `openapi.yaml`, example JSON and HMAC test vectors. **This is the single source of truth between Java and Python.** Wire format is snake_case.
- `searxng/`, `scripts/`, `docker-compose*.yml`, `Makefile`.
- Design: `PLAN.md`. `PLAN_AMENDMENT_OSS.md` overrides it for the open-source LLM (Ollama via the OpenAI-compatible API), the SearXNG search and the Docker setup.

## Commands (everything is meant to run in Docker)
- `make init`: creates `.env` with random secrets.
- `make up`: runs the full stack. `make up-gpu` and `make up-hostllm` are the alternatives.
- `make test-py`, `make test-java`, `make lint`: run inside containers.
- Local Python without Docker: `cd agent && pip install -e '.[dev]' && pytest -q`.
- Local Java without Docker: `cd web && ./mvnw -B test`.

## Current status (handoff)
- Verified 2026-12-01: 710 Python tests and 148 Java tests pass; ruff and mypy clean. Both images build and the full stack runs in Docker (`make up`).
- Default pipeline is `hybrid` (rule-based sections first, then short LLM text) with the non-thinking `qwen3:4b-instruct-2507-q4_K_M` on CPU. See `PLAN_AMENDMENT_FLIGHTS.md` (flights, hybrid mode, AI tabs) and `README.md` "Current status".
- Amadeus Self-Service is shut down; the app uses web search plus deep links.
- **Branch `langgraph` (T30-T41 of `PLAN_AMENDMENT_LANGGRAPH.md`; not merged, `main` is unchanged):** hash-locked deps (`make lock`, `--require-hashes --no-deps`, `make audit-py` clean), LangGraph orchestrator behind `ORCHESTRATOR=classic|graph` (default `classic`), tracing-off guard (`agent/app/telemetry_guard.py`), per-task model routing (`LLM_TASK_MODELS`, default = the single tested model), `make bench-tasks`. 934 Python tests pass on the branch; the orchestrator suites run on both orchestrators and `tests/test_graph_parity.py` compares them on the plan's 8 points. Java untouched. Not done: Docker E2E (T42), live bench run, default flip (T43), removing classic (T44), a visual mobile check. Python tests/lint: `make test-py AGENT_TEST_IMAGE=<own tag> && make lint AGENT_TEST_IMAGE=<own tag>` (the tag override stops parallel checkouts from overwriting each other's image).

## Rules
- Security first. Secrets come from env only. No PII (names, DOB, nationality) in logs. Keep the HMAC between web and agent. Keep the SSRF guard in `agent/app/services/netguard.py` and `tools/web.py`. Keep the official-domain allowlist for visa fetches. Keep the URL provenance check and the output sanitization in the web app.
- Do not collect passport numbers.
- If you change a field, change `contracts/`, the Pydantic models (`agent/app/models`) and the Java records (`web/.../contract`) together, then run both test suites.
- Only the `web` service publishes a port, and only on 127.0.0.1. `ollama` and `searxng` stay on internal networks.
