"""Flexible-dates flight scan: pure rules. No network, no logging of dates, prices or names.

Only DATED observations with a stated departure day count for a date; undated or month-only prices never do.
Month-level DATED prices (no stated day) count only for the month hint (the cheapest per scanned month), never for
a date. Observations in another currency without a conversion are left out, never compared raw.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.config import Settings
from app.models.common import DatesMode, Money
from app.models.request import PlanRequest
from app.models.sections import DateEvidence, ObservedTripKind, PriceObservation, PriceScope
from app.orchestration.fallbacks import party_from_request
from app.orchestration.gaps import slack_days
from app.services.cache import ResultCache
from app.services.fare_picks import convert_offers
from app.services.fare_service import FareService, RequestCap
from app.tools.fares.base import FareOffer
from app.tools.flight_research import FlightResearchResult, ResearchRequest, carriers_named, research_flights
from app.tools.web import WebToolkit

logger = logging.getLogger(__name__)

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MON_DAY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\b")
_DAY_MON = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\b")
_MIN_GAP_DAYS = 3
_MAX_OPTIONS = 4
_MIN_REMAINING_S = 5.0


def candidate_starts(req: PlanRequest, max_dates: int) -> list[date]:
    """Evenly spread start dates inside the window; empty when the dates are not flexible or have no room."""
    slack = slack_days(req)
    d = req.dates
    if d.mode != DatesMode.FLEXIBLE or d.window_start is None or slack is None or slack < 1 or max_dates < 2:
        return []
    n = min(max_dates, slack + 1)
    offsets = sorted({round(i * slack / (n - 1)) for i in range(n)})
    return [d.window_start + timedelta(days=o) for o in offsets]


def _month_index(word: str) -> int | None:
    w = word.lower()[:3]
    return _MONTHS.index(w) + 1 if w in _MONTHS else None


def stated_departure_day(text: str | None, month: str) -> int | None:
    """The day of month the observation states as its departure, when the first date in the text is in `month`
    ("YYYY-MM"). Otherwise None."""
    if not text:
        return None
    try:
        want = int(month[5:7])
    except ValueError:
        return None
    first: tuple[int, int, int] | None = None  # (position, month, day)
    for m in _MON_DAY.finditer(text):
        mi = _month_index(m.group(1))
        if mi is not None:
            first = (m.start(), mi, int(m.group(2)))
            break
    for m in _DAY_MON.finditer(text):
        mi = _month_index(m.group(2))
        if mi is not None and (first is None or m.start() < first[0]):
            first = (m.start(), mi, int(m.group(1)))
            break
    if first is None or first[1] != want or not 1 <= first[2] <= 31:
        return None
    return first[2]


@dataclass(frozen=True)
class DatePrice:
    start: date
    end: date
    price: Money
    stops: int | None
    carriers: tuple[str, ...]


def _amount_in(o: PriceObservation, currency: str) -> Money | None:
    if o.amount.currency == currency:
        return o.amount
    if o.amount_converted is not None and o.amount_converted.currency == currency:
        return o.amount_converted
    return None


def _codes(names: list[str]) -> tuple[str, ...]:
    out: list[str] = []
    for n in names:
        for c in carriers_named(n):
            if c not in out:
                out.append(c)
    return tuple(out)


def _counted(o: PriceObservation) -> bool:
    """A DATED, non-outlier, per-person, not one-way observation."""
    return (o.date_evidence == DateEvidence.DATED and not o.outlier and o.scope == PriceScope.PER_PERSON
            and o.trip_kind != ObservedTripKind.ONE_WAY)


@dataclass(frozen=True)
class MonthLow:
    month: str  # "YYYY-MM"
    price: Money


def month_low(res: FlightResearchResult, currency: str) -> Money | None:
    """The lowest counted per-person round-trip amount in `currency`; no stated-day check. A price whose nearby text
    names another month is left out (one snippet can list several months)."""
    best: Money | None = None
    for o in res.observations:
        if not _counted(o) or o.names_other_month:
            continue
        money = _amount_in(o, currency)
        if money is not None and (best is None or money.amount < best.amount):
            best = money
    return best


def month_hint(lows: Sequence[MonthLow], *, good_pct: float) -> tuple[MonthLow, MonthLow] | None:
    """(cheaper, compared): the cheapest month and the second cheapest, when the second is at least `good_pct`
    dearer. Equal prices never hint."""
    if len(lows) < 2:
        return None
    ordered = sorted(lows, key=lambda m: (m.price.amount, m.month))
    cheap, second = ordered[0], ordered[1]
    threshold = cheap.price.amount * (Decimal(1) + Decimal(str(good_pct)) / Decimal(100))
    if second.price.amount > cheap.price.amount and second.price.amount >= threshold:
        return cheap, second
    return None


def price_for_date(res: FlightResearchResult, start: date, length_days: int, currency: str) -> DatePrice | None:
    """The lowest counted per-person round-trip price stated for exactly this departure day."""
    month = f"{start.year:04d}-{start.month:02d}"
    best: tuple[Decimal, PriceObservation, Money] | None = None
    for o in res.observations:
        if not _counted(o):
            continue
        if stated_departure_day(o.travel_dates_text, month) != start.day:
            continue
        money = _amount_in(o, currency)
        if money is None:
            continue
        if best is None or money.amount < best[0]:
            best = (money.amount, o, money)
    if best is None:
        return None
    _, o, money = best
    return DatePrice(start, start + timedelta(days=length_days), money, o.stops, _codes(o.carriers))


class OptionTag(StrEnum):
    CHEAPEST = "CHEAPEST"
    GOOD_FEW_STOPS = "GOOD_FEW_STOPS"
    OTHER_DATES = "OTHER_DATES"


@dataclass(frozen=True)
class DateOption:
    price: DatePrice
    tags: tuple[OptionTag, ...]


def pick_options(prices: list[DatePrice], *, max_stops: int | None, good_pct: float) -> list[DateOption]:
    """Cheapest date, the best date with few stops within `good_pct` of it, then spread-out extras (0 to 4)."""
    if not prices:
        return []
    by_price = sorted(prices, key=lambda p: (p.price.amount, p.start))
    cheapest = by_price[0]
    limit = max_stops if max_stops is not None else 1
    ceiling = cheapest.price.amount * (Decimal(1) + Decimal(str(good_pct)) / Decimal(100))
    good_pool = sorted(
        (p for p in prices if p.stops is not None and p.stops <= limit and p.price.amount <= ceiling),
        key=lambda p: (p.stops, p.price.amount, p.start),
    )
    good = good_pool[0] if good_pool else None
    chosen: list[DateOption] = []
    if good is not None and good.start == cheapest.start:
        chosen.append(DateOption(cheapest, (OptionTag.CHEAPEST, OptionTag.GOOD_FEW_STOPS)))
    else:
        chosen.append(DateOption(cheapest, (OptionTag.CHEAPEST,)))
        if good is not None:
            chosen.append(DateOption(good, (OptionTag.GOOD_FEW_STOPS,)))
    for p in by_price:
        if len(chosen) >= _MAX_OPTIONS:
            break
        if all(abs((p.start - c.price.start).days) >= _MIN_GAP_DAYS for c in chosen):
            chosen.append(DateOption(p, (OptionTag.OTHER_DATES,)))
    return chosen


def _leg_stops(o: FareOffer) -> int | None:
    """The larger stop count of both legs; None when either leg states none (unknown is never 0, M7)."""
    if o.outbound.stops is None:
        return None
    if o.inbound is None:
        return o.outbound.stops
    return None if o.inbound.stops is None else max(o.outbound.stops, o.inbound.stops)


async def _fare_day_prices(
    base: ResearchRequest, req: PlanRequest, starts: list[date], length: int, *, fares: FareService,
    fx: Any, deadline_s: float, clock: Callable[[], float],
) -> dict[date, DatePrice]:
    """Aviasales per-day prices for the candidate starts: one cached `day_prices` call per distinct month, adults
    only. Any refusal or failure leaves those days to the web path. Never raises (except cancellation)."""
    party = party_from_request(req)
    if party.children or party.infants or not starts:
        return {}
    if req.preferences.flights.cabin_class.value != "ECONOMY":
        return {}  # I2: Aviasales cached fares are economy only; the web path prices these days
    months = sorted({s.strftime("%Y-%m") for s in starts})
    cap = RequestCap(len(months))
    began = clock()
    out: dict[date, DatePrice] = {}
    for month in months:
        remaining = deadline_s - (clock() - began)
        if remaining < _MIN_REMAINING_S:
            break
        try:
            res = await asyncio.wait_for(
                fares.day_prices(base.origin_iata, base.dest_iata, month, length, base.target_currency, cap),
                timeout=remaining)
            month_prices = res.prices
        except Exception:  # noqa: BLE001 - a failed month is left to the web path
            month_prices = {}
        for start in (s for s in starts if s.strftime("%Y-%m") == month):
            o = month_prices.get(start)
            if o is None:
                continue
            conv, _dropped = await convert_offers([o], base.target_currency, fx)
            if not conv:
                continue  # unconvertible: never compared raw
            stops = _leg_stops(o)
            if stops is None and req.preferences.flights.max_stops is not None:
                continue  # the traveller set a stop limit and this fare's stops are unknown: the web path prices the day
            code = o.outbound.carriers[:1]
            out[start] = DatePrice(start, start + timedelta(days=length),
                                   Money(amount=conv[0][1], currency=base.target_currency.upper()),
                                   stops, tuple(code))
    return out


@dataclass(frozen=True)
class ScanOutcome:
    checked: int
    priced: tuple[DatePrice, ...]
    options: tuple[DateOption, ...]
    month_lows: tuple[MonthLow, ...] = ()


async def scan_dates(
    base: ResearchRequest,
    req: PlanRequest,
    *,
    web: WebToolkit,
    settings: Settings,
    fx: Any,
    cache: ResultCache | None,
    clock: Callable[[], float] = time.monotonic,
    fares: FareService | None = None,
) -> ScanOutcome:
    """Research each candidate start date one after another within a total deadline. Never raises for one date."""
    starts = candidate_starts(req, settings.flight_scan_max_dates)
    length = req.dates.length_days or 0
    began = clock()
    priced: list[DatePrice] = []
    checked = searches = 0
    lows: dict[str, Money] = {}
    fare_prices: dict[date, DatePrice] = {}
    if fares is not None:
        fare_prices = await _fare_day_prices(base, req, starts, length, fares=fares, fx=fx,
                                             deadline_s=settings.flight_scan_deadline_s, clock=clock)
    for start in starts:
        if start in fare_prices:
            checked += 1
            priced.append(fare_prices[start])
            continue
        remaining = settings.flight_scan_deadline_s - (clock() - began)
        if remaining < _MIN_REMAINING_S:
            break
        end = start + timedelta(days=length)
        rr = dataclasses.replace(base, month=start.strftime("%Y-%m"), depart_date=start, return_date=end,
                                 alt_dest_iata=None)
        cfg = settings.model_copy(update={
            "flight_research_max_searches": min(settings.flight_scan_searches_per_date, settings.flight_research_max_searches),
            "flight_research_deadline_s": min(settings.flight_research_deadline_s, remaining),
        })
        checked += 1
        try:
            # A call that overruns what is left of the deadline is abandoned (unpriced); earlier dates survive.
            res = await asyncio.wait_for(
                research_flights(rr, web=web, settings=cfg, cache=cache, fx=fx, clock=clock), timeout=remaining)
            if not res.cached:
                searches += res.research.searches_run
            ml = month_low(res, base.target_currency)
            if ml is not None and (rr.month not in lows or ml.amount < lows[rr.month].amount):
                lows[rr.month] = ml
            p = price_for_date(res, start, length, base.target_currency)
        except Exception:  # noqa: BLE001 - one failed date is simply unpriced
            p = None
        if p is not None:
            priced.append(p)
    options = pick_options(priced, max_stops=req.preferences.flights.max_stops,
                           good_pct=settings.flight_scan_good_price_pct)
    month_lows = tuple(MonthLow(m, lows[m]) for m in sorted(lows))
    status = "NONE" if not priced else ("PARTIAL" if checked < len(starts) else "PRICED")
    logger.info("flight_scan", extra={
        "event": "flight_scan", "status": status, "items_kept": len(priced), "items_dropped": checked - len(priced),
        "seconds": round(clock() - began, 1), "web_searches": searches,
        "months_priced": len(month_lows), "fare_dates": len(fare_prices),
    })
    return ScanOutcome(checked, tuple(priced), tuple(options), month_lows)
