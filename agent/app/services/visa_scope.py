"""Visa page scope filter (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.11.3c).

``scope_of`` decides whether a page found for a visa search belongs to the trip's country pair. It is a pure
function and it only ever removes results: the allowlist classification in ``link_policy`` stays a precondition
and nothing here grants trust. Only the counts kept/dropped are logged, never the countries.

Detection order (the first rule that applies decides): provider URL patterns (VFS, TLScontact, BLS), embassy
subdomains, then the generic token rule over host labels, path segments and title.
"""

from __future__ import annotations

import gettext
import logging
import re
import unicodedata
from collections.abc import Callable, Iterable
from enum import StrEnum
from functools import lru_cache
from typing import TypeVar
from urllib.parse import urlsplit

import pycountry

from app.services.link_policy import OfficialDomains, host_matches, load_official_domains

logger = logging.getLogger(__name__)

T = TypeVar("T")


class Scope(StrEnum):
    MATCH = "MATCH"
    GENERIC = "GENERIC"
    OTHER_COUNTRY = "OTHER_COUNTRY"


MATCH, GENERIC, OTHER_COUNTRY = Scope.MATCH, Scope.GENERIC, Scope.OTHER_COUNTRY

# ccTLDs that are used as generic domains, not country-bound.
_GENERIC_CCTLDS = frozenset({"io", "co", "me", "tv", "ai", "cc", "fm", "ly", "nu", "to", "ws"})
# ISO3 codes that collide with ordinary URL words; ignored in the generic token rule.
_ISO3_STOP = frozenset({"and", "com", "can", "per", "pan", "mar", "dom", "lie", "set", "net"})
_ISO2_ALIASES = {"uk": "GB"}
_EN_ALIASES = {
    "england": "GB", "great britain": "GB", "britain": "GB", "scotland": "GB", "wales": "GB",
    "uae": "AE", "holland": "NL", "ivory coast": "CI", "burma": "MM", "turkey": "TR", "turkiye": "TR",
    "america": "US", "usa": "US", "south korea": "KR", "north korea": "KP", "russia": "RU",
    "czech republic": "CZ", "swaziland": "SZ", "east timor": "TL", "cape verde": "CV",
}


def _fold(text: str) -> str:
    """Lower-case, accents stripped."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _fold(text)).strip("-")


def _compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(text))


@lru_cache(maxsize=1)
def _tables() -> tuple[dict[str, str], dict[str, str], list[tuple[str, str]]]:
    """(iso3 -> iso2, compact name -> iso2, [(slug name, iso2)] longest first)."""
    try:
        fr = gettext.translation("iso3166-1", pycountry.LOCALES_DIR, languages=["fr"]).gettext
    except (OSError, ValueError):
        fr = None
    iso3: dict[str, str] = {}
    compact: dict[str, str] = {}
    slugs: dict[str, str] = {}

    def add(name: str, iso2: str) -> None:
        s = _slug(name)
        if len(s) >= 4:  # very short names collide with ordinary words
            slugs.setdefault(s, iso2)
            compact.setdefault(s.replace("-", ""), iso2)

    for c in pycountry.countries:
        iso2 = c.alpha_2
        iso3[c.alpha_3.lower()] = iso2
        names = {c.name, getattr(c, "common_name", None) or c.name}
        names |= {n.split(",")[0] for n in list(names)}
        if fr is not None:
            names |= {fr(n) for n in list(names)}
        for n in names:
            add(n, iso2)
    for n, iso2 in _EN_ALIASES.items():
        add(n, iso2)
    ordered = sorted(slugs.items(), key=lambda kv: -len(kv[0]))
    return iso3, compact, ordered


def _iso2_of(code: str) -> str | None:
    code = code.lower()
    if code in _ISO2_ALIASES:
        return _ISO2_ALIASES[code]
    if len(code) == 2 and code.isalpha() and pycountry.countries.get(alpha_2=code.upper()) is not None:
        return code.upper()
    return None


def _names_in(text: str) -> set[str]:
    """ISO2 codes of country names found in ``text`` (longest names first so 'guinea-bissau' wins over 'guinea')."""
    _, _, ordered = _tables()
    work = f"-{_slug(text)}-"
    found: set[str] = set()
    for name, iso2 in ordered:
        pat = f"-{name}-"
        if pat in work:
            found.add(iso2)
            work = work.replace(pat, "-")
    return found


def _tokens(parts: Iterable[str]) -> list[str]:
    out: list[str] = []
    for p in parts:
        out += [t for t in re.split(r"[^a-z0-9]+", _fold(p)) if t]
    return out


def _iso3_to_iso2(tok: str) -> str | None:
    return _tables()[0].get(tok.lower())


def _country_from_name_segment(seg: str) -> str | None:
    return _tables()[1].get(_compact(seg))


# ----------------------------------------------------------------------------- rule 1: providers


def _vfs(host: str, segs: list[str], dest: str, res: str) -> Scope | None:
    if host == "visa.vfsglobal.com":
        if not segs:
            return None
        a = _iso3_to_iso2(segs[0]) if len(segs[0]) == 3 and segs[0].isalpha() else None
        if a is None:
            return None  # not a country path: let the generic rule decide
        if a != res:
            return OTHER_COUNTRY
        for seg in segs[1:3]:
            b = _iso3_to_iso2(seg) if len(seg) == 3 and seg.isalpha() else None
            if b is not None:
                return MATCH if b == dest else OTHER_COUNTRY
        return MATCH
    if host in ("www.vfsglobal.com", "vfsglobal.com") and len(segs) >= 2:
        d, r = _country_from_name_segment(segs[0]), _country_from_name_segment(segs[1])
        if d is None and r is None:
            return None
        if (d is not None and d != dest) or (r is not None and r != res):
            return OTHER_COUNTRY
        return MATCH if d is not None and r is not None else GENERIC
    return None


_TLS_PAIR = re.compile(r"^([a-z]{2})2([a-z]{2})\d*$")


def _tls(host: str, segs: list[str], dest: str, res: str) -> Scope | None:
    label_part = host[: -len("tlscontact.com")].rstrip(".")
    host_cc: str | None = None
    for label in label_part.split("."):
        for tok in label.split("-"):
            if len(tok) == 2 and _iso2_of(tok):
                host_cc = _iso2_of(tok)
    if host_cc is None:
        return None
    if host_cc != dest:
        return OTHER_COUNTRY
    res_cc: str | None = None
    for seg in segs:
        m = _TLS_PAIR.match(seg)
        if m and _iso2_of(m.group(1)) and _iso2_of(m.group(2)):
            if _iso2_of(m.group(2)) != dest:
                return OTHER_COUNTRY
            res_cc = _iso2_of(m.group(1))
            break
    if res_cc is None:
        first = segs[0] if segs else ""
        if first == "visa" and len(segs) > 1:
            first = segs[1]
        if len(first) == 2:
            res_cc = _iso2_of(first)
    if res_cc is None:
        return GENERIC
    return MATCH if res_cc == res else OTHER_COUNTRY


# ----------------------------------------------------------------------------- rule 2: embassy subdomains


def _embassy(host: str, domains: Iterable[str], res: str) -> Scope | None:
    for d in domains:
        base, _, suffix = d.partition(".")
        m = re.fullmatch(rf"(?:www\.)?{re.escape(base)}-([a-z]{{2}})\.{re.escape(suffix)}", host)
        if m:
            cc = _iso2_of(m.group(1))
            return (MATCH if cc == res else OTHER_COUNTRY) if cc else None
        if not host_matches(host, d):
            continue
        if host == d or host == f"www.{d}":
            return GENERIC
        sub = host[: -(len(d) + 1)] if host.endswith("." + d) else None
        if sub is not None and "." not in sub and len(sub) == 2:
            cc = _iso2_of(sub)
            return (MATCH if cc == res else OTHER_COUNTRY) if cc else None
    return None


# ----------------------------------------------------------------------------- rule 3: generic tokens


def _cctld_country(host: str) -> str | None:
    tld = host.rsplit(".", 1)[-1]
    if len(tld) != 2 or tld in _GENERIC_CCTLDS:
        return None
    return _iso2_of(tld)


def _mentions(host: str, segs: list[str], title: str, extra_compact_host: bool = False) -> set[str]:
    found: set[str] = set()
    for tok in _tokens([host, *segs]):
        if len(tok) == 3 and tok not in _ISO3_STOP:
            c = _iso3_to_iso2(tok)
            if c:
                found.add(c)
    found |= _names_in(" ".join([host, *segs, title]))
    cc = _cctld_country(host)
    if cc:
        found.add(cc)
    if extra_compact_host:  # bls<country>visa.com style hosts
        label = _compact(host.split(".")[-2]) if host.count(".") else ""
        for name, iso2 in _tables()[1].items():
            if name in label:
                found.add(iso2)
    return found


def scope_of(
    url: str, title: str, dest_iso2: str, res_iso2: str, *, official: OfficialDomains | None = None
) -> Scope:
    """MATCH, GENERIC or OTHER_COUNTRY for a page found while researching ``res`` -> ``dest`` visa rules."""
    dest, res = dest_iso2.upper(), res_iso2.upper()
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        return GENERIC
    segs = [s for s in parts.path.split("/") if s]
    segs_l = [_fold(s) for s in segs]
    title = title or ""
    official = official or load_official_domains()

    # 1. providers
    result: Scope | None = None
    if host_matches(host, "vfsglobal.com"):
        result = _vfs(host, segs_l, dest, res)
    elif host_matches(host, "tlscontact.com"):
        result = _tls(host, segs_l, dest, res)
    elif host_matches(host, "blsinternational.com") or re.fullmatch(r"(www\.)?bls[a-z0-9-]*visa\.[a-z.]+", host):
        found = _mentions(host, segs_l, title, extra_compact_host=True)
        if found - {dest, res}:
            return OTHER_COUNTRY
        return MATCH if res in found else GENERIC
    if result is not None:
        return result

    # 2. embassy subdomains
    result = _embassy(host, official.embassy_subdomain_domains, res)
    if result is not None:
        return result

    # 3. generic token rule
    others = _mentions(host, segs_l, title) - {dest}
    if res in others:
        return MATCH
    if others:
        return OTHER_COUNTRY
    return GENERIC


def filter_by_scope(
    items: Iterable[T],
    dest_iso2: str,
    res_iso2: str,
    *,
    url: Callable[[T], str],
    title: Callable[[T], str],
    official: OfficialDomains | None = None,
) -> list[T]:
    """Drop OTHER_COUNTRY items; MATCH sorts before GENERIC (stable). Logs the counts only."""
    keep: list[tuple[int, T]] = []
    dropped = 0
    for it in items:
        sc = scope_of(url(it), title(it), dest_iso2, res_iso2, official=official)
        if sc is OTHER_COUNTRY:
            dropped += 1
        else:
            keep.append((0 if sc is MATCH else 1, it))
    keep.sort(key=lambda p: p[0])
    logger.info("visa_scope kept=%d dropped=%d", len(keep), dropped, extra={"event": "visa_scope"})
    return [it for _, it in keep]
