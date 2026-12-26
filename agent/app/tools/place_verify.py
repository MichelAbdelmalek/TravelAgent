"""Place verification (docs/process/PLAN_AMENDMENT_RESEARCH.md A6.5; user-approved). A fixed pipeline, NO LLM.

Looks the AI-written places up on OpenStreetMap (public Nominatim + Overpass, 1 request per second to Nominatim,
2 s to Overpass, one request at a time per host, breaker on 429/503/504, generic User-Agent) and, as a second
source, on the place's own website. Queries contain only the place name, the city name and the ISO2 country, never
traveller data, dates or diet text. Every request goes through `WebToolkit.fetch_raw` (SSRF guard, allowlist of the
two OSM hosts, JSON only, 512 KB cap). Review platforms are never contacted.

States: VERIFIED (matched in OSM or on the official site, with source and date), NOT_FOUND (every lookup ran and
nothing matched; the place is kept and flagged by the caller), UNCHECKED (deadline, breaker, service down, cap).

Logs carry counts, enum outcomes and milliseconds only: no place names, no city names, no queries.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from html.parser import HTMLParser
from urllib.parse import quote, urlencode, urlsplit

from pydantic import BaseModel

from app.config import Settings
from app.models.common import LinkKind, Trust
from app.models.sections import PlaceVerification, VerifyStatus
from app.services import place_match as pm
from app.services.cache import ResultCache
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_of,
    is_never_fetch,
    make_link,
    make_source,
    normalize_url,
)
from app.services.netguard import BlockedURL
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.tools.flight_research import PoliteFetcher
from app.tools.web import JSON_CONTENT_TYPES, FetchPolicy, WebToolkit

logger = logging.getLogger(__name__)

NOMINATIM_SPACING_S = 1.0
OVERPASS_SPACING_S = 2.0
JSON_MAX_BYTES = 512_000
SITE_MAX_BYTES = 500_000
BREAKER_TTL_S = 900
BREAKER_STATUSES = frozenset({429, 502, 503, 504})
CACHE_NS = "PLACE_VERIFY_CITY"
HIT_CACHE_NS = "PLACE_VERIFY_HIT"  # A10.4d: verified OSM hits by name, city, country and kind
AGGREGATORS = frozenset({
    "tripadvisor.com", "yelp.com", "booking.com", "expedia.com", "hotels.com", "agoda.com", "trivago.com", "thefork.com",
    "opentable.com", "zomato.com", "foursquare.com", "facebook.com", "instagram.com", "wikipedia.org", "google.com",
    "airbnb.com", "kayak.com", "lonelyplanet.com", "timeout.com", "wanderlog.com", "restaurantguru.com", "mapcarta.com",
})
DIET_WORDS = {
    "halal": "halal", "vegan": "vegan", "vegetarian": "vegetarian", "végétarien": "vegetarian", "vegetarisch": "vegetarian",
    "kosher": "kosher", "gluten-free": "gluten_free", "gluten free": "gluten_free", "sans gluten": "gluten_free",
}


def _retry_after_s(value: str | None) -> float:
    """Retry-After as whole seconds (0 to 3600). An HTTP-date, junk or a negative value counts as 0."""
    if value is None or not re.fullmatch(r"\s*\d{1,4}\s*", value):
        return 0.0
    n = int(value)
    return float(n) if 0 <= n <= 3600 else 0.0


class _Down(Exception):
    """Service unavailable (breaker open, 429/503/504, transport failure): remaining lookups are UNCHECKED."""


@dataclass(frozen=True)
class PlaceQuery:
    key: str  # opaque id the caller uses to find the result again
    name: str
    city: str
    country: str  # ISO2
    kind: str  # restaurant | hotel | attraction | area


@dataclass
class PlaceResult:
    key: str
    verification: PlaceVerification
    website: str | None = None
    opening_hours_hint: str | None = None
    tags: dict[str, str] = field(default_factory=dict)
    diet_hits: dict[str, str] = field(default_factory=dict)  # diet -> "osm" | "site"
    # A8.5 (internal, not contract): the name was found only OUTSIDE the stay city (name-only check)
    elsewhere: bool = False
    # A9.3 (internal): the stay city of the TRIP where the name was found instead (the item belongs there)
    other_city: str | None = None


class CityGeo(BaseModel):
    south: float
    west: float
    north: float
    east: float
    lat: float
    lon: float
    osm_type: str | None = None  # A10.7: lets the seasonal lookup link the OSM object it geocoded (OSM data only)
    osm_id: int | None = None

    def bbox(self) -> pm.BBox:
        return pm.BBox(self.south, self.west, self.north, self.east)

    @property
    def osm_url(self) -> str | None:
        if self.osm_type in ("node", "way", "relation") and self.osm_id:
            return f"https://www.openstreetmap.org/{self.osm_type}/{self.osm_id}"
        return None


class _CachedHit(BaseModel):
    """OSM data only (never traveller data): the fields of a matched `OsmCandidate` and the day it was read."""

    name: str
    lat: float
    lon: float
    osm_type: str
    osm_id: int
    tags: dict[str, str]
    checked_on: date

    def candidate(self) -> pm.OsmCandidate:
        return pm.OsmCandidate(self.name, self.lat, self.lon, dict(self.tags), self.osm_type, self.osm_id)


@dataclass
class OsmState:
    breaker: CircuitBreaker
    nominatim: HostPacer
    overpass: HostPacer
    # A10.4a: recent transient (502/504) breaker trips per host, to recognise a persistent outage (times only)
    transient_trips: dict[str, deque[float]] = field(default_factory=dict)


_SHARED: OsmState | None = None


def shared_osm_state() -> OsmState:
    global _SHARED
    if _SHARED is None:
        _SHARED = OsmState(CircuitBreaker(BREAKER_TTL_S), HostPacer(NOMINATIM_SPACING_S), HostPacer(OVERPASS_SPACING_S))
    return _SHARED


class _Title(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._in = 0
        self.text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("title", "h1"):
            self._in += 1
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("title", "h1") and self._in:
            self._in -= 1
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in:
            self.parts.append(data)
        if sum(len(t) for t in self.text) < 60_000:
            self.text.append(data)


def site_signals(html: str, name: str) -> tuple[bool, dict[str, str]]:
    """(page title/h1 contains the name, diet words found in the page text). Pure."""
    p = _Title()
    try:
        p.feed(html[:SITE_MAX_BYTES])
    except Exception:  # noqa: BLE001 - malformed HTML is simply "not confirmed"
        return False, {}
    heads = pm.fold(" ".join(p.parts))
    tokens = [t for t in pm.fold(name).split() if t not in pm._STOP and t not in pm._GENERIC]
    confirmed = bool(tokens) and all(t in heads.split() or t in heads for t in tokens)
    body = pm.fold(" ".join(p.text))
    diets: dict[str, str] = {}
    for word, diet in DIET_WORDS.items():
        if pm.fold(word) in body and diet not in diets:
            diets[diet] = word
    return confirmed, diets


def page_mentions_city(html: str, terms: tuple[str, ...]) -> bool:
    """A8.5: does the page text name the stay city (or one of its spellings)? Pure. Empty terms never match."""
    p = _Title()
    try:
        p.feed(html[:SITE_MAX_BYTES])
    except Exception:  # noqa: BLE001
        return False
    body = f" {pm.fold(' '.join(p.text))} "
    return any(t and re.search(rf"(?<!\w){re.escape(pm.fold(t))}(?!\w)", body) is not None for t in terms)


_OSM_CLASS_KEYS = ("leisure", "historic", "tourism", "amenity", "place", "highway")


def osm_class_of(tags: dict[str, str]) -> str | None:
    """First of leisure|historic|tourism|amenity|place|highway that is present, as key=value (at most 40 chars)."""
    for k in _OSM_CLASS_KEYS:
        v = tags.get(k)
        if v and re.fullmatch(r"[a-z_]+", v):
            return f"{k}={v}"[:40]
    return None


def _city_terms(city: str, country: str) -> tuple[str, ...]:
    """The stay city plus every local spelling that maps to it (München for Munich)."""
    from app.services import country_facts

    want = pm.fold(city)
    terms = [city]
    for local, plan in country_facts.aliases_for(country):
        if pm.fold(plan) == want:
            terms.append(local)
    return tuple(terms)


def _filter_site_results(results: list[dict], name: str, official: OfficialDomains) -> str | None:
    tokens = [t for t in pm.fold(name).split() if t not in pm._STOP and t not in pm._GENERIC]
    for r in results:
        url = normalize_url(str(r.get("url", "")))
        if url is None or not url.startswith("https://"):
            continue
        host = host_of(url)
        if is_never_fetch(url, official) or classify(url, official) is Trust.COMMERCIAL:
            continue
        if any(host == a or host.endswith("." + a) for a in AGGREGATORS | official.commercial):
            continue
        title = pm.fold(str(r.get("title", "")))
        if tokens and all(t in title for t in tokens):
            return url
    return None


class PlaceVerifier:
    def __init__(
        self,
        web: WebToolkit,
        settings: Settings,
        official: OfficialDomains,
        *,
        trace: object | None = None,
        state: OsmState | None = None,
        cache: ResultCache | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        today: date | None = None,
    ) -> None:
        self.web, self.settings, self.official, self.trace = web, settings, official, trace
        self.clock = clock
        self.today = today or date.today()
        st = state or shared_osm_state()
        if sleep is not None:  # tests inject a fake clock; the shared pacers keep their own clock otherwise
            st = OsmState(
                st.breaker, HostPacer(NOMINATIM_SPACING_S, clock, sleep), HostPacer(OVERPASS_SPACING_S, clock, sleep),
                st.transient_trips,
            )
        self.state = st
        self._sleep = st.overpass._sleep  # the pacer's sleep: the injected one in tests, asyncio.sleep otherwise
        self.retries = 0
        self.overpass_down = False
        self.cache = cache
        self.nom_url = settings.place_verify_nominatim_url.rstrip("/")
        self.ovp_url = settings.place_verify_overpass_url
        self.nom_host, self.ovp_host = host_of(self.nom_url + "/"), host_of(self.ovp_url)
        self.policy = FetchPolicy(mode="allowlist", extra_domains=frozenset({self.nom_host, self.ovp_host}))
        self.ua = settings.place_verify_user_agent
        self.nominatim_calls = 0
        self._nom_cap: int | None = None  # per-city-group share of PLACE_VERIFY_MAX_NOMINATIM while `verify` runs (A10.4b)
        self.site_fetches = 0
        self.site_not_in_city = 0
        self.elsewhere_hits = 0
        self.other_city_hits = 0
        self._others: list[tuple[str, str]] = []
        self.requests = 0
        self.cities: dict[tuple[str, str], CityGeo | None] = {}
        if cache is not None and settings.place_verify_cache_ttl > 0:
            cache.register(CACHE_NS, settings.place_verify_cache_ttl)
        if cache is not None and settings.place_verify_hit_cache_ttl > 0:
            cache.register(HIT_CACHE_NS, settings.place_verify_hit_cache_ttl)

    # ------------------------------------------------------------------ http
    async def _get_json(self, url: str, host: str, pacer: HostPacer, timeout: float, *, time_left: float = 1e9) -> object:
        """One JSON request through the shared pacer and breaker (A9.1).

        429/503 (or any Retry-After on a non-502/504 answer): long breaker, never retried. 502/504: one retry on the
        Overpass host after max(backoff, Retry-After) when it fits the deadline, then a SHORT breaker. No header change,
        no other host, no parallel request.
        """
        st = self.settings
        for attempt in (1, 2):
            if self.state.breaker.is_open(host):
                raise _Down("breaker open")
            try:
                async with pacer.slot(host):
                    self.requests += 1
                    resp = await self.web.fetch_raw(
                        url, self.policy, headers={"User-Agent": self.ua, "Accept": "application/json"},
                        max_bytes=JSON_MAX_BYTES, timeout=timeout, allowed_content_types=JSON_CONTENT_TYPES,
                    )
            except BlockedURL as exc:
                raise _Down(type(exc).__name__) from exc
            if resp.status in (502, 504):
                retry_after = _retry_after_s(resp.headers.get("retry-after"))
                wait = max(st.osm_retry_backoff_s, retry_after)
                if (
                    attempt == 1
                    and host == self.ovp_host
                    and retry_after <= st.osm_retry_after_max_s
                    and 2 * wait <= time_left  # A10.4a: the retry must leave at least as much time again
                ):
                    self.retries += 1
                    time_left -= wait
                    await self._sleep(wait)
                    continue
                self._trip_transient(host, resp.status)
                raise _Down("gateway")
            if resp.status in BREAKER_STATUSES or "retry-after" in resp.headers:
                self.state.breaker.trip(host, f"status_{resp.status}")
                raise _Down("throttled")
            if resp.status >= 400:
                raise _Down(f"http_{resp.status}")
            try:
                return json.loads(resp.body.decode("utf-8", errors="replace"))
            except ValueError as exc:
                raise _Down("bad_json") from exc
        raise _Down("gateway")  # pragma: no cover - the loop always returns or raises

    @property
    def nominatim_cap(self) -> int:
        """The Nominatim single-lookup cap in force: the whole PLACE_VERIFY_MAX_NOMINATIM, or this city group's share."""
        total = self.settings.place_verify_max_nominatim
        return total if self._nom_cap is None else min(total, self._nom_cap)

    def _trip_transient(self, host: str, status: int) -> None:
        """A10.4a: a 502/504 opens the SHORT breaker; `osm_outage_trips` of them within `osm_outage_window_s` mean the
        service is down, so the breaker opens for the longer outage memo instead (host and counts only in the log)."""
        st = self.settings
        now = self.state.breaker.now()
        trips = self.state.transient_trips.setdefault(host, deque())
        trips.append(now)
        while trips and now - trips[0] > st.osm_outage_window_s:
            trips.popleft()
        if len(trips) >= st.osm_outage_trips:
            trips.clear()
            self.state.breaker.trip(host, f"status_{status}", ttl_s=st.osm_outage_memo_s)
            logger.info("osm_outage_memo host=%s ttl=%d", host, int(st.osm_outage_memo_s))
        else:
            self.state.breaker.trip(host, f"status_{status}", ttl_s=st.osm_breaker_transient_s)

    async def _nominatim(self, q: str, limit: int, extra: bool, time_left: float) -> object:
        params = {"q": q, "format": "jsonv2", "limit": str(limit), "namedetails": "1", "accept-language": "en"}
        if extra:
            params["extratags"] = "1"
        return await self._get_json(
            f"{self.nom_url}/search?{urlencode(params)}", self.nom_host, self.state.nominatim, min(15.0, max(2.0, time_left)),
            time_left=time_left,
        )

    async def _city(self, city: str, country: str, time_left: float) -> CityGeo | None:
        key = (city.casefold(), country.upper())
        if key in self.cities:
            return self.cities[key]
        ckey = f"city|{key[0]}|{key[1]}"
        if self.cache is not None:
            hit = self.cache.get(CACHE_NS, ckey)
            if isinstance(hit, CityGeo):
                self.cities[key] = hit
                return hit
        data = await self._nominatim(f"{city},{country}", 1, False, time_left)
        geo: CityGeo | None = None
        if isinstance(data, list) and data and isinstance(data[0], dict):
            box = pm.parse_bbox(data[0].get("boundingbox"))
            try:
                lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
            except (KeyError, TypeError, ValueError):
                lat = lon = None  # type: ignore[assignment]
            if box is not None and lat is not None and lon is not None:
                otype = str(data[0].get("osm_type") or "")
                try:
                    oid = int(data[0].get("osm_id") or 0)
                except (TypeError, ValueError):
                    oid = 0
                geo = CityGeo(
                    south=box.south, west=box.west, north=box.north, east=box.east, lat=lat, lon=lon,
                    osm_type=otype if otype in ("node", "way", "relation") else None, osm_id=oid or None,
                )
        self.cities[key] = geo
        if geo is not None and self.cache is not None:
            self.cache.put(CACHE_NS, ckey, geo)
        return geo

    # ---- public helpers for the nearby lookup (A7.5): same pacer, breaker, cache and allowlist policy
    async def city_geo(self, city: str, country: str, time_left: float) -> CityGeo | None:
        return await self._city(city, country, time_left)

    async def overpass_query(self, query: str, time_left: float) -> object:
        """One Overpass request (shared pacer and breaker). Raises `_Down` when the service is unavailable."""
        sep = "&" if "?" in self.ovp_url else "?"
        try:
            return await self._get_json(
                f"{self.ovp_url}{sep}data={quote(query, safe='')}", self.ovp_host, self.state.overpass,
                min(25.0, max(2.0, time_left)), time_left=time_left,
            )
        except _Down:
            self.overpass_down = True
            raise

    async def _overpass(self, names: list[str], geo: CityGeo, time_left: float) -> list[pm.OsmCandidate]:
        out: list[pm.OsmCandidate] = []
        sep = "&" if "?" in self.ovp_url else "?"
        started = self.clock()
        for q in pm.build_overpass_queries(names, geo.bbox()):
            left = time_left - (self.clock() - started)
            try:
                data = await self._get_json(
                    f"{self.ovp_url}{sep}data={quote(q, safe='')}", self.ovp_host, self.state.overpass,
                    min(25.0, max(2.0, left)), time_left=left,
                )
            except _Down:
                self.overpass_down = True
                raise
            out.extend(pm.candidates_from_overpass(data))
        return out

    # ------------------------------------------------------------------ official site
    async def _site_check(
        self, url: str, name: str, time_left: float, city_terms: tuple[str, ...] = ()
    ) -> tuple[bool, dict[str, str], str | None, bool]:
        """(name confirmed, diet words, final url, city named on the page)."""
        if self.site_fetches >= self.settings.place_verify_max_site_fetches or time_left <= 1:
            return False, {}, None, False
        host = host_of(url)
        if not host or is_never_fetch(url, self.official):
            return False, {}, None, False
        self.site_fetches += 1
        fetcher = PoliteFetcher(
            self.web, FetchPolicy(mode="allowlist", extra_domains=frozenset({host})), _SiteState(self.state), timeout_s=10.0,
            user_agent=self.ua,
        )
        out = await fetcher.fetch(url, time_left, content_types=frozenset({"text/html"}), max_bytes=SITE_MAX_BYTES)
        if out.kind != "ok" or out.resp is None:
            return False, {}, None, False
        html = out.resp.body.decode("utf-8", errors="replace")
        ok, diets = site_signals(html, name)
        return ok, diets, normalize_url(out.resp.url) or url, page_mentions_city(html, city_terms)

    async def _elsewhere(
        self, q: PlaceQuery, bbox: pm.BBox, center: tuple[float, float], time_left: float,
        others: list[tuple[str, str]] | None = None,
    ) -> tuple[bool, str | None, pm.OsmCandidate | None]:
        """A8.5 / A9.3: one name-only Nominatim query (no city, no traveller data). Returns (elsewhere, other_city, hit):
        elsewhere is True when the name exists but every matching hit is outside the stay city; other_city is the stay
        city of the TRIP (from `others`) that contains a matching hit. Counts against PLACE_VERIFY_MAX_NOMINATIM."""
        if (
            not self.settings.place_verify_elsewhere_check
            or q.kind not in ("hotel", "restaurant", "attraction", "any", "area")
            or self.nominatim_calls >= self.nominatim_cap
            or time_left <= 1
        ):
            return False, None, None
        self.nominatim_calls += 1
        try:
            data = await self._nominatim(q.name, 5, True, time_left)
        except _Down:
            return False, None, None
        named = [
            c for c in pm.candidates_from_nominatim(data)
            if pm.best_similarity(q.name, c) >= pm.SIMILARITY_MIN and pm.type_consistent(q.kind, c.tags)
        ]
        if not named:
            return False, None, None

        def inside(c: pm.OsmCandidate, box: pm.BBox, ctr: tuple[float, float]) -> bool:
            return box.contains(c.lat, c.lon) or pm.haversine_km(ctr[0], ctr[1], c.lat, c.lon) <= pm.CITY_RADIUS_KM

        if any(inside(c, bbox, center) for c in named):
            return False, None, None
        self.elsewhere_hits += 1
        for ocity, ocountry in others or []:
            try:
                geo = await self._city(ocity, ocountry, time_left)
            except _Down:
                break
            if geo is None:
                continue
            for c in named:
                if inside(c, geo.bbox(), (geo.lat, geo.lon)):
                    self.other_city_hits += 1
                    return True, ocity, c
        return True, None, None

    async def _find_site(self, name: str, city: str) -> str | None:
        found = await self.web.search_results(f'"{name}" {city}', max_results=6)
        return _filter_site_results(found or [], name, self.official)

    # ---- A10.5: one named lookup (a web-search candidate confirmed by one map lookup)
    async def lookup_named(self, name: str, city: str, country: str, kind: str, time_left: float) -> PlaceResult | None:
        """One Nominatim lookup `name,city` for a place found elsewhere (e.g. a restaurant's own website in a search
        result), matched with the same rules as `verify`. VERIFIED result or None. Never calls `_elsewhere`, never
        fetches a site, never raises; counts against PLACE_VERIFY_MAX_NOMINATIM."""
        clean_name, clean_city = pm.sanitize_name(name), pm.sanitize_name(city)
        if not clean_name or not clean_city or kind not in pm.KINDS or not self.settings.place_verify_enabled:
            return None
        q = PlaceQuery("named", clean_name, clean_city, country.upper(), kind)
        cached = self._cached_result(q)
        if cached is not None:
            return cached
        try:
            geo = await self._city(clean_city, country, time_left)
            if geo is None or self.nominatim_calls >= self.nominatim_cap or time_left <= 1:
                return None
            self.nominatim_calls += 1
            data = await self._nominatim(f"{clean_name},{clean_city}", 3, True, time_left)
        except _Down:
            return None
        hit = pm.match(kind, clean_name, pm.candidates_from_nominatim(data), geo.bbox(), (geo.lat, geo.lon))
        if hit is None:
            return None
        self._store_hit(q, hit)
        return self._verified(q, hit)

    # ------------------------------------------------------------------ main
    def _verified(self, q: PlaceQuery, c: pm.OsmCandidate) -> PlaceResult:
        src = make_source(c.url, f"OpenStreetMap: {c.name}"[:200], self.official)
        link = make_link(c.url, "OpenStreetMap", LinkKind.MAP, self.official)
        if self.trace is not None:
            self.trace.add_url(c.url, "OpenStreetMap")  # type: ignore[attr-defined]
        pv = PlaceVerification(
            status=VerifyStatus.VERIFIED, checked_on=self.today, sources=[s for s in [src] if s], osm_link=link,
            matched_name=pm.sanitize_name(c.name), diet_evidence=pm.diet_evidence_lines(c.tags), lat=c.lat, lon=c.lon,
            osm_class=osm_class_of(c.tags),
        )
        hint = pm.opening_hours_hint(c.tags)
        return PlaceResult(
            q.key, pv, website=pm.website_of(c.tags),
            opening_hours_hint=f"{hint} (per OpenStreetMap, {self.today.isoformat()})" if hint else None,
            tags=c.tags, diet_hits={d: "osm" for d in pm.diet_evidence(c.tags)},
        )

    # ---- A10.4d verified-hit cache (OSM data only, in memory)
    @staticmethod
    def _hit_key(q: PlaceQuery) -> str:
        return f"hit|v1|{pm.fold(q.name)}|{pm.fold(q.city)}|{q.country.upper()}|{q.kind}"

    def _store_hit(self, q: PlaceQuery, c: pm.OsmCandidate) -> None:
        """Only a result found in the query's OWN city is stored (a moved result belongs to another city's key)."""
        if self.cache is None or self.settings.place_verify_hit_cache_ttl <= 0:
            return
        self.cache.put(HIT_CACHE_NS, self._hit_key(q), _CachedHit(
            name=c.name, lat=c.lat, lon=c.lon, osm_type=c.osm_type, osm_id=c.osm_id, tags=dict(c.tags), checked_on=self.today,
        ))

    def _cached_result(self, q: PlaceQuery) -> PlaceResult | None:
        if self.cache is None or self.settings.place_verify_hit_cache_ttl <= 0:
            return None
        hit = self.cache.get(HIT_CACHE_NS, self._hit_key(q))
        if not isinstance(hit, _CachedHit):
            return None
        res = self._verified(q, hit.candidate())
        res.verification = res.verification.model_copy(update={"checked_on": hit.checked_on})
        return res

    def _resolve_cached(self, group: list[PlaceQuery], results: dict[str, PlaceResult]) -> list[PlaceQuery]:
        rest: list[PlaceQuery] = []
        for q in group:
            cached = self._cached_result(q)
            if cached is None:
                rest.append(q)
            else:
                results[q.key] = cached
        return rest

    def _unchecked(self, q: PlaceQuery) -> PlaceResult:
        return PlaceResult(q.key, PlaceVerification(status=VerifyStatus.UNCHECKED))

    async def verify(
        self, queries: list[PlaceQuery], other_cities: list[tuple[str, str]] | None = None
    ) -> dict[str, PlaceResult]:
        """Verify at most PLACE_VERIFY_MAX_PLACES places inside PLACE_VERIFY_DEADLINE_S. Never raises."""
        started = self.clock()
        deadline = started + self.settings.place_verify_deadline_s
        self._others = [
            (c, k.upper()) for c, k in ((pm.sanitize_name(c0) or "", k0) for c0, k0 in (other_cities or [])) if c and k
        ]
        todo: list[PlaceQuery] = []
        for q in queries:
            name = pm.sanitize_name(q.name)
            city = pm.sanitize_name(q.city)
            if name and city and q.kind in pm.KINDS:
                todo.append(PlaceQuery(q.key, name, city, q.country.upper(), q.kind))
        todo = todo[: self.settings.place_verify_max_places]
        results: dict[str, PlaceResult] = {}
        if not todo or not self.settings.place_verify_enabled:
            return results
        by_city: dict[tuple[str, str], list[PlaceQuery]] = {}
        for q in todo:
            by_city.setdefault((q.city, q.country), []).append(q)
        down = False
        try:
            async with asyncio.timeout(self.settings.place_verify_deadline_s):
                remaining = len(todo)
                for (city, country), group in by_city.items():
                    if down:
                        break
                    # A10.4b: each city group gets its share of the time left (a group that ends early leaves the rest on)
                    now = self.clock()
                    city_deadline = min(deadline, now + (deadline - now) * len(group) / max(1, remaining))
                    # the same share of the Nominatim cap, so the first city cannot use every lookup (elsewhere checks count)
                    left_calls = max(0, self.settings.place_verify_max_nominatim - self.nominatim_calls)
                    self._nom_cap = self.nominatim_calls + -(-left_calls * len(group) // max(1, remaining))
                    remaining -= len(group)
                    try:
                        await self._verify_city(city, country, group, results, city_deadline)
                    except _Down:
                        down = True
                    finally:
                        self._nom_cap = None
        except TimeoutError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.info("place_verify failed reason=%s", type(exc).__name__)
        for q in todo:
            results.setdefault(q.key, self._unchecked(q))
        counts = {s: sum(1 for r in results.values() if r.verification.status is s) for s in VerifyStatus}
        logger.info(
            "place_verify places=%d verified=%d not_found=%d unchecked=%d requests=%d nominatim_single=%d site_fetches=%d "
            "site_not_in_city=%d elsewhere=%d other_city_hits=%d retries=%d overpass_down=%d ms=%d",
            len(todo), counts[VerifyStatus.VERIFIED], counts[VerifyStatus.NOT_FOUND], counts[VerifyStatus.UNCHECKED],
            self.requests, self.nominatim_calls, self.site_fetches, self.site_not_in_city, self.elsewhere_hits, self.other_city_hits,
            self.retries, int(self.overpass_down), int((self.clock() - started) * 1000),
        )
        return results

    async def _verify_city(
        self, city: str, country: str, group: list[PlaceQuery], results: dict[str, PlaceResult], deadline: float
    ) -> None:
        geo = await self._city(city, country, deadline - self.clock())
        if geo is None:
            return  # city not found: UNCHECKED (nothing could be looked up)
        bbox, center = geo.bbox(), (geo.lat, geo.lon)
        group = self._resolve_cached(group, results)
        cands: list[pm.OsmCandidate] = []
        for i in range(0, len(group), pm.OVERPASS_MAX_NAMES):
            try:
                cands.extend(await self._overpass([q.name for q in group[i : i + pm.OVERPASS_MAX_NAMES]], geo, deadline - self.clock()))
            except _Down:
                # Overpass is a bulk shortcut only: when the public server is busy, fall back to one Nominatim lookup per place
                break
        misses: list[PlaceQuery] = []
        for q in group:
            hit = pm.match(q.kind, q.name, cands, bbox, center)
            if hit is not None:
                results[q.key] = self._verified(q, hit)
                self._store_hit(q, hit)
            else:
                misses.append(q)
        for q in misses:
            if self.clock() >= deadline:
                return
            ran_all = False
            hit = None
            if self.nominatim_calls < self.nominatim_cap:
                self.nominatim_calls += 1
                data = await self._nominatim(f"{q.name},{city}", 3, True, deadline - self.clock())
                hit = pm.match(q.kind, q.name, pm.candidates_from_nominatim(data), bbox, center)
                ran_all = True
            if hit is not None:
                results[q.key] = self._verified(q, hit)
                self._store_hit(q, hit)
                continue
            # second source: the place's own website (found by search; aggregators and review sites excluded)
            site_ok = False
            city_ok = False
            site_url: str | None = None
            diets: dict[str, str] = {}
            try:
                if self.site_fetches < self.settings.place_verify_max_site_fetches:
                    site_url = await self._find_site(q.name, city)
                    if site_url:
                        site_ok, diets, final, city_ok = await self._site_check(
                            site_url, q.name, deadline - self.clock(), _city_terms(city, country)
                        )
                        site_url = final or site_url
            except Exception as exc:  # noqa: BLE001 - the website is optional
                logger.info("place_verify site failed reason=%s", type(exc).__name__)
            if site_ok and site_url and not city_ok:
                # A8.5: a page that never names the stay city does not verify a place in that city (a Vienna hotel's
                # site must not pass for a Berlin stay)
                site_ok = False
                self.site_not_in_city += 1
            if site_ok and site_url:
                src = make_source(site_url, f"Website of {q.name}"[:200], self.official)
                if self.trace is not None:
                    self.trace.add_url(site_url, q.name)  # type: ignore[attr-defined]
                pv = PlaceVerification(
                    status=VerifyStatus.VERIFIED, checked_on=self.today, sources=[s for s in [src] if s], matched_name=q.name,
                    diet_evidence=[f"Website mentions '{w}' ({self.today.isoformat()})" for w in diets.values()][:4],
                )
                results[q.key] = PlaceResult(q.key, pv, website=site_url, diet_hits={d: "site" for d in diets})
            elif ran_all:  # Overpass is a bulk shortcut only: a miss whose Nominatim lookup ran is NOT_FOUND
                others = [(c, k) for c, k in self._others if pm.fold(c) != pm.fold(city)]
                if q.kind in ("hotel", "restaurant") or others:
                    elsewhere, other_city, other_hit = await self._elsewhere(q, bbox, center, deadline - self.clock(), others)
                else:  # A10.4c: for itinerary kinds the flag only matters with another stay city: no request
                    elsewhere, other_city, other_hit = False, None, None
                if other_city and other_hit is not None:
                    ocountry = next((k for c, k in others if c == other_city), country)
                    moved = self._verified(PlaceQuery(q.key, q.name, other_city, ocountry, q.kind), other_hit)
                    moved.elsewhere, moved.other_city = True, other_city
                    results[q.key] = moved
                else:
                    results[q.key] = PlaceResult(
                        q.key, PlaceVerification(status=VerifyStatus.NOT_FOUND, checked_on=self.today), elsewhere=elsewhere
                    )
            # else: the Nominatim cap was reached before this place was looked up, so "not all lookups ran": UNCHECKED


class _SiteState(HostState):
    """Breaker + pacer for own-website fetches: a fresh breaker, 2 s per site host, the clock of the OSM pacers."""

    def __init__(self, st: OsmState) -> None:
        super().__init__(CircuitBreaker(BREAKER_TTL_S), HostPacer(2.0, st.overpass._clock, st.overpass._sleep))


def hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


