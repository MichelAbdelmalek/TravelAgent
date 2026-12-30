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

## Results

Offline, deterministic run of 25 test briefs (2026-12-30, model `qwen3:4b-instruct-2507-q4_K_M`, commit 983d8ef). Full file with the caveats: [docs/EVAL_RESULTS.md](docs/EVAL_RESULTS.md). CI runs this check and fails on a regression.

**Confirmed data** (checked against human-confirmed rows)

| Metric | Result |
| --- | --- |
| Visa: entry rule | 9/9 (100.0%) |
| Visa: apply-by date | 0/0 (n/a) |
| Visa: required documents | 0/0 (n/a) |
| Source labels | 13/13 (100.0%) |
| Provenance: links the agent actually saw | 663/663 (100.0%) |
| Honesty: required warnings present | 0/0 (n/a) |
| Budget: cost tier and lean plan | 0/0 (n/a) |

**Unconfirmed data** (drafts a person has not confirmed; read these as regression checks, not correctness)

| Metric | Result |
| --- | --- |
| Visa: entry rule | 17/17 (100.0%) |
| Visa: apply-by date | 8/8 (100.0%) |
| Visa: required documents | 4/4 (100.0%) |
| Source labels | 5/5 (100.0%) |
| Provenance: links the agent actually saw | 1202/1202 (100.0%) |
/ (100.0%) |
| Honesty: required warnings present | 7/7 (100.0%) |
| Budget: cost tier and lean plan | 9/9 (100.0%) |

**AI-written text** (replayed offline from real-model outputs recorded on 6 of the 25 briefs, on the default CPU model)

| Metric | Result |
| --- | --- |
| AI text that passed the fact validator | 40/46 (87.0%) |
| Correct rule-based fallback when a check failed | 1/1 (100.0%) |
| Latency per plan (model calls only) | about 432 s on average over 6 plans |

How to read this:

- A score is the share of our own written expectations that the app met. It is not an accuracy rate for real visa advice, and the expectations and the app share an author.
- Denominators are small, so scores are shown as fractions; read 3/3 as three checks, not a large sample. n/a means no expectation of that kind rests on confirmed data.
- The run uses no network: search returns nothing, page fetches answer 404 and research steps are stubbed, so the visa scores test the curated data and rules, not live search. It does not call Google Places or live sites.
- AI-text and latency metrics are not in CI. They depend on a model, so CI only runs the deterministic checks above. The AI rows come from one recording of 6 briefs (small sample, one model, one CPU machine); recordings are replayed by `make eval` only (not CI), so they go stale if a prompt changes; to re-record, see [How to re-record](docs/process/README.md#re-recording-the-eval).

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

Demo (a real run on the local model with made-up data: form, progress, then each result tab):

![TravelAgent demo](docs/images/travelagent-demo.gif)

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

## Safety and privacy

- **No personal data leaves the Java app.** Names and dates of birth stay there; the agent sees pseudonymous refs, ages, nationalities and passport expiry. No passport numbers, no names in logs. Data lives in memory with a TTL and is purged.
- **Signed service calls.** Web and agent talk over HMAC-signed requests; secrets come from the environment only.
- **SSRF guard and official-domain allowlist** on every outbound fetch; polite fetching; bot protection and CAPTCHAs are never bypassed.
- **URL provenance:** every link in the output must come from a search result, a fetch or a link builder; unknown URLs are dropped.
- **Strict CSP**, output sanitization and CSRF protection in the web app.
- **Honest labels:** AI text is badged and validated against the computed facts; on failure the page falls back to rule-based text and says why.
- The LLM and search run locally, so no trip data goes to an LLM vendor. Never expose the app to the internet without `APP_AUTH_ENABLED=true`.
- Known HIGH risk: open models hallucinate visa rules, fees and links more than frontier models. Mitigations: provenance check, link checker, code-enforced allowlist for the visa agent, a disclaimer on every visa section.

Details and known risks: [SECURITY.md](SECURITY.md).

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
More: hardware and model choice in [docs/MODELS.md](docs/MODELS.md); all settings in [docs/CONFIGURATION.md](docs/CONFIGURATION.md); optional features (questions, flight scan, fares, re-plan) in [docs/HITL_AND_FLIGHT_SCAN.md](docs/HITL_AND_FLIGHT_SCAN.md); the classic and LangGraph orchestrators in [docs/ORCHESTRATOR.md](docs/ORCHESTRATOR.md).

Tests:

```bash
make test-py     # agent: pytest in a container (LLM mocked with respx, --network none)
make test-java   # web: mvn test in a maven:3.9-temurin-21 container
make hmac-vectors  # optional: shared HMAC test vectors used by both test suites
make lint
```

Test counts and the date they were taken are in [docs/STATUS.md](docs/STATUS.md).

Troubleshooting:

- First start is slow: `ollama-init` is downloading models. Watch with `make logs`.
- `agent` unhealthy: check `docker compose logs agent` (missing `AGENT_HMAC_SECRET` fails fast).
- Plans time out on CPU: use a smaller model or the host-llm profile.

## Limitations and next steps

Honest list, last refreshed 2026-12-30 (the data items were refreshed 2026-12-07):

- **Some data is drafted and not human-confirmed.** Since 2026-12-07 a person has confirmed the Lebanon, Egypt and US Schengen rows (original 2018 text of Regulation (EU) 2018/1806, later amendments not checked) and four application centres (EG to NL, LB to NL, LB to DE, LB to FR); the UK and Canada rows were AI-checked only. Pending: Egypt to Greece (H10), the residence-permit rule (H15), ETIAS, and the flight data checks. The plan pages label these as drafts.
- **Human data tasks (H0 to H8):** confirm those entry rows, add plug types, emergency numbers and the EES border note, add a German rail rate, review the German diet phrases and country-facts aliases, re-read the seasonal events file each cycle, and review the Dutch cost levels. See `docs/process/PLAN_AMENDMENT_CYCLE5.md`.
- **Map data depends on a public service.** The public Overpass API often answers 502, so the OpenStreetMap vegetarian list and day-trip lookups can be missing; the page says so instead of inventing places.
- **Small local model.** The default CPU model (Qwen3 4B Instruct) limits how rich the AI text can be. A larger model through a host Ollama is possible (`make up-hostllm`).
- **Prices are estimates.** Fare sources are optional and off by default; without them flight figures are teaser prices or a distance estimate, labelled as such. Cost levels are rough planning figures.
- **Not yet done:** a mobile-width visual check, a clean dependency audit (see [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md): OSV-Scanner, Trivy, pip-audit and gitleaks ran; OWASP Dependency-Check did not complete without an NVD key and two image scans failed; after the patch upgrades 9 Java advisories remain (4 critical, 2 high, 3 moderate; 8 need the Spring Boot 4 / Spring Framework 7 major, 1 has no fix listed) and 4 orjson advisories have no fixed release), and the Docker end-to-end comparison of the two orchestrators. The LangGraph orchestrator is merged into `main`; `ORCHESTRATOR=classic` is the default (see [docs/ORCHESTRATOR.md](docs/ORCHESTRATOR.md)).

How the project was built and reviewed: [docs/process/README.md](docs/process/README.md). Status details by cycle: [docs/STATUS.md](docs/STATUS.md).

## Licence

The code is under the [Apache License 2.0](LICENSE). Models and dependencies keep their own licences: Qwen3 is Apache-2.0, and Llama models (optional) use the Llama Community License, which you accept yourself. See [SECURITY.md](SECURITY.md) for the dependency licence check.
