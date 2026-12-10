"""Flexible-dates flight scan: pure rules. No network, no logging of dates, prices or names.

Only DATED observations with a stated departure day count; undated or month-only prices never do. Observations in
another currency without a conversion are left out, never compared raw.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from app.models.common import DatesMode, Money
from app.models.request import PlanRequest
from app.models.sections import DateEvidence, ObservedTripKind, PriceObservation, PriceScope
from app.orchestration.gaps import slack_days
from app.tools.flight_research import FlightResearchResult, carriers_named

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MON_DAY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\b")
_DAY_MON = re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\b")
_MIN_GAP_DAYS = 3
_MAX_OPTIONS = 4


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


def price_for_date(res: FlightResearchResult, start: date, length_days: int, currency: str) -> DatePrice | None:
    """The lowest counted per-person round-trip price stated for exactly this departure day."""
    month = f"{start.year:04d}-{start.month:02d}"
    best: tuple[Decimal, PriceObservation, Money] | None = None
    for o in res.observations:
        if (o.date_evidence != DateEvidence.DATED or o.outlier or o.scope != PriceScope.PER_PERSON
                or o.trip_kind == ObservedTripKind.ONE_WAY):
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
