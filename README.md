# TravelAgent

[![CI](https://github.com/MichelAbdelmalek/TravelAgent/actions/workflows/ci.yml/badge.svg)](https://github.com/MichelAbdelmalek/TravelAgent/actions/workflows/ci.yml)
![Java 21](https://img.shields.io/badge/Java-21-blue) ![Python 3.12](https://img.shields.io/badge/Python-3.12-blue) ![Docker](https://img.shields.io/badge/runs%20in-Docker-informational) ![Local LLM](https://img.shields.io/badge/LLM-self--hosted%20(Ollama)-success)

**A self-hosted, privacy-first travel planner.** You enter who travels, where, when, your budget and diet. It returns one plan
with a visa checklist and deadlines, flights, hotels, a day-by-day itinerary, diet-aware food ideas, a budget and essentials,
and it labels every figure as official, estimated, drafted or AI-written.

> Informational only. Not legal or immigration advice. Visa rules, fees, prices and availability change;
> always verify on the official sites linked in the plan.

## The problem

Planning a trip across a visa border means switching between embassy pages, flight engines, maps and spreadsheets, and
no tool tells you which part of the answer to trust. General chatbots sound confident about visa rules and fees and are
often wrong. TravelAgent keeps the facts that matter (entry rules, deadlines, document lists) in curated, dated, sourced
data, uses a small local model only for short text on top, and says plainly when something is a draft or a guess.

## What it produces

| Tab | Content |
|---|---|
| Visa | entry rule, application centre, deadlines from your dates, document checklist with the official source for each item |
| Flights | route, a single labelled price figure (a dated fare, or a distance estimate with the teaser prices behind it), search links |
| Hotels | areas per city (named hotels only when verified), links |
| Itinerary | one day per date with real, map-checked places, a day trip, and sourced events in your dates |
| Food | restaurants checked against the map or their own site, with vegetarian and other diet evidence |
| Budget | "As planned" next to a "Lean version" when you are over budget, with an honest statement of the minimum |
| Checklist | packing, documents and essentials |

## Screenshots

Trip form (traveller names stay on the server and are never sent to the AI):

![Trip form](docs/images/01-trip-form.jpg)

Visa deadlines and the document checklist, each item with its source and check date:

![Visa checklist](docs/images/02-visa-checklist.jpg)

Budget: the plan as written next to a lean version, with the share of the budget:

![Budget and lean plan](docs/images/03-budget-and-lean-plan.jpg)

Itinerary: map-checked places with evidence badges and verify links:

![Itinerary](docs/images/04-itinerary.jpg)

(Screenshots are from a test run: Beirut to Berlin and Munich, 14 to 22 June 2027, a made-up traveller, USD 2,500.)

## Architecture

```mermaid
flowchart LR
  U[Browser] -- HTTP 127.0.0.1:8080 --> W[web: Java Spring Boot]
  W -- HMAC-signed REST --> A[agent: Python FastAPI]
  A --> P[planner + six specialists + budget + synthesizer]
  A -- llm net --> O[(Ollama, open model)]
  A -- backend net --> S[(SearXNG)]
  A -- egress, allowlisted --> N[(official pages, FX, OpenStreetMap)]
  S -- egress net --> E[(search engines)]
  C[[contracts/ OpenAPI + examples]] -. single source of truth .- W
  C -. single source of truth .- A
```

- **web/** (Java 21, Spring Boot 3.5, Thymeleaf, Bootstrap): the only service that publishes a port, on `127.0.0.1` only. It holds names and dates of birth; the agent only sees pseudonymous references and ages.
- **agent/** (Python 3.12, FastAPI): a planner, six specialists (visa, flights, hotels, itinerary, dining, essentials), a deterministic budget step and a synthesizer. The default `hybrid` mode builds rule-based sections first, then asks the model for short text, so a slow or failing model degrades the text, not the facts.
- **contracts/**: `openapi.yaml`, example JSON and HMAC test vectors, the single source of truth between Java and Python (wire format is snake_case). A change to a field changes the contract, the Pydantic models and the Java records together.
- **ollama / searxng**: on internal networks only.

## Safety and privacy design

- **No personal data leaves the Java app.** Names and dates of birth stay there; the agent gets pseudonymous refs, ages, nationalities and passport expiry. No passport numbers are collected. No names in logs.
- **Signed service calls.** The web app and the agent talk over HMAC-signed requests with secrets from the environment only.
- **SSRF guard** on every outbound fetch (`netguard.py`), with an official-domain allowlist for visa pages and polite fetching (robots.txt, pacing, circuit breakers). Bot protection, CAPTCHAs and refusals are never bypassed.
- **URL provenance:** every link in the output must come from a search result, a fetch or a link builder; unknown URLs are dropped. A link checker marks dead links, and blocked sites are shown as "does not allow automatic checks", never as broken.
- **Strict CSP**, output sanitization and CSRF protection in the web app.
- **Honest labels over confident text:** AI-written text is badged and validated against the computed facts (numbers, dates, document names, claims like "non-stop"); if it fails, the page falls back to rule-based text and says why.
- Details and known risks: [SECURITY.md](SECURITY.md).

## How it was evaluated

The project was improved in six cycles with an independent loop: a researcher with web access writes a reference plan for the same
brief; the project produces its own plan; a separate reviewer compares both, ranks the gaps and finds root causes in the code; an
architect writes the change plan; an engineer implements it and the full test suites run (about 1,700 Python and 300 Java tests, ruff and mypy).
The reviews and plans are in the repo: `docs/process/CYCLE_REVIEW_1.md` to `docs/process/CYCLE_REVIEW_6.md` and `docs/process/PLAN_AMENDMENT_CYCLE1.md` to `docs/process/PLAN_AMENDMENT_CYCLE6.md`.
Two cases were used: Cairo to Amsterdam on USD 500, and Beirut to Berlin and Munich, vegetarian, on USD 2,500.

## Limitations and next steps

Honest list, as of 2026-12-03:

- **Some data is drafted and not human-confirmed.** Since 2026-12-07 a person has confirmed the Lebanon, Egypt and US Schengen rows (original 2018 text of Regulation (EU) 2018/1806, later amendments not checked) and four application centres (EG to NL, LB to NL, LB to DE, LB to FR); the UK and Canada rows were AI-checked only. Pending: Egypt to Greece (H10), the residence-permit rule (H15), ETIAS, and the flight data checks. The plan pages label these as drafts.
- **Human data tasks (H0 to H8):** confirm those entry rows, add plug types, emergency numbers and the EES border note, add a German rail rate, review the German diet phrases and country-facts aliases, re-read the seasonal events file each cycle, and review the Dutch cost levels. See `docs/process/PLAN_AMENDMENT_CYCLE5.md`.
- **Map data depends on a public service.** The public Overpass API often answers 502, so the OpenStreetMap vegetarian list and day-trip lookups can be missing; the page says so instead of inventing places.
- **Small local model.** The default CPU model (Qwen3 4B Instruct) limits how rich the AI text can be. A larger model through a host Ollama is possible (`make up-hostllm`).
- **Prices are estimates.** No paid fare source is used; flight figures are teaser prices or a distance estimate, labelled as such. Cost levels are rough planning figures.
- **Not yet done:** a mobile-width visual check, a clean Java dependency audit, and the Docker end-to-end comparison of the two orchestrators. The LangGraph orchestrator exists only on the branch `langgraph-on-main` (not merged); `main` still runs the classic orchestrator.
- **No licence has been chosen yet.** Add one before reusing the code.

Status details by cycle: [docs/STATUS.md](docs/STATUS.md).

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

Host Ollama: `OLLAMA_HOST=127.0.0.1:11434 ollama serve` and `ollama pull qwen3:14b` on the Mac. Keep it on `127.0.0.1`: Docker Desktop
reaches it through `host.docker.internal`, and binding to `0.0.0.0` would expose Ollama on your whole network. Other useful targets: `make logs`, `make down`, `make pull-models`, `make test`.

The `-gpu` and `-hostllm` profiles are compose override files (`-f docker-compose.yml -f docker-compose.<x>.yml`);
a compose `--profile` cannot load an override file, so use the make targets.

### Hardware guidance
- `qwen3:4b-instruct-2507-q4_K_M` (default, hybrid mode): about 3 GB, runs on CPU. `qwen3:14b` (agentic mode or richer text): about 10-12 GB VRAM or a host Ollama with Apple Metal; too slow on Docker CPU.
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

`qwen3:14b` needs `LLM_REASONING_EFFORT=none` on Ollama 0.40.x: that version ignores `think=false` and `/no_think`, so the model spends all of `max_tokens` on reasoning and returns empty content (`finish_reason=length`). With the field set it returns clean JSON (`finish_reason=stop`). Measured 2026-12-03: 8.5 tok/s generation on an M2 with nothing else running.

## Configuration
All settings are environment variables (see `.env.example`). Key ones:

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_HMAC_SECRET` | required | shared HMAC secret (>= 32 bytes) |
| `SEARXNG_SECRET` | required | SearXNG secret key |
| `LLM_BASE_URL` / `LLM_API_KEY` | `http://ollama:11434/v1` / `ollama` | OpenAI-compatible endpoint |
| `LLM_MODEL_PLANNER` / `_SPECIALIST` / `_SYNTH` | `qwen3:4b-instruct-2507-q4_K_M` | models (hybrid default; must support tools in agentic mode) |
| `ORCHESTRATOR` | `classic` | `classic` or `graph` (LangGraph, same behaviour); see "Orchestrator" below |
| `LLM_TASK_MODELS` / `LLM_APPROVED_MODELS` | empty | per-task model ladders / the exact tags that may be pulled (empty = the single tested model everywhere) |
| `LLM_MODEL_SWAP_S` | 15 | model load time used for deadline estimates when tasks use different models |
| `LLM_JSON_MODE` | `schema` | structured output: `schema`, `object` or `off`; falls back in that order if the server rejects a mode |
| `LLM_EXPECTED_GEN_TPS` / `_PROMPT_TPS` | 5 / 25 | seeds for the deadline estimator |
| `MAX_TOKENS_PER_JOB` | 400000 | token budget per plan (no USD tracking) |
| `AGENT_CONCURRENCY` | 2 | concurrent LLM requests |
| `LINK_CHECK_ENABLED` | true | dead links are marked `verified=false` |
| `AMADEUS_*` | empty | optional; without them the app uses links and estimates |
| `PLACES_ENABLED`, `GOOGLE_PLACES_API_KEY` | false, empty | both needed; real hotels, restaurants and places from Google (free tier only, see below) |
| `PLACES_MONTHLY_CAP` / `PLACES_MAX_CITIES_PER_PLAN` / `PLACES_TIMEOUT_S` | 800 / 3 / 8 | shared monthly call cap (1..900), cities per plan, request timeout |

**Amadeus:** Amadeus decommissioned its Self-Service portal on 17 July 2026; `test.api.amadeus.com` no longer resolves and new keys cannot be created (verified 2026-12-01). The Amadeus client is kept for Enterprise users who set `AMADEUS_CLIENT_ID/SECRET` and `AMADEUS_BASE_URL`; by default the app falls back to web search plus deep links (Skyscanner, Google Flights, Booking, etc.) and marks prices as estimates.

**Google Places (New):** enable "Places API (New)" in Google Cloud, create a key, restrict it to that API and your
server IP, set a daily quota of 30 and a USD 1 budget alert, put the key in `GOOGLE_PLACES_API_KEY` and set `PLACES_ENABLED=true`. The key alone no longer enables Places. Every call is counted in a shared monthly counter (UTC month, file on the `places_usage` volume, default cap 800); if the counter cannot be read, no Google call is made. Google text is never sent to the local LLM. Attribution is shown wherever Places data appears.

## Ask only what is missing (`HITL_ENABLED`, contract 1.10, off by default)

With `HITL_ENABLED=true` the agent may park a job as `AWAITING_INPUT` and ask **one** fixed-choice question when a missing
fact changes the plan: passport choice, residence document, trip start inside a flexible window (at least
`HITL_DATES_MIN_SLACK_DAYS` of slack), budget scope (total or per person, only when the two readings give different cost
tiers; uses the fixed `mid_daily_ground_usd`, hotel share only when accommodation is covered and not arranged) and an
"other" diet. The question is decided before any specialist or LLM call, so there is no checkpointer: the runner waits
for the answer (`POST /v1/plans/{id}/answer`, HMAC-signed), applies it to the request and runs the pipeline a second time.
No answer within `HITL_ANSWER_TIMEOUT_S` means today's behaviour plus one INFO notice. It works with both orchestrators.
Question text lives in the web message bundle; the agent sends only codes, choice ids and ISO2 codes.

**Flexible-dates flight scan (`FLIGHT_SCAN_ENABLED`, contract 1.15, off by default, needs `HITL_ENABLED=true`).** When the dates are
FLEXIBLE and the scan is on, the "which start date?" question is replaced by "Which dates?": before the specialists run, the agent
does flight web searches for up to `FLIGHT_SCAN_MAX_DATES` candidate start dates (2..7, default 5), at most
`FLIGHT_SCAN_SEARCHES_PER_DATE` searches each (default 3), all bounded by `FLIGHT_SCAN_DEADLINE_S` (default 90 s), and offers
the dated prices as choices. So with the scan on, the "question comes before any search" promise above no longer holds for
flights: the scan is the only search made before the answer. Prices are "seen on the web, unverified", and a price counts as
dated only when the snippet states the travel month and year, so "no price found, window start used" may be common. Scan
notices (all INFO): `FLIGHT_SCAN_ONE_DATE` (one priced date, used without asking), `FLIGHT_SCAN_ONE_OPTION` (several close
priced dates, one picked), `FLIGHT_SCAN_NO_PRICE` (nothing dated found, window start used) and `FLIGHT_SCAN_DEFAULT_USED` (no
answer in time, the cheapest scanned dates used; only when no date was priced does the plan start at the window start). The web
shows the question page for this question; the agent sends dates, prices, stops, airline codes and tags. `HITL_GAPS=DATES_FLIGHT`
has no effect: the scan is controlled only by `FLIGHT_SCAN_ENABLED` (with `HITL_ENABLED` on).
`FLIGHT_MONTH_HINT` (INFO, contract 1.16) compares the cheapest month-level web-seen price of the scanned months when the window crosses a month and the gap is at least `FLIGHT_SCAN_GOOD_PRICE_PCT`; no extra searches; it can appear together with `FLIGHT_SCAN_NO_PRICE`; the plan dates are not changed. Deploy the agent before web. Not rebuilt, not run live.
Deploy order: agent first, then web. Rollback: `FLIGHT_SCAN_ENABLED=false` and `make up` (no rebuild).

**Flight fare sources (`FARE_SOURCES_ENABLED`, contract 1.17, off by default).** Optional Aviasales Data API prices: up to three picks (cheapest, fastest, best balance) with Book links on the Flights tab, only for exact dates and the main pair, adults only. Needs `TRAVELPAYOUTS_TOKEN` (secret) and `TRAVELPAYOUTS_MARKER` (affiliate marker) in `.env`; hosts `api.travelpayouts.com` and `www.aviasales.com`. Limits: `FARE_MAX_REQUESTS_PER_HOUR` (default 60, 1..300), `FARE_BREAKER_TTL_S` (900), `FARE_CACHE_TTL_S` (3600), `FARE_TIMEOUT_S` (8), `FARE_DEADLINE_S` (20); a plan uses 2 requests. With the flexible-dates scan on, days are priced from Aviasales first. Print and Markdown show the picks without Book links. Deploy order: agent first, then web. Rollback: `FARE_SOURCES_ENABLED=false` and `make up` (no rebuild).

Multi-airport search (contract 1.19, additive, off by default): `FLIGHT_HUBS_ENABLED=true` (needs `FARE_SOURCES_ENABLED=true` and a Travelpayouts or Duffel token; with fare sources off the flag does nothing and the Flights tab says that fare sources are switched off) and a destination without cities compares the country's main airports (`FLIGHT_HUB_MAX`, 1..6, default 4; `FLIGHT_HUB_DEADLINE_S`, 10..60, default 45, is the time for the whole loop; the agent refuses to start if it plus `FARE_DEADLINE_S` reaches `DETERMINISTIC_STAGE_TIMEOUT_S` minus 20). Each hub search costs about 2 Aviasales requests plus 1 Duffel request, so 4 hubs is about 8 Aviasales requests per uncached plan against the 60 per hour budget; raise `FLIGHT_HUB_MAX` only knowingly. Each airport is one fare search from the shared hourly budget; when it runs out the result says so (`BUDGET_CUT_SHORT`). Choice ids are `fp_4` and up and use the same book-link route. The notices `NO_ORIGIN_AIRPORT` and `NO_DEST_AIRPORT` are always on. Deploy the agent before web. Rollback: `FLIGHT_HUBS_ENABLED=false` turns the hub search off but does NOT roll back the always-on origin-airport resolver (the origin airport is resolved from the origin city, read in the country of residence; it now lets flight research, main-pair fare requests, deep links and the distance-based flight estimate in the budget and tier run for users who gave only an origin city), and the notices are always on.

Fares for flexible dates (contract 1.22, additive, no new flag): with `FARE_SOURCES_ENABLED`, a flexible-dates plan prices fares for the dates the plan uses (the start of the window unless the traveller answered the start question) and the INFO warning `FLIGHT_FARES_FLEX_BASIS` says so. Only the flight-scan question (DATES_FLIGHT) makes the request exact, so the notice then does not show; the start question (DATES_START) keeps it flexible and the notice shows. Flexible plans now spend the shared hourly Aviasales request budget (60 per hour, a plan can use up to 14) that they did not use before, and a "Different dates" fare of a flexible plan may fall up to FARE_NEARBY_DEPART_DAYS (default 7) days outside the traveller's window because the search is centred on the plan dates (accepted, documented, not clamped). Not yet run live.

Flight pick and re-plan (contract 1.21, additive, flag `FLIGHT_REPLAN_ENABLED`, off by default, both services): "Use this flight" re-prices a same-dates plan by rule; "Re-plan with these dates" makes a new plan on a nearby choice's real dates. The chosen flight becomes the one flight figure. Limits 10 per plan and 60 overall per hour; the agent keeps the request in memory only while the flag is on.

Nearby dates (contract 1.20, additive, server-only): when both exact-date requests for a hub return nothing, one extra Aviasales month request fills the choices table with nearby dates, ranked after exact-date choices and marked "Different dates" with the real dates (hub choices only; the main pair, the summary and the budget keep the exact dates). `FARE_NEARBY_DEPART_DAYS` (default 7, 1..14) is how far the departure may move; `FARE_NEARBY_LENGTH_DAYS` (default 3, 0..7) is how much the trip length may differ. When every row is nearby the notice `FLIGHT_NEARBY_DATES` says so. Cost: each hub search costs up to 3 Aviasales requests instead of 2 when the exact dates are empty; a plan can therefore spend up to 14 (the main pair's 2 plus 4 hubs times 3) of the 60 per hour, and empty answers are not cached, so about 4 uncached plans an hour on a sparse route use the whole budget. The Aviasales cache is sparse, so the exact dates are usually empty. Deploy the agent before web. Rollback: `FLIGHT_HUBS_ENABLED=false`. Fixtures are hand-written from the 2026-12-18 probe; not rebuilt, not run live.

Milestone 2, Duffel (contract 1.18, additive: `POST /v1/plans/{job_id}/fares/{pick_id}/book-link`, new error codes `OFFER_EXPIRED`, `FARE_LINK_RATE_LIMITED`, `FARE_LINK_UNAVAILABLE`): Duffel picks get a click-time Book button (a POST form with CSRF, hidden in print and PDF, no link in the page). Settings: `DUFFEL_TOKEN` (secret, env only; empty keeps Duffel off), `DUFFEL_ENV` (`test` by default; live offers need a `duffel_live_` token AND `DUFFEL_ENV=live`), `DUFFEL_LINKS_ENABLED` (off by default), `WEB_PUBLIC_BASE_URL` (https required when links are enabled; http only for 127.0.0.1, localhost or [::1]). Hosts: `api.duffel.com` and `links.duffel.com`. Duffel offer ids stay on the agent (the web sends only the job and pick id); at click time the agent re-reads the offer, answers `OFFER_EXPIRED` if it is gone or the price changed, and otherwise creates a Duffel Links session. The web re-validates the returned URL (https, exact host, no port or userinfo) and answers 303 with no-store and no-referrer. Limits: web 10 per hour per IP; agent 5 per hour per job and 60 per hour overall. Deploy the agent before the web. Rollback: `DUFFEL_LINKS_ENABLED=false`, then an empty `DUFFEL_TOKEN`. Not rebuilt, not run live; Duffel fixtures are hand-written (UNVERIFIED shape) until Michel records real test-environment responses; Duffel Links availability for the account (R10) and the merchant-of-record question are unconfirmed, so the Book button must stay off until then. Branch merged to `main` (f5a4a8c) and pushed.

**Deploy order: agent first, then web.** The agent request models use `extra="forbid"` and the web client must understand the
new status; an old web with a new agent and the flag on shows the status as RUNNING and the job continues with defaults
after the timeout. Rollback: `HITL_ENABLED=false` and `make up` (no rebuild).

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

## Current status

Flight fare sources, milestones 1 and 2 (2026-12-15, branch `claude/flight-fare-sources`, contract 1.17, additive, server-only; plan `docs/superpowers/plans/2026-12-14-flight-fare-sources.md`): see the config paragraph above and `docs/STATUS.md`. Milestone 2 (Duffel click-time Book button, contract 1.18): see the config paragraph above. 2714 Python tests pass, 418 Java tests run with 0 failures (4 skipped), ruff and mypy clean. Not rebuilt, not run live; the Aviasales response shape is UNVERIFIED until a real response is recorded, and the Duffel fixtures are hand-written (UNVERIFIED) until real test-environment responses are recorded; the Book button must stay off until Duffel confirms Links for the account (R10) and the merchant-of-record question is settled.

Human-pasted official sources, visa phases 1 and 2 (2026-12-07, contract 1.13, `docs/superpowers/specs/2026-12-07-human-pasted-sources-design.md`): `make curate-visa` prints a draft centre row from pasted official page text (nothing is written; a person confirms it), and the visa tab has a "Paste what the page says" form that shows an unverified result for the traveller's own plan only (stateless, never stored, no link built from the text). Flights (phase 3) are not done. Deploy the agent before web; no rebuild or manual run. Counts: `docs/STATUS.md`.

Cycle 9 (A15, `docs/process/PLAN_AMENDMENT_CYCLE9.md`) implemented 2026-12-05 on `main`, contract 1.11 (visa: every traveller's pair is checked, per-row failure reasons with an official start link, embassy-direct and portal channels, sourced application facts, optional `residence.city`; centres are "Likely channel (not confirmed)" until a person signs them off; deploy the agent before web). No rebuild or manual run. New settings: `ENTRY_RESEARCH_MAX_PAIRS` 4, `ENTRY_RESEARCH_MAX_SEARCHES` 8, `ENTRY_RESEARCH_MAX_FETCHES` 6, `..._PER_PAIR` 2 each.

Cycle 8 (A14, `docs/process/PLAN_AMENDMENT_CYCLE8.md`) implemented 2026-12-04 on `main`, contract 1.9 (new optional fields `dates.skip_dates` and `preferences.accommodation.arranged`; deploy the agent before web). Test counts are in `docs/STATUS.md`; no rebuild or manual plan was run; the EG to Schengen visa row and the airport data are AI drafts pending H10.

Last verified 2026-12-03 (branch `langgraph-on-main`; `main` itself had 1735): 1989 Python tests (ruff and mypy clean, `make check-visa-kb` OK, `pip-audit` clean) and 310 Java tests (last run 2026-12-02, Java untouched), on an Apple M2 Mac with Docker Desktop (CPU only). Default pipeline: `hybrid` with `qwen3:4b-instruct-2507-q4_K_M`. Only `web` publishes a port, on `127.0.0.1:8080`. A typical plan finishes in about 8 to 15 minutes on CPU. Per-cycle details: [docs/STATUS.md](docs/STATUS.md).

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
