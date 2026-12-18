"""Fare service: eligibility, cache, deadline and per-source fallback for the Flights section.

A failing source never raises out of `picks_for`: it becomes a `FareSkip` and the others still answer (only
`CancelledError` propagates). Nothing here logs dates, prices, IATA codes, offer ids, URLs, tokens or the marker;
the one `fare_picks` line carries the allowlisted keys only. Cache keys come from `FareQuery.cache_key` (a hash of
IATA codes, dates, party, cabin, currency): never a token or marker. Duffel offers are never cached.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import httpx
from pydantic import BaseModel

from app.config import Settings
from app.models.brief import TripBrief
from app.models.common import DatesMode, Money
from app.models.request import PlanRequest
from app.models.sections import (
    FareLeg,
    FarePick,
    FareSearch,
    FareSkip,
    FareSkipReason,
    FareSource,
    TripType,
)
from app.orchestration.fallbacks import flight_search_params
from app.services.cache import ResultCache
from app.services.fare_picks import build_fare_picks_with_offers, convert_offers
from app.tools.fares.aviasales import AviasalesClient
from app.tools.fares.base import FareOffer, FareQuery, FareSourceClient, FareUnavailable, shared_fare_gate
from app.tools.fares.duffel import DuffelClient

if TYPE_CHECKING:
    from app.services.fx import FxService

log = logging.getLogger(__name__)

FARES_CACHE = "FARES"
_IATA = re.compile(r"^[A-Z]{3}$")
# Requests one `search()` makes at its source (the Aviasales client: any stops, then direct only).
_REQUESTS_PER_SEARCH = {FareSource.AVIASALES_CACHED: 2, FareSource.DUFFEL_LIVE: 1}


_Asked = tuple[list["FareOffer"], bool, "FareSkipReason | None", list, int]


class CachedOffers(BaseModel):
    """FareOffer rows as plain dicts. `offer_ref` is never stored, so a cached offer is never bookable."""

    offers: list[dict[str, Any]]


class RequestCap:
    """A per-scan ceiling on `day_prices` requests (Task 12), so the scan cannot silently exceed its own cap."""

    def __init__(self, limit: int) -> None:
        self.limit = max(0, limit)
        self.used = 0

    def take(self) -> bool:
        if self.used >= self.limit:
            return False
        self.used += 1
        return True


@dataclass
class DayPrices:
    """Result of `FareService.day_prices`: never raised. `reason` is None on success, else why `prices` is empty."""

    prices: dict[date, FareOffer]
    reason: FareSkipReason | None = None


@dataclass
class FareOutcome:
    picks: list[FarePick]
    search: FareSearch
    offer_refs: dict[str, str]  # pick id -> Duffel offer id (never leaves the agent)
    urls: list[str]  # Book URLs for the provenance check
    nearby_ids: frozenset[str] = frozenset()  # pick ids whose offer has different (nearby) dates


def fare_query(req: PlanRequest, brief: TripBrief) -> FareQuery | tuple[None, FareSkipReason]:
    if req.dates.mode != DatesMode.EXACT:
        return None, FareSkipReason.NOT_EXACT_DATES
    params = flight_search_params(req, brief)
    if params.trip_type == TripType.OPEN_JAW:
        return None, FareSkipReason.OPEN_JAW
    origin, dest = (params.origin_iata or "").upper(), (params.destination_iata or "").upper()
    if not (_IATA.match(origin) and _IATA.match(dest)):
        return None, FareSkipReason.NO_AIRPORT
    party = brief.party
    return FareQuery(
        origin=origin,
        dest=dest,
        depart=params.depart_date,
        ret=params.return_date,
        adults=party.adults,
        child_ages=tuple(party.children_ages),
        infants=party.infants,
        cabin=req.preferences.flights.cabin_class.value,
        currency=req.budget.currency.upper(),
    )


def _has_minors(q: FareQuery, brief: TripBrief) -> bool:
    return bool(q.child_ages or q.infants or brief.party.children)


def _to_dict(o: FareOffer) -> dict[str, Any]:
    return {
        "source": o.source.value,
        "price_per_person": o.price_per_person.model_dump(mode="json"),
        "price_total": o.price_total.model_dump(mode="json") if o.price_total else None,
        "outbound": o.outbound.model_dump(mode="json"),
        "inbound": o.inbound.model_dump(mode="json") if o.inbound else None,
        "checked_bags": o.checked_bags,
        "cabin_bag": o.cabin_bag,
        "seen_at": o.seen_at.isoformat() if o.seen_at else None,
        "expires_at": o.expires_at.isoformat() if o.expires_at else None,
        "book_url": o.book_url,
        "dates_differ": o.dates_differ,
    }


def _from_dict(d: dict[str, Any]) -> FareOffer:
    return FareOffer(
        source=FareSource(d["source"]),
        price_per_person=Money.model_validate(d["price_per_person"]),
        price_total=Money.model_validate(d["price_total"]) if d.get("price_total") else None,
        outbound=FareLeg.model_validate(d["outbound"]),
        inbound=FareLeg.model_validate(d["inbound"]) if d.get("inbound") else None,
        checked_bags=d.get("checked_bags"),
        cabin_bag=d.get("cabin_bag"),
        seen_at=datetime.fromisoformat(d["seen_at"]) if d.get("seen_at") else None,
        expires_at=datetime.fromisoformat(d["expires_at"]) if d.get("expires_at") else None,
        book_url=d.get("book_url"),
        offer_ref=None,
        dates_differ=bool(d.get("dates_differ", False)),
    )


class FareService:
    def __init__(
        self,
        clients: Sequence[FareSourceClient],
        *,
        settings: Settings,
        fx: FxService | None,
        cache: ResultCache | None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._clients = list(clients)
        self._s = settings
        self._fx = fx
        self._clock = clock
        self._cache = cache if settings.fare_cache_ttl_s > 0 else None
        if self._cache is not None:
            self._cache.register(FARES_CACHE, settings.fare_cache_ttl_s)

    def now(self) -> float:
        """The injected monotonic clock (used for the hub loop's overall deadline)."""
        return self._clock()

    # -- one source ------------------------------------------------------------------------------------------
    def _cache_get(self, key: str) -> list[FareOffer] | None:
        if self._cache is None:
            return None
        hit = self._cache.get(FARES_CACHE, key)
        if not isinstance(hit, CachedOffers):
            return None
        try:
            return [_from_dict(d) for d in hit.offers]
        except (ValueError, KeyError, TypeError):
            return None

    async def _ask(self, client: FareSourceClient, q: FareQuery) -> tuple[list[FareOffer], bool, FareSkipReason | None]:
        """(offers, from_cache, skip reason). Never raises except CancelledError. The caller bounds the time
        (`FARE_DEADLINE_S` over search plus conversion; the client applies `FARE_TIMEOUT_S` per HTTP call)."""
        key = q.cache_key(client.source)
        if client.source != FareSource.DUFFEL_LIVE:
            cached = self._cache_get(key)
            if cached:
                return cached, True, None
        try:
            offers = await client.search(q)
        except FareUnavailable as exc:
            return [], False, exc.reason
        except TimeoutError:
            return [], False, FareSkipReason.TIMEOUT
        except Exception:  # noqa: BLE001 - a source must never take the plan down; CancelledError is not an Exception
            return [], False, FareSkipReason.ERROR
        if not offers:
            return [], False, FareSkipReason.NO_RESULT
        if self._cache is not None and client.source != FareSource.DUFFEL_LIVE:
            self._cache.put(FARES_CACHE, key, CachedOffers(offers=[_to_dict(o) for o in offers]))
        return offers, False, None

    async def _ask_and_convert(self, client: FareSourceClient, q: FareQuery) -> _Asked:
        """One source: search then FX conversion, both inside the single plan-wide `FARE_DEADLINE_S` window
        (sources run concurrently, so the whole of `picks_for` is bounded by it)."""
        async def work() -> _Asked:
            offers, from_cache, reason = await self._ask(client, q)
            if reason is not None:
                return offers, from_cache, reason, [], 0
            conv, drop = await convert_offers(offers, q.currency, self._fx)
            return offers, from_cache, None, conv, drop

        try:
            return await asyncio.wait_for(work(), timeout=self._s.fare_deadline_s)
        except TimeoutError:
            return [], False, FareSkipReason.TIMEOUT, [], 0
        except Exception:  # noqa: BLE001 - e.g. an FX failure; CancelledError is not an Exception
            return [], False, FareSkipReason.ERROR, [], 0

    # -- the plan --------------------------------------------------------------------------------------------
    async def picks_for(self, req: PlanRequest, brief: TripBrief, *, nearby: bool = False) -> FareOutcome | None:
        """Picks for the exact dates. Only a caller that passes `nearby=True` (the hub choices) lets the Aviasales
        client fall back to nearby dates; the main pair never does, and the window is part of the cache key."""
        if not self._clients:
            return None
        q = fare_query(req, brief)
        if not isinstance(q, FareQuery):
            return None
        if nearby:
            q = dataclasses.replace(q, nearby_depart_days=self._s.fare_nearby_depart_days,
                                    nearby_length_days=self._s.fare_nearby_length_days)
        started = self._clock()
        skipped: list[FareSkip] = []
        asked_clients: list[FareSourceClient] = []
        for c in self._clients:
            if c.source == FareSource.AVIASALES_CACHED and _has_minors(q, brief):
                skipped.append(FareSkip(source=c.source, reason=FareSkipReason.PARTY_HAS_MINORS))
            elif c.source == FareSource.AVIASALES_CACHED and q.cabin != "ECONOMY":
                skipped.append(FareSkip(source=c.source, reason=FareSkipReason.CABIN_NOT_SUPPORTED))  # I2: economy-only prices
            elif c.source == FareSource.DUFFEL_LIVE and not self._s.duffel_live_ready:
                skipped.append(FareSkip(source=c.source, reason=FareSkipReason.NOT_LIVE))
            else:
                asked_clients.append(c)
        results = await asyncio.gather(*(self._ask_and_convert(c, q) for c in asked_clients))

        answered: list[FareSource] = []
        priced = []
        dropped = 0
        requests = 0
        any_cached = False
        for c, (_offers, from_cache, reason, conv, drop) in zip(asked_clients, results, strict=True):
            if not from_cache and reason != FareSkipReason.BREAKER_OPEN:
                month = (c.source == FareSource.AVIASALES_CACHED and q.ret is not None and q.nearby_depart_days is not None
                         and (reason == FareSkipReason.NO_RESULT or any(o.dates_differ for o in _offers)))
                requests += 3 if month else _REQUESTS_PER_SEARCH.get(c.source, 1)
            any_cached = any_cached or from_cache
            if reason is not None:
                skipped.append(FareSkip(source=c.source, reason=reason))
                continue
            dropped += drop
            if not conv:
                skipped.append(FareSkip(source=c.source, reason=FareSkipReason.NOT_CONVERTIBLE))
                continue
            answered.append(c.source)
            priced.extend(conv)

        if any(not o.dates_differ for o, _ in priced):  # exact fares from any source always outrank nearby-date ones
            priced = [it for it in priced if not it[0].dates_differ]
        pairs = build_fare_picks_with_offers(priced, q.currency)
        picks = [p for p, _ in pairs]
        if self._s.duffel_links_enabled:  # Duffel picks carry no link; the web app books them through the agent
            picks = [p.model_copy(update={"book_via_agent": True}) if p.source == FareSource.DUFFEL_LIVE else p
                     for p in picks]
        refs: dict[str, str] = {p.id: o.offer_ref for p, o in pairs if p.source == FareSource.DUFFEL_LIVE and o.offer_ref}
        urls = [p.book_link.url for p in picks if p.book_link]
        nearby_ids = frozenset(p.id for p, o in pairs if o.dates_differ)
        search = FareSearch(
            asked=[c.source for c in asked_clients],
            answered=answered,
            skipped=skipped,
            generated_at=datetime.now(UTC),
        )
        live = requests > 0
        log.info(
            "fare_picks",
            extra={
                "status": "PICKED" if picks else ("SKIPPED" if not asked_clients else "NONE"),
                "items_kept": len(picks),
                "items_dropped": dropped,
                "seconds": round(self._clock() - started, 2),
                "requests": requests,
                "cached": any_cached and not live,
            },
        )
        return FareOutcome(picks=picks, search=search, offer_refs=refs, urls=urls, nearby_ids=nearby_ids)

    # -- flexible-dates scan (Task 12) -----------------------------------------------------------------------
    async def day_prices(
        self, origin: str, dest: str, month: str, length_days: int, currency: str, cap: RequestCap
    ) -> DayPrices:
        """Cheapest cached round trip per day through the first source that offers it; spends one `cap` unit.

        Never raises (only `CancelledError` propagates). On any failure `prices` is empty and `reason` says why:
        NOT_CONFIGURED (no source), BUDGET_SPENT (cap used up, so the caller falls back to web search),
        TIMEOUT, the source's own FareUnavailable reason, or ERROR.
        """
        client = next((c for c in self._clients if hasattr(c, "day_prices")), None)
        if client is None:
            return DayPrices({}, FareSkipReason.NOT_CONFIGURED)
        key = hashlib.sha256("|".join(["DAYS", client.source.value, origin, dest, month, str(length_days),
                                       currency.upper()]).encode()).hexdigest()
        cached = self._day_cache_get(key)
        if cached:
            return DayPrices(cached)  # a cache hit spends no request and no cap unit
        if not cap.take():
            return DayPrices({}, FareSkipReason.BUDGET_SPENT)
        try:
            prices = await asyncio.wait_for(
                client.day_prices(origin, dest, month, length_days, currency),  # type: ignore[attr-defined]
                timeout=self._s.fare_deadline_s,
            )
        except FareUnavailable as exc:
            return DayPrices({}, exc.reason)
        except TimeoutError:
            return DayPrices({}, FareSkipReason.TIMEOUT)
        except Exception:  # noqa: BLE001 - never raise out; CancelledError is not an Exception
            return DayPrices({}, FareSkipReason.ERROR)
        if prices and self._cache is not None:
            self._cache.put(FARES_CACHE, key, CachedOffers(
                offers=[{**_to_dict(o), "day": d.isoformat()} for d, o in prices.items()]))
        return DayPrices(prices)

    def _day_cache_get(self, key: str) -> dict[date, FareOffer] | None:
        if self._cache is None:
            return None
        hit = self._cache.get(FARES_CACHE, key)
        if not isinstance(hit, CachedOffers):
            return None
        try:
            return {date.fromisoformat(d["day"]): _from_dict(d) for d in hit.offers}
        except (ValueError, KeyError, TypeError):
            return None


def build_fare_service(
    http: httpx.AsyncClient | None, settings: Settings, fx: FxService | None, cache: ResultCache | None
) -> FareService | None:
    if not settings.fare_sources_enabled:
        return None
    clients: list[FareSourceClient] = []
    if settings.aviasales_enabled:
        clients.append(AviasalesClient(http, settings, shared_fare_gate(settings)))
    if settings.duffel_enabled:  # not live-ready: picks_for records NOT_LIVE and never calls it
        clients.append(DuffelClient(http, settings, shared_fare_gate(settings)))
    if not clients:
        return None
    return FareService(clients, settings=settings, fx=fx, cache=cache)
