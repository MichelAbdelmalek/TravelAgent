"""Day-by-day skeleton of a trip: one entry per calendar day with its city and kind. Pure; reads only the brief."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from app.models.brief import TripBrief


@dataclass(frozen=True)
class DayInfo:
    day: int
    date: date
    city: str
    kind: str  # ARRIVAL | FULL | TRANSFER | DEPARTURE


def day_infos(brief: TripBrief) -> list[DayInfo]:
    """One entry per calendar day of the trip (nights + 1). Dates and cities come from the brief only."""
    start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
    total = max(2, (end - start).days + 1)
    stops = list(brief.city_plan)
    out: list[DayInfo] = []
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
            kind = "FULL"
        prev_idx = idx
        out.append(DayInfo(day=n + 1, date=d, city=stops[idx].city, kind=kind))
    return out
