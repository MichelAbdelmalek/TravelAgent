"""Per-country wording and plug facts (A8.10). Pure: no network, no LLM.

`data/country_facts.yaml` is pinned in `data/CHECKSUMS` and verified at first load. A mismatch or a malformed file makes
every lookup return None (fail closed): the callers then use generic wording and never a guessed value.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import yaml

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_FILE = "country_facts.yaml"
_PLUG_RE = re.compile(r"^[A-O]$")


class CountryFactsError(RuntimeError):
    pass


@dataclass(frozen=True)
class Price:
    amount: Decimal
    currency: str


@dataclass(frozen=True)
class TransitPassRow:
    name: str
    price: Price
    valid_from: dt.date | None
    previous_price: Price | None
    period: str
    coverage: str
    source: str
    last_checked: dt.date
    subscription_note: str | None = None


@dataclass(frozen=True)
class EmergencyRow:
    service: str
    number: str
    source: str
    last_checked: dt.date


@dataclass(frozen=True)
class BorderNote:
    text: str
    source: str
    last_checked: dt.date


@dataclass(frozen=True)
class CountryFacts:
    iso2: str
    demonym: str | None
    languages: tuple[str, ...]
    plug_types: tuple[str, ...]
    city_aliases: dict[str, str]
    transit_pass: TransitPassRow | None = None
    emergency_numbers: tuple[EmergencyRow, ...] = ()
    border_note: BorderNote | None = None
    nearest_airports: dict[str, tuple[str, ...]] = field(default_factory=dict)  # folded city -> airport codes (A14.3)


_AMOUNT_RE = re.compile(r"^\d{1,4}\.\d{2}$")
_PASS_HOSTS = ("bahn.de",)  # hosts the curator lists for transit-pass rows (operator pages)


def _https_host(url: object) -> str:
    from urllib.parse import urlsplit

    u = urlsplit(str(url or ""))
    if u.scheme != "https" or not u.hostname:
        raise CountryFactsError("row source must be an https URL")
    return u.hostname.lower()


def _date(value: object, what: str) -> dt.date:
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise CountryFactsError(f"bad {what}") from exc


def _price(v: object) -> Price:
    if not isinstance(v, dict):
        raise CountryFactsError("bad price")
    amount, cur = str(v.get("amount", "")), str(v.get("currency", ""))
    if not _AMOUNT_RE.match(amount) or not re.fullmatch(r"[A-Z]{3}", cur):
        raise CountryFactsError("bad price")
    return Price(Decimal(amount), cur)


def _official_source(url: object) -> str:
    from app.models.common import Trust
    from app.services.link_policy import classify

    _https_host(url)
    if classify(str(url)) is not Trust.GOVERNMENT:
        raise CountryFactsError("row source must be an official host")
    return str(url)


def _transit_pass(v: object) -> TransitPassRow | None:
    if v is None:
        return None
    if not isinstance(v, dict):
        raise CountryFactsError("bad transit pass")
    host = _https_host(v.get("source"))
    if not any(host == h or host.endswith("." + h) for h in _PASS_HOSTS):
        raise CountryFactsError("transit pass source host not listed")
    name, cov = str(v.get("name") or "").strip(), str(v.get("coverage") or "").strip()
    if not name or not cov or len(name) > 60 or len(cov) > 240:
        raise CountryFactsError("bad transit pass text")
    period = str(v.get("period") or "")
    if period != "CALENDAR_MONTH":
        raise CountryFactsError("bad transit pass period")
    valid_from = _date(v["valid_from"], "valid_from") if v.get("valid_from") else None
    prev = _price(v["previous_price"]) if v.get("previous_price") else None
    note = str(v["subscription_note"]).strip()[:200] if v.get("subscription_note") else None
    return TransitPassRow(name, _price(v.get("price")), valid_from, prev, period, cov, str(v["source"]),
                          _date(v.get("last_checked"), "last_checked"), note)


def _emergency(v: object) -> tuple[EmergencyRow, ...]:
    out = []
    for row in v or []:  # type: ignore[attr-defined]
        if not isinstance(row, dict) or not row.get("source") or not row.get("last_checked"):
            raise CountryFactsError("emergency row needs source and last_checked")
        number = str(row.get("number") or "")
        service = str(row.get("service") or "").strip()
        if not re.fullmatch(r"[0-9+ ]{2,16}", number) or not service or len(service) > 40:
            raise CountryFactsError("bad emergency row")
        out.append(EmergencyRow(service, number, _official_source(row["source"]), _date(row["last_checked"], "last_checked")))
    return tuple(out)


def _border(v: object) -> BorderNote | None:
    if v is None:
        return None
    if not isinstance(v, dict) or not v.get("source") or not v.get("last_checked"):
        raise CountryFactsError("border note needs source and last_checked")
    text = str(v.get("text") or "").strip()
    if not text or len(text) > 200:
        raise CountryFactsError("bad border note text")
    return BorderNote(text, _official_source(v["source"]), _date(v["last_checked"], "last_checked"))


def _nearest_airports(iso: str, v: object) -> dict[str, tuple[str, ...]]:
    """A14.3: validated map folded city -> up to 3 airport codes (each in airports.csv and in the same country)."""
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise CountryFactsError("bad nearest_airports")
    from app.services import flight_data

    out: dict[str, tuple[str, ...]] = {}
    for city, codes in v.items():
        if not isinstance(codes, list) or not 1 <= len(codes) <= 3 or not str(city).strip():
            raise CountryFactsError("bad nearest_airports row")
        clean = tuple(str(c) for c in codes)
        for c in clean:
            if not re.fullmatch(r"[A-Z]{3}", c):
                raise CountryFactsError("bad airport code")
            ap = flight_data.get_airport(c)
            if ap is None or ap.country.upper() != iso:
                raise CountryFactsError("nearest airport not in airports.csv or in another country")
        out[_fold(str(city))] = clean
    return out


def _verify(base: Path) -> bytes:
    try:
        pinned = None
        for line in (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#") and parts[1].lstrip("*") == _FILE:
                pinned = parts[0].lower()
        raw = (base / _FILE).read_bytes()
    except OSError as exc:
        raise CountryFactsError("country facts unreadable") from exc
    if not pinned or hashlib.sha256(raw).hexdigest() != pinned:
        raise CountryFactsError("country facts checksum missing or mismatched")
    return raw


@lru_cache
def _load(data_dir: str | None = None) -> dict[str, CountryFacts]:
    base = Path(data_dir) if data_dir else _DATA_DIR
    try:
        doc = yaml.safe_load(_verify(base))
        out: dict[str, CountryFacts] = {}
        for k, v in doc["countries"].items():
            iso = str(k).upper()
            plugs = tuple(str(p).upper() for p in v.get("plug_types") or [])
            if not all(_PLUG_RE.match(p) for p in plugs):
                raise CountryFactsError("bad plug type")
            langs = tuple(str(x).lower() for x in v.get("languages") or [])
            if not all(re.fullmatch(r"[a-z]{2}", x) for x in langs):
                raise CountryFactsError("bad language code")
            demonym = v.get("demonym")
            if demonym is not None and not re.fullmatch(r"[A-Za-z][A-Za-z -]{1,29}", str(demonym)):
                raise CountryFactsError("bad demonym")
            aliases = {str(a): str(b) for a, b in (v.get("city_aliases") or {}).items()}
            out[iso] = CountryFacts(
                iso, str(demonym) if demonym else None, langs, plugs, aliases,
                _transit_pass(v.get("transit_pass")), _emergency(v.get("emergency_numbers")), _border(v.get("border_note")),
                _nearest_airports(iso, v.get("nearest_airports")),
            )
        # optional SCHENGEN group rows apply to members that have no row of their own
        grp = (doc.get("groups") or {}).get("SCHENGEN")
        if grp:
            g_em, g_bn = _emergency(grp.get("emergency_numbers")), _border(grp.get("border_note"))
            for m in grp.get("members") or []:
                iso = str(m).upper()
                f = out.get(iso)
                if f is None:
                    continue
                out[iso] = CountryFacts(
                    f.iso2, f.demonym, f.languages, f.plug_types, f.city_aliases, f.transit_pass,
                    f.emergency_numbers or g_em, f.border_note or g_bn, f.nearest_airports,
                )
    except CountryFactsError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError, yaml.YAMLError) as exc:
        raise CountryFactsError("country facts malformed") from exc
    return out


def get(iso2: str | None, data_dir: Path | None = None) -> CountryFacts | None:
    if not iso2:
        return None
    try:
        return _load(str(data_dir) if data_dir else None).get(iso2.strip().upper())
    except CountryFactsError:
        return None


def demonym(iso2: str | None, data_dir: Path | None = None) -> str | None:
    f = get(iso2, data_dir)
    return f.demonym if f else None


def phrase_language(iso2: str | None, data_dir: Path | None = None) -> str | None:
    f = get(iso2, data_dir)
    return f.languages[0] if f and f.languages else None


def adapter_needed(home: str | None, dest: str | None, data_dir: Path | None = None) -> bool | None:
    """True when the destination uses a plug type the home country does not. None when either row is missing."""
    h, d = get(home, data_dir), get(dest, data_dir)
    if h is None or d is None or not h.plug_types or not d.plug_types:
        return None
    return not set(d.plug_types) <= set(h.plug_types)


def transit_pass(iso2: str | None, on: dt.date, data_dir: Path | None = None) -> TransitPassRow | None:
    """The pass row of a country; `price_on` picks the price valid on a date."""
    f = get(iso2, data_dir)
    return f.transit_pass if f else None


def pass_price_on(row: TransitPassRow, on: dt.date) -> Price:
    """The price whose valid_from <= on, else the previous price (when the row has one)."""
    if row.valid_from is None or on >= row.valid_from or row.previous_price is None:
        return row.price
    return row.previous_price


def emergency_numbers(iso2: str | None, data_dir: Path | None = None) -> tuple[EmergencyRow, ...]:
    f = get(iso2, data_dir)
    return f.emergency_numbers if f else ()


def nearest_airports(iso2: str | None, city: str, data_dir: Path | None = None) -> tuple[str, ...]:
    """Airport codes near a stay city that has no airport of its own, nearest first (empty when unknown)."""
    f = get(iso2, data_dir)
    return f.nearest_airports.get(_fold(city), ()) if f else ()


def border_note(iso2: str | None, data_dir: Path | None = None) -> BorderNote | None:
    f = get(iso2, data_dir)
    return f.border_note if f else None


def _fold(text: str) -> str:
    n = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in n if not unicodedata.combining(ch)).casefold().strip()


def city_alias(country: str | None, city: str, data_dir: Path | None = None) -> str | None:
    """The plan's English spelling for a local spelling ('München' -> 'Munich'), else None."""
    f = get(country, data_dir)
    if f is None:
        return None
    want = _fold(city)
    for local, plan in f.city_aliases.items():
        if _fold(local) == want:
            return plan
    return None


def all_aliases() -> dict[str, str]:
    """Folded local spelling -> plan spelling over every country (for matching when the country is not known)."""
    try:
        data = _load(None)
    except CountryFactsError:
        return {}
    return {_fold(a): b for f in data.values() for a, b in f.city_aliases.items()}


def aliases_for(country: str | None, data_dir: Path | None = None) -> list[tuple[str, str]]:
    """(local spelling, plan spelling) pairs of one country; empty when unknown."""
    f = get(country, data_dir)
    return list(f.city_aliases.items()) if f else []
