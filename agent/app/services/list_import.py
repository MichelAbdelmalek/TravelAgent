"""Country lists pasted from an official page (for example Annex I / II of Regulation (EU) 2018/1806) -> ISO2 codes.

Pure: no network, no LLM, no I/O. A name that cannot be mapped is returned verbatim in `unmatched`, never dropped and
never guessed, so the person who confirms the row sees every line the importer could not place (territories, travel
document categories, sentences). Input is cut at 20,000 characters; every scan is linear.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import pycountry

MAX_CHARS = 20_000
MAX_ITEM = 80
_BULLET = re.compile(r"^\s*(?:[-‐-―•·*]+\s+|\(?\d{1,3}[.)]\s+|\(\d{1,3}\)\s*)")
_TRAILING_MARK = re.compile(r"\s*(?:\*+|\(\d{1,2}\)|[¹²³⁰-⁹]+)\s*$")
_PAREN = re.compile(r"\s*\([^)]*\)")

# Names as the Regulation and the national lists write them that pycountry does not resolve (or resolves to a long form).
# Kosovo has no ISO 3166 code; XK is the user-assigned code used by the EU. Hong Kong, Macao and Taiwan are listed by the
# Regulation as territories or entities and are kept under their ISO codes so a passport of that issuer can match.
_ALIASES = {
    "kosovo": "XK", "hong kong": "HK", "macao": "MO", "macau": "MO", "taiwan": "TW",
    "burma/myanmar": "MM", "burma": "MM", "russia": "RU", "russian federation": "RU", "syria": "SY", "iran": "IR",
    "laos": "LA", "bolivia": "BO", "venezuela": "VE", "tanzania": "TZ", "moldova": "MD", "vietnam": "VN",
    "south korea": "KR", "north korea": "KP", "brunei": "BN", "czechia": "CZ", "micronesia": "FM",
    "the gambia": "GM", "gambia": "GM", "the bahamas": "BS", "bahamas": "BS", "turkey": "TR", "türkiye": "TR",
    "democratic republic of the congo": "CD", "congo (kinshasa)": "CD", "republic of the congo": "CG",
    "congo (brazzaville)": "CG", "cape verde": "CV", "ivory coast": "CI", "swaziland": "SZ", "east timor": "TL",
    "macedonia": "MK", "the former yugoslav republic of macedonia": "MK", "united states of america": "US",
    "united states": "US", "united kingdom": "GB", "palestine": "PS",
}


@dataclass(frozen=True)
class ParsedList:
    iso2: tuple[str, ...]
    unmatched: tuple[str, ...]


def split_items(text: str) -> list[str]:
    """One item per line or per semicolon; bullets, numbering and footnote marks removed; empty items dropped."""
    out: list[str] = []
    for raw in re.split(r"[\n;]+", unicodedata.normalize("NFKC", text[:MAX_CHARS])):
        item = _TRAILING_MARK.sub("", _BULLET.sub("", raw)).strip()
        if item:
            out.append(item)
    return out


def _lookup(name: str) -> str | None:
    key = name.casefold()
    if key in _ALIASES:
        return _ALIASES[key]
    try:
        return str(pycountry.countries.lookup(name).alpha_2)
    except LookupError:
        return None


def parse_country_list(text: str) -> ParsedList:
    found: set[str] = set()
    unmatched: list[str] = []
    for item in split_items(text):
        code = None
        if len(item) <= MAX_ITEM:
            code = _lookup(item) or _lookup(_PAREN.sub("", item).strip())
        if code is not None:
            found.add(code)
        elif item not in unmatched:
            unmatched.append(item)
    return ParsedList(iso2=tuple(sorted(found)), unmatched=tuple(unmatched))
