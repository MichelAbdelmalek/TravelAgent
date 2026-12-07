"""Facts read from official page text that a PERSON pasted (human-pasted sources, visa). Pure: no network, no LLM, no I/O.

The text is untrusted. It is stripped of HTML, normalized, capped at 20,000 characters and read with the same
deterministic rules as the fetched pages (`channel_extract`). Every fact carries a quote that occurs word for word in
the normalized paste. The source URL must be a government host on the allowlist, so a paste can never claim a provider
or a commercial page as its source. Nothing here stores, caches, logs or builds a link from the text; the caller owns
the (single) response. The result is never "confirmed": only a maintainer sets `checked_by: person` in the data.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urlsplit

from app.models.sections import ApplicationFact
from app.services.channel_extract import _PATTERNS, _quote, extract, extract_facts
from app.services.link_policy import OfficialDomains, Trust, classify, host_of, load_official_domains
from app.services.visa_kb import VisaKb, effective_state, person_confirmed

MAX_CHARS = 20_000
_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
                         "«": '"', "»": '"', "–": "-", "—": "-"})
_INVISIBLE = re.compile("[​‌‍⁠﻿­]")
_FAMILY_LABEL = {"VFS_GLOBAL": "VFS Global", "TLSCONTACT": "TLScontact", "BLS_INTERNATIONAL": "BLS International"}


@dataclass(frozen=True)
class PasteRejected:
    reason: str


@dataclass(frozen=True)
class PastedFacts:
    channel: str  # VFS_GLOBAL | TLSCONTACT | BLS_INTERNATIONAL | EMBASSY | UNKNOWN
    providers: tuple[str, ...]
    quote: str  # verbatim substring of `normalize_paste(text)`
    source_host: str
    facts: tuple[ApplicationFact, ...]
    residence_matched: bool
    reason: str | None


class _TextOnly(HTMLParser):
    """Visible text only: tags, comments and the content of script/style/template are dropped. Linear time."""

    _SKIP = frozenset({"script", "style", "template", "noscript"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skip:
            self._skip -= 1
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def normalize_paste(text: str) -> str:
    """HTML stripped, NFKC, non-breaking spaces, zero-width characters and smart quotes mapped to plain ones, whitespace
    collapsed, cut at 20,000 characters. Case is kept so that a quote stays exactly what the page said."""
    parser = _TextOnly()
    try:
        parser.feed(text[: MAX_CHARS * 4])
        parser.close()
        plain = "".join(parser.parts)
    except Exception:  # noqa: BLE001 - malformed markup must never break the request
        plain = text[: MAX_CHARS * 4]
    plain = unicodedata.normalize("NFKC", plain)
    plain = _INVISIBLE.sub("", plain).translate(_QUOTES)
    return " ".join(plain.split())[:MAX_CHARS]


def _official_host(source_url: str, official: OfficialDomains) -> str | None:
    parts = urlsplit(source_url.strip())
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or not parts.hostname:
        return None
    host = host_of(source_url.strip())
    if not host or host != parts.hostname.lower() or classify(source_url.strip(), official) is not Trust.GOVERNMENT:
        return None
    return host


def extract_pasted(
    text: str,
    source_url: str,
    residence: str,
    destination: str,
    *,
    official: OfficialDomains | None = None,
    today: date | None = None,
) -> PastedFacts | PasteRejected:
    if len(text) > MAX_CHARS:
        return PasteRejected("The pasted text is longer than 20,000 characters; paste only the part about applying.")
    official = official or load_official_domains()
    host = _official_host(source_url, official)
    if host is None:
        return PasteRejected("The source address is not an official government page we know, so the paste was not read.")
    norm = normalize_paste(text)
    if not norm:
        return PasteRejected("Nothing readable was pasted.")
    hit = extract(norm, source_url.strip(), residence, dest_iso2=destination)
    if hit is None or not hit.quote or hit.quote not in norm:
        named = tuple(fam for fam, pat in _PATTERNS.items() if next(pat.finditer(norm), None) is not None)
        if not named:
            return PasteRejected("The text names no application provider or embassy next to your country of residence.")
        first = min((m for fam in named for m in [next(_PATTERNS[fam].finditer(norm))]), key=lambda m: m.start())
        labels = ", ".join(_FAMILY_LABEL.get(f, f) for f in named)
        return PastedFacts(
            channel="UNKNOWN", providers=named, quote=_quote(norm, first.start(), first.end()), source_host=host, facts=(),
            residence_matched=False,
            reason=f"Provider named ({labels}), residence not matched: the text does not name your country next to it. Draft only.",
        )
    facts, _unknown = extract_facts(norm, source_url.strip(), residence, official=official, checked_on=today or date.today())
    facts = tuple(f for f in facts if f.text and f.text in norm)
    reason = "Two application channels are named; read the page to see which applies." if hit.channel == "UNKNOWN" else None
    return PastedFacts(
        channel=hit.channel, providers=hit.providers, quote=hit.quote, source_host=host, facts=facts,
        residence_matched=True, reason=reason,
    )


Comparison = Literal["MATCHES", "DIFFERS", "NO_REVIEWED_ROW", "REVIEWED_IS_DRAFT", "NOT_COMPARABLE"]


def compare_with_reviewed(facts: PastedFacts, residence: str, destination: str, kb: VisaKb | None) -> Comparison:
    """Channel family of the paste against the shipped centre row. Only a person-confirmed row can produce DIFFERS; a
    draft row is just shown. A paste that names no single channel for the residence (UNKNOWN) is NOT_COMPARABLE. The
    reviewed data is never changed."""
    row = kb.centre(residence, destination) if kb is not None else None
    if row is None:
        return "NO_REVIEWED_ROW"
    if not person_confirmed(row) or effective_state(row).draft:
        return "REVIEWED_IS_DRAFT"
    reviewed = str(row.data.get("channel", "")).upper()
    if facts.channel == "UNKNOWN" or not facts.residence_matched or reviewed in ("", "UNKNOWN"):
        return "NOT_COMPARABLE"
    return "MATCHES" if facts.channel == reviewed else "DIFFERS"
