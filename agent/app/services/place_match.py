"""Pure helpers for place verification (A6.5): name sanitising, similarity, geometry, type consistency,
OSM diet tags and the Overpass query builder. No I/O, no logging, no traveller data.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from urllib.parse import quote

NAME_MAX = 80
SIMILARITY_MIN = 0.85
CITY_RADIUS_KM = 3.0
OVERPASS_MAX_NAMES = 12
OVERPASS_URL_MAX_CHARS = 6000
NAME_KEYS = ("name", "name:en", "int_name", "alt_name", "old_name", "official_name", "short_name")
MAX_VARIANTS = 8
# A9.2g: generic district names are not places to look up
GENERIC_AREA_NAMES = frozenset({
    "old town", "old city", "city centre", "city center", "town centre", "centre", "center", "downtown",
    "historic centre", "historic center", "altstadt", "innenstadt",
})

_NAME_OK = re.compile(r"[^\w .,'&()-]", re.UNICODE)
_WS = re.compile(r"\s+")
_STOP = frozenset({"the", "a", "an", "le", "la", "les", "el", "los", "las", "il", "der", "die", "das", "de", "du", "of", "and", "et", "y", "und"})
_GENERIC = frozenset({"restaurant", "cafe", "café", "bar", "hotel", "museum", "musee", "musée", "bistro", "trattoria", "pub"})

KINDS = ("restaurant", "hotel", "attraction", "area", "any")


def sanitize_name(name: str | None) -> str | None:
    """Plain letters, digits and `.,'&()-` only, at most 80 chars. None if nothing usable is left."""
    if not name:
        return None
    cleaned = _WS.sub(" ", _NAME_OK.sub(" ", name)).strip()[:NAME_MAX].strip()
    return cleaned if len(cleaned) >= 2 else None


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text)
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = t.casefold().replace("&", " and ")
    t = re.sub(r"[^\w\s]", " ", t)
    return _WS.sub(" ", t).strip()


def _tokens(text: str) -> list[str]:
    return [t for t in fold(text).split() if t not in _STOP]


_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def translit(text: str) -> str:
    """German umlaut transliteration (ä to ae, ß to ss) before folding, so Muenchen and München agree."""
    return fold(text.translate(_TRANSLIT))


def _score(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    fa, fb = " ".join(ta), " ".join(tb)
    if fa == fb or sorted(ta) == sorted(tb):
        return 1.0
    score = SequenceMatcher(None, fa, fb).ratio()
    sa, sb = set(ta), set(tb)
    short, long_ = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    distinctive = {t for t in short if t not in _GENERIC}
    if short <= long_ and distinctive and (len(short) >= 2 or max(len(t) for t in distinctive) >= 5):
        score = max(score, 0.9)
    sorted_ratio = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return max(score, sorted_ratio)


def name_similarity(a: str, b: str) -> float:
    """Token-set aware similarity in 0..1 with diacritics folded; the umlaut-transliterated score counts too."""
    plain = _score(a, b)
    if plain >= 1.0:
        return plain
    return max(plain, _score(translit(a), translit(b)))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


@dataclass(frozen=True)
class BBox:
    south: float
    west: float
    north: float
    east: float

    def contains(self, lat: float, lon: float) -> bool:
        return self.south <= lat <= self.north and self.west <= lon <= self.east

    @property
    def center(self) -> tuple[float, float]:
        return ((self.south + self.north) / 2, (self.west + self.east) / 2)

    def overpass(self) -> str:
        return f"{self.south:.5f},{self.west:.5f},{self.north:.5f},{self.east:.5f}"


def parse_bbox(raw: object) -> BBox | None:
    """Nominatim boundingbox: [south, north, west, east] as strings. A degenerate or oversized box is rejected."""
    if not isinstance(raw, list) or len(raw) != 4:
        return None
    try:
        s, n, w, e = (float(x) for x in raw)
    except (TypeError, ValueError):
        return None
    if not (-90 <= s < n <= 90 and -180 <= w < e <= 180):
        return None
    if (n - s) > 1.5 or (e - w) > 2.5:  # a country-sized box would make the Overpass query heavy
        return None
    return BBox(s, w, n, e)


@dataclass(frozen=True)
class OsmCandidate:
    name: str
    lat: float
    lon: float
    tags: dict[str, str] = field(default_factory=dict)
    osm_type: str = "node"
    osm_id: int = 0

    @property
    def url(self) -> str:
        t = self.osm_type if self.osm_type in ("node", "way", "relation") else "node"
        return f"https://www.openstreetmap.org/{t}/{self.osm_id}"


_RESTAURANT = {"restaurant", "cafe", "fast_food", "bar", "pub", "food_court", "ice_cream", "biergarten"}
_HOTEL_TOURISM = {"hotel", "guest_house", "hostel", "apartment", "motel", "chalet", "resort"}
_ATTRACTION_TOURISM = {"attraction", "museum", "gallery", "viewpoint", "zoo", "theme_park", "aquarium", "artwork"}
_ATTRACTION_AMENITY = {"place_of_worship", "theatre", "arts_centre", "library", "marketplace", "townhall", "fountain"}
_AREA_PLACE = {"suburb", "neighbourhood", "quarter", "city_block", "borough", "district", "village", "town", "hamlet", "locality"}


def type_consistent(kind: str, tags: dict[str, str]) -> bool:
    amenity, tourism = tags.get("amenity", ""), tags.get("tourism", "")
    if kind == "restaurant":
        return amenity in _RESTAURANT
    if kind == "hotel":
        return tourism in _HOTEL_TOURISM
    if kind == "attraction":
        return bool(
            tourism in _ATTRACTION_TOURISM or tags.get("historic") or tags.get("leisure") or tags.get("natural")
            or amenity in _ATTRACTION_AMENITY or tags.get("building") in {"cathedral", "church", "mosque", "synagogue", "temple"}
            or tags.get("man_made") in {"tower", "lighthouse", "bridge"} or tags.get("waterway") or tags.get("shop") == "mall"
            or tags.get("place") == "square" or tags.get("highway") == "pedestrian" or tags.get("barrier") == "city_gate"
            or tags.get("boundary") == "protected_area"
        )
    if kind == "area":
        return (
            tags.get("place", "") in _AREA_PLACE or tags.get("place") == "square"
            or tags.get("highway") == "pedestrian"  # A12.4b: a pedestrian zone or square drawn as a way (Marienplatz)
            or tags.get("boundary") in {"administrative", "neighbourhood"}
        )
    if kind == "any":  # itinerary stops: a sight, a restaurant, a hotel or an area all count
        return any(type_consistent(k, tags) for k in ("restaurant", "hotel", "attraction", "area"))
    return False


def name_variants(c: OsmCandidate) -> list[str]:
    """The names an OSM object goes by: `name`, then name:en, int_name, alt_name, old_name, official_name and
    short_name (alt_name and old_name split on `;`), sanitised, de-duplicated by fold, at most 8."""
    raw: list[str] = [c.name]
    for key in NAME_KEYS:
        v = c.tags.get(key)
        if not v:
            continue
        raw.extend(v.split(";") if key in ("alt_name", "old_name") else [v])
    out: list[str] = []
    seen: set[str] = set()
    for r in raw:
        n = sanitize_name(r)
        if n and fold(n) not in seen:
            seen.add(fold(n))
            out.append(n)
    return out[:MAX_VARIANTS]


def best_similarity(name: str, c: OsmCandidate) -> float:
    return max((name_similarity(name, v) for v in name_variants(c)), default=0.0)


def match(
    kind: str,
    name: str,
    candidates: list[OsmCandidate],
    bbox: BBox | None,
    center: tuple[float, float] | None = None,
) -> OsmCandidate | None:
    """Best candidate with similarity >= 0.85, inside the city bbox (or <= 3 km from its centre) and of a
    consistent type. Ties go to the higher similarity, then to the nearest to the centre. Deterministic."""
    best: tuple[float, float, int, OsmCandidate] | None = None
    ctr = center or (bbox.center if bbox else None)
    for i, c in enumerate(candidates):
        sim = best_similarity(name, c)
        if sim < SIMILARITY_MIN or not type_consistent(kind, c.tags):
            continue
        inside = bbox.contains(c.lat, c.lon) if bbox is not None else False
        near = ctr is not None and haversine_km(ctr[0], ctr[1], c.lat, c.lon) <= CITY_RADIUS_KM
        if not (inside or near):
            continue
        dist = haversine_km(ctr[0], ctr[1], c.lat, c.lon) if ctr else 0.0
        key = (-sim, dist, i, c)
        if best is None or key[:3] < best[:3]:
            best = key
    return best[3] if best else None


_DIET_KEYS = {
    "vegetarian": "diet:vegetarian", "vegan": "diet:vegan", "halal": "diet:halal", "kosher": "diet:kosher",
    "gluten_free": "diet:gluten_free",
}


def diet_evidence(tags: dict[str, str]) -> dict[str, str]:
    """Diet tag -> OSM value (`yes` or `only`). Keys: vegetarian, vegan, halal, kosher, gluten_free."""
    out: dict[str, str] = {}
    for diet, key in _DIET_KEYS.items():
        v = tags.get(key, "").strip().lower()
        if v in ("yes", "only"):
            out[diet] = v
    return out


def diet_evidence_lines(tags: dict[str, str]) -> list[str]:
    return [f"OSM: {_DIET_KEYS[d]}={v}" for d, v in diet_evidence(tags).items()][:4]


def website_of(tags: dict[str, str]) -> str | None:
    for key in ("website", "contact:website", "url"):
        v = tags.get(key, "").strip()
        if v:
            if "://" not in v:
                v = "https://" + v
            return v[:500]
    return None


def opening_hours_hint(tags: dict[str, str]) -> str | None:
    v = _WS.sub(" ", tags.get("opening_hours", "")).strip()
    return v[:120] if v else None


_OVERPASS_META = re.compile(r"([\\.^$|?*+()\[\]{}])")


def overpass_regex_escape(name: str) -> str:
    return _OVERPASS_META.sub(r"\\\1", name).replace('"', "")


_DIACRITIC_GROUPS = {
    "a": "à|á|â|ã|ä|å", "e": "è|é|ê|ë", "i": "ì|í|î|ï", "o": "ò|ó|ô|õ|ö", "u": "ù|ú|û|ü", "c": "ç", "n": "ñ", "y": "ý|ÿ",
}
_DIGRAPHS = {"ae": "ä", "oe": "ö", "ue": "ü"}


def _ql(piece: str) -> str:
    """Escape one regex piece for an Overpass QL string literal (regex escape, then the QL level)."""
    return overpass_regex_escape(piece).replace("\\", "\\\\")


def overpass_diacritic_regex(name: str) -> str:
    """Diacritic-insensitive regex for one sanitised name, built from ALTERNATION groups only (multi-byte UTF-8 inside
    a bracket class is unsafe in Overpass regex). a becomes (a|à|á|...), ue becomes (ue|ü), ss becomes (ss|ß)."""
    low = name.lower()
    out: list[str] = []
    i = 0
    while i < len(low):
        pair = low[i : i + 2]
        ch = low[i]
        if pair in _DIGRAPHS:
            out.append(f"({pair}|{_DIGRAPHS[pair]}|{_DIGRAPHS[pair].upper()})")
            i += 2
            continue
        if pair == "ss" or ch == "ß":
            out.append("(ss|ß)")
            i += 2 if pair == "ss" else 1
            continue
        base = unicodedata.normalize("NFKD", ch)[0] if ch.isalpha() else ch
        if base in _DIACRITIC_GROUPS and base.isascii():
            variants = _DIACRITIC_GROUPS[base]
            out.append("(" + "|".join([base, *variants.split("|"), *(v.upper() for v in variants.split("|"))]) + ")")
        else:
            out.append(_ql(ch))
        i += 1
    return "".join(out)


def _query(uniq: list[str], bbox: BBox, timeout_s: int, diacritics: bool) -> str:
    plain = "|".join(_ql(n) for n in uniq)
    a = "|".join(overpass_diacritic_regex(n) for n in uniq) if diacritics else plain
    bb = bbox.overpass()
    return (
        f'[out:json][timeout:{timeout_s}];(nwr["name"~"^({a})$",i]({bb});nwr["name:en"~"^({plain})$",i]({bb});'
        f'nwr["alt_name"~"^({plain})$",i]({bb}););out tags center 50;'
    )


def build_overpass_queries(names: list[str], bbox: BBox, timeout_s: int = 20) -> list[str]:
    """A9.2f: a union over name, name:en and alt_name for at most 12 sanitised names per query; a chunk is halved until
    the URL-encoded query is at most 6,000 characters. Empty list when no usable name is left."""
    safe = [sanitize_name(n) for n in names]
    uniq = list(dict.fromkeys(n for n in safe if n))
    chunks = [uniq[i : i + OVERPASS_MAX_NAMES] for i in range(0, len(uniq), OVERPASS_MAX_NAMES)]
    out: list[str] = []
    while chunks:
        chunk = chunks.pop(0)
        q = _query(chunk, bbox, timeout_s, True)
        if len(quote(q, safe="")) <= OVERPASS_URL_MAX_CHARS:
            out.append(q)
        elif len(chunk) > 1:
            half = len(chunk) // 2
            chunks = [chunk[:half], chunk[half:], *chunks]
        else:
            plain = _query(chunk, bbox, timeout_s, False)  # a single very long name: no diacritic groups
            if len(quote(plain, safe="")) <= OVERPASS_URL_MAX_CHARS:
                out.append(plain)
    return out


def build_overpass_query(names: list[str], bbox: BBox, timeout_s: int = 20) -> str | None:
    """The first query of `build_overpass_queries` (kept for single-chunk callers)."""
    qs = build_overpass_queries(names, bbox, timeout_s)
    return qs[0] if qs else None


def candidates_from_overpass(payload: object) -> list[OsmCandidate]:
    out: list[OsmCandidate] = []
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        return out
    for el in elements[:200]:
        if not isinstance(el, dict) or not isinstance(el.get("tags"), dict):
            continue
        tags = {str(k): str(v) for k, v in el["tags"].items()}
        name = tags.get("name")
        lat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
        lon = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
        if not name or not isinstance(lat, int | float) or not isinstance(lon, int | float):
            continue
        out.append(OsmCandidate(name, float(lat), float(lon), tags, str(el.get("type", "node")), int(el.get("id", 0) or 0)))
    return out


def candidates_from_nominatim(payload: object) -> list[OsmCandidate]:
    out: list[OsmCandidate] = []
    if not isinstance(payload, list):
        return out
    for el in payload[:10]:
        if not isinstance(el, dict):
            continue
        try:
            lat, lon = float(el["lat"]), float(el["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        tags: dict[str, str] = {}
        extra = el.get("extratags")
        if isinstance(extra, dict):
            tags.update({str(k): str(v) for k, v in extra.items() if v is not None})
        cls, typ = str(el.get("category") or el.get("class") or ""), str(el.get("type") or "")
        if cls and typ:
            tags.setdefault(cls, typ)
        if cls == "place":
            tags.setdefault("place", typ)
        nd = el.get("namedetails")
        if isinstance(nd, dict):
            for k in NAME_KEYS:
                v = nd.get(k)
                if isinstance(v, str) and v.strip():
                    tags.setdefault(k, v.strip())
        name = str(el.get("name") or "")
        if not name:
            dn = str(el.get("display_name") or "")
            name = dn.split(",")[0].strip()
        if not name:
            continue
        try:
            oid = int(el.get("osm_id", 0) or 0)
        except (TypeError, ValueError):
            oid = 0
        out.append(OsmCandidate(name, lat, lon, tags, str(el.get("osm_type", "node")), oid))
    return out
