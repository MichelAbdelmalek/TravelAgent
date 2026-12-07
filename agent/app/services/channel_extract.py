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

from app.models.common import LinkKind
from app.models.sections import ApplicationFact, ApplicationFactKind, ChannelOrigin
from app.services.link_policy import (
    OfficialDomains,
    Trust,
    classify,
    host_matches,
    host_of,
    make_link,
    make_source,
    normalize_url,
)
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
# Local-language country names (pasted pages, human-pasted sources): Arabic, French and German for the countries whose
# official pages are often read in those languages.
_LOCAL_NAMES = {
    "LB": ("لبنان", "Liban", "Libanon"),
    "EG": ("مصر", "Égypte", "Egypte", "Ägypten"),
}


@dataclass(frozen=True)
class ChannelHit:
    channel: str  # VFS_GLOBAL | TLSCONTACT | BLS_INTERNATIONAL | EMBASSY | EVISA_PORTAL | ETA_PORTAL | UNKNOWN (two channels named)
    providers: tuple[str, ...]  # every provider family named next to the residence country
    quote: str  # verbatim substring of the page text, at most 240 characters
    form_url: str | None = None
    source_url: str = ""
    candidates: tuple[str, ...] = field(default=())
    facts: tuple[ApplicationFact, ...] = ()  # A15.T6, sourced from the same page
    unknown_facts: tuple[ApplicationFactKind, ...] = ()  # A15.T6, kinds the page did not state
    checked_on: date | None = None  # A10.2: the day the page was read (set by the channel lookup; a cache hit keeps the original)


def residence_names(iso2: str) -> list[str]:
    c = pycountry.countries.get(alpha_2=iso2.upper())
    names: list[str] = list(_EXTRA_NAMES.get(iso2.upper(), ())) + list(_LOCAL_NAMES.get(iso2.upper(), ()))
    if c is not None:
        names += [str(v) for v in (getattr(c, "name", None), getattr(c, "common_name", None), getattr(c, "official_name", None)) if v]
    return sorted({n for n in names if len(n) >= 3}, key=len, reverse=True)


def _name_re(names: Iterable[str]) -> re.Pattern[str] | None:
    parts = [re.escape(n) for n in names]
    return re.compile(r"(?<![^\W\d_])(?:" + "|".join(parts) + r")(?![^\W\d_])", re.I) if parts else None


class _Combined:
    """Case-insensitive full names plus case-sensitive short names (VFS, BLS)."""

    def __init__(self, names: Sequence[str]) -> None:
        full = [re.escape(n) for n in names if len(n) > 4]
        short = [re.escape(n) for n in names if len(n) <= 4]
        self._rx: list[re.Pattern[str]] = []
        if full:
            self._rx.append(re.compile(r"(?<![^\W\d_])(?:" + "|".join(full) + r")(?![^\W\d_])", re.I))
        if short:
            self._rx.append(re.compile(r"(?<![^\W\d_])(?:" + "|".join(short) + r")(?![^\W\d_])"))

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        for r in self._rx:
            yield from r.finditer(text)


_PATTERNS: dict[str, _Combined] = {fam: _Combined(names) for fam, names in PROVIDER_NAMES.items()}


# A15.T5. The embassy or consulate itself as the place to apply (no provider named near the phrase). English phrases,
# plus French, German and Dutch embassy wording; Greek pages are read in their English version only.
_EMBASSY_RX = [re.compile(p, re.I) for p in (
    r"in person (?:at|to) the (?:consular section of the )?(?:embassy|consulate)",
    r"by appointment (?:at|with) the (?:consular section of the )?(?:embassy|consulate)",
    r"(?:submit|lodge|file|hand in|apply)[^.\n]{0,80}\b(?:directly )?(?:at|to|with) the (?:consular section of the )?(?:embassy|consulate)",
    r"(?:déposer|déposez)[^.\n]{0,80}(?:à|au|auprès de)\s+l[’']?(?:ambassade|consulat)",
    r"(?:antrag|visumantrag)[^.\n]{0,80}persönlich[^.\n]{0,60}(?:botschaft|konsulat)",
    r"(?:aanvraag|visum)[^.\n]{0,80}(?:bij|op) de (?:ambassade|consulaat)",
)]


def _embassy_hit(text: str, rx: re.Pattern[str]) -> str | None:
    """Quote of the first embassy-direct phrase with the residence country within +-300 characters and NO provider name
    within the same window; None otherwise."""
    for pat in _EMBASSY_RX:
        for m in pat.finditer(text):
            window = text[max(0, m.start() - WINDOW): m.end() + WINDOW]
            if not rx.search(window):
                continue
            if any(any(True for _ in prov.finditer(window)) for prov in _PATTERNS.values()):
                continue
            return _quote(text, m.start(), m.end())
    return None


def portal_hit(entry_type: str, dest_iso2: str, official: OfficialDomains, day: date | None = None) -> ChannelHit | None:
    """EVISA_PORTAL / ETA_PORTAL when the entry type is EVISA or ETA_REQUIRED and the destination has an application
    portal in `visa_hints.yaml` (data, not a page read). The link is the portal itself; the quote stays empty."""
    channel = {"EVISA": "EVISA_PORTAL", "ETA_REQUIRED": "ETA_PORTAL"}.get(entry_type)
    portal = official.portals.get(dest_iso2.upper()) or None
    if channel is None or not portal:
        return None
    return ChannelHit(channel=channel, providers=(), quote="", form_url=portal, source_url=portal, checked_on=day)


K = ApplicationFactKind
ALL_KINDS: tuple[ApplicationFactKind, ...] = (
    K.CENTRE, K.BOOKING, K.LEAD_TIME, K.VISA_FEE, K.SERVICE_FEE, K.BIOMETRICS, K.WALK_IN,
)
_FACT_RX: dict[ApplicationFactKind, re.Pattern[str]] = {
    ApplicationFactKind.CENTRE: re.compile(r"\b(?:visa|application) (?:centre|center)s?\b", re.I),
    ApplicationFactKind.LEAD_TIME: re.compile(r"appointments?\b[^.\n]{0,80}\b(?:days?|weeks?)\b|\b(?:days?|weeks?)\b[^.\n]{0,60}appointments?", re.I),
    ApplicationFactKind.VISA_FEE: re.compile(r"\bvisa fees?\b", re.I),
    ApplicationFactKind.SERVICE_FEE: re.compile(r"\bservice (?:fees?|charges?)\b", re.I),
    ApplicationFactKind.BIOMETRICS: re.compile(r"\bfingerprints?\b|\bbiometrics?\b|\bbiometric data\b", re.I),
    ApplicationFactKind.WALK_IN: re.compile(r"\bwalk[- ]?ins?\b|\bwithout (?:an )?appointment\b", re.I),
}
_BOOKING_RE = re.compile(r"appointment|book|booking|rendez|termin|afspraak", re.I)
FACT_SCOPE_BEFORE, FACT_SCOPE_AFTER = 600, 900
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def extract_facts(
    text: str,
    url: str,
    residence_iso2: str,
    *,
    links: Sequence[tuple[str, str]] = (),
    official: OfficialDomains | None = None,
    checked_on: date,
    origin: ChannelOrigin = ChannelOrigin.OFFICIAL_PAGE,
    source_title: str = "Official page",
) -> tuple[tuple[ApplicationFact, ...], tuple[ApplicationFactKind, ...]]:
    """A15.T6. (facts, unknown kinds). Sentences of the page near the residence country name, quoted verbatim (<= 240).
    Fee text is never parsed to money. A booking link counts only when its host is an official or authorized-provider
    domain (`classify`). Pure: no network."""
    rx = _name_re(residence_names(residence_iso2))
    src = make_source(url, source_title, official) if url else None
    kinds = list(ALL_KINDS)
    if rx is None or not text or src is None:
        return (), tuple(kinds)
    m = rx.search(text)
    found: dict[ApplicationFactKind, ApplicationFact] = {}
    if m is not None:
        win = text[max(0, m.start() - FACT_SCOPE_BEFORE): m.end() + FACT_SCOPE_AFTER]
        for sent in (x.strip() for x in _SENT_SPLIT.split(win)):
            if not sent:
                continue
            for kind, pat in _FACT_RX.items():
                if kind not in found and pat.search(sent):
                    found[kind] = ApplicationFact(
                        kind=kind, text=sent[:QUOTE_MAX].strip(), link=None, source=src, checked_on=checked_on, origin=origin,
                    )
        for link_url, anchor in links:
            if ApplicationFactKind.BOOKING in found:
                break
            if not _BOOKING_RE.search(anchor) and not _BOOKING_RE.search(link_url.split("://", 1)[-1].split("/", 1)[-1]):
                continue
            if classify(link_url, official) not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
                continue
            ln = make_link(link_url, (anchor or "Book an appointment")[:120], LinkKind.APPOINTMENT, official)
            if ln is not None:
                found[ApplicationFactKind.BOOKING] = ApplicationFact(
                    kind=ApplicationFactKind.BOOKING, text=(anchor or "Booking page named on the official page")[:QUOTE_MAX],
                    link=ln, source=src, checked_on=checked_on, origin=origin,
                )
    ordered = tuple(found[k] for k in kinds if k in found)
    return ordered, tuple(k for k in kinds if k not in found)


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
    emb = _embassy_hit(text, rx)
    if emb is not None:
        hits["EMBASSY"] = emb
    if not hits:
        return None
    fams = tuple(hits)
    form = form_link(links, dest_iso2, official) if (links and dest_iso2 and official is not None) else None
    first = next(iter(hits.values()))
    facts: tuple[ApplicationFact, ...] = ()
    unknown: tuple[ApplicationFactKind, ...] = ()
    if official is not None:
        facts, unknown = extract_facts(text, url, residence_iso2, links=links, official=official, checked_on=date.today())
    if len(fams) >= 2:
        return ChannelHit(channel="UNKNOWN", providers=fams, quote=first, form_url=form, source_url=url, candidates=fams)
    return ChannelHit(channel=fams[0], providers=fams, quote=first, form_url=form, source_url=url, facts=facts, unknown_facts=unknown)
