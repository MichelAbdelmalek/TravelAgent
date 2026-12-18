"""Fare sources: query/offer types, the source protocol, the shared gate and a host-pinned JSON client.

No secret ever enters a cache key, an exception message or a log line here. Log keys are limited to the
allowlist in the plan (event, source, status, reason, items_kept, items_dropped, seconds, requests, cached).
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.models.common import Money
from app.models.sections import FareLeg, FareSkipReason, FareSource
from app.services import netguard
from app.services.politeness import CircuitBreaker

_WINDOW_S = 3600.0


@dataclass(frozen=True)
class FareQuery:
    origin: str
    dest: str
    depart: date
    ret: date | None
    adults: int
    child_ages: tuple[int, ...] = ()
    infants: int = 0
    cabin: str = "ECONOMY"
    currency: str = "USD"
    nearby_depart_days: int | None = None  # set only for hub queries that accept the month fallback
    nearby_length_days: int | None = None

    def cache_key(self, source: FareSource) -> str:
        parts = [
            source.value,
            self.origin,
            self.dest,
            self.depart.isoformat(),
            self.ret.isoformat() if self.ret else "",
            str(self.adults),
            ",".join(str(a) for a in self.child_ages),
            str(self.infants),
            self.cabin,
            self.currency,
        ]
        if self.nearby_depart_days is not None:
            parts.append(f"near{self.nearby_depart_days}/{self.nearby_length_days}")
        return hashlib.sha256("|".join(parts).encode()).hexdigest()


@dataclass(frozen=True)
class FareOffer:
    """Internal offer from one source; not a contract model."""

    source: FareSource
    price_per_person: Money
    price_total: Money | None
    outbound: FareLeg
    inbound: FareLeg | None
    checked_bags: int | None
    cabin_bag: bool | None
    seen_at: datetime | None
    expires_at: datetime | None
    book_url: str | None
    offer_ref: str | None  # Duffel offer id; never serialised to the result
    dates_differ: bool = False  # a nearby-dates fare whose real dates are not the requested ones


class FareSourceClient(Protocol):
    source: FareSource

    async def search(self, q: FareQuery) -> list[FareOffer]: ...


class FareUnavailable(Exception):
    def __init__(self, reason: FareSkipReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class FareTooLarge(FareUnavailable):
    """The response exceeded the byte cap. Reason is ERROR; callers must not trip a breaker for it."""

    def __init__(self) -> None:
        super().__init__(FareSkipReason.ERROR)


class FareGate:
    """Per-source hourly request budget (sliding 3600 s window) plus a per-source circuit breaker."""

    def __init__(self, max_per_hour: int, breaker_ttl_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._max = max_per_hour
        self._clock = clock
        self._breaker = CircuitBreaker(ttl_s=breaker_ttl_s, clock=clock)
        self._stamps: dict[FareSource, deque[float]] = {}

    def _prune(self, source: FareSource) -> deque[float]:
        q = self._stamps.setdefault(source, deque())
        cutoff = self._clock() - _WINDOW_S
        while q and q[0] <= cutoff:
            q.popleft()
        return q

    def acquire(self, source: FareSource) -> FareSkipReason | None:
        if self._breaker.is_open(source.value):
            return FareSkipReason.BREAKER_OPEN
        q = self._prune(source)
        if len(q) >= self._max:
            return FareSkipReason.BUDGET_SPENT
        q.append(self._clock())
        return None

    def trip(self, source: FareSource) -> None:
        self._breaker.trip(source.value, "fare_source")

    def remaining(self, source: FareSource) -> int:
        return max(0, self._max - len(self._prune(source)))


_SHARED: FareGate | None = None


def shared_fare_gate(settings: Settings) -> FareGate:
    """One process-wide gate so the budget and breaker hold across plans, scans and jobs."""
    global _SHARED
    if _SHARED is None:
        _SHARED = FareGate(settings.fare_max_requests_per_hour, float(settings.fare_breaker_ttl_s))
    return _SHARED


def _pin_check(allowed_hosts: frozenset[str]) -> Callable[[str], None]:
    def check(url: str) -> None:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or parts.port is not None or host not in allowed_hosts:
            raise netguard.BlockedURL("host not allowed")

    return check


async def fare_json(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    allowed_hosts: frozenset[str],
    headers: dict[str, str],
    body: dict[str, Any] | None,
    timeout: float,
    max_bytes: int = 1_000_000,
) -> tuple[int, dict[str, Any]]:
    """JSON call to a pinned host through the SSRF guard: no redirects, JSON only, 1 MB cap."""
    content = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
    req_headers = {"Accept": "application/json", **headers}
    try:
        resp = await netguard.safe_request(
            http,
            method,
            url,
            headers=req_headers,
            timeout=timeout,
            max_bytes=max_bytes,
            max_redirects=0,
            allowed_content_types={"application/json"},
            url_check=_pin_check(allowed_hosts),
            content=content,
        )
    except netguard.ResponseTooLarge as exc:
        raise FareTooLarge() from exc
    except netguard.BlockedURL as exc:  # includes RequestFailed, ResponseTooLarge, UnsupportedContentType
        raise FareUnavailable(FareSkipReason.ERROR) from exc
    try:
        data = json.loads(resp.body)
    except ValueError as exc:
        raise FareUnavailable(FareSkipReason.ERROR) from exc
    if not isinstance(data, dict):
        raise FareUnavailable(FareSkipReason.ERROR)
    return resp.status, data
