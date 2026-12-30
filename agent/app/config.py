"""Service settings. All configuration comes from environment variables; secrets are SecretStr."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PipelineMode(StrEnum):
    HYBRID = "hybrid"
    AGENTIC = "agentic"
    DETERMINISTIC = "deterministic"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None, extra="ignore", case_sensitive=False, hide_input_in_errors=True
    )

    # ---- HMAC (shared with the Java web app)
    agent_hmac_key_id: str = "k1"
    agent_hmac_secret: SecretStr
    agent_hmac_secret_previous: SecretStr | None = None
    hmac_max_skew_seconds: int = 300
    max_request_bytes: int = 65536

    # ---- LLM (OpenAI-compatible endpoint, Ollama by default)
    llm_base_url: str = "http://ollama:11434/v1"
    llm_api_key: SecretStr = SecretStr("ollama")
    llm_model_planner: str = "qwen3:4b-instruct-2507-q4_K_M"
    llm_model_specialist: str = "qwen3:4b-instruct-2507-q4_K_M"
    llm_model_synth: str = "qwen3:4b-instruct-2507-q4_K_M"
    # Per-task model routing (A3.5). LLM_TASK_MODELS is a JSON object {task: [model, fallback, ...]} (empty = every task
    # uses its LLM_MODEL_* role variable, i.e. the single tested model). Only tags in LLM_APPROVED_MODELS are allowed
    # (empty = the union of the three role variables) and only those are ever pulled by scripts/pull-models.sh.
    llm_task_models: str = ""
    llm_approved_models: str = ""
    llm_model_swap_s: float = Field(default=15.0, ge=0.0)  # measured model load time (seed until `make bench-tasks`)
    llm_timeout_s: float = 240.0  # per call (CPU profile)
    llm_temperature: float = 0.2
    llm_max_output_tokens: int = 6000  # ceiling for agentic tool loops; hybrid steps pass their own cap
    max_tokens_per_job: int = 20_000
    agent_concurrency: int = 1
    # Think mode off: "/no_think" is appended to the system prompt (Qwen3 soft switch) and
    # extra_body {"think": false} is sent (Ollama native flag). Set LLM_NO_THINK=false for non-Qwen3 servers.
    llm_no_think: bool = True
    # Top-level `reasoning_effort` on /v1/chat/completions ("" = field not sent). "none" switches Qwen3 reasoning off on
    # recent Ollama (0.40.x ignores think=false and /no_think there). Other servers may reject the unknown field.
    llm_reasoning_effort: Literal["", "none", "low", "medium", "high"] = ""
    # Structured output for hybrid steps: "schema" (json_schema, grammar-constrained on Ollama) -> "object"
    # (json_object) -> "off" (prompt only). A mode the server rejects (HTTP 400/422) falls back to the next one.
    llm_json_mode: Literal["schema", "object", "off"] = "schema"
    # Attempts per call on connection errors / 5xx / 429. Timeouts are never retried.
    llm_max_attempts: int = 2

    # ---- pipeline (A2.2.2 / A2.2.5)
    pipeline_mode: PipelineMode = PipelineMode.HYBRID
    # classic = the hand-written orchestrator; graph = the same steps as a LangGraph StateGraph (A3, A13). Rollback: classic.
    orchestrator: Literal["classic", "graph"] = "classic"
    # A13 Part 2 (ask only what is missing). Off by default; works on both orchestrators; no checkpointer (A3.6).
    hitl_enabled: bool = False
    hitl_answer_timeout_s: float = Field(default=600, ge=60, le=1800)
    hitl_gaps: str = "PASSPORT_CHOICE,RESIDENCE_STATUS,DATES_START,BUDGET_SCOPE,DIET_OTHER"
    hitl_dates_min_slack_days: int = Field(default=7, ge=3, le=30)
    # Ordered, comma separated. Tab steps (ITINERARY, DINING, HOTELS) are written by the LLM in hybrid mode (A2.11).
    # VISA_EXPLAIN (A3.5, on by default by user decision) writes the short 'your document pack' text of the visa tab.
    # SYNTH runs after HOTELS (A7 decision) so the AI overview sees the final budget. LEAN_TEXT (A7) is known but NOT a default step since A8 (user decision: the lean intro is a fixed template).
    llm_enrich_steps: str = "ITINERARY,VISA_EXPLAIN,DINING,FLIGHTS_SUMMARY,HOTELS,SYNTH,MENU_READ,REVIEW_SUMMARY"
    synth_max_tokens: int = 450
    visa_explain_max_tokens: int = Field(default=300, ge=40, le=400)
    flights_summary_max_tokens: int = 160
    synth_max_prompt_tokens: int = 1200
    # ---- per-tab LLM generation (A2.11.2)
    itinerary_ai_max_days: int = Field(default=10, ge=1, le=30)  # days after this keep the rule-based day
    llm_phase_cutoff_s: float = Field(default=720.0, ge=0.0)  # no new LLM step starts after this much job time
    # User decision: named restaurants and hotels, labelled "AI-suggested, may not exist, verify".
    # false -> generic ideas (dining) and areas (hotels) only.
    llm_allow_named_places: bool = True
    itinerary_max_tokens_cap: int = Field(default=900, ge=100)
    # Itinerary is generated in sequential chunks of at most this many days, one short call each (A2.11 chunking).
    itinerary_chunk_days: int = Field(default=3, ge=1, le=10)
    itinerary_chunk_max_tokens: int = Field(default=520, ge=100)
    dining_max_tokens_cap: int = Field(default=600, ge=100)
    hotels_max_tokens_cap: int = Field(default=400, ge=100)
    deterministic_stage_timeout_s: float = 90.0
    llm_expected_gen_tps: float = 5.0
    llm_expected_prompt_tps: float = 25.0

    # ---- web tools
    searxng_url: str = "http://searxng:8080"
    web_fetch_max_chars: int = 12000
    web_fetch_enabled: bool = True
    link_check_enabled: bool = True

    # ---- optional providers
    amadeus_client_id: SecretStr | None = None
    amadeus_client_secret: SecretStr | None = None
    amadeus_base_url: str = "https://test.api.amadeus.com"
    google_places_api_key: SecretStr | None = None
    places_flag: bool = Field(False, validation_alias="PLACES_ENABLED")
    places_monthly_cap: int = Field(800, ge=1, le=900)
    places_max_cities_per_plan: int = Field(3, ge=1, le=6)
    places_timeout_s: float = Field(8.0, ge=2, le=20)
    places_breaker_ttl_s: int = Field(900, ge=60, le=86400)
    places_counter_path: str = "/data/places/usage.json"
    places_base_url: str = "https://places.googleapis.com"
    fx_api_base_url: str = "https://api.frankfurter.dev/v1"

    # ---- limits
    max_concurrent_jobs: int = 1
    max_queued_jobs: int = 20
    job_ttl_seconds: int = 7200
    job_timeout_seconds: int = 900
    agent_timeout_seconds: int = 300
    max_tool_iterations: int = 10
    max_web_searches_per_agent: int = 6
    max_web_fetches_per_agent: int = 6
    tool_timeout_s: float = 45.0

    # ---- cache TTLs
    cache_ttl_visa_seconds: int = 86400
    cache_ttl_essentials_seconds: int = 86400
    cache_ttl_flights_seconds: int = 1800
    cache_ttl_hotels_seconds: int = 10800

    # ---- flight scoring (A2.4, version fs-1). Weights >= 0 with a positive sum, validated at startup.
    flight_w_price: float = 0.5
    flight_w_comfort: float = 0.3
    flight_w_duration: float = 0.2
    flight_pen_stop: float = 12.0
    flight_pen_tight: float = 10.0
    flight_tight_intl_min: int = 60
    flight_tight_domestic_min: int = 45
    flight_pen_long_layover: float = 2.5  # per started 30 min above flight_long_layover_min
    flight_long_layover_min: int = 180
    flight_cap_long_layover: float = 20.0
    flight_pen_overnight: float = 15.0
    flight_pen_redeye: float = 8.0  # doubled when avoid_overnight
    flight_pen_early: float = 5.0
    flight_pen_late: float = 4.0
    flight_pen_excess_10min: float = 1.0
    flight_cap_excess: float = 30.0
    flight_pen_self_transfer: float = 15.0
    flight_pen_airport_change: float = 20.0
    flight_pen_bag: float = 5.0
    flight_bonus_preferred: float = 5.0
    # half-penalties for unknown data (A2.4.3)
    flight_pen_unknown_stops: float = 12.0  # fs-2: same as one known stop (A2.11.3a)
    flight_unknown_stops_comfort_cap: int = Field(default=55, ge=0, le=100)  # fs-2
    flight_pen_unknown_layover: float = 5.0
    flight_pen_unknown_redeye: float = 2.0
    flight_pen_unknown_bags: float = 2.5

    # ---- flight price research (A2.5). Official airline domains only (no Wikipedia), robots.txt honoured.
    flight_research_enabled: bool = True
    flight_research_max_searches: int = Field(default=8, ge=0, le=10)
    flight_research_max_fetches: int = Field(default=4, ge=0, le=8)
    flight_research_deadline_s: float = Field(default=45.0, ge=1.0, le=120.0)
    flight_research_cache_ttl: int = Field(default=21600, ge=0)
    flight_research_host_spacing_s: float = Field(default=2.0, ge=1.0, le=60.0)  # min gap per host (politeness floor)
    flight_research_fetch_timeout_s: float = Field(default=15.0, ge=1.0, le=60.0)
    flight_research_breaker_ttl_s: int = Field(default=3600, ge=60)  # host pause after 403/429/503/challenge
    flight_research_robots_ttl_s: int = Field(default=86400, ge=60)
    # Flexible-dates flight scan (Phase 1). Off by default; bounds are enforced in `_flight_scan_bounds`.
    flight_scan_enabled: bool = False
    flight_scan_max_dates: int = 5
    flight_scan_searches_per_date: int = 3
    flight_scan_deadline_s: float = 90
    flight_scan_good_price_pct: float = 15

    # Flight fare sources (milestone 1: Aviasales Data API). Off by default; contract 1.17; deploy the agent before the web.
    fare_sources_enabled: bool = False
    travelpayouts_token: SecretStr | None = None
    travelpayouts_marker: str | None = Field(default=None, repr=False)  # not a secret, but never logged
    travelpayouts_base_url: str = "https://api.travelpayouts.com"
    aviasales_book_base_url: str = "https://www.aviasales.com"
    fare_max_requests_per_hour: int = Field(default=60, ge=1, le=300)
    fare_breaker_ttl_s: int = Field(default=900, ge=60, le=7200)
    fare_cache_ttl_s: int = Field(default=3600, ge=0, le=21600)
    fare_timeout_s: float = Field(default=8.0, ge=1.0, le=20.0)
    fare_deadline_s: float = Field(default=20.0, ge=5.0, le=60.0)

    # Duffel (milestone 2). Offers reach a traveller only with a duffel_live_ token AND duffel_env == "live".
    duffel_token: SecretStr | None = None
    duffel_env: Literal["test", "live"] = "test"
    duffel_base_url: str = "https://api.duffel.com"
    duffel_version: str = "v2"
    duffel_supplier_timeout_ms: int = Field(default=10000, ge=2000, le=20000)
    duffel_links_enabled: bool = False
    duffel_links_hosts: str = "links.duffel.com"
    web_public_base_url: str = "http://127.0.0.1:8080"
    fare_link_max_per_job_per_hour: int = Field(default=5, ge=1, le=20)
    fare_link_max_per_hour: int = Field(default=60, ge=1, le=300)

    # Multi-airport search (contract 1.19): with fare sources on and no destination cities, ask the country's main airports.
    flight_hubs_enabled: bool = False
    flight_hub_max: int = Field(default=4, ge=1, le=6)
    flight_hub_deadline_s: float = Field(default=45.0, ge=10.0, le=60.0)  # overall time for the hub loop
    # Nearby-dates fallback for hub choices only (contract 1.20); the main pair stays exact dates.
    fare_nearby_depart_days: int = Field(default=7, ge=1, le=14)
    fare_nearby_length_days: int = Field(default=3, ge=0, le=7)
    # A flight choice can start a new plan (contract 1.21); keeps the trip request in agent memory until the plan expires.
    flight_replan_enabled: bool = False

    # ---- visa knowledge base and indicative entry-type data (docs/process/PLAN_AMENDMENT_VISA.md A3.2)
    visa_kb_stale_days: int = Field(default=180, ge=1)
    passport_index_stale_months: int = Field(default=6, ge=1)

    # ---- visa official-page research (docs/process/PLAN_AMENDMENT_VISA.md A3.3.3). Exact pages from visa_sources.yaml (fetch: true) only.
    visa_source_max_fetches: int = Field(default=5, ge=0, le=8)  # live page fetches per job
    visa_source_cache_ttl: int = Field(default=0, ge=0)  # 0 = live on every request (no cross-job cache); >0 caches extracted items only
    visa_provider_fetch: bool = False  # VFS/TLScontact/BLS pages are never fetched unless a maintainer enables this
    visa_research_deadline_s: float = Field(default=30.0, ge=1.0, le=90.0)  # overall visa research deadline

    # ---- entry-type research (docs/process/PLAN_AMENDMENT_RESEARCH.md A6.2; Wikipedia/Wikivoyage NOT used, A6.D).
    # Official-domain search + rule extraction + an optional LLM fallback that reads short windows of fetched text.
    entry_research_enabled: bool = True
    entry_research_llm: bool = True  # false -> deterministic extraction only (no fetched text reaches a prompt)
    # A15: every distinct pair is checked (not only UNKNOWN ones); budgets are per pair, with run totals.
    entry_research_max_pairs: int = Field(default=4, ge=0, le=6)
    entry_research_max_searches: int = Field(default=8, ge=0, le=12)
    entry_research_max_fetches: int = Field(default=6, ge=0, le=8)
    entry_research_max_searches_per_pair: int = Field(default=2, ge=0, le=3)
    entry_research_max_fetches_per_pair: int = Field(default=2, ge=0, le=3)
    entry_research_deadline_s: float = Field(default=20.0, ge=1.0, le=60.0)
    entry_research_llm_timeout_s: float = Field(default=25.0, ge=5.0, le=60.0)
    entry_research_cache_ttl: int = Field(default=604800, ge=0)
    visa_draft_confirm_enabled: bool = True

    # ---- place verification (A6.5): public Nominatim + Overpass (OpenStreetMap), own websites. No LLM.
    place_verify_enabled: bool = True
    place_verify_deadline_s: float = Field(default=40.0, ge=5.0, le=120.0)
    place_verify_max_places: int = Field(default=30, ge=0, le=60)
    place_verify_max_nominatim: int = Field(default=12, ge=0, le=40)
    place_verify_max_site_fetches: int = Field(default=6, ge=0, le=20)
    place_verify_cache_ttl: int = Field(default=2592000, ge=0)
    place_verify_nominatim_url: str = "https://nominatim.openstreetmap.org"
    place_verify_overpass_url: str = "https://overpass-api.de/api/interpreter"
    # Comma separated hostnames of a self-hosted Nominatim/Overpass (explicit opt-in; nothing else is accepted
    # besides the hosts listed under secondary_sources in official_domains.yaml).
    place_verify_self_hosts: str = ""
    place_verify_user_agent: str = "TravelAgentBot/1.0 (+self-hosted trip planner)"

    # ---- dining depth (A6.5b): menu from the restaurant's own site, sourced review points, meal slots.
    dining_deep_enabled: bool = True
    dining_deep_max_restaurants: int = Field(default=6, ge=0, le=12)
    dining_deep_deadline_s: float = Field(default=90.0, ge=10.0, le=240.0)
    dining_deep_per_restaurant_s: float = Field(default=25.0, ge=5.0, le=60.0)
    dining_deep_llm_max_calls: int = Field(default=4, ge=0, le=12)  # 0 = deterministic only
    dining_menu_max_bytes: int = Field(default=600_000, ge=10_000, le=1_000_000)
    dining_review_max_searches: int = Field(default=2, ge=0, le=3)
    dining_review_max_page_fetches: int = Field(default=2, ge=0, le=3)
    dining_max_walk_min: int = Field(default=20, ge=5, le=45)
    dining_walk_kmh: float = Field(default=4.8, ge=2.0, le=7.0)
    dining_detour_factor: float = Field(default=1.3, ge=1.0, le=2.5)

    # ---- lean plan (A7.2). A rebuilt low-cost variant of the whole trip; deterministic, dates never change.
    lean_plan_enabled: bool = True
    # OVER = only when the budget does not fit; OVER_OR_WITHIN = also when spend is above 90% of the budget (user decision).
    lean_plan_trigger: Literal["OVER", "OVER_OR_WITHIN"] = "OVER_OR_WITHIN"
    lean_max_paid_per_day: int = Field(default=1, ge=0, le=3)
    lean_max_daytrip_days: int = Field(default=2, ge=0, le=5)
    lean_cluster_km: int = Field(default=10, ge=2, le=50)
    lean_min_nights: int = Field(default=2, ge=1, le=7)
    lean_activity_factor: float = Field(default=0.5, ge=0.0, le=1.0)
    lean_peak_factor: float = Field(default=1.15, ge=1.0, le=1.6)
    lean_text_max_tokens: int = Field(default=90, ge=40, le=160)

    # ---- nearby day-trip candidates (A7.5). Effective only when PLACE_VERIFY_ENABLED=true (same OSM approval).
    nearby_candidates_enabled: bool = True
    nearby_radius_km: int = Field(default=40, ge=5, le=80)
    nearby_max_candidates: int = Field(default=8, ge=0, le=12)
    nearby_deadline_s: float = Field(default=15.0, ge=3.0, le=40.0)

    # ---- visa deadlines (A7.7) and flight evidence (A7.3)
    visa_appointment_lead_days: int = Field(default=21, ge=0, le=90)
    flight_stale_phrase_days: int = Field(default=45, ge=7, le=120)

    # ---- cycle 2 (A8)
    budget_tier_mid_min_ratio: float = Field(default=1.0, ge=0.6, le=1.3)  # ground budget / MID ground cost; below = LOW
    hotels_tokens_per_city: int = Field(default=150, ge=90, le=220)
    place_verify_elsewhere_check: bool = True  # name-only Nominatim query: a hotel/restaurant only found elsewhere is dropped
    nearby_min_km: int = Field(default=12, ge=5, le=40)
    nearby_daytrip_min_nights: int = Field(default=3, ge=2, le=14)
    rail_detour_factor: float = Field(default=1.25, ge=1.0, le=1.6)
    rail_max_km: int = Field(default=900, ge=300, le=1500)
    intercity_enabled: bool = True
    lean_free_osm_classes: str = (
        "leisure=park,leisure=garden,historic=memorial,historic=monument,tourism=viewpoint,place=square,highway=pedestrian"
    )
    # Map-based vegetarian/vegan restaurant list (OpenStreetMap via Overpass; same approval as PLACE_VERIFY_ENABLED).
    veg_osm_enabled: bool = True
    veg_osm_max_per_city: int = Field(default=8, ge=0, le=15)
    veg_osm_radius_km: int = Field(default=4, ge=1, le=15)
    veg_osm_deadline_s: float = Field(default=15.0, ge=3.0, le=40.0)

    # ---- cycle 3 (A9). OSM transient handling, per-section place-check time, hotel mode, nearby notability filter.
    osm_breaker_transient_s: float = Field(default=120.0, ge=30.0, le=600.0)  # breaker TTL for 502/504 (429/503 keep 900 s)
    osm_retry_backoff_s: float = Field(default=8.0, ge=5.0, le=30.0)
    osm_retry_after_max_s: float = Field(default=30.0, ge=10.0, le=60.0)
    place_verify_itinerary_s: float = Field(default=20.0, ge=5.0, le=60.0)
    place_verify_dining_s: float = Field(default=10.0, ge=3.0, le=40.0)
    place_verify_hotels_s: float = Field(default=10.0, ge=3.0, le=40.0)
    hotels_named: bool = False  # named hotels need this AND llm_allow_named_places
    nearby_require_wikidata: bool = True

    # ---- cycle 4 (A10). Visa channel lookup, OSM outage memo, web vegetarian rows, curated seasonal file.
    visa_channel_fetch_enabled: bool = True
    visa_channel_fetch_timeout_s: float = Field(default=12.0, ge=3.0, le=20.0)
    visa_channel_cache_ttl: int = Field(default=604800, ge=0, le=2592000)  # 0 = no cache
    osm_outage_trips: int = Field(default=2, ge=2, le=5)
    osm_outage_window_s: float = Field(default=1800.0, ge=600.0, le=3600.0)
    osm_outage_memo_s: float = Field(default=900.0, ge=300.0, le=1800.0)
    place_verify_hit_cache_ttl: int = Field(default=2592000, ge=0, le=2592000)
    veg_web_enabled: bool = True  # effective only with PLACE_VERIFY_ENABLED=true
    veg_web_max_queries_per_city: int = Field(default=2, ge=1, le=2)
    veg_web_max_per_city: int = Field(default=6, ge=0, le=8)
    veg_web_deadline_s: float = Field(default=15.0, ge=5.0, le=30.0)
    seasonal_highlights_enabled: bool = True
    seasonal_max_lookups: int = Field(default=4, ge=0, le=8)

    # ---- ops
    log_level: str = "INFO"
    log_llm_content: bool = False
    agent_stub_mode: bool = False
    stub_result_path: str | None = None

    @field_validator(
        "agent_hmac_secret_previous",
        "amadeus_client_id",
        "amadeus_client_secret",
        "google_places_api_key",
        "stub_result_path",
        "travelpayouts_token",
        "travelpayouts_marker",
        "duffel_token",
        mode="before",
    )
    @classmethod
    def _empty_to_none(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip() == "":
            return None
        return v

    @field_validator("llm_api_key", mode="before")
    @classmethod
    def _default_api_key(cls, v: Any) -> Any:
        if v is None or (isinstance(v, str) and v.strip() == ""):
            return "ollama"
        return v

    @field_validator("agent_hmac_secret")
    @classmethod
    def _secret_len(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("AGENT_HMAC_SECRET must be at least 32 bytes")
        if v.get_secret_value().startswith("change-me"):
            raise ValueError("AGENT_HMAC_SECRET still has the .env.example placeholder; run `make init`")
        return v

    @field_validator("pipeline_mode", mode="before")
    @classmethod
    def _norm_mode(cls, v: Any) -> Any:
        return v.strip().lower() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _hitl_bounds(self) -> Settings:
        valid = {"PASSPORT_CHOICE", "RESIDENCE_STATUS", "DATES_START", "BUDGET_SCOPE", "DIET_OTHER", "DATES_FLIGHT"}
        codes = [x.strip() for x in self.hitl_gaps.split(",") if x.strip()]
        if not set(codes) <= valid:
            raise ValueError("HITL_GAPS contains an unknown gap code")
        if self.hitl_enabled and self.pipeline_mode == PipelineMode.AGENTIC:
            raise ValueError("HITL_ENABLED needs a hybrid or deterministic pipeline")
        scan_s = self.flight_scan_deadline_s + 15 if self.flight_scan_enabled else 0  # scan-then-park first run
        if self.hitl_answer_timeout_s + self.job_timeout_seconds + 300 + scan_s > self.job_ttl_seconds:
            raise ValueError(
                "HITL_ANSWER_TIMEOUT_S + JOB_TIMEOUT_SECONDS + 300 (+ FLIGHT_SCAN_DEADLINE_S + 15 when the scan is on) "
                "must not exceed JOB_TTL_SECONDS"
            )
        return self

    @model_validator(mode="after")
    def _flight_scan_bounds(self) -> Settings:
        if not 2 <= self.flight_scan_max_dates <= 7:
            raise ValueError("FLIGHT_SCAN_MAX_DATES must be between 2 and 7")
        if self.flight_scan_searches_per_date < 1:
            raise ValueError("FLIGHT_SCAN_SEARCHES_PER_DATE must be at least 1")
        if self.flight_scan_enabled and self.flight_scan_searches_per_date > self.flight_research_max_searches:
            raise ValueError("FLIGHT_SCAN_SEARCHES_PER_DATE must not exceed FLIGHT_RESEARCH_MAX_SEARCHES")
        if not 10 <= self.flight_scan_deadline_s <= 300:
            raise ValueError("FLIGHT_SCAN_DEADLINE_S must be between 10 and 300")
        if self.flight_scan_enabled and self.flight_scan_deadline_s >= self.job_timeout_seconds:
            raise ValueError("FLIGHT_SCAN_DEADLINE_S must be below JOB_TIMEOUT_SECONDS when the scan is on")
        if not 0 <= self.flight_scan_good_price_pct <= 100:
            raise ValueError("FLIGHT_SCAN_GOOD_PRICE_PCT must be between 0 and 100")
        return self

    @model_validator(mode="after")
    def _hub_deadline_fits(self) -> Settings:
        # the hub loop (its deadline plus one last call up to FARE_DEADLINE_S) must leave 20 s of the stage timeout
        # for research and the main fare picks, or the whole flights section would fall back
        if self.flight_hub_deadline_s + self.fare_deadline_s >= self.deterministic_stage_timeout_s - 20:
            raise ValueError("FLIGHT_HUB_DEADLINE_S + FARE_DEADLINE_S must be below DETERMINISTIC_STAGE_TIMEOUT_S minus 20")
        return self

    @model_validator(mode="after")
    def _fare_hosts(self) -> Settings:
        from urllib.parse import urlsplit

        for name, url, host in (
            ("TRAVELPAYOUTS_BASE_URL", self.travelpayouts_base_url, "api.travelpayouts.com"),
            ("AVIASALES_BOOK_BASE_URL", self.aviasales_book_base_url, "www.aviasales.com"),
            ("DUFFEL_BASE_URL", self.duffel_base_url, "api.duffel.com"),
            ("PLACES_BASE_URL", self.places_base_url, "places.googleapis.com"),
        ):
            parts = urlsplit(url)
            try:
                port = parts.port
            except ValueError:
                port = -1
            if parts.scheme != "https" or parts.hostname != host or parts.username or parts.password or port:
                raise ValueError(f"{name} must be an https URL on exactly {host}")
        return self

    @model_validator(mode="after")
    def _web_public_base(self) -> Settings:
        if not self.duffel_links_enabled:
            return self
        from urllib.parse import urlsplit

        parts = urlsplit(self.web_public_base_url)
        try:
            parts.port  # noqa: B018 - raises on a bad port
        except ValueError:
            raise ValueError("WEB_PUBLIC_BASE_URL has a bad port") from None
        local = parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1")
        if (
            not (parts.scheme == "https" or local)
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("WEB_PUBLIC_BASE_URL must be https (http only for 127.0.0.1, localhost or [::1]) without userinfo, query or fragment")
        return self

    @property
    def aviasales_enabled(self) -> bool:
        return bool(self.fare_sources_enabled and self.travelpayouts_token and self.travelpayouts_marker)

    @property
    def duffel_enabled(self) -> bool:
        return bool(self.fare_sources_enabled and self.duffel_token)

    @property
    def duffel_live_ready(self) -> bool:
        return bool(
            self.duffel_enabled
            and self.duffel_token is not None
            and self.duffel_token.get_secret_value().startswith("duffel_live_")
            and self.duffel_env == "live"
        )

    @model_validator(mode="after")
    def _flight_weights(self) -> Settings:
        ws = (self.flight_w_price, self.flight_w_comfort, self.flight_w_duration)
        if min(ws) < 0 or sum(ws) <= 0:
            raise ValueError("FLIGHT_W_* weights must be >= 0 and sum to more than 0")
        return self

    @model_validator(mode="after")
    def _cycle2_bounds(self) -> Settings:
        import re

        if self.nearby_min_km >= self.nearby_radius_km:
            raise ValueError("NEARBY_MIN_KM must be smaller than NEARBY_RADIUS_KM")
        parts = [x.strip() for x in self.lean_free_osm_classes.split(",") if x.strip()]
        if len(parts) > 12 or not all(re.fullmatch(r"[a-z_]+=[a-z_]+", x) for x in parts):
            raise ValueError("LEAN_FREE_OSM_CLASSES must be at most 12 key=value pairs (lower case letters and _)")
        return self

    @model_validator(mode="after")
    def _cycle3_bounds(self) -> Settings:
        if self.osm_breaker_transient_s >= 900:
            raise ValueError("OSM_BREAKER_TRANSIENT_S must be below the 900 s throttle breaker")
        if self.osm_retry_after_max_s < self.osm_retry_backoff_s:
            raise ValueError("OSM_RETRY_AFTER_MAX_S must be at least OSM_RETRY_BACKOFF_S")
        return self

    @model_validator(mode="after")
    def _cycle4_bounds(self) -> Settings:
        if self.osm_outage_memo_s <= self.osm_breaker_transient_s:
            raise ValueError("OSM_OUTAGE_MEMO_S must be greater than OSM_BREAKER_TRANSIENT_S")
        return self

    @property
    def lean_free_classes(self) -> frozenset[str]:
        return frozenset(x.strip() for x in self.lean_free_osm_classes.split(",") if x.strip())

    @model_validator(mode="after")
    def _place_verify_hosts(self) -> Settings:
        """Nominatim/Overpass must be https hosts from secondary_sources, or an explicitly listed self-host."""
        from urllib.parse import urlsplit

        from app.services.link_policy import host_matches, load_official_domains

        allowed = set(load_official_domains().secondary) | {
            h.strip().lower() for h in self.place_verify_self_hosts.split(",") if h.strip()
        }
        for name, url in (
            ("PLACE_VERIFY_NOMINATIM_URL", self.place_verify_nominatim_url),
            ("PLACE_VERIFY_OVERPASS_URL", self.place_verify_overpass_url),
        ):
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme != "https" or not host or parts.username or parts.password:
                raise ValueError(f"{name} must be an https URL without credentials")
            if not any(host_matches(host, a) for a in allowed):
                raise ValueError(f"{name} host is not in secondary_sources nor PLACE_VERIFY_SELF_HOSTS")
        return self

    @model_validator(mode="after")
    def _model_routing(self) -> Settings:
        from app.llm.routing import validate_routing  # local import: routing imports the agent runtime

        validate_routing(self)
        return self

    @property
    def approved_models(self) -> list[str]:
        from app.llm.routing import approved_models

        return approved_models(self)

    @property
    def task_models(self) -> dict[str, list[str]]:
        from app.llm.routing import parse_task_models

        return parse_task_models(self.llm_task_models)

    @property
    def enrich_steps(self) -> list[str]:
        return [x.strip().upper() for x in self.llm_enrich_steps.split(",") if x.strip()]

    @property
    def amadeus_enabled(self) -> bool:
        return self.amadeus_client_id is not None and self.amadeus_client_secret is not None

    @property
    def places_enabled(self) -> bool:
        return self.places_flag and self.google_places_api_key is not None

    @property
    def places_key_missing(self) -> bool:
        return self.places_flag and self.google_places_api_key is None

    @property
    def debug(self) -> bool:
        return self.log_level.upper() == "DEBUG"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
