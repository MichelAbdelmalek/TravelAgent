"""Graph state: control data only (A3.2.1).

Allowed: enums, counters, booleans, step names and model tags. Never in state: the PlanRequest or any field of it,
the brief, section models, URLs, prompts, LLM text, exception messages, the job id. A test fixes this key allowlist and
serializes every intermediate state looking for sentinel strings.

(No `from __future__ import annotations` here: LangGraph resolves the TypedDict hints at runtime.)
"""

from operator import add
from typing import Annotated, TypedDict


class NodeOutcome(TypedDict):
    node: str
    status: str  # AgentStatus value
    error_code: str | None  # AgentErrorCode value
    seconds: float


class PlanGraphState(TypedDict, total=False):
    mode: str  # "hybrid" | "agentic" | "deterministic"
    selected: list[str]  # Section enum values requested
    outcomes: Annotated[list[NodeOutcome], add]
    use_llm: bool
    enrich_queue: list[str]  # remaining steps, from settings.enrich_steps
    enrich_current: str | None
    invalid_streak: int
    llm_unreachable: bool
    model_unreliable: bool
    steps_run: list[str]
    steps_skipped: list[str]
    tab_reasons: dict[str, str]  # step -> enum reason strings only
    ai_tabs: list[str]
    ai_overview: bool
    ai_flights_summary: bool
    last_model: str | None  # model tag of the previous LLM call (swap estimate)
    deep_done: bool  # the dining-depth stage (MENU_READ / REVIEW_SUMMARY) already ran
    fallback: dict[str, list[str]]  # step -> [code, detail]: closed enums or an exception class name (A12.6)
    ai_visa_explain: bool
    ai_lean_text: bool
    has_visa_docs: bool
    hitl_code: str | None  # A13 Part 2: the gap code asked about (enum), the only HITL key
    enrich_kind: str | None  # the gate's last decision: "llm" | "deep" | "done"


STATE_KEYS: frozenset[str] = frozenset(PlanGraphState.__annotations__)
