"""Bundled flight reference data (airports, airlines) and route facts. No network, no runtime deps.

`data/CHECKSUMS` pins the SHA-256 of `airports.csv` and `airlines.yaml`. Both are verified when the
data is first loaded; a mismatch raises `FlightDataError` (fail closed: callers fall back to no facts).
"""

from __future__ import annotations

import csv
import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from app.models.sections import RouteFacts

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_DATA_FILES = ("airports.csv", "airlines.yaml")
EARTH_RADIUS_KM = 6371.0088
CRUISE_SPEED_KMH = 800.0
# Taxi, climb and descent overhead added to every nonstop estimate.
NONSTOP_OVERHEAD_MIN = 30
ROUTE_FACTS_ATTRIBUTION = "Great-circle distance and typical cruise speed; an estimate, not a schedule."


class FlightDataError(RuntimeError):
    pass


@dataclass(frozen=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str
    lat: float
    lon: float
    tz: str


@dataclass(frozen=True)
class Airline:
    code: str
    name: str
    domains: tuple[str, ...]


def verify_checksums(data_dir: Path | None = None) -> None:
    """Raise FlightDataError unless every bundled file matches its pinned SHA-256."""
    base = data_dir or _DATA_DIR
    try:
        lines = (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise FlightDataError("CHECKSUMS file missing") from exc
    pinned: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2:
            raise FlightDataError("malformed CHECKSUMS line")
        pinned[parts[1].lstrip("*")] = parts[0].lower()
    for name in _DATA_FILES:
        want = pinned.get(name)
        if not want:
            raise FlightDataError(f"no pinned checksum for {name}")
        try:
            got = hashlib.sha256((base / name).read_bytes()).hexdigest()
        except OSError as exc:
            raise FlightDataError(f"{name} unreadable") from exc
        if got != want:
            raise FlightDataError(f"checksum mismatch for {name}")


@lru_cache
def load_airports() -> dict[str, Airport]:
    verify_checksums()
    out: dict[str, Airport] = {}
    with (_DATA_DIR / "airports.csv").open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            out[row["iata"]] = Airport(
                iata=row["iata"],
                name=row["name"],
                city=row["city"],
                country=row["country"],
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                tz=row["tz"],
            )
    return out


_HUBS_FILE = "country_hubs.yaml"
_MAX_HUBS = 6


@lru_cache
def _load_hubs() -> dict[str, tuple[str, ...]]:
    """country -> hub IATA codes from the pinned `country_hubs.yaml`. Fail closed: any problem gives {}."""
    try:
        verify_checksums()
        raw = (_DATA_DIR / _HUBS_FILE).read_bytes()
        pinned = ""
        for line in (_DATA_DIR / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#") and parts[1].lstrip("*") == _HUBS_FILE:
                pinned = parts[0].lower()
        if not pinned or hashlib.sha256(raw).hexdigest() != pinned:
            return {}
        doc = yaml.safe_load(raw.decode("utf-8"))
    except (FlightDataError, OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    if not isinstance(doc, dict):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for country, entry in doc.items():
        codes = entry.get("airports") if isinstance(entry, dict) else None
        if isinstance(country, str) and isinstance(codes, list):
            out[country.upper()] = tuple(str(c).upper() for c in codes)
    return out


def country_hubs(country: str | None) -> list[Airport]:
    """Main airports of a country, ordered by traffic, at most 6. Only codes known in airports.csv with the
    same country are returned; unknown country gives []."""
    if not country:
        return []
    cc = country.strip().upper()
    airports = load_airports()
    hubs = [airports[c] for c in _load_hubs().get(cc, ()) if c in airports and airports[c].country == cc]
    return hubs[:_MAX_HUBS]


@lru_cache
def load_airlines() -> dict[str, Airline]:
    verify_checksums()
    raw = yaml.safe_load((_DATA_DIR / "airlines.yaml").read_text(encoding="utf-8"))
    out: dict[str, Airline] = {}
    for a in raw.get("airlines", []):
        out[str(a["code"]).upper()] = Airline(
            code=str(a["code"]).upper(), name=a["name"], domains=tuple(a["domains"])
        )
    return out


def get_airport(iata: str | None) -> Airport | None:
    if not iata:
        return None
    return load_airports().get(iata.strip().upper())


_GENERIC_NAME_RE = re.compile(
    r"(?i)\b(?:airport\s+of|international|airport|aeroport|a\u00e9roport|flughafen)\b"
)


def airport_short_name(iata: str | None) -> str | None:
    """Airport name without the generic words, e.g. 'Berlin Brandenburg Airport' -> 'Berlin Brandenburg'.
    None when the airport is unknown or nothing is left."""
    a = get_airport(iata)
    if a is None:
        return None
    name = _GENERIC_NAME_RE.sub(" ", a.name)
    name = re.sub(r"[^\w\s-]", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" -")
    return name or None


def city_coords(city: str, country: str, iata: str | None = None) -> tuple[float, float] | None:
    """(lat, lon) of a stay city from airports.csv: the given airport, else the first airport of the same folded
    city name and country. None when unknown (never a guess)."""
    a = get_airport(iata)
    if a is not None:
        return a.lat, a.lon
    want = _fold(city)
    for ap in load_airports().values():
        if ap.country.upper() == (country or "").upper() and _fold(ap.city) == want:
            return ap.lat, ap.lon
    return None


def city_airport(city: str, country: str) -> Airport | None:
    """The first airport of airports.csv with the same folded city and country (None when unknown)."""
    want = _fold(city)
    for ap in load_airports().values():
        if ap.country.upper() == (country or "").upper() and _fold(ap.city) == want:
            return ap
    return None


def airport_for_stay(city: str | None, country: str | None) -> Airport | None:
    """The one resolver of a stay city's airport (A14.3): an exact folded city match in airports.csv, else the first
    nearest airport of `country_facts.nearest_airports`. None when neither is known (never a guess)."""
    if not city or not country:
        return None
    ap = city_airport(city.strip(), country)
    if ap is not None:
        return ap
    from app.services import country_facts

    codes = country_facts.nearest_airports(country, city)
    return get_airport(codes[0]) if codes else None


def resolve_origin_airport(city: str | None, country: str | None) -> Airport | None:
    """The airport of the trip's origin city (same rule as a stay city: exact city, else the first nearest airport).
    None when unknown (never a guess). The request has no origin country (the residence country stands in), so a city
    name that airports.csv lists in more than one country is ambiguous and resolves to None."""
    if city:
        want = _fold(city)
        if len({ap.country.upper() for ap in load_airports().values() if _fold(ap.city) == want}) > 1:
            return None
    return airport_for_stay(city, country)


def other_nearby_airports(city: str | None, country: str | None) -> list[Airport]:
    """Further airports listed for a stay city that has none of its own (excludes the one the resolver picks)."""
    if not city or not country or city_airport(city.strip(), country) is not None:
        return []
    from app.services import country_facts

    aps = [get_airport(c) for c in country_facts.nearest_airports(country, city)[1:]]
    return [a for a in aps if a is not None]


def _fold(text: str) -> str:
    n = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in n if not unicodedata.combining(ch)).casefold().strip()


def get_airline(code: str | None) -> Airline | None:
    if not code:
        return None
    return load_airlines().get(code.strip().upper())


def great_circle_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def distance_km(origin_iata: str, dest_iata: str) -> int | None:
    a, b = get_airport(origin_iata), get_airport(dest_iata)
    if a is None or b is None:
        return None
    return round(great_circle_km(a.lat, a.lon, b.lat, b.lon))


def nonstop_estimate_minutes(distance: int | float) -> int:
    """Typical nonstop block time: cruise at 800 km/h plus 30 min overhead, rounded to 5 minutes."""
    raw = distance / CRUISE_SPEED_KMH * 60 + NONSTOP_OVERHEAD_MIN
    return int(round(raw / 5.0)) * 5


def route_facts(origin_iata: str, dest_iata: str) -> RouteFacts:
    """RouteFacts with distance and nonstop estimate. Unknown airports give nulls, never guesses."""
    d = distance_km(origin_iata, dest_iata)
    if d is None:
        return RouteFacts()
    return RouteFacts(
        distance_km=d,
        nonstop_estimate_minutes=nonstop_estimate_minutes(d),
        attribution=ROUTE_FACTS_ATTRIBUTION,
    )
