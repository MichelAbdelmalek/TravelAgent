"""Day-by-day skeleton of a trip: one entry per calendar day with its city and kind. Pure; reads only the brief."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.models.brief import TripBrief

SKIP_DAY_TITLE = "Already planned by you"


@dataclass(frozen=True)
class DayInfo:
    day: int
    date: date
    city: str
    kind: str  # ARRIVAL | FULL | TRANSFER | DEPARTURE | SKIP (a day the traveller already planned, contract 1.9)
    stop_index: int = 0  # index of the stay (brief.city_plan) the day belongs to


def day_infos(brief: TripBrief) -> list[DayInfo]:
    """One entry per calendar day of the trip (nights + 1). Dates and cities come from the brief only."""
    start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
    total = max(2, (end - start).days + 1)
    stops = list(brief.city_plan)
    out: list[DayInfo] = []
    skip = set(brief.skip_dates)
    prev_idx = 0
    for n in range(total):
        d = start + timedelta(days=n)
        idx = 0
        for i, s in enumerate(stops):
            if s.check_in <= d:
                idx = i
        if n == 0:
            kind = "ARRIVAL"
        elif n == total - 1:
            kind = "DEPARTURE"
        elif idx != prev_idx:
            kind = "TRANSFER"
        else:
            kind = "SKIP" if d in skip else "FULL"  # a skip date on a TRANSFER day stays a TRANSFER day (A14.5.3)
        prev_idx = idx
        out.append(DayInfo(day=n + 1, date=d, city=stops[idx].city, kind=kind, stop_index=idx))
    return out


def skipped_transfer_dates(brief: TripBrief) -> list[date]:
    """Skip dates that fall on a TRANSFER day (the transfer is kept; the caller adds an INFO warning)."""
    skip = set(brief.skip_dates)
    return [i.date for i in day_infos(brief) if i.kind == "TRANSFER" and i.date in skip]


def skip_days_by_stop(brief: TripBrief) -> list[int]:
    """Number of SKIP days per stay (same order as brief.city_plan)."""
    counts = [0] * len(brief.city_plan)
    for i in day_infos(brief):
        if i.kind == "SKIP":
            counts[i.stop_index] += 1
    return counts
