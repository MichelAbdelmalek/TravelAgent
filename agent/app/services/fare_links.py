"""Click-time Duffel Links session (contract 1.18). Runs only when a person clicks Book on a fare pick.

Order: links enabled and live-ready, pick known, limiter, offer re-check, then POST /links/sessions through the
DuffelClient (pinned host, no redirects, size cap, shared fare gate). The returned URL goes only to the HMAC
caller and is never logged. Logs carry only allowlisted keys: no URL, offer id, reference, job id or price.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections import deque
from collections.abc import Callable
from decimal import Decimal
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx

from app.config import Settings
from app.jobs.store import Job
from app.models.common import Money
from app.models.fares import FareBookLink
from app.models.sections import FarePick, FareSource
from app.tools.fares.base import FareOffer, FareUnavailable
from app.tools.fares.duffel import DuffelClient

log = logging.getLogger(__name__)
_WINDOW_S = 3600.0
_SRC = FareSource.DUFFEL_LIVE.value

Code = Literal["OFFER_EXPIRED", "FARE_LINK_RATE_LIMITED", "FARE_LINK_UNAVAILABLE", "NOT_FOUND"]


class FareLinkError(Exception):
    def __init__(self, code: Code) -> None:
        super().__init__(code)
        self.code: Code = code


class LinkLimiter:
    """Sliding 3600 s window per job and overall. A refused call records nothing."""

    def __init__(self, per_job: int, overall: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._per_job = per_job
        self._overall = overall
        self._clock = clock
        self._all: deque[float] = deque()
        self._jobs: dict[UUID, deque[float]] = {}

    @staticmethod
    def _prune(q: deque[float], cutoff: float) -> None:
        while q and q[0] <= cutoff:
            q.popleft()

    def allow(self, job_id: UUID) -> bool:
        now = self._clock()
        cutoff = now - _WINDOW_S
        self._prune(self._all, cutoff)
        for k, q in list(self._jobs.items()):
            self._prune(q, cutoff)
            if not q:
                del self._jobs[k]
        mine = self._jobs.get(job_id, deque())
        if len(mine) >= self._per_job or len(self._all) >= self._overall:
            return False
        self._jobs.setdefault(job_id, mine).append(now)
        self._all.append(now)
        return True


def _log(status: str, reason: str | None = None) -> None:
    extra = {"source": _SRC, "status": status}
    if reason:
        extra["reason"] = reason
    log.info("fare_link", extra=extra)


def _allowed_url(value: object, hosts: frozenset[str]) -> str | None:
    """The URL only when it is https, has no userinfo, no port, and its host is exactly an allowlisted one."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        return None
    if any(c.isspace() or c == "\\" or ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or port is not None or parts.username is not None or parts.password is not None:
        return None
    if not host or host.lower() not in hosts or "@" in parts.netloc or ":" in parts.netloc:
        return None
    return value


def _same_price(pick: FarePick, offer: FareOffer) -> bool:
    """Per-person AND total must match. A missing total is recomputed as per-person x passengers; never 'equal' by default."""
    a, b = pick.price_per_person, offer.price_per_person
    if a.currency != b.currency or Decimal(a.amount) != Decimal(b.amount):
        return False
    known = pick.price_total or offer.price_total
    if known is None or Decimal(b.amount) <= 0 or Decimal(a.amount) <= 0:
        return False
    n = (Decimal(known.amount) / Decimal(a.amount)).to_integral_value()
    if n < 1:
        return False
    pt = pick.price_total or Money(amount=Decimal(a.amount) * n, currency=a.currency)
    ot = offer.price_total or Money(amount=Decimal(b.amount) * n, currency=b.currency)
    return pt.currency == ot.currency == a.currency and Decimal(pt.amount) == Decimal(ot.amount)


async def create_book_link(
    job: Job, pick_id: str, *, duffel: DuffelClient, settings: Settings, limiter: LinkLimiter, http: httpx.AsyncClient | None
) -> FareBookLink:
    del http  # the one HTTP path is the DuffelClient's (pinned host, no redirects, size cap, shared gate)
    if not (settings.duffel_links_enabled and settings.duffel_live_ready):
        _log("refused", "NOT_LIVE")
        raise FareLinkError("FARE_LINK_UNAVAILABLE")
    offer_id = job.fare_offers.get(pick_id)
    flights = job.result.flights if job.result is not None else None
    candidates = [*flights.fare_picks, *(c.pick for c in flights.flight_choices)] if flights else []  # contract 1.19
    pick = next((p for p in candidates if p.id == pick_id), None)
    if offer_id is None or pick is None:
        raise FareLinkError("NOT_FOUND")
    if not limiter.allow(job.job_id):
        _log("refused", "RATE_LIMITED")
        raise FareLinkError("FARE_LINK_RATE_LIMITED")
    try:
        offer = await duffel.get_offer(offer_id)
    except FareUnavailable:
        raise FareLinkError("FARE_LINK_UNAVAILABLE") from None
    now = dt.datetime.now(dt.UTC)
    shown = pick.price_per_person
    if (
        offer is None
        or offer.expires_at is None
        or offer.expires_at <= now
        or not _same_price(pick, offer)
    ):
        _log("offer_expired")
        raise FareLinkError("OFFER_EXPIRED")
    cur = shown.currency
    base = f"{settings.web_public_base_url.rstrip('/')}/plans/{job.job_id}/flights"
    data = {
        "reference": uuid4().hex,
        "success_url": f"{base}?booked=1",
        "failure_url": f"{base}?book_failed=1",
        "abandonment_url": f"{base}?book_abandoned=1",
        "traveller_currency": cur,
        "markup_amount": "0",
        "markup_currency": cur,
        "flights": {"enabled": "true"},
        "stays": {"enabled": "false"},
    }
    try:
        raw = await duffel.create_links_session(data)
    except FareUnavailable:
        raise FareLinkError("FARE_LINK_UNAVAILABLE") from None
    hosts = frozenset(h.strip().lower() for h in settings.duffel_links_hosts.split(",") if h.strip())
    url = _allowed_url(raw, hosts)
    if url is None:
        _log("bad_url", "ERROR")
        raise FareLinkError("FARE_LINK_UNAVAILABLE")
    _log("ok")
    return FareBookLink(url=url, expires_at=offer.expires_at)
