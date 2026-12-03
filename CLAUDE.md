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
- Verified 2026-12-03 (cycle 6 / A12 implemented, contract still 1.8, no new host or config, `PLAN_AMENDMENT_CYCLE6.md`: id-free visa text, low end only beside its figure, CJK filter, vegetarian web query in DE/AT/NL with guide-host blocking and a server-only 20-result read cap in `tools/web.py`, low-end observation listed, pedestrian area anchors, "Reason: ..." on AI fallbacks plus `ai_fallback` log line; 1735 Python tests pass, ruff, mypy and `make check-visa-kb` clean; no Java change so the Java suite was not re-run; no rebuild; H0 to H8 still pending). Previous: 2026-12-02 (cycle 5 / A11 implemented, contract still 1.8, `PLAN_AMENDMENT_CYCLE5.md`; A10 / 1.8 is `PLAN_AMENDMENT_CYCLE4.md`; A9 / 1.7 is `PLAN_AMENDMENT_CYCLE3.md`; A8 / 1.6 is `PLAN_AMENDMENT_CYCLE2.md`; A7 / 1.5 is `PLAN_AMENDMENT_CYCLE1.md`): (A11 baseline: 1680 Python tests and 310 Java tests pass (4 skipped UI snapshots); ruff and mypy clean; `make check-visa-kb` OK.) A11 is label and itinerary hygiene (OSM link without warning badge, rule-based warning, seasonal `in_city`/`weekday`/near-miss hint and per-row logs, time-of-day order, one-day chunk retry with partial AI itinerary, flight low-end direction, day-trip transport in the planned budget, exact-name review titles, `VEG_WEB_NONE`); no new host or config. Human data tasks H0 to H8 are pending. The images and the full stack were last built and run on 2026-12-01 and were not rebuilt after A7 to A11.
- A9 (cycle 3): Overpass 502/504 retried once then a short breaker (120 s; 429/503 keep 900 s; `overpass-api.de` only), NOT_FOUND no longer depends on Overpass, the name matcher uses `name:en`/`alt_name`/umlauts, wrong-city relocation, `HOTELS_NAMED=false` default (areas), stars check in named mode, per-section place-check budgets, `only`/`yes` vegetarian query, ring day-trip query, intercity margin guard, Deutschlandticket row, role-bound visa dates, claims check for the flights summary. Human data tasks H1 to H6 are still pending (Lebanon Schengen row, plug types, emergency numbers, EES note, DE rail rate, German diet phrases); do not fill them without a verified source.
- A7 adds the lean plan (deterministic low-cost variant when over budget or above 90%), flight price evidence labels, nearby day trips (Overpass), channel-from-official-page, one visa deadline function and `/healthz` `entry_table`. `LLM_ENRICH_STEPS` ends `...HOTELS,SYNTH,MENU_READ,REVIEW_SUMMARY` (A8 user decision: `LEAN_TEXT` is still a known step but off by default; the lean intro is a fixed template). The passport-index dataset is still not shipped (licence not approved).
- Default pipeline is `hybrid` (rule-based sections first, then short LLM text) with the non-thinking `qwen3:4b-instruct-2507-q4_K_M` on CPU. See `PLAN_AMENDMENT_FLIGHTS.md` (flights, hybrid mode, AI tabs) and `README.md` "Current status".
- Amadeus Self-Service is shut down; the app uses web search plus deep links. LangGraph migration is planned in `PLAN_AMENDMENT_LANGGRAPH.md` and is not implemented on `main`.
- 2026-12-02: A6 research and verification implemented (`PLAN_AMENDMENT_RESEARCH.md`, contract 1.4; Wikipedia/Wikivoyage NOT used, NOT_FOUND places kept and flagged). Counts and live verification: see README "Current status". `make lint`, `make test-py` and `make test-java` were run; `make up` and a manual EG to NL / LB to FR plan were not (no rebuild allowed in that session).
- A8 (cycle 2): budget tier from the ground budget (cut-off `BUDGET_TIER_MID_MIN_RATIO` 1.0, HIGH only by stars), flight figure basis, open-jaw evidence, known visa channel wins, link check states, per-city hotels with coverage notes and an "elsewhere" drop, diet wording and phrase table, day trips and transfers, fixed lean intro, server-built title, plus a map-based vegetarian restaurant list (`VEG_OSM_*`). New data: `country_facts.yaml` (AI-drafted, no plug rows because IEC refused automated access), `diet_terms.yaml` additions (now pinned), `intercity_rail_per_km` (NL only), `rail_operators` (DE, NL, IT, AT). **H1 is still pending:** a person must confirm `req.lb.schengen` against Annex I of Regulation (EU) 2018/1806 (EUR-Lex gave no readable text to the agent) and the other SEED rows (GB, US, CA were AI-checked and stay drafts); until then the LB to DE page correctly says "Draft, verify".
- Not done: hash-locked `agent/requirements.txt` (`make lock`), a clean `make audit` report, and a visual mobile check.

## Rules
- Security first. Secrets come from env only. No PII (names, DOB, nationality) in logs. Keep the HMAC between web and agent. Keep the SSRF guard in `agent/app/services/netguard.py` and `tools/web.py`. Keep the official-domain allowlist for visa fetches. Keep the URL provenance check and the output sanitization in the web app.
- Do not collect passport numbers.
- If you change a field, change `contracts/`, the Pydantic models (`agent/app/models`) and the Java records (`web/.../contract`) together, then run both test suites.
- Only the `web` service publishes a port, and only on 127.0.0.1. `ollama` and `searxng` stay on internal networks.
