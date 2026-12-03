"""Map-based vegetarian/vegan restaurant list per stay city (A8, user decision 2). A fixed pipeline, NO LLM.

One Overpass `around` query per distinct stay city (the same OSM hosts, pacer, breaker, SSRF guard and JSON-only
policy as place verification and the nearby lookup; the city centre comes from the place-verify Nominatim lookup):

    nwr["amenity"~"^(restaurant|cafe|fast_food)$"]["diet:vegetarian"~"^(yes|only)$"]["name"](around:R,lat,lon);

Queries hold only fixed tag filters and the city centre, never a traveller's name, dates or diet text. Results are
ranked `only` before `yes`, then places with a website, then distance. Names are untrusted OSM data: sanitised and
filtered before they can be shown. The rows are server-built (`ai_generated=False`), VERIFIED by construction (found on
OpenStreetMap) and labelled as an OSM tag, never as a compliance claim. AI-suggested names that the place check does
not find stay KEPT AND FLAGGED (A6); nothing here removes them.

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
from app.models.common import Confidence, LinkKind
from app.models.sections import PlaceSource, PlaceVerification, Restaurant, VerifyStatus
from app.services import place_match as pm
from app.services.cache import ResultCache
from app.services.link_policy import OfficialDomains, make_link, make_source
from app.tools import deeplinks as dl
from app.tools.place_verify import PlaceVerifier, _Down

logger = logging.getLogger(__name__)

CACHE_NS = "VEG_OSM"
MAX_NAME_CHARS = 60
OVERPASS_LIMIT_PER_SET = 30  # A9.6: per set (`only`, then `yes` without the `only` ones), so `only` places cannot be crowded out
_AMENITY = "^(restaurant|cafe|fast_food)$"
_BAD_NAME = re.compile(r"https?:|www\.|@|\.(?:com|net|org|io)\b|\d{4,}|[<>{}\[\]\\|]", re.I)
_CUISINE_OK = re.compile(r"^[a-z_;]{2,40}$")


class VegOutcome(StrEnum):
    OK = "OK"
    EMPTY = "EMPTY"
    DISABLED = "DISABLED"
    NO_DIET = "NO_DIET"
    NO_BUDGET = "NO_BUDGET"
    NO_CITY = "NO_CITY"
    DOWN = "DOWN"
    TIMEOUT = "TIMEOUT"


class VegCandidate(BaseModel):
    name: str
    lat: float
    lon: float
    osm_url: str
    level: str  # "only" | "yes" (the strongest value of the tag that applies)
    tag: str  # "diet:vegetarian" | "diet:vegan"
    website: str | None = None
    cuisine: str | None = None
    distance_km: float = 0.0


class _Cached(BaseModel):
    items: list[VegCandidate]


@dataclass
class VegResult:
    by_city: dict[str, list[VegCandidate]] = field(default_factory=dict)  # key: casefolded stay city
    outcome: VegOutcome = VegOutcome.DISABLED

    @property
    def count(self) -> int:
        return sum(len(v) for v in self.by_city.values())


def wanted_tags(diets: list[str]) -> list[str]:
    """OSM tags that satisfy the chosen diets: VEGAN needs diet:vegan; VEGETARIAN also accepts diet:vegan."""
    out: list[str] = []
    if "VEGETARIAN" in diets:
        out.append("diet:vegetarian")
    if "VEGAN" in diets or "VEGETARIAN" in diets:
        out.append("diet:vegan")
    if "VEGAN" in diets and "VEGETARIAN" not in diets:
        out = ["diet:vegan"]
    return out


def build_query(tags: list[str], lat: float, lon: float, radius_km: int) -> str | None:
    """Overpass QL from fixed tag names only (A9.6: two sets, `only` and `yes` minus `only`, each with its own limit, so
    the ranking happens before the truncation). None without a tag."""
    if not tags:
        return None
    around = f"(around:{int(radius_km) * 1000},{lat:.5f},{lon:.5f})"

    def part(level: str) -> str:
        return "".join(f'nwr["amenity"~"{_AMENITY}"]["{t}"="{level}"]["name"]{around};' for t in tags)

    n = OVERPASS_LIMIT_PER_SET
    return (
        f"[out:json][timeout:20];({part('only')})->.o;({part('yes')})->.y;(.y; - .o;)->.y;"
        f".o out tags center {n};.y out tags center {n};"
    )


def rank_candidates(
    cands: list[pm.OsmCandidate], center: tuple[float, float], tags: list[str], city: str, limit: int
) -> list[VegCandidate]:
    city_fold = pm.fold(city)
    seen: set[str] = set()
    rows: list[tuple[int, int, float, str, VegCandidate]] = []
    for c in cands:
        name = pm.sanitize_name(c.name)
        if not name or len(name) > MAX_NAME_CHARS or _BAD_NAME.search(c.name) or pm.fold(name) in (city_fold, ""):
            continue
        key = pm.fold(name)
        if key in seen:
            continue
        # the strongest applicable value: `only` beats `yes`; a tag that is not wanted never counts
        best: tuple[str, str] | None = None
        for t in tags:
            v = c.tags.get(t, "").strip().lower()
            if v in ("yes", "only") and (best is None or (v == "only" and best[1] != "only")):
                best = (t, v)
        if best is None:
            continue
        seen.add(key)
        dist = pm.haversine_km(center[0], center[1], c.lat, c.lon)
        site = pm.website_of(c.tags)
        raw_c = c.tags.get("cuisine", "").strip().lower()
        cuisine = raw_c.replace(";", ", ").replace("_", " ") if _CUISINE_OK.match(raw_c) else None
        rows.append((
            0 if best[1] == "only" else 1, 0 if site else 1, dist, key,
            VegCandidate(
                name=name, lat=c.lat, lon=c.lon, osm_url=c.url, level=best[1], tag=best[0], website=site,
                cuisine=cuisine, distance_km=round(dist, 1),
            ),
        ))
    rows.sort(key=lambda r: r[:4])
    return [r[4] for r in rows[: max(0, limit)]]


async def find_veg_restaurants(
    verifier: PlaceVerifier,
    cities: list[tuple[str, str]],
    diets: list[str],
    settings: Settings,
    *,
    cache: ResultCache | None = None,
    time_budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> VegResult:
    """One Overpass query per distinct stay city (city, ISO2). Never raises; a failure means no candidates."""
    started = clock()
    res = VegResult()

    def done(outcome: VegOutcome) -> VegResult:
        res.outcome = outcome
        logger.info("veg_osm outcome=%s n=%d ms=%d", outcome.value, res.count, int((clock() - started) * 1000))
        return res

    if not settings.veg_osm_enabled or not settings.place_verify_enabled or settings.veg_osm_max_per_city <= 0:
        return done(VegOutcome.DISABLED)
    tags = wanted_tags(diets)
    if not tags:
        return done(VegOutcome.NO_DIET)
    budget = settings.veg_osm_deadline_s if time_budget_s is None else min(settings.veg_osm_deadline_s, time_budget_s)
    if budget <= 0:
        return done(VegOutcome.NO_BUDGET)
    deadline = started + budget
    if cache is not None and settings.place_verify_cache_ttl > 0:
        cache.register(CACHE_NS, settings.place_verify_cache_ttl)
    outcome = VegOutcome.EMPTY
    seen: set[tuple[str, str]] = set()
    try:
        for city, country in cities:
            key = (city.casefold(), country.upper())
            if key in seen:
                continue
            seen.add(key)
            left = deadline - clock()
            if left <= 1:
                outcome = VegOutcome.TIMEOUT
                break
            ckey = f"veg2|{key[0]}|{key[1]}|{','.join(tags)}|{settings.veg_osm_radius_km}|{settings.veg_osm_max_per_city}"
            if cache is not None:
                hit = cache.get(CACHE_NS, ckey)
                if isinstance(hit, _Cached):
                    res.by_city[key[0]] = list(hit.items)
                    continue
            geo = await verifier.city_geo(city, country, left)
            if geo is None:
                outcome = VegOutcome.NO_CITY
                continue
            q = build_query(tags, geo.lat, geo.lon, settings.veg_osm_radius_km)
            if q is None:
                continue
            data = await verifier.overpass_query(q, deadline - clock())
            ranked = rank_candidates(
                pm.candidates_from_overpass(data), (geo.lat, geo.lon), tags, city, settings.veg_osm_max_per_city
            )
            res.by_city[key[0]] = ranked
            if cache is not None and ranked:
                cache.put(CACHE_NS, ckey, _Cached(items=ranked))
    except _Down:
        return done(VegOutcome.DOWN)
    except TimeoutError:
        return done(VegOutcome.TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - best effort; no candidates means the dining tab is unchanged
        logger.info("veg_osm failed reason=%s", type(exc).__name__)
        return done(VegOutcome.DOWN)
    return done(VegOutcome.OK if res.count else outcome)


def to_restaurants(
    city: str, cands: list[VegCandidate], diets: list[str], official: OfficialDomains, urls: list[str], today: date,
    start: int = 1,
) -> list[Restaurant]:
    """Server-built rows (never AI text). The note says what the OSM tag says and that it is not a promise."""
    out: list[Restaurant] = []
    for i, c in enumerate(cands, start=start):
        label = "vegetarian" if c.tag == "diet:vegetarian" else "vegan"
        how = "only vegetarian food" if (c.tag == "diet:vegetarian" and c.level == "only") else (
            "only vegan food" if c.level == "only" else f"{label} options")
        src = make_source(c.osm_url, f"OpenStreetMap: {c.name}"[:200], official)
        osm_link = make_link(c.osm_url, "OpenStreetMap", LinkKind.MAP, official)
        map_link = make_link(dl.google_maps_search_url(f"{c.name} {city}"), f"Google Maps: {c.name}", LinkKind.MAP, official)
        site = make_link(c.website, "Website", LinkKind.RESTAURANT, official) if c.website else None
        for ln in (osm_link, map_link, site):
            if ln is not None:
                urls.append(ln.url)
        out.append(Restaurant(
            id=f"osm_r{i}", name=c.name, city=city, cuisine=c.cuisine, diet_tags=[t for t in diets if t in ("VEGAN", "VEGETARIAN")],
            diet_confidence=Confidence.MEDIUM, map_link=map_link, website=site, source=PlaceSource.WEB_SEARCH,
            notes=f"Listed on OpenStreetMap with {how} ({c.tag}={c.level}, {today.isoformat()}). A map tag, not a guarantee: "
            "check the menu and opening times, and tell staff about allergies.",
            ai_generated=False,
            verification=PlaceVerification(
                status=VerifyStatus.VERIFIED, checked_on=today, sources=[s for s in [src] if s], osm_link=osm_link,
                matched_name=c.name, diet_evidence=[f"OSM: {c.tag}={c.level}"], lat=c.lat, lon=c.lon,
            ),
        ))
    return out
