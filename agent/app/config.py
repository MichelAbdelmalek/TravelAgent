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
    # Structured output for hybrid steps: "schema" (json_schema, grammar-constrained on Ollama) -> "object"
    # (json_object) -> "off" (prompt only). A mode the server rejects (HTTP 400/422) falls back to the next one.
    llm_json_mode: Literal["schema", "object", "off"] = "schema"
    # Attempts per call on connection errors / 5xx / 429. Timeouts are never retried.
    llm_max_attempts: int = 2

    # ---- pipeline (A2.2.2 / A2.2.5)
    pipeline_mode: PipelineMode = PipelineMode.HYBRID
    # classic = the hand-written orchestrator; graph = the same steps as a LangGraph StateGraph (A3). Rollback: classic.
    orchestrator: Literal["classic", "graph"] = "classic"
    # Ordered, comma separated. Tab steps (ITINERARY, DINING, HOTELS) are written by the LLM in hybrid mode (A2.11).
    llm_enrich_steps: str = "ITINERARY,DINING,SYNTH,FLIGHTS_SUMMARY,HOTELS"
    synth_max_tokens: int = 450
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

    # ---- flight price research (A2.5). Official airline domains + en.wikipedia.org only, robots.txt honoured.
    flight_research_enabled: bool = True
    flight_research_max_searches: int = Field(default=6, ge=0, le=10)
    flight_research_max_fetches: int = Field(default=4, ge=0, le=8)
    flight_research_deadline_s: float = Field(default=45.0, ge=1.0, le=120.0)
    flight_research_cache_ttl: int = Field(default=21600, ge=0)
    flight_research_host_spacing_s: float = Field(default=2.0, ge=1.0, le=60.0)  # min gap per host (politeness floor)
    flight_research_fetch_timeout_s: float = Field(default=15.0, ge=1.0, le=60.0)
    flight_research_breaker_ttl_s: int = Field(default=3600, ge=60)  # host pause after 403/429/503/challenge
    flight_research_robots_ttl_s: int = Field(default=86400, ge=60)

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
    def _flight_weights(self) -> Settings:
        ws = (self.flight_w_price, self.flight_w_comfort, self.flight_w_duration)
        if min(ws) < 0 or sum(ws) <= 0:
            raise ValueError("FLIGHT_W_* weights must be >= 0 and sum to more than 0")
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
        return self.google_places_api_key is not None

    @property
    def debug(self) -> bool:
        return self.log_level.upper() == "DEBUG"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
