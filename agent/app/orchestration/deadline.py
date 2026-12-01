"""Deadline-aware scheduler for optional LLM steps (A2.2.5, A3.5).

Before each step: t = prompt_tokens / prompt_tps + max_tokens / gen_tps. The step runs only if
t * 1.3 < remaining_job_time - reserve (reserve = link check and assembly). The rates start at the
configured expectations and move by an EWMA of what each finished call actually achieved.

With model routing the generation rate is kept per model (the configured expectation is the seed for any model not
seen yet) and a call on a different model than the previous one pays a swap penalty: LLM_MODEL_SWAP_S plus the
re-evaluation of the prompt (the cached KV prefix is lost). Callers that pass no model (the default, single-model
setup) get exactly the old behaviour.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.config import Settings

SAFETY_FACTOR = 1.3
RESERVE_S = 75.0
EWMA_ALPHA = 0.5
_MIN_TPS, _MAX_TPS = 0.2, 500.0


def estimate_tokens(text: str) -> int:
    """chars/3.5 heuristic (no tokenizer available)."""
    return math.ceil(len(text) / 3.5)


@dataclass(frozen=True)
class Decision:
    run: bool
    estimate_s: float
    remaining_s: float


class DeadlineScheduler:
    def __init__(
        self,
        settings: Settings,
        *,
        deadline: float,
        clock: Callable[[], float] = time.monotonic,
        reserve_s: float = RESERVE_S,
    ) -> None:
        self.deadline = deadline  # absolute, in `clock` units
        self.clock = clock
        self.reserve_s = reserve_s
        self._seed_gen_tps = max(_MIN_TPS, settings.llm_expected_gen_tps)
        self._gen_by_model: dict[str | None, float] = {}  # key None = "no model given" (legacy / single model)
        self.prompt_tps = max(_MIN_TPS, settings.llm_expected_prompt_tps)
        self.swap_s = max(0.0, settings.llm_model_swap_s)
        self.last_model: str | None = None  # model tag of the previous finished LLM call

    # ---- rates -------------------------------------------------------------
    def gen_tps_for(self, model: str | None) -> float:
        return self._gen_by_model.get(model, self._seed_gen_tps)

    @property
    def gen_tps(self) -> float:
        """Rate of the model used last (or the default key); kept for callers that do not route."""
        return self.gen_tps_for(self.last_model if self.last_model in self._gen_by_model else None)

    # ---- clock -------------------------------------------------------------
    def remaining(self) -> float:
        return self.deadline - self.clock()

    def budget_s(self) -> float:
        """Wall time a step may still use (job time left minus the reserve)."""
        return self.remaining() - self.reserve_s

    # ---- estimate / decide / observe -----------------------------------------
    def swap_penalty(self, prompt_tokens: int, model: str | None) -> float:
        if model is None or self.last_model is None or model == self.last_model:
            return 0.0
        return self.swap_s + prompt_tokens / self.prompt_tps

    def estimate(self, prompt_tokens: int, max_tokens: int, model: str | None = None) -> float:
        return prompt_tokens / self.prompt_tps + max_tokens / self.gen_tps_for(model) + self.swap_penalty(prompt_tokens, model)

    def decide(self, prompt_tokens: int, max_tokens: int, model: str | None = None) -> Decision:
        est = self.estimate(prompt_tokens, max_tokens, model)
        rem = self.remaining()
        return Decision(run=est * SAFETY_FACTOR < rem - self.reserve_s, estimate_s=est, remaining_s=rem)

    def observe(self, prompt_tokens: int, completion_tokens: int, wall_s: float, model: str | None = None) -> None:
        """Update the model's generation rate from a finished call (the prompt rate is kept as configured) and
        remember which model ran last. A call that ran on a swapped-in model also paid the load, so the swap and the
        prompt evaluation are taken out of the wall time before the rate is measured."""
        swapped = self.swap_penalty(prompt_tokens, model)
        if model is not None:
            self.last_model = model
        if completion_tokens < 8 or wall_s <= 0:
            return
        gen_time = wall_s - prompt_tokens / self.prompt_tps - max(0.0, swapped - prompt_tokens / self.prompt_tps)
        if gen_time < 0.5:
            return
        measured = min(_MAX_TPS, max(_MIN_TPS, completion_tokens / gen_time))
        prev = self.gen_tps_for(model)
        self._gen_by_model[model] = EWMA_ALPHA * measured + (1 - EWMA_ALPHA) * prev
