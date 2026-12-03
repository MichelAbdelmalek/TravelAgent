"""Curated seasonal highlights (A10.6, A10.7; R5). A small hand-verified file of dated events and anchors.

`data/seasonal_highlights.yaml` is SHA-256 pinned in CHECKSUMS (fail closed: a mismatch, a missing pin or any invalid row
gives no rows at all). Each row carries the organiser's official URL and the day an engineer or maintainer read it. The
URLs are NEVER fetched: they are shown as links only. Nothing here uses a network, an LLM or traveller text: matching
uses the trip's dates, its stay cities and its closed-vocabulary interest tags.

Placement is pure (`place_in_city`, `daytrip_candidate`, `base_hint`); the enricher does the geocoding with one
`PlaceVerifier` (curated place names only) and passes the points in.
"""

from __future__ import annotations

import calendar
import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.models.common import Money, Trust
from app.models.sections import (
    ItemKind,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    PlaceRef,
    TimeOfDay,
)
from app.services import interest_tags as it
from app.services import place_match as pm
from app.services.day_plan import DayInfo
from app.services.link_policy import OfficialDomains, classify, is_never_fetch, make_source

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_FILE = "seasonal_highlights.yaml"
_ID = re.compile(r"^[a-z0-9_.]+$")
_ISO2 = re.compile(r"^[A-Z]{2}$")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_KINDS = ("EVENT", "ANCHOR")
MAX_ROWS = 60


class SeasonalError(RuntimeError):
    pass


@dataclass(frozen=True)
class SeasonalRow:
    id: str
    country: str
    city: str
    kind: str  # EVENT | ANCHOR
    name: str
    geocode: str
    match_names: tuple[str, ...]  # folded
    tags: tuple[str, ...]
    date_from: date
    date_to: date | None  # None = open from date_from
    time_text: str | None
    free: bool
    note: str
    official_url: str
    suggested_base: str | None
    last_checked: date
    checked_by: str
    in_city: bool = False  # A11.2: an ANCHOR that is inside its stay city by definition (needs no geocoded point)
    weekday: int | None = None  # A11.2: ISO weekday the organiser states for a short EVENT window


@dataclass(frozen=True)
class SeasonalMatch:
    row: SeasonalRow
    days: tuple[DayInfo, ...]  # trip days inside the row's window, in a stay city of the row's country


# ----------------------------------------------------------------------------- loader


def _verify(base: Path) -> bytes:
    try:
        pinned = None
        for line in (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) != 2:
                raise SeasonalError("malformed CHECKSUMS line")
            if parts[1].lstrip("*") == _FILE:
                pinned = parts[0].lower()
        raw = (base / _FILE).read_bytes()
    except OSError as exc:
        raise SeasonalError("seasonal data unreadable") from exc
    if not pinned:
        raise SeasonalError("no pinned checksum for seasonal_highlights.yaml")
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise SeasonalError("checksum mismatch for seasonal_highlights.yaml")
    return raw


def _text(node: dict[str, Any], key: str, limit: int, *, required: bool = True) -> str | None:
    v = node.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise SeasonalError(f"missing {key}")
        return None
    if not isinstance(v, str) or len(v) > limit:
        raise SeasonalError(f"bad {key}")
    return v.strip()


def _day(node: dict[str, Any], key: str, *, required: bool = True) -> date | None:
    v = node.get(key)
    if v is None:
        if required:
            raise SeasonalError(f"missing {key}")
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except ValueError as exc:
        raise SeasonalError(f"bad {key}") from exc


def _row(node: Any, vocabulary: set[str]) -> SeasonalRow:
    if not isinstance(node, dict):
        raise SeasonalError("row is not a mapping")
    rid = _text(node, "id", 64) or ""
    country = _text(node, "country", 2) or ""
    kind = _text(node, "kind", 10) or ""
    if not _ID.match(rid) or not _ISO2.match(country) or kind not in _KINDS:
        raise SeasonalError("bad id, country or kind")
    tags = node.get("tags")
    if not isinstance(tags, list) or not tags or any(str(t) not in vocabulary for t in tags):
        raise SeasonalError("unknown or missing tag")
    names = node.get("match_names") or []
    if not isinstance(names, list) or len(names) > 4:
        raise SeasonalError("bad match_names")
    url = _text(node, "official_url", 300) or ""
    if not url.startswith("https://") or is_never_fetch(url) or classify(url) is Trust.COMMERCIAL:
        raise SeasonalError("official_url must be an https page that is neither a review nor a commercial host")
    d_from, d_to, checked = _day(node, "date_from"), _day(node, "date_to", required=False), _day(node, "last_checked")
    assert d_from is not None and checked is not None
    if d_to is not None and d_to < d_from:
        raise SeasonalError("date_to before date_from")
    name = _text(node, "name", 80) or ""
    base = _text(node, "suggested_base", 60, required=False)
    in_city = node.get("in_city", False)
    if not isinstance(in_city, bool) or (in_city and kind != "ANCHOR"):
        raise SeasonalError("bad in_city")
    weekday = node.get("weekday")
    if weekday is not None:
        if (
            isinstance(weekday, bool) or not isinstance(weekday, int) or not 1 <= weekday <= 7 or kind != "EVENT"
            or d_to is None or (d_to - d_from).days > 13
        ):
            raise SeasonalError("bad weekday")
    return SeasonalRow(
        id=rid, country=country, city=_text(node, "city", 60) or "", kind=kind, name=name,
        geocode=_text(node, "geocode", 80) or "", match_names=tuple(pm.fold(str(n)) for n in names) or (pm.fold(name),),
        tags=tuple(str(t) for t in tags), date_from=d_from, date_to=d_to, time_text=_text(node, "time_text", 40, required=False),
        free=bool(node.get("free", False)), note=_text(node, "note", 160) or "", official_url=url, suggested_base=base,
        last_checked=checked, checked_by=_text(node, "checked_by", 40) or "", in_city=in_city, weekday=weekday,
    )


@lru_cache
def _load(data_dir: str | None = None) -> tuple[SeasonalRow, ...]:
    base = Path(data_dir) if data_dir else _DATA_DIR
    try:
        doc = yaml.safe_load(_verify(base))
        vocab = set(it.vocabulary())
        rows_raw = doc["rows"]
        if not isinstance(rows_raw, list) or len(rows_raw) > MAX_ROWS:
            raise SeasonalError("rows malformed")
        rows = tuple(_row(n, vocab) for n in rows_raw)
        if len({r.id for r in rows}) != len(rows):
            raise SeasonalError("duplicate id")
    except SeasonalError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as exc:
        raise SeasonalError("seasonal data malformed") from exc
    return rows


def load(data_dir: Path | None = None) -> list[SeasonalRow]:
    """The curated rows, or [] when the file fails its checksum or any row is invalid (fail closed)."""
    try:
        return list(_load(str(data_dir) if data_dir else None))
    except SeasonalError as exc:
        reason = "checksum" if "checksum" in str(exc) else "invalid"
        logger.warning("seasonal_highlights unavailable reason=%s", reason)
        return []


# ----------------------------------------------------------------------------- matching (pure)


def _in_window(row: SeasonalRow, d: date) -> bool:
    return d >= row.date_from and (row.date_to is None or d <= row.date_to)


def matches(
    rows: list[SeasonalRow], infos: list[DayInfo], stays: list[tuple[str, str]], tags: list[str]
) -> list[SeasonalMatch]:
    """Rows that apply to this trip. A row matches when its country is a stay country, the trip has a day in its window,
    and either (i) it is an EVENT in the city the traveller is in on one of those days (no tag needed), or (ii) one of
    its tags is among the trip's interest tags. `days` are the window days spent in a stay city of the row's country."""
    country_of = {c.casefold(): k.upper() for c, k in stays}
    out: list[SeasonalMatch] = []
    for row in rows:
        window = tuple(
            i for i in infos if _in_window(row, i.date) and country_of.get(i.city.casefold()) == row.country
        )
        if not window:
            continue
        in_city_event = row.kind == "EVENT" and any(i.city.casefold() == row.city.casefold() for i in window)
        if in_city_event or set(row.tags) & set(tags):
            out.append(SeasonalMatch(row, window))
    return out


# ----------------------------------------------------------------------------- texts


def dates_text(row: SeasonalRow) -> str:
    a, b = row.date_from, row.date_to
    if b is None:
        return f"from {a.day} {a:%B %Y}"
    if a == b:
        return f"{a.day} {a:%B %Y}"
    if (a.month, a.year) == (b.month, b.year):
        return f"{a.day} to {b.day} {b:%B %Y}"
    if a.year == b.year:
        return f"{a.day} {a:%B} to {b.day} {b:%B %Y}"
    return f"{a.day} {a:%B %Y} to {b.day} {b:%B %Y}"


def _time_of_day(row: SeasonalRow) -> TimeOfDay:
    m = _TIME.search(row.time_text or "")
    hour = int(m.group(1)) if m else 0
    return TimeOfDay.EVENING if hour >= 17 else TimeOfDay.AFTERNOON if hour >= 12 else TimeOfDay.MORNING


def item_description(row: SeasonalRow, weekday_note: str = "") -> str:
    when = dates_text(row) + (f", {row.time_text}" if row.time_text else "") + (", free entry" if row.free else "")
    return f"{when}. {row.note}{weekday_note} (checked {row.last_checked.isoformat()})"[:600]


def day_trip_detail(row: SeasonalRow) -> str:
    return f"Open {dates_text(row)} as stated on its official site (checked {row.last_checked.isoformat()})."


# ----------------------------------------------------------------------------- placement (pure)


def already_in(section: ItinerarySection, row: SeasonalRow) -> bool:
    """True when an itinerary item already names the row's place (folded `match_names` or the row name)."""
    names = (pm.fold(row.name), *row.match_names)
    return any(
        x.place is not None and any(n and n in pm.fold(x.place.name) for n in names) for d in section.days for x in d.items
    )


def best_day(
    row: SeasonalRow, targets: list[DayInfo], by_day: dict[int, ItineraryDay]
) -> tuple[DayInfo, bool]:
    """A11.2b. The day for a window event or an open anchor: the organiser's weekday when stated and present, then days
    without a day trip, then the middle of the remaining dates, then the day with the fewest real places."""
    from app.orchestration import tabs  # local: orchestration imports services

    pool, used = list(targets), False
    if row.weekday:
        same = [i for i in pool if i.date.isoweekday() == row.weekday]
        if same:
            pool, used = same, True
    free = [i for i in pool if not any(x.day_trip for x in by_day[i.day].items)]
    pool = free or pool
    mid = (min(i.date.toordinal() for i in pool) + max(i.date.toordinal() for i in pool)) / 2
    real = lambda i: sum(  # noqa: E731
        1 for x in by_day[i.day].items if x.place is not None and not tabs._is_filler(x, i.city)
    )
    return min(pool, key=lambda i: (real(i), abs(i.date.toordinal() - mid), i.day)), used


def _weekday_note(row: SeasonalRow, targets: list[DayInfo], chosen: DayInfo) -> str:
    assert row.weekday is not None
    name = calendar.day_name[row.weekday - 1]
    many = sum(1 for i in targets if i.date.isoweekday() == row.weekday) > 1
    return (
        f" The organiser says it takes place on a {name}; the {'first ' if many else 'only '}{name} in your dates is "
        f"{chosen.date.day} {chosen.date:%B}."
    )


def place_in_city(
    section: ItinerarySection, found: list[tuple[SeasonalMatch, tuple[float, float] | None]],
    infos: list[DayInfo], centers: dict[str, tuple[float, float]], official: OfficialDomains, urls: list[str], *,
    min_km: float, currency: str = "EUR", outcomes: dict[str, str] | None = None,
) -> int:
    """A10.7a. Insert an EVENT, or an ANCHOR that is `in_city` or whose point is within `min_km` of its stay city's
    centre, on the best FULL day of that city (events: inside their window). Skips a row an item already names. Returns
    the number of items added. `found` pairs each match with its geocoded point (None when it could not be looked up).
    `outcomes[row.id]` receives one enum value per row (A11.2a)."""
    from app.orchestration import fallbacks, tabs  # local: orchestration imports services

    def note(row: SeasonalRow, value: str) -> None:
        if outcomes is not None:
            outcomes[row.id] = value

    by_day = {d.day_number: d for d in section.days}
    added = 0
    for m, point in found:
        row = m.row
        if row.kind == "ANCHOR" and not row.in_city:
            ctr = centers.get(row.city.casefold())
            if point is None:
                note(row, "NO_POINT")
                continue
            if ctr is None:
                note(row, "NO_CENTRE")
                continue
            if pm.haversine_km(ctr[0], ctr[1], point[0], point[1]) > min_km:
                note(row, "OUTSIDE_CITY")  # an anchor outside the city is a day trip candidate instead
                continue
        if already_in(section, row):
            note(row, "ALREADY")
            continue
        targets = [
            i for i in m.days
            if i.kind == "FULL" and i.city.casefold() == row.city.casefold() and by_day.get(i.day) is not None
        ]
        if not targets:
            note(row, "NO_FULL_DAY")
            continue
        info, weekday_used = best_day(row, targets, by_day)
        day: ItineraryDay = by_day[info.day]
        link = fallbacks._maps_link(f"{row.name} {info.city}", f"Google Maps: {row.name}", official, urls)
        src = make_source(row.official_url, "Organiser's page", official)
        if src is not None:
            urls.append(src.url)
        item = ItineraryItem(
            id=f"d{info.day}ev", time_of_day=_time_of_day(row), title=row.name[:200],
            description=item_description(row, _weekday_note(row, targets, info) if weekday_used else ""),
            place=PlaceRef(name=row.name[:200], map_link=link), ai_generated=False,
            item_kind=ItemKind.EVENT if row.kind == "EVENT" else ItemKind.SIGHT, event_source=src,
            estimated_cost=Money(amount=Decimal(0), currency=currency) if row.free else None,
        )
        if len(day.items) >= tabs.MAX_DAY_ITEMS:  # the filler items go first
            day.items = [x for x in day.items if not tabs._is_filler(x, info.city)]
        day.items = [*day.items, item][: tabs.MAX_DAY_ITEMS]
        if any(x is item for x in day.items):  # a day full of real places keeps its places: nothing is added
            added += 1
            note(row, "PLACED")
        else:
            note(row, "DAY_FULL")
    return added


@dataclass(frozen=True)
class NearMiss:
    row: SeasonalRow
    day: date
    other_city: str
    first_city: str
    second_city: str


def near_misses(rows: list[SeasonalRow], brief: Any) -> list[NearMiss]:
    """A11.2c. For a 2-stop trip only: EVENT rows in one of the two stay cities that the plan misses but the reversed city
    order would catch on a FULL day. Pure; advice only."""
    from app.services.day_plan import day_infos

    stops = list(brief.city_plan)
    if len(stops) != 2 or stops[0].city.casefold() == stops[1].city.casefold():
        return []
    start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
    s1, s2 = stops
    rev = brief.model_copy(update={"city_plan": [
        s2.model_copy(update={"check_in": start, "check_out": start + timedelta(days=s2.nights)}),
        s1.model_copy(update={"check_in": start + timedelta(days=s2.nights), "check_out": end}),
    ]})
    orig, flipped = day_infos(brief), day_infos(rev)
    countries = {s1.country.upper(), s2.country.upper()}
    cities = {s1.city.casefold(), s2.city.casefold()}
    out: list[NearMiss] = []
    for row in rows:
        if row.kind != "EVENT" or row.country not in countries or row.city.casefold() not in cities:
            continue
        inside = [i for i in orig if _in_window(row, i.date)]
        if any(i.city.casefold() == row.city.casefold() for i in inside):
            continue
        hit = next(
            (i for i in flipped if _in_window(row, i.date) and i.kind == "FULL" and i.city.casefold() == row.city.casefold()),
            None,
        )
        if hit is None:
            continue
        other = next((i.city for i in orig if i.date == hit.date), "")
        out.append(NearMiss(row, hit.date, other, s2.city, s1.city))
    return out


def daytrip_candidate(
    m: SeasonalMatch, point: tuple[float, float], center: tuple[float, float], osm_url: str | None, *,
    min_km: float, radius_km: float, nights_ok: bool = True,
):
    """A10.7b. A NearbyCandidate for an ANCHOR outside `min_km` and within `radius_km` of its stay city that has a FULL
    day in its window, else None. `osm_url` is the OSM object Nominatim returned (no URL, no candidate)."""
    from app.tools.nearby_candidates import NearbyCandidate

    row = m.row
    dist = pm.haversine_km(center[0], center[1], point[0], point[1])
    if row.kind != "ANCHOR" or row.in_city or not nights_ok or osm_url is None or not (min_km < dist <= radius_km):
        return None
    if not any(i.kind == "FULL" and i.city.casefold() == row.city.casefold() for i in m.days):
        return None
    return NearbyCandidate(
        n=0, name=row.name, kind="seasonal", distance_km=max(1, round(dist)), lat=point[0], lon=point[1], osm_url=osm_url,
        completeness=99, source="seasonal", detail=day_trip_detail(row), source_url=row.official_url,
        date_from=row.date_from, date_to=row.date_to,
    )


def base_hint(
    names: list[str], stay_city: str, base: str, stay_center: tuple[float, float], base_center: tuple[float, float],
    points: list[tuple[float, float]],
) -> str | None:
    """A10.7c. Advice only (the plan keeps the user's city): fires when the mean distance from `base` to the matched
    points is at least 5 km shorter than from the stay city. Distances are rounded; no other figure is shown."""
    if len(points) < 2 or not names:
        return None
    d_stay = sum(pm.haversine_km(stay_center[0], stay_center[1], p[0], p[1]) for p in points) / len(points)
    d_base = sum(pm.haversine_km(base_center[0], base_center[1], p[0], p[1]) for p in points) / len(points)
    if d_base + 5 > d_stay:
        return None
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return (
        f"For {listed} in your dates, {base} is closer (about {round(d_base)} km on average) than {stay_city} "
        f"(about {round(d_stay)} km). This is a suggestion only; your plan keeps {stay_city}."
    )


__all__ = [
    "NearMiss", "SeasonalError", "SeasonalMatch", "SeasonalRow", "already_in", "base_hint", "best_day", "near_misses", "dates_text", "daytrip_candidate", "load",
    "matches", "place_in_city",
]
