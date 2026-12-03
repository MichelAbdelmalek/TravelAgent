"""Application channel and form named on an already-fetched OFFICIAL government page (A7.6). Pure: no network, no LLM.

Input is page text (and the page's links) that the entry research already fetched from a GOVERNMENT, in-scope page.
A provider (VFS Global, TLScontact, BLS International) counts only when the traveller's residence country is named
within +-300 characters of the mention, so a page that lists several countries cannot attach the wrong provider.
The result is MEDIUM at best and never confirms the channel (`channel_confirmed` stays False): a curated entry always
wins. Provider sites are never fetched.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from html import unescape
from urllib.parse import urljoin

import pycountry

from app.services.link_policy import OfficialDomains, host_matches, host_of, normalize_url
from app.services.visa_centres import PROVIDER_NAMES

WINDOW = 300
QUOTE_MAX = 240
MAX_LINKS = 200
_FORM_RE = re.compile(r"form|apply|application|aanvraag|formulaire", re.I)
_A_RE = re.compile(r"<a\s[^>]*?href\s*=\s*([\"'])(.*?)\1[^>]*>(.*?)</a>", re.I | re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_EXTRA_NAMES = {
    "EG": ("Arab Republic of Egypt",), "US": ("United States", "USA"), "GB": ("United Kingdom", "UK"),
    "AE": ("United Arab Emirates", "UAE"), "TR": ("Turkey", "Türkiye", "Turkiye"), "RU": ("Russia", "Russian Federation"),
    "KR": ("South Korea", "Republic of Korea"), "CZ": ("Czech Republic", "Czechia"), "VN": ("Vietnam", "Viet Nam"),
}


@dataclass(frozen=True)
class ChannelHit:
    channel: str  # VFS_GLOBAL | TLSCONTACT | BLS_INTERNATIONAL | UNKNOWN (two providers named)
    providers: tuple[str, ...]  # every provider family named next to the residence country
    quote: str  # verbatim substring of the page text, at most 240 characters
    form_url: str | None = None
    source_url: str = ""
    candidates: tuple[str, ...] = field(default=())
    checked_on: date | None = None  # A10.2: the day the page was read (set by the channel lookup; a cache hit keeps the original)


def residence_names(iso2: str) -> list[str]:
    c = pycountry.countries.get(alpha_2=iso2.upper())
    names: list[str] = list(_EXTRA_NAMES.get(iso2.upper(), ()))
    if c is not None:
        names += [str(v) for v in (getattr(c, "name", None), getattr(c, "common_name", None), getattr(c, "official_name", None)) if v]
    return sorted({n for n in names if len(n) >= 3}, key=len, reverse=True)


def _name_re(names: Iterable[str]) -> re.Pattern[str] | None:
    parts = [re.escape(n) for n in names]
    return re.compile(r"(?<![A-Za-z])(?:" + "|".join(parts) + r")(?![A-Za-z])", re.I) if parts else None


class _Combined:
    """Case-insensitive full names plus case-sensitive short names (VFS, BLS)."""

    def __init__(self, names: Sequence[str]) -> None:
        full = [re.escape(n) for n in names if len(n) > 4]
        short = [re.escape(n) for n in names if len(n) <= 4]
        self._rx: list[re.Pattern[str]] = []
        if full:
            self._rx.append(re.compile(r"(?<![A-Za-z])(?:" + "|".join(full) + r")(?![A-Za-z])", re.I))
        if short:
            self._rx.append(re.compile(r"(?<![A-Za-z])(?:" + "|".join(short) + r")(?![A-Za-z])"))

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        for r in self._rx:
            yield from r.finditer(text)


_PATTERNS: dict[str, _Combined] = {fam: _Combined(names) for fam, names in PROVIDER_NAMES.items()}


def extract_links(html: str, base_url: str) -> list[tuple[str, str]]:
    """(absolute https URL, anchor text) pairs from raw HTML. Bounded; no network."""
    out: list[tuple[str, str]] = []
    for m in _A_RE.finditer(html[:600_000]):
        href = unescape(m.group(2)).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = normalize_url(urljoin(base_url, href))
        if url is None or not url.startswith("https://"):
            continue
        anchor = " ".join(unescape(_TAG_RE.sub(" ", m.group(3))).split())[:120]
        out.append((url, anchor))
        if len(out) >= MAX_LINKS:
            break
    return out


def _quote(text: str, start: int, end: int) -> str:
    lo = max(0, start - 100)
    hi = min(len(text), end + 100)
    q = text[lo:hi].strip()
    if len(q) > QUOTE_MAX:
        q = text[start:end][:QUOTE_MAX].strip()
    return q


def form_link(
    links: Sequence[tuple[str, str]], dest_iso2: str, official: OfficialDomains
) -> str | None:
    """First link whose host is an official domain of the destination (or an EU official domain) and whose anchor or
    path looks like an application form."""
    allowed = set(official.by_country.get(dest_iso2.upper(), ())) | {
        d for d in official.government_global if d.endswith("europa.eu")
    }
    for url, anchor in links:
        host = host_of(url)
        if not any(host_matches(host, d) for d in allowed):
            continue
        path = url.split("://", 1)[1].split("/", 1)[1] if "/" in url.split("://", 1)[1] else ""
        if _FORM_RE.search(anchor) or _FORM_RE.search(path):
            return url
    return None


def extract(
    text: str,
    url: str,
    residence_iso2: str,
    *,
    links: Sequence[tuple[str, str]] = (),
    dest_iso2: str | None = None,
    official: OfficialDomains | None = None,
) -> ChannelHit | None:
    """The provider family named next to the residence country, or None. Two different families -> UNKNOWN with both."""
    rx = _name_re(residence_names(residence_iso2))
    if rx is None or not text:
        return None
    hits: dict[str, str] = {}
    for fam, pat in _PATTERNS.items():
        for m in pat.finditer(text):
            window = text[max(0, m.start() - WINDOW): m.end() + WINDOW]
            if rx.search(window):
                hits[fam] = _quote(text, m.start(), m.end())
                break
    if not hits:
        return None
    fams = tuple(hits)
    form = form_link(links, dest_iso2, official) if (links and dest_iso2 and official is not None) else None
    first = next(iter(hits.values()))
    if len(fams) >= 2:
        return ChannelHit(channel="UNKNOWN", providers=fams, quote=first, form_url=form, source_url=url, candidates=fams)
    return ChannelHit(channel=fams[0], providers=fams, quote=first, form_url=form, source_url=url)
