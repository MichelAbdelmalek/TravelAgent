"""Per-task model routing (docs/process/PLAN_AMENDMENT_LANGGRAPH.md A3.5).

`LLM_TASK_MODELS` maps a task to a ladder of model tags. A task that is not in the map resolves to its role variable
(`LLM_MODEL_PLANNER`, `LLM_MODEL_SPECIALIST`, or `LLM_MODEL_SYNTH` for the enrichment steps), and all three default to
the single tested model, so by default every task uses one model and nothing here changes behaviour.

Rules:
- a tag must match TAG_RE and be in `LLM_APPROVED_MODELS` (default: the union of the three role variables), otherwise
  startup fails; nothing is ever pulled by the agent (it only *lists* models, at startup and at most every 10 minutes,
  and only when some ladder has more than one rung);
- a call goes to the first available rung; it moves to the next rung ONLY on "model not found / not loaded"
  (`ModelNotFound`), never on an invalid output or a timeout (a swap mid-deadline costs more than the rule-based
  fallback); when no rung is left it raises `ModelUnavailable` for that task only;
- log lines carry model tags only (a tag is not personal data), never prompts or outputs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, TypeVar

from app.agents.runtime import ModelNotFound, ModelUnavailable

if TYPE_CHECKING:
    from app.config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
LIST_TTL_S = 600.0

TASKS: tuple[str, ...] = (
    "PLANNER",
    "SPECIALIST_VISA",
    "SPECIALIST_FLIGHTS",
    "SPECIALIST_HOTELS",
    "SPECIALIST_ITINERARY",
    "SPECIALIST_DINING",
    "SPECIALIST_ESSENTIALS",
    "SYNTH_AGENTIC",
    "SYNTH",
    "FLIGHTS_SUMMARY",
    "ITINERARY",
    "DINING",
    "HOTELS",
    # steps and call sites added on main by cycles 1 to 6 (A13.P1.6)
    "VISA_EXPLAIN",
    "MENU_READ",
    "REVIEW_SUMMARY",
    "LEAN_TEXT",
    "ENTRY_EXTRACT",
)


def role_model(settings: Settings, task: str) -> str:
    """The role variable a task falls back to when it is not in LLM_TASK_MODELS."""
    if task == "PLANNER":
        return settings.llm_model_planner
    if task.startswith("SPECIALIST_") or task == "ENTRY_EXTRACT":
        return settings.llm_model_specialist
    # SYNTH_AGENTIC, SYNTH, FLIGHTS_SUMMARY, ITINERARY, DINING, HOTELS, VISA_EXPLAIN, MENU_READ, REVIEW_SUMMARY, LEAN_TEXT
    return settings.llm_model_synth


def parse_task_models(raw: str) -> dict[str, list[str]]:
    """Parse the LLM_TASK_MODELS JSON object ({task: "tag" | ["tag", fallback, ...]}). Raises ValueError."""
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("LLM_TASK_MODELS must be a JSON object") from exc
    if not isinstance(data, dict):
        raise ValueError("LLM_TASK_MODELS must be a JSON object")
    out: dict[str, list[str]] = {}
    for task, value in data.items():
        if task not in TASKS:
            raise ValueError(f"LLM_TASK_MODELS: unknown task (allowed: {', '.join(TASKS)})")
        tags = [value] if isinstance(value, str) else value
        if not isinstance(tags, list) or not tags or not all(isinstance(t, str) for t in tags):
            raise ValueError("LLM_TASK_MODELS: each task needs a model tag or a non-empty list of tags")
        out[task] = list(dict.fromkeys(tags))
    return out


def approved_models(settings: Settings) -> list[str]:
    """LLM_APPROVED_MODELS, or the union of the three role variables when it is empty."""
    raw = settings.llm_approved_models.strip()
    if raw:
        tags = [t.strip() for t in raw.split(",") if t.strip()]
    else:
        tags = [settings.llm_model_planner, settings.llm_model_specialist, settings.llm_model_synth]
    return list(dict.fromkeys(tags))


def validate_routing(settings: Settings) -> None:
    """Startup validation: every tag valid and approved. Raises ValueError (tags are not echoed back except as a
    count/position hint, they are configuration and not secrets, but the message stays generic)."""
    approved = approved_models(settings)
    for tag in approved:
        if not TAG_RE.match(tag):
            raise ValueError("LLM_APPROVED_MODELS contains an invalid model tag")
    for tag in (settings.llm_model_planner, settings.llm_model_specialist, settings.llm_model_synth):
        if not TAG_RE.match(tag):
            raise ValueError("a LLM_MODEL_* value is not a valid model tag")
        if tag not in approved:
            raise ValueError("a LLM_MODEL_* value is not in LLM_APPROVED_MODELS")
    for task, tags in parse_task_models(settings.llm_task_models).items():
        for tag in tags:
            if not TAG_RE.match(tag):
                raise ValueError(f"LLM_TASK_MODELS[{task}] contains an invalid model tag")
            if tag not in approved:
                raise ValueError(f"LLM_TASK_MODELS[{task}] uses a model that is not in LLM_APPROVED_MODELS")


def _variants(tag: str) -> set[str]:
    return {tag, tag + ":latest"} if ":" not in tag else {tag, tag.removesuffix(":latest")}


class ModelRouter:
    def __init__(
        self,
        settings: Settings,
        lister: Callable[[], Awaitable[set[str]]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._map: Mapping[str, list[str]] = parse_task_models(settings.llm_task_models)
        self._lister = lister
        self._clock = clock
        self._available: set[str] | None = None  # None until a listing succeeded
        self._listed_at: float | None = None
        self._missing: set[str] = set()  # rungs that answered "model not found" at call time
        self._dropped_logged: set[str] = set()

    # ---------------------------------------------------------------- ladders
    def ladder(self, task: str) -> list[str]:
        return list(self._map.get(task) or [role_model(self.settings, task)])

    @property
    def needs_listing(self) -> bool:
        return any(len(self.ladder(t)) > 1 for t in TASKS)

    def _is_available(self, tag: str) -> bool:
        if tag in self._missing:
            return False
        if self._available is None:
            return True
        return bool(_variants(tag) & self._available)

    def resolve(self, task: str) -> list[str]:
        """The rungs of the task's ladder that are (believed to be) available, in ladder order."""
        rungs = self.ladder(task)
        if len(rungs) == 1:
            # a single model is never dropped by a listing (default config: behaviour identical to before routing)
            return rungs
        out = [m for m in rungs if self._is_available(m)]
        for m in rungs:
            if m not in out and m not in self._dropped_logged:
                self._dropped_logged.add(m)
                logger.warning("model_rung_dropped", extra={"event": "model_rung_dropped", "step": task, "model": m})
        return out

    def primary(self, task: str) -> str:
        rungs = self.resolve(task)
        return rungs[0] if rungs else self.ladder(task)[0]

    @property
    def routed(self) -> bool:
        """True when LLM_TASK_MODELS maps at least one task. With the default (empty) map the scheduler is driven exactly
        as before routing existed (no model key, one generation rate), so single-model behaviour is unchanged."""
        return bool(self._map)

    def sched_model(self, task: str) -> str | None:
        """The model tag the deadline scheduler should key its estimate on, or None for the legacy single-model mode."""
        return self.primary(task) if self.routed else None

    # ---------------------------------------------------------------- listing (never pulls)
    async def refresh_if_due(self) -> None:
        if self._lister is None or not self.needs_listing:
            return
        now = self._clock()
        if self._listed_at is not None and now - self._listed_at < LIST_TTL_S:
            return
        self._listed_at = now  # also on failure, so an unreachable server is not asked on every call
        try:
            listed = await asyncio.wait_for(self._lister(), 5.0)
        except Exception as exc:  # noqa: BLE001 - keep the previous availability, never fail the job for this
            logger.warning("model_list_failed", extra={"event": "model_list_failed", "reason": type(exc).__name__})
            return
        self._available = set(listed)
        self._missing.clear()

    # ---------------------------------------------------------------- calls
    async def call(self, task: str, fn: Callable[[str], Awaitable[T]]) -> T:
        """Run `fn(model)` on the first available rung; next rung only on ModelNotFound."""
        await self.refresh_if_due()
        rungs = self.resolve(task)
        for model in rungs:
            try:
                return await fn(model)
            except ModelNotFound:
                if len(rungs) > 1:
                    self._missing.add(model)  # a lone model is retried on the next call, as before routing existed
                logger.warning("model_not_found", extra={"event": "model_not_found", "step": task, "model": model})
        raise ModelUnavailable(task)
