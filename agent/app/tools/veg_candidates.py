"""Vegetarian-friendly restaurants from web search, confirmed by one map lookup each (A10.5, R4). NO LLM, no new host.

Per distinct stay city: at most two SearXNG queries ("vegetarian restaurant {city}", "vegan restaurant {city}"; city and
diet words only, never traveller data). A search result becomes a candidate only when it is an https page on the
restaurant's OWN site (no aggregator, review site, government or provider host), the title yields a plausible restaurant
name, the title or snippet names the diet, and ONE Nominatim lookup by name inside the stay city's box confirms the
place exists (`PlaceVerifier.lookup_named`). A restaurant need not be fully vegetarian: the row says what the page and
the map say, and that the menu must be checked. No website is fetched in this cycle.

Logs carry counts only (no names, no cities).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from app.config import Settings
from app.models.common import Confidence, LinkKind, Trust
from app.models.sections import PlaceSource, PlaceVerification, Restaurant
from app.services import place_match as pm
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_of,
    is_never_fetch,
    make_link,
    normalize_url,
)
from app.tools import deeplinks as dl
from app.tools.place_verify import PlaceResult, PlaceVerifier
from app.tools.veg_restaurants import _BAD_NAME

logger = logging.getLogger(__name__)


class VegWebReason(StrEnum):
    """A11.8. Internal (no contract field): why the web vegetarian step produced no row. One INFO warning and one log line."""

    NO_TIME = "NO_TIME"
    SEARCH_UNAVAILABLE = "SEARCH_UNAVAILABLE"
    NO_OWN_SITE_RESULTS = "NO_OWN_SITE_RESULTS"
    NO_MAP_MATCH = "NO_MAP_MATCH"
    ALREADY_SHOWN = "ALREADY_SHOWN"
    FAILED = "FAILED"

VEG_SEARCH_RESULTS = 20  # A12.3b: results read from the one SearXNG response (server cap; the LLM tool keeps 10)
_LOCAL_VEG_QUERY = {
    "DE": "vegetarisches Restaurant {city}",
    "AT": "vegetarisches Restaurant {city}",
    "NL": "vegetarisch restaurant {city}",
}
_SEPARATORS = (" | ", " – ", " — ", " - ", " · ", ": ")
_LISTICLE = re.compile(
    r"(?i)\b(best|top\s*\d+|\d+\s+best|guide|list|near me|restaurants in|where to eat"
    r"|besten|beste|die\s+\d+|\d+\s+besten|tipps|tips|empfehlungen|de\s+beste)\b"
)
_GUIDE_LABELS = frozenset({
    "tripadvisor", "yelp", "thefork", "happycow", "opentable", "zomato", "foursquare", "restaurantguru", "quandoo",
    "lieferando", "ubereats", "wolt", "timeout", "lonelyplanet", "michelin", "reddit", "facebook", "instagram", "google",
    "wanderlog", "mapcarta",
})
_SLD = frozenset({"co", "com", "org", "net", "ac", "gov", "edu"})
_DIET_WORDS = (
    "vegetarian", "vegetarisch", "vegetarien", "vegetariano", "vegan", "vegane", "veganes", "plant based", "plant-based",
)


@dataclass(frozen=True)
class WebVegCandidate:
    name: str
    url: str
    evidence_word: str


@dataclass
class WebVegResult:
    by_city: dict[str, list[tuple[WebVegCandidate, PlaceResult]]] = field(default_factory=dict)  # key: casefolded city
    searches: int = 0
    candidates: int = 0
    lookups: int = 0
    verified: int = 0
    skipped: int = 0  # A11.8: candidates the caller already shows
    search_failed: int = 0  # searches that returned None
    deadline_hit: bool = False
    failed: bool = False


def queries_for(city: str, diets: list[str], max_queries: int = 2, country: str = "") -> list[str]:
    """City and diet words only. VEGETARIAN gets the English query plus, in DE, AT and NL, the local-language one
    (A12.3a; elsewhere the vegan one); VEGAN only gets the vegan one ("vegan" is the same word in German and Dutch)."""
    qs: list[str] = []
    if "VEGETARIAN" in diets:
        qs.append(f"vegetarian restaurant {city}")
        local = _LOCAL_VEG_QUERY.get((country or "").upper())
        qs.append(local.format(city=city) if local else f"vegan restaurant {city}")
    elif "VEGAN" in diets:
        qs.append(f"vegan restaurant {city}")
    return qs[:max(0, max_queries)]


def host_label(host: str) -> str:
    """The registrable label of a host: 'www.kopps-berlin.de' -> 'kopps-berlin', 'x.co.uk' -> 'x'."""
    labels = host.lower().removeprefix("www.").split(".")
    if len(labels) >= 3 and labels[-2] in _SLD:
        return labels[-3]
    if len(labels) >= 2:
        return labels[-2]
    return labels[0]


def is_guide_host(host: str) -> bool:
    """A guide, review or social host in any ccTLD (www.tripadvisor.de, guide.michelin.com, happycow.net, reddit.com)."""
    return any(label in _GUIDE_LABELS for label in host.lower().split(".")[:-1])


def _compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", pm.fold(s))


def owns(name: str, host: str) -> bool:
    """The host carries the name: the compact name (3+ characters) or one of its tokens (4+) sits in the host label."""
    c = _compact(host_label(host))
    cn = _compact(name)
    if len(cn) >= 3 and cn in c:
        return True
    return any(len(t) >= 4 and t in c for t in re.findall(r"[a-z0-9]+", pm.fold(name)))


def split_title(title: str) -> list[str]:
    parts = [title]
    for sep in _SEPARATORS:
        parts = [q for p in parts for q in p.split(sep)]
    return [p.strip() for p in parts if p.strip()]


def _acceptable(name: str, city: str) -> bool:
    from app.orchestration import tabs  # local import: tabs imports many tools

    if not 2 <= len(name) <= 60 or _BAD_NAME.search(name) or _LISTICLE.search(name):
        return False
    if tabs.is_generic_name(name, city) or pm.fold(name) == pm.fold(city):
        return False
    return _compact(name) not in _GUIDE_LABELS


def pick_name(title: str, host: str, city: str) -> str | None:
    """A12.3c. The restaurant name from the left segment of a result title, else from the right one when the host
    carries that brand ("Veganes Restaurant Berlin | Kopps" on kopps-berlin.de). A site that is itself the brand on the
    right of someone else's title is a third party."""
    parts = split_title(title)
    if not parts:
        return None
    right = parts[-1] if len(parts) >= 2 and _acceptable(parts[-1], city) and owns(parts[-1], host) else None
    # a left segment that only describes the diet ("Vegetarisches Restaurant München") is not a name when the host's own
    # brand stands on the right (city exonyms are not in the generic word list)
    if right is not None and re.search(r"\b(veg|plant)", pm.fold(parts[0])) and not owns(parts[0], host):
        return right
    left_ok = _acceptable(parts[0], city)
    # a real-looking name on the left with the site itself as the brand on the right: a listing on a third party's site
    if left_ok and len(parts) >= 2 and _compact(parts[-1]) == _compact(host_label(host)) and not owns(parts[0], host):
        return None
    if left_ok:
        return parts[0]
    return right
    if _acceptable(parts[0], city):
        return parts[0]
    return right


def name_from_title(title: str) -> str | None:
    """The part of a result title before the first separator, 2 to 60 characters, never a listicle or a URL."""
    t = title.strip()
    cut = len(t)
    for sep in _SEPARATORS:
        i = t.find(sep)
        if i != -1:
            cut = min(cut, i)
    name = t[:cut].strip()
    if not 2 <= len(name) <= 60 or _BAD_NAME.search(name) or _LISTICLE.search(name):
        return None
    return name


def _evidence_word(text: str) -> str | None:
    folded = f" {pm.fold(text)} "
    for w in _DIET_WORDS:
        if f" {pm.fold(w)} " in folded:
            return w.replace("-", " ") if w == "plant-based" else w
    return None


def candidates_from_results(results: list[dict], city: str, official: OfficialDomains) -> list[WebVegCandidate]:
    """Own-site candidates from one search result list. Pure."""
    from app.tools.place_verify import AGGREGATORS

    out: list[WebVegCandidate] = []
    seen: set[str] = set()
    blocked = AGGREGATORS | official.commercial
    for r in results or []:
        url = normalize_url(str(r.get("url", "")))
        if url is None or not url.startswith("https://") or is_never_fetch(url, official):
            continue
        if classify(url, official) in (Trust.COMMERCIAL, Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
            continue
        host = host_of(url)
        if any(host == a or host.endswith("." + a) for a in blocked) or is_guide_host(host):
            continue
        title = str(r.get("title", ""))
        name = pick_name(title, host, city)
        if name is None:
            continue
        word = _evidence_word(f"{title} {r.get('snippet', '')}")
        key = pm.fold(name)
        if word is None or key in seen:
            continue
        seen.add(key)
        out.append(WebVegCandidate(name=name, url=url, evidence_word=word))
    return out


async def find_web_veg(
    verifier: PlaceVerifier,
    web: object,
    stays: list[tuple[str, str]],
    diets: list[str],
    settings: Settings,
    official: OfficialDomains,
    time_budget_s: float,
    *,
    skip: Callable[[str, str], bool] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> WebVegResult:
    """Per distinct stay city: search, filter, then one named lookup per candidate; only VERIFIED places are kept.
    `skip(city, folded_name)` lets the caller drop names it already shows. Never raises."""
    started = clock()
    deadline = started + max(0.0, time_budget_s)
    res = WebVegResult()
    seen: set[tuple[str, str]] = set()
    try:
        for city, country in stays:
            key = (city.casefold(), country.upper())
            if key in seen:
                continue
            seen.add(key)
            cands: list[WebVegCandidate] = []
            for q in queries_for(city, diets, settings.veg_web_max_queries_per_city, country):
                if clock() >= deadline:
                    res.deadline_hit = True
                    break
                res.searches += 1
                found = await web.search_results(q, max_results=VEG_SEARCH_RESULTS)  # type: ignore[attr-defined]
                if found is None:
                    res.search_failed += 1
                for c in candidates_from_results(found or [], city, official):
                    if all(pm.fold(c.name) != pm.fold(x.name) for x in cands):
                        cands.append(c)
            kept = [c for c in cands if skip is None or not skip(city, pm.fold(c.name))]
            res.skipped += len(cands) - len(kept)
            cands = kept
            cands = cands[: settings.veg_web_max_per_city]
            res.candidates += len(cands)
            rows: list[tuple[WebVegCandidate, PlaceResult]] = []
            for c in cands:
                left = deadline - clock()
                if left <= 1:
                    res.deadline_hit = True
                    break
                res.lookups += 1
                got = await verifier.lookup_named(c.name, city, country, "restaurant", left)
                if got is not None and got.verification.status.value == "VERIFIED":
                    rows.append((c, got))
                    res.verified += 1
            res.by_city[key[0]] = rows
    except Exception as exc:  # noqa: BLE001 - optional enrichment; the dining tab stays as it was
        res.failed = True
        logger.info("veg_web failed reason=%s", type(exc).__name__)
    logger.info(
        "veg_web cities=%d searches=%d candidates=%d lookups=%d verified=%d",
        len(seen), res.searches, res.candidates, res.lookups, res.verified,
    )
    return res


def web_veg_reason(res: WebVegResult) -> VegWebReason | None:
    """A11.8. None when at least one row was verified; else the first matching cause."""
    if res.verified > 0:
        return None
    if res.failed:
        return VegWebReason.FAILED
    if res.searches == 0 or (res.deadline_hit and res.candidates > res.lookups):
        return VegWebReason.NO_TIME
    if res.searches and res.search_failed == res.searches:
        return VegWebReason.SEARCH_UNAVAILABLE
    if res.candidates == 0 and res.skipped > 0:
        return VegWebReason.ALREADY_SHOWN
    if res.candidates == 0:
        return VegWebReason.NO_OWN_SITE_RESULTS
    return VegWebReason.NO_MAP_MATCH


def to_web_restaurants(
    city: str, pairs: list[tuple[WebVegCandidate, PlaceResult]], diets: list[str], official: OfficialDomains,
    urls: list[str], today: date, start: int = 1,
) -> list[Restaurant]:
    """Server-built rows (`ai_generated=False`). The diet evidence is what the map tags and the page title say."""
    out: list[Restaurant] = []
    for i, (c, got) in enumerate(pairs, start=start):
        v = got.verification
        osm_lines = [x for x in v.diet_evidence if x.startswith("OSM: diet:")]
        evidence = [*osm_lines, f"Own website mentions '{c.evidence_word}' (search result, {today.isoformat()})"][:4]
        osm_tagged = any("diet:vegetarian" in x or "diet:vegan" in x for x in osm_lines)
        label = "vegan" if "vegan" in c.evidence_word else "vegetarian"
        site = make_link(c.url, "Website", LinkKind.RESTAURANT, official)
        map_link = make_link(dl.google_maps_search_url(f"{c.name} {city}"), f"Google Maps: {c.name}", LinkKind.MAP, official)
        for ln in (site, map_link, v.osm_link):
            if ln is not None:
                urls.append(ln.url)
        out.append(Restaurant(
            id=f"web_r{i}", name=c.name, city=city, diet_tags=[t for t in diets if t in ("VEGAN", "VEGETARIAN")],
            diet_confidence=Confidence.MEDIUM if osm_tagged else Confidence.LOW, map_link=map_link, website=site,
            source=PlaceSource.WEB_SEARCH, ai_generated=False,
            notes=f"Found on its own website for {label} food and on OpenStreetMap ({today.isoformat()}). Not necessarily "
            "fully vegetarian: check the menu and opening times, and tell staff about allergies.",
            verification=PlaceVerification(
                status=v.status, checked_on=today, sources=list(v.sources), osm_link=v.osm_link, matched_name=v.matched_name,
                diet_evidence=evidence, lat=v.lat, lon=v.lon, osm_class=v.osm_class,
            ),
        ))
    return out
