# Configuration

Moved from the README. Text is unchanged.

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

## Outbound fetching and links (moved from the README safety section)

- **SSRF guard** on every outbound fetch (`netguard.py`), with an official-domain allowlist for visa pages and polite fetching (robots.txt, pacing, circuit breakers). Bot protection, CAPTCHAs and refusals are never bypassed.
- **URL provenance:** every link in the output must come from a search result, a fetch or a link builder; unknown URLs are dropped. A link checker marks dead links, and blocked sites are shown as "does not allow automatic checks", never as broken.

