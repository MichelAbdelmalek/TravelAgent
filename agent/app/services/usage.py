"""Token-only usage accounting (self-hosted LLM: no USD)."""

from __future__ import annotations

import threading

from app.models.common import Usage


class TokenBudgetExceeded(Exception):
    """MAX_TOKENS_PER_JOB was exhausted."""


class UsageTracker:
    def __init__(self, max_tokens: int) -> None:
        self.max_tokens = max_tokens
        self.input_tokens = 0
        self.output_tokens = 0
        self.web_searches = 0
        self.web_fetches = 0
        self._lock = threading.Lock()

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add_tokens(self, input_tokens: int, output_tokens: int) -> None:
        with self._lock:
            self.input_tokens += max(0, input_tokens)
            self.output_tokens += max(0, output_tokens)

    def add_web_search(self) -> None:
        with self._lock:
            self.web_searches += 1

    def add_web_fetch(self) -> None:
        with self._lock:
            self.web_fetches += 1

    def check(self) -> None:
        if self.total_tokens >= self.max_tokens:
            raise TokenBudgetExceeded

    def snapshot(self) -> Usage:
        return Usage(
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            web_searches=self.web_searches,
            web_fetches=self.web_fetches,
            estimated_cost_usd=None,
        )
