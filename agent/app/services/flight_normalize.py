"""Deterministic flight normalisation (amendment A2.3). Pure functions, no I/O, never an LLM tool.

Unknown is None, never a guess. Local times are naive ISO strings (`2027-05-12T08:35`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.models.common import Money
from app.models.sections import FlightSegment
from app.services.budget import q2
from app.services.flight_data import get_airport

OVERNIGHT_MIN_LAYOVER = 240  # minutes
RED_EYE_MIN_AIR = 240  # minutes
_RED_EYE_DEP_START = 21 * 60  # 21:00
_RED_EYE_DEP_END = 4 * 60  # 03:59 inclusive, so < 04:00
_NIGHT_START, _NIGHT_END = 1 * 60, 5 * 60  # 01:00-05:00 window (red-eye)
_OVERNIGHT_START, _OVERNIGHT_END = 0, 5 * 60  # 00:00-05:00 window (overnight layover)
_MAX_SEGMENT_MIN = 24 * 60


# ----------------------------------------------------------------------------- money


def per_person_to_total(amount: Decimal, adults: int, children: int) -> Decimal:
    """Per-person fare to total for the party. Infants are excluded (see `infant_reason`)."""
    return q2(amount * (max(adults, 0) + max(children, 0)))


def convert_amount(amount: Decimal, rate: Decimal | float | str) -> Decimal:
    """Convert with Decimal and ROUND_HALF_UP to cents. `rate` is units of target per source unit."""
    return q2(amount * Decimal(str(rate)))


def convert_money(money: Money, target_currency: str, rate: Decimal | float | str | None) -> Money | None:
    """Money in the request currency, or None when FX is unavailable for a foreign currency."""
    target = target_currency.upper()
    if money.currency.upper() == target:
        return Money(amount=q2(money.amount), currency=target)
    if rate is None:
        return None
    return Money(amount=convert_amount(money.amount, rate), currency=target)


def infant_reason(infants: int) -> str | None:
    if infants <= 0:
        return None
    noun = "infant" if infants == 1 else "infants"
    return f"Fares exclude {infants} {noun}: lap-infant fares vary by airline"


# ----------------------------------------------------------------------------- time helpers


def parse_local(value: str | None) -> datetime | None:
    """Parse a naive local ISO datetime. Offsets are not accepted (local time only)."""
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo is None else None


def _zone(iata: str) -> ZoneInfo | None:
    ap = get_airport(iata)
    if ap is None:
        return None
    try:
        return ZoneInfo(ap.tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def segment_minutes(seg: FlightSegment) -> int | None:
    """Air time: the reported duration, else derived from local times and airport time zones."""
    if seg.duration_minutes is not None and seg.duration_minutes > 0:
        return seg.duration_minutes
    dep, arr = parse_local(seg.depart_at_local), parse_local(seg.arrive_at_local)
    z_from, z_to = _zone(seg.from_iata), _zone(seg.to_iata)
    if dep is None or arr is None or z_from is None or z_to is None:
        return None
    delta = arr.replace(tzinfo=z_to) - dep.replace(tzinfo=z_from)
    minutes = int(delta.total_seconds() // 60)
    return minutes if 0 < minutes <= _MAX_SEGMENT_MIN else None


def _window_overlap(start: datetime, end: datetime, w_start: int, w_end: int) -> int:
    """Minutes of [start, end) that fall inside the daily window [w_start, w_end) (minutes after midnight)."""
    total = 0
    day = datetime(start.year, start.month, start.day) - timedelta(days=1)
    while day < end:
        lo = max(start, day + timedelta(minutes=w_start))
        hi = min(end, day + timedelta(minutes=w_end))
        if hi > lo:
            total += int((hi - lo).total_seconds() // 60)
        day += timedelta(days=1)
    return total


# ----------------------------------------------------------------------------- layover and red-eye


def layover_minutes(prev: FlightSegment, nxt: FlightSegment) -> int | None:
    """`next.depart - prev.arrive` in local time. Valid only when both share the connection airport."""
    if prev.to_iata.upper() != nxt.from_iata.upper():
        return None
    arr, dep = parse_local(prev.arrive_at_local), parse_local(nxt.depart_at_local)
    if arr is None or dep is None:
        return None
    minutes = int((dep - arr).total_seconds() // 60)
    return minutes if minutes >= 0 else None


def is_overnight_layover(arrive_local: datetime, depart_local: datetime) -> bool:
    """4 h or longer, and overlapping 00:00-05:00 local at the connection airport."""
    minutes = int((depart_local - arrive_local).total_seconds() // 60)
    if minutes < OVERNIGHT_MIN_LAYOVER:
        return False
    return _window_overlap(arrive_local, depart_local, _OVERNIGHT_START, _OVERNIGHT_END) > 0


def is_red_eye_segment(seg: FlightSegment) -> bool | None:
    """Departs 21:00-03:59 local, air time >= 4 h, and airborne during part of 01:00-05:00 departure-local.

    None when it cannot be decided (unparseable departure or unknown air time).
    """
    dep = parse_local(seg.depart_at_local)
    if dep is None:
        return None
    mins = dep.hour * 60 + dep.minute
    if not (mins >= _RED_EYE_DEP_START or mins < _RED_EYE_DEP_END):
        return False
    air = segment_minutes(seg)
    if air is None:
        return None
    if air < RED_EYE_MIN_AIR:
        return False
    # Elapsed time is zone-independent, so the departure-zone clock at landing is depart + air.
    return _window_overlap(dep, dep + timedelta(minutes=air), _NIGHT_START, _NIGHT_END) > 0


# ----------------------------------------------------------------------------- itinerary facts


@dataclass
class ItineraryFacts:
    stops: int | None = None
    via_iata: list[str] = field(default_factory=list)
    longest_layover_minutes: int | None = None
    overnight_layover: bool | None = None
    airport_change: bool | None = None
    red_eye: bool | None = None
    duration_minutes: int | None = None  # per direction (outbound-style), None if unknown
    missing: list[str] = field(default_factory=list)


def analyze_direction(segments: list[FlightSegment]) -> ItineraryFacts:
    """Facts for one direction. An empty list yields all-unknown facts."""
    facts = ItineraryFacts()
    if not segments:
        return facts
    facts.stops = len(segments) - 1
    layovers: list[int] = []
    overnight: list[bool] = []
    layovers_unknown = False
    airport_change = False
    for prev, nxt in zip(segments, segments[1:], strict=False):
        if prev.to_iata.upper() != nxt.from_iata.upper():
            airport_change = True
            layovers_unknown = True
            facts.via_iata.append(prev.to_iata.upper())
            continue
        facts.via_iata.append(prev.to_iata.upper())
        lay = layover_minutes(prev, nxt)
        arr, dep = parse_local(prev.arrive_at_local), parse_local(nxt.depart_at_local)
        if lay is None or arr is None or dep is None:
            layovers_unknown = True
            continue
        layovers.append(lay)
        overnight.append(is_overnight_layover(arr, dep))
    if facts.stops == 0:
        facts.longest_layover_minutes = None
        facts.overnight_layover = False
        facts.airport_change = False
    else:
        facts.airport_change = airport_change  # decided by IATA codes alone, always known
        if layovers:
            facts.longest_layover_minutes = max(layovers)
        if any(overnight):
            facts.overnight_layover = True
        elif layovers_unknown:
            facts.overnight_layover = None
        else:
            facts.overnight_layover = False
        if layovers_unknown and facts.longest_layover_minutes is None:
            facts.missing.append("layover")
    reds = [is_red_eye_segment(s) for s in segments]
    if any(r is True for r in reds):
        facts.red_eye = True
    elif any(r is None for r in reds):
        facts.red_eye = None
        facts.missing.append("red_eye")
    else:
        facts.red_eye = False
    facts.duration_minutes = direction_duration(segments)
    return facts


def direction_duration(segments: list[FlightSegment]) -> int | None:
    """Door-to-door minutes for one direction: air times plus layovers, else absolute arrive - depart."""
    if not segments:
        return None
    airs = [segment_minutes(s) for s in segments]
    lays = [layover_minutes(a, b) for a, b in zip(segments, segments[1:], strict=False)]
    if all(a is not None for a in airs) and all(x is not None for x in lays):
        return sum(a for a in airs if a is not None) + sum(x for x in lays if x is not None)
    first, last = segments[0], segments[-1]
    dep, arr = parse_local(first.depart_at_local), parse_local(last.arrive_at_local)
    z_from, z_to = _zone(first.from_iata), _zone(last.to_iata)
    if dep is None or arr is None or z_from is None or z_to is None:
        return None
    minutes = int((arr.replace(tzinfo=z_to) - dep.replace(tzinfo=z_from)).total_seconds() // 60)
    return minutes if 0 < minutes <= 3 * _MAX_SEGMENT_MIN else None


def trip_duration(outbound: int | None, inbound: int | None) -> int | None:
    """Round trip: mean of both directions (half-up), or the known one. Unknown stays None."""
    if outbound is not None and inbound is not None:
        return int((Decimal(outbound + inbound) / 2).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return outbound if outbound is not None else inbound


def analyze_itinerary(outbound: list[FlightSegment], inbound: list[FlightSegment] | None = None) -> ItineraryFacts:
    """Combine both directions into the FlightOption facts (worst case wins, unknown stays unknown)."""
    out = analyze_direction(outbound)
    back = analyze_direction(inbound or [])
    parts = [p for p in (out, back) if p.stops is not None]
    merged = ItineraryFacts()
    if not parts:
        return merged
    merged.stops = max(p.stops for p in parts if p.stops is not None)
    for p in parts:
        for v in p.via_iata:
            if v not in merged.via_iata:
                merged.via_iata.append(v)
        for m in p.missing:
            if m not in merged.missing:
                merged.missing.append(m)
    lays = [p.longest_layover_minutes for p in parts if p.longest_layover_minutes is not None]
    merged.longest_layover_minutes = max(lays) if lays else None
    merged.overnight_layover = _any_tri([p.overnight_layover for p in parts])
    merged.airport_change = _any_tri([p.airport_change for p in parts])
    merged.red_eye = _any_tri([p.red_eye for p in parts])
    merged.duration_minutes = trip_duration(out.duration_minutes, back.duration_minutes)
    return merged


def _any_tri(values: list[bool | None]) -> bool | None:
    """True if any True; None if no True but some unknown; else False."""
    if any(v is True for v in values):
        return True
    if any(v is None for v in values):
        return None
    return False
