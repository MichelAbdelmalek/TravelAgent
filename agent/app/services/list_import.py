"""Country lists pasted from an official page (for example Annex I / II of Regulation (EU) 2018/1806) -> ISO2 codes.

Pure: no network, no LLM, no I/O. A name that cannot be mapped is returned verbatim in `unmatched`, never dropped and
never guessed, so the person who confirms the row sees every line the importer could not place (territories, travel
document categories, sentences). Input over 20,000 characters is cut at a line end and reported (`truncated`); every scan is linear.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import pycountry

MAX_CHARS = 20_000
MAX_ITEM = 80
_BULLET = re.compile(r"^\s*(?:[-‐-―•·*]+\s+|\(?\d{1,3}[.)]\s+|\(\d{1,3}\)\s*)")
_TRAILING_MARK = re.compile(r"\s*(\*+|\(\d{1,2}\)|\(\*+\)|\d{1,2})\s*$")
_SUPERSCRIPT = str.maketrans("¹²³⁰⁴⁵⁶⁷⁸⁹", "1230456789")
MIN_ITEM = 4  # shorter items are stray words or page numbers ("and", "No", "250"), never country names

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
    flagged: tuple[tuple[str, str, str], ...] = ()  # (name, ISO2, footnote mark): the row carries a condition to read
    truncated: bool = False  # the input was longer than MAX_CHARS and was cut at a line end


def _cut(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_CHARS:
        return text, False
    head = text[:MAX_CHARS]
    return head[: head.rfind("\n") if "\n" in head else 0], True


def _marked_items(text: str) -> list[tuple[str, str]]:
    """(item, footnote mark or '') per line or semicolon; bullets and numbering removed; empty items dropped."""
    out: list[tuple[str, str]] = []
    for raw in re.split(r"[\n;]+", unicodedata.normalize("NFKC", text.translate(_SUPERSCRIPT))):
        item = _BULLET.sub("", raw).strip()
        m = _TRAILING_MARK.search(item) if len(item) > 1 else None
        mark = ""
        # a bare trailing number is a footnote only when letters precede it ("Georgia 2"); "(1)" and "*" always are
        if m and (m.group(1)[0] in "*(" or re.search(r"[^\W\d_]\s*$", item[: m.start()])):
            mark, item = m.group(1), item[: m.start()].strip()
        if item:
            out.append((item, mark))
    return out


def split_items(text: str) -> list[str]:
    """One item per line or per semicolon; bullets, numbering and footnote marks removed; empty items dropped."""
    return [item for item, _mark in _marked_items(_cut(text)[0])]


def _names() -> dict[str, str]:
    table: dict[str, str] = {}
    for c in pycountry.countries:
        for attr in ("name", "official_name", "common_name"):
            v = getattr(c, attr, None)
            if v:
                table.setdefault(v.casefold(), str(c.alpha_2))
    return table


_NAMES = _names()


def _lookup(name: str) -> str | None:
    """Exact names only (alias table, then ISO name / official name / common name). Codes, numbers and short words are
    never matched, and a qualifier in parentheses is part of the name, not noise."""
    if len(name) < MIN_ITEM or name.isdigit():
        return None
    key = name.casefold()
    return _ALIASES.get(key) or _NAMES.get(key)


def parse_country_list(text: str) -> ParsedList:
    body, truncated = _cut(text)
    found: set[str] = set()
    unmatched: list[str] = []
    flagged: list[tuple[str, str, str]] = []
    for item, mark in _marked_items(body):
        code = _lookup(item) if len(item) <= MAX_ITEM else None
        if code is not None:
            found.add(code)
            if mark:
                flagged.append((item, code, mark))
        elif item not in unmatched:
            unmatched.append(item)
    return ParsedList(iso2=tuple(sorted(found)), unmatched=tuple(unmatched), flagged=tuple(flagged), truncated=truncated)
