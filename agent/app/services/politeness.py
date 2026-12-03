"""Per-host politeness for flight research: circuit breaker and request spacing (A2.5.4).

* `CircuitBreaker`: after a 403/429/503, a Retry-After or a bot-challenge page the host is not contacted
  again for `ttl_s` (default 1 h). In memory only. There is no retry and no way around it.
* `HostPacer`: one request at a time per host, at least `min_interval_s` between requests to the same host.

Both take an injectable clock/sleep so tests never wait. State lives in a `HostState` shared by the process.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

Clock = Callable[[], float]


class CircuitBreaker:
    def __init__(self, ttl_s: float = 3600.0, clock: Clock = time.monotonic) -> None:
        self.ttl_s = ttl_s
        self._clock = clock
        self._open_until: dict[str, float] = {}

    def now(self) -> float:
        """The breaker's own clock (injectable in tests); used to time outage memos on the same scale as the TTLs."""
        return self._clock()

    def is_open(self, host: str) -> bool:
        host = host.lower()
        until = self._open_until.get(host)
        if until is None:
            return False
        if self._clock() >= until:
            del self._open_until[host]
            return False
        return True

    def trip(self, host: str, reason: str, ttl_s: float | None = None) -> None:
        """Open the breaker for `host`; `ttl_s` overrides the instance TTL for this trip only."""
        host = host.lower()
        self._open_until[host] = self._clock() + (self.ttl_s if ttl_s is None else ttl_s)
        logger.warning("flight research breaker opened host=%s reason=%s", host, reason)  # domain only

    def open_hosts(self) -> list[str]:
        return sorted(h for h in list(self._open_until) if self.is_open(h))

    def reset(self) -> None:
        self._open_until.clear()


class HostPacer:
    def __init__(
        self,
        min_interval_s: float = 2.0,
        clock: Clock = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.min_interval_s = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._last: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._host_interval: dict[str, float] = {}

    def raise_interval(self, host: str, seconds: float) -> None:
        """Honour a robots.txt Crawl-delay: only ever lengthens the gap for that host."""
        host = host.lower()
        self._host_interval[host] = max(self._host_interval.get(host, 0.0), seconds, self.min_interval_s)

    def wait_needed(self, host: str) -> float:
        """Seconds a request to `host` would have to wait right now (so callers can respect a deadline)."""
        host = host.lower()
        last = self._last.get(host)
        if last is None:
            return 0.0
        gap = max(self.min_interval_s, self._host_interval.get(host, 0.0))
        return max(0.0, gap - (self._clock() - last))

    @asynccontextmanager
    async def slot(self, host: str) -> AsyncIterator[None]:
        host = host.lower()
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            wait = self.wait_needed(host)
            if wait > 0:
                await self._sleep(wait)
            try:
                yield
            finally:
                self._last[host] = self._clock()


class HostState:
    """Breaker + pacer bundle."""

    def __init__(self, breaker: CircuitBreaker, pacer: HostPacer) -> None:
        self.breaker = breaker
        self.pacer = pacer


_SHARED: HostState | None = None


def shared_host_state(breaker_ttl_s: float = 3600.0, spacing_s: float = 2.0) -> HostState:
    """Process-wide state so the breaker and spacing hold across jobs."""
    global _SHARED
    if _SHARED is None:
        _SHARED = HostState(CircuitBreaker(breaker_ttl_s), HostPacer(spacing_s))
    return _SHARED
