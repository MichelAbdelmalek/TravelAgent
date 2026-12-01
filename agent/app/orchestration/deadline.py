"""Deadline-aware scheduler for optional LLM steps (A2.2.5).

Before each step: t = prompt_tokens / prompt_tps + max_tokens / gen_tps. The step runs only if
t * 1.3 < remaining_job_time - reserve (reserve = link check and assembly). The rates start at the
configured expectations and move by an EWMA of what each finished call actually achieved.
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
        self.gen_tps = max(_MIN_TPS, settings.llm_expected_gen_tps)
        self.prompt_tps = max(_MIN_TPS, settings.llm_expected_prompt_tps)

    def remaining(self) -> float:
        return self.deadline - self.clock()

    def budget_s(self) -> float:
        """Wall time a step may still use (job time left minus the reserve)."""
        return self.remaining() - self.reserve_s

    def estimate(self, prompt_tokens: int, max_tokens: int) -> float:
        return prompt_tokens / self.prompt_tps + max_tokens / self.gen_tps

    def decide(self, prompt_tokens: int, max_tokens: int) -> Decision:
        est = self.estimate(prompt_tokens, max_tokens)
        rem = self.remaining()
        return Decision(run=est * SAFETY_FACTOR < rem - self.reserve_s, estimate_s=est, remaining_s=rem)

    def observe(self, prompt_tokens: int, completion_tokens: int, wall_s: float) -> None:
        """Update the generation rate from a finished call (prompt rate is kept as configured)."""
        if completion_tokens < 8 or wall_s <= 0:
            return
        gen_time = wall_s - prompt_tokens / self.prompt_tps
        if gen_time < 0.5:
            return
        measured = min(_MAX_TPS, max(_MIN_TPS, completion_tokens / gen_time))
        self.gen_tps = EWMA_ALPHA * measured + (1 - EWMA_ALPHA) * self.gen_tps
