"""Nearby day-trip candidates from OpenStreetMap (A7.5). A fixed pipeline, NO LLM.

Per stay city: one Overpass `around` query built from the closed interest-tag vocabulary (never from free text):
`nwr[<selector>]["name"]["wikidata"](around:R,lat,lon)` minus the same query for the min distance, `out tags center 80;`. The city centre comes from the place-verify Nominatim
lookup (shared cache, pacer and breaker); the request goes through the same allowlist of the configured OSM hosts only.
Candidates are ranked by tag completeness (presence of `website`, `opening_hours`, `wikidata`; the wikidata id is never
fetched), then by distance. Names are untrusted OSM data: they are sanitised and filtered before they can reach a prompt.

Logs carry an enum outcome, a count and milliseconds only: no names, no coordinates, no tags.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from pydantic import BaseModel

from app.config import Settings
from app.services import interest_tags as it
from app.services import place_match as pm
from app.services.cache import ResultCache
from app.tools.place_verify import PlaceVerifier, _Down

logger = logging.getLogger(__name__)

CACHE_NS = "NEARBY_CANDIDATES"
MIN_DISTANCE_KM = 5.0  # default of rank_candidates; the job passes NEARBY_MIN_KM (A8.7, default 12)
MAX_NAME_CHARS = 60
OVERPASS_LIMIT = 80
_BAD_NAME = re.compile(r"https?:|www\.|@|\.(?:com|net|org|io)\b|\d{4,}|[<>{}\[\]\\|]", re.I)
_KIND_OK = re.compile(r"[a-z_]+")


class NearbyOutcome(StrEnum):
    OK = "OK"
    EMPTY = "EMPTY"
    DISABLED = "DISABLED"
    NO_TAGS = "NO_TAGS"
    NO_BUDGET = "NO_BUDGET"
    NO_CITY = "NO_CITY"
    DOWN = "DOWN"
    TIMEOUT = "TIMEOUT"


class NearbyCandidate(BaseModel):
    n: int
    name: str
    kind: str
    distance_km: int
    lat: float
    lon: float
    osm_url: str
    completeness: int = 0
    # A10.7 (internal, not contract): "osm" for Overpass candidates, "seasonal" for a curated-row anchor
    source: str = "osm"
    detail: str | None = None  # seasonal: the dated sentence taken from the curated row
    source_url: str | None = None  # seasonal: the organiser's page (link only)
    date_from: date | None = None  # seasonal: the window in which the place is open (None = no limit)
    date_to: date | None = None

    def open_on(self, day: date) -> bool:
        return (self.date_from is None or day >= self.date_from) and (self.date_to is None or day <= self.date_to)


class _CachedCandidates(BaseModel):
    items: list[NearbyCandidate]


@dataclass
class NearbyResult:
    by_city: dict[str, list[NearbyCandidate]] = field(default_factory=dict)  # key: casefolded stay city
    outcome: NearbyOutcome = NearbyOutcome.DISABLED
    urls: list[str] = field(default_factory=list)  # OSM element URLs (for the provenance set)

    @property
    def count(self) -> int:
        return sum(len(v) for v in self.by_city.values())


def build_query(
    selectors: list[tuple[tuple[str, str], ...]], lat: float, lon: float, radius_km: int, min_km: int = 0,
    require_wikidata: bool = True,
) -> str | None:
    """Overpass QL from curated selectors only (keys and values were validated at load). None without selectors.

    A9.7: the query returns the RING between `min_km` and `radius_km` (all eligible, then truncated), and with
    `require_wikidata` only objects that carry a wikidata tag (an existence filter: the id is never fetched), so
    in-city objects cannot crowd the far day trips out of the result limit."""
    if not selectors:
        return None
    wd = '["wikidata"]' if require_wikidata else ""

    def around(km: int) -> str:
        return f"(around:{int(km) * 1000},{lat:.5f},{lon:.5f})"

    def part(km: int) -> str:
        return "".join(
            f'nwr{"".join(f"[{chr(34)}{k}{chr(34)}={chr(34)}{v}{chr(34)}]" for k, v in sel)}["name"]{wd}{around(km)};'
            for sel in selectors
        )

    if min_km > 0:
        return (
            f"[out:json][timeout:20];({part(radius_km)})->.all;({part(min_km)})->.near;(.all; - .near;);"
            f"out tags center {OVERPASS_LIMIT};"
        )
    return f"[out:json][timeout:20];({part(radius_km)});out tags center {OVERPASS_LIMIT};"


def _kind(tags: dict[str, str], selectors: list[tuple[tuple[str, str], ...]]) -> str:
    for sel in selectors:
        if all(tags.get(k) == v for k, v in sel):
            return sel[-1][1] if _KIND_OK.fullmatch(sel[-1][1]) else "place"
    return "place"


def _completeness(tags: dict[str, str]) -> int:
    return sum(1 for k in ("website", "opening_hours", "wikidata") if tags.get(k))


def rank_candidates(
    cands: list[pm.OsmCandidate], center: tuple[float, float], selectors: list[tuple[tuple[str, str], ...]],
    city: str, limit: int, min_km: float = MIN_DISTANCE_KM,
) -> list[NearbyCandidate]:
    """Sanitise, drop the city itself and near duplicates, rank by completeness then distance, keep `limit`."""
    city_fold = pm.fold(city)
    seen: set[str] = set()
    rows: list[tuple[int, float, pm.OsmCandidate, str]] = []
    for c in cands:
        name = pm.sanitize_name(c.name)
        if not name or len(name) > MAX_NAME_CHARS or _BAD_NAME.search(c.name) or pm.fold(name) in (city_fold, ""):
            continue
        key = pm.fold(name)
        if key in seen:
            continue
        dist = pm.haversine_km(center[0], center[1], c.lat, c.lon)
        if dist < min_km:
            continue
        seen.add(key)
        rows.append((-_completeness(c.tags), dist, c, name))
    rows.sort(key=lambda r: (r[0], r[1], pm.fold(r[3])))
    out: list[NearbyCandidate] = []
    for i, (neg, dist, c, name) in enumerate(rows[: max(0, limit)], start=1):
        out.append(NearbyCandidate(
            n=i, name=name, kind=_kind(c.tags, selectors), distance_km=max(1, round(dist)), lat=c.lat, lon=c.lon,
            osm_url=c.url, completeness=-neg,
        ))
    return out


async def find_nearby(
    verifier: PlaceVerifier,
    cities: list[tuple[str, str]],
    tags: list[str],
    settings: Settings,
    *,
    cache: ResultCache | None = None,
    time_budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> NearbyResult:
    """One Overpass query per distinct stay city (city, ISO2). Never raises; a failure means no candidates."""
    started = clock()
    res = NearbyResult()

    def done(outcome: NearbyOutcome) -> NearbyResult:
        res.outcome = outcome
        logger.info("nearby outcome=%s n=%d ms=%d", outcome.value, res.count, int((clock() - started) * 1000))
        return res

    if not settings.nearby_candidates_enabled or not settings.place_verify_enabled or settings.nearby_max_candidates <= 0:
        return done(NearbyOutcome.DISABLED)
    selectors = it.osm_selectors(tags)
    if not tags or not selectors:
        return done(NearbyOutcome.NO_TAGS)
    budget = settings.nearby_deadline_s if time_budget_s is None else min(settings.nearby_deadline_s, time_budget_s)
    if budget <= 0:
        return done(NearbyOutcome.NO_BUDGET)
    deadline = started + budget
    if cache is not None and settings.place_verify_cache_ttl > 0:
        cache.register(CACHE_NS, settings.place_verify_cache_ttl)
    outcome = NearbyOutcome.EMPTY
    seen: set[tuple[str, str]] = set()
    try:
        for city, country in cities:
            key = (city.casefold(), country.upper())
            if key in seen:
                continue
            seen.add(key)
            left = deadline - clock()
            if left <= 1:
                outcome = NearbyOutcome.TIMEOUT
                break
            wd = "w1" if settings.nearby_require_wikidata else "w0"
            ckey = f"nearby2|{key[0]}|{key[1]}|{','.join(sorted(tags))}|{settings.nearby_radius_km}|{settings.nearby_min_km}|{wd}"
            if cache is not None:
                hit = cache.get(CACHE_NS, ckey)
                if isinstance(hit, _CachedCandidates):
                    res.by_city[key[0]] = list(hit.items)
                    res.urls.extend(c.osm_url for c in res.by_city[key[0]])
                    continue
            geo = await verifier.city_geo(city, country, left)
            if geo is None:
                outcome = NearbyOutcome.NO_CITY
                continue
            q = build_query(
                selectors, geo.lat, geo.lon, settings.nearby_radius_km, settings.nearby_min_km, settings.nearby_require_wikidata
            )
            if q is None:
                continue
            data = await verifier.overpass_query(q, deadline - clock())
            ranked = rank_candidates(
                pm.candidates_from_overpass(data), (geo.lat, geo.lon), selectors, city, settings.nearby_max_candidates,
                float(settings.nearby_min_km),
            )
            res.by_city[key[0]] = ranked
            res.urls.extend(c.osm_url for c in ranked)
            if cache is not None and ranked:
                cache.put(CACHE_NS, ckey, _CachedCandidates(items=ranked))
    except _Down:
        return done(NearbyOutcome.DOWN)
    except TimeoutError:
        return done(NearbyOutcome.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - best effort; no candidates means the job behaves as before
        logger.info("nearby failed reason=%s", type(exc).__name__)
        return done(NearbyOutcome.DOWN)
    return done(NearbyOutcome.OK if res.count else outcome)
