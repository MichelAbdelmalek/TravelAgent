"""Pure parsers for entry-type research (docs/process/PLAN_AMENDMENT_RESEARCH.md A6.2, amended by A6.D).

Only official-page text is parsed here: a deterministic keyword extractor around the nationality name, and the
validator for the optional LLM fallback. There is no Wikipedia/Wikivoyage table parser (not approved).

Nothing in this module performs I/O or logs. Inputs are text and ISO2 codes; outputs are small frozen values.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import pycountry

from app.models.sections import Requirement

WINDOW_CHARS = 300
LLM_WINDOW_CHARS = 600
LLM_INPUT_CHARS = 2500
MAX_QUOTE = 240
MIN_QUOTE = 20
MAX_STAY_DAYS = 3650

# Order matters: "free" phrases are blanked out before the others are searched, so that
# "do not need a visa" never also counts as "need a visa".
_FREE = re.compile(
    r"(?:do(?:es)?\s+not|don't|doesn't|need\s+not|no\s+longer)\s+(?:need|require|have\s+to\s+(?:have|obtain))\s+(?:a\s+|an\s+)?(?:short[- ]stay\s+|schengen\s+|entry\s+)?visa"
    r"|visa[- ]free|visa[- ]exempt|without\s+(?:a\s+|any\s+)?visa|exempt(?:ed)?\s+from\s+(?:the\s+)?(?:short[- ]stay\s+)?visa"
    r"|no\s+visa\s+(?:is\s+)?(?:required|needed)|visa\s+(?:is\s+)?not\s+(?:required|needed)|not\s+(?:required|obliged)\s+to\s+(?:have|hold|obtain)\s+a\s+visa",
    re.I,
)
_ARRIVAL = re.compile(r"visa[- ]on[- ]arrival|visa\s+on\s+arrival", re.I)
_EVISA = re.compile(r"\be-?visas?\b|electronic\s+visa", re.I)
_ETA = re.compile(r"\beta\b|\betias\b|electronic\s+travel\s+authori[sz]ation", re.I)
_REQUIRED = re.compile(
    r"(?:require|need|must\s+(?:have|obtain|apply\s+for|hold))s?\s+(?:a\s+|an\s+)?(?:short[- ]stay\s+|schengen\s+|entry\s+|tourist\s+)?visa"
    r"|visa\s+(?:is\s+|are\s+)?(?:required|needed|mandatory|compulsory)|subject\s+to\s+(?:a\s+)?visa",
    re.I,
)
_NO_ADMISSION = re.compile(r"admission\s+(?:is\s+)?refused|entry\s+(?:is\s+)?(?:banned|prohibited|suspended)|not\s+(?:be\s+)?admitted", re.I)

_PATTERNS: tuple[tuple[Requirement, re.Pattern[str]], ...] = (
    (Requirement.VISA_FREE, _FREE),
    (Requirement.NO_ADMISSION, _NO_ADMISSION),
    (Requirement.VISA_ON_ARRIVAL, _ARRIVAL),
    (Requirement.EVISA, _EVISA),
    (Requirement.ETA_REQUIRED, _ETA),
    (Requirement.VISA_REQUIRED, _REQUIRED),
)
_STAY = re.compile(r"(?<![\d/-])(\d{1,3})\s+days?\b", re.I)
_INJECTION = re.compile(
    r"ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)|instruction|system\s+prompt|as\s+an\s+ai\b|</|<untrusted|"
    r"\b(?:VISA_FREE|VISA_REQUIRED|VISA_ON_ARRIVAL|EVISA|ETA_REQUIRED|NO_ADMISSION)\b|assistant\s*:|\bjson\b",
)

# Demonyms for common nationalities (country names come from pycountry). Small on purpose.
_DEMONYMS: dict[str, tuple[str, ...]] = {
    "CI": ("Ivorian",), "EG": ("Egyptian",), "LB": ("Lebanese",), "JO": ("Jordanian",), "SY": ("Syrian",), "IQ": ("Iraqi",), "MA": ("Moroccan",),
    "DZ": ("Algerian",), "TN": ("Tunisian",), "SA": ("Saudi",), "AE": ("Emirati",), "TR": ("Turkish", "Turk"), "IN": ("Indian",),
    "PK": ("Pakistani",), "BD": ("Bangladeshi",), "LK": ("Sri Lankan",), "NG": ("Nigerian",), "GH": ("Ghanaian",),
    "KE": ("Kenyan",), "ET": ("Ethiopian",), "ZA": ("South African",), "US": ("American",), "GB": ("British",),
    "FR": ("French",), "DE": ("German",), "IT": ("Italian",), "ES": ("Spanish",), "PT": ("Portuguese",), "NL": ("Dutch",),
    "BE": ("Belgian",), "CH": ("Swiss",), "AT": ("Austrian",), "SE": ("Swedish",), "NO": ("Norwegian",), "DK": ("Danish",),
    "FI": ("Finnish",), "PL": ("Polish",), "GR": ("Greek",), "IE": ("Irish",), "RU": ("Russian",), "UA": ("Ukrainian",),
    "CN": ("Chinese",), "JP": ("Japanese",), "KR": ("South Korean",), "PH": ("Filipino",), "ID": ("Indonesian",),
    "TH": ("Thai",), "VN": ("Vietnamese",), "MY": ("Malaysian",), "BR": ("Brazilian",), "MX": ("Mexican",),
    "AR": ("Argentine", "Argentinian"), "CO": ("Colombian",), "CA": ("Canadian",), "AU": ("Australian",), "NZ": ("New Zealand",),
    "IR": ("Iranian",), "AF": ("Afghan",), "PS": ("Palestinian",), "SD": ("Sudanese",), "LY": ("Libyan",), "YE": ("Yemeni",),
}
_SPECIAL_NAMES: dict[str, tuple[str, ...]] = {
    "US": ("United States", "USA", "U.S."), "GB": ("United Kingdom", "UK", "U.K."), "KR": ("South Korea", "Republic of Korea"),
    "CZ": ("Czech Republic", "Czechia"), "TR": ("Turkey", "Türkiye", "Turkiye"), "AE": ("United Arab Emirates", "UAE"),
    "RU": ("Russia", "Russian Federation"), "PS": ("Palestine",), "IR": ("Iran",), "SY": ("Syria",), "VN": ("Vietnam", "Viet Nam"),
    "CI": ("Ivory Coast",),
}


@dataclass(frozen=True)
class EntryParse:
    entry_type: Requirement
    max_stay_days: int | None
    quote: str
    conflict: bool = False


def country_name(iso2: str) -> str | None:
    c = pycountry.countries.get(alpha_2=iso2.upper())
    if c is None:
        return None
    return str(getattr(c, "common_name", None) or c.name)


def _ascii_fold(term: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", term) if not unicodedata.combining(ch))


def nationality_terms(iso2: str) -> list[str]:
    """Names and demonyms to look for around a nationality mention (longest first, deduplicated)."""
    iso2 = iso2.upper()
    c = pycountry.countries.get(alpha_2=iso2)
    terms: list[str] = []
    if c is not None:
        for attr in ("name", "common_name", "official_name"):
            v = getattr(c, attr, None)
            if v:
                terms.append(str(v))
    terms.extend(_SPECIAL_NAMES.get(iso2, ()))
    terms.extend(_DEMONYMS.get(iso2, ()))
    terms.extend(_ascii_fold(t) for t in list(terms))  # pages often write Cote d'Ivoire for Côte d'Ivoire
    seen: set[str] = set()
    out: list[str] = []
    for t in sorted((t.strip() for t in terms if t and len(t.strip()) >= 2), key=len, reverse=True):
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def _term_re(terms: list[str]) -> re.Pattern[str] | None:
    if not terms:
        return None
    alt = "|".join(re.escape(t) for t in terms)
    # short acronyms (UK, USA, UAE) must match exactly; names are case-insensitive
    return re.compile(r"(?<![A-Za-z])(?:" + alt + r")(?![A-Za-z])", re.I)


def normalise(text: str) -> str:
    """Case-folded, whitespace-collapsed, NFKC text for verbatim-quote comparison."""
    t = unicodedata.normalize("NFKC", text).casefold()
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", t).strip()


def keyword_types(text: str) -> set[Requirement]:
    """Entry types the keyword map finds in `text`. 'Free' phrases are blanked out first."""
    found: set[Requirement] = set()
    work = text
    for req, pat in _PATTERNS:
        if pat.search(work):
            found.add(req)
        work = pat.sub(" ", work) if req is Requirement.VISA_FREE else work
    return found


def stay_days(text: str) -> int | None:
    vals = {int(m.group(1)) for m in _STAY.finditer(text)}
    vals = {v for v in vals if 1 <= v <= MAX_STAY_DAYS}
    return min(vals) if vals else None


def _windows(text: str, terms: list[str], radius: int, limit: int = 6) -> list[tuple[int, int]]:
    rx = _term_re(terms)
    if rx is None:
        return []
    spans: list[tuple[int, int]] = []
    for m in rx.finditer(text):
        lo, hi = max(0, m.start() - radius), min(len(text), m.end() + radius)
        # never cross a blank line: a different paragraph is a different statement
        cut = text.rfind("\n\n", lo, m.start())
        if cut >= 0:
            lo = cut + 2
        cut = text.find("\n\n", m.end(), hi)
        if cut >= 0:
            hi = cut
        if spans and lo <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], hi))
        else:
            spans.append((lo, hi))
        if len(spans) >= limit:
            break
    return spans


def _clip_quote(text: str) -> str:
    q = re.sub(r"\s+", " ", text).strip()
    return q[:MAX_QUOTE]


_SPECIAL = r"(?:diplomat\w*|service|official|special|consular)"
_SPECIAL_PASSPORT = re.compile(rf"\b{_SPECIAL}(?:\s*(?:,|/|and|or)\s*{_SPECIAL})*\s+passports?\b|\bdiplomats?\b", re.I)


def parse_official_text(text: str, nat_iso2: str, *, ordinary_only: bool = False) -> EntryParse | None:
    """Deterministic extraction from official-page text. None when nothing is found.

    A window of +-300 characters around each mention of the nationality is searched. Exactly one entry type across
    all windows gives a result. Two or more different types give `EntryParse(UNKNOWN, ..., conflict=True)` so the
    caller can use the LLM fallback instead. `ordinary_only` skips every window that mentions diplomatic, service,
    official, special or consular passports (a check of a confirmed row must not read an exemption for those holders
    as the ordinary rule).
    """
    text = text[:400_000]
    terms = nationality_terms(nat_iso2)
    spans = _windows(text, terms, WINDOW_CHARS)
    if not spans:
        return None
    types: set[Requirement] = set()
    best_span: tuple[int, int] | None = None
    for lo, hi in spans:
        if ordinary_only and _SPECIAL_PASSPORT.search(text[lo:hi]):
            continue
        found = keyword_types(text[lo:hi])
        if found and best_span is None:
            best_span = (lo, hi)
        types |= found
    if not types or best_span is None:
        return None
    window = text[best_span[0]:best_span[1]]
    if len(types) > 1:
        return EntryParse(Requirement.UNKNOWN, None, _clip_quote(window), conflict=True)
    (only,) = types
    rx = _term_re(terms)
    # quote: the sentence that holds the mention, falling back to a clipped window
    quote = _clip_quote(window)
    if rx is not None:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", window):
            if rx.search(sent) and len(sent.strip()) >= MIN_QUOTE:
                quote = _clip_quote(sent)
                break
    return EntryParse(only, stay_days(window), quote)


def llm_input(text: str, nat_iso2: str) -> str:
    """Windows of +-600 chars around the nationality mentions, at most 2 500 chars. Empty if there is no mention."""
    text = text[:400_000]
    spans = _windows(text, nationality_terms(nat_iso2), LLM_WINDOW_CHARS, limit=4)
    parts: list[str] = []
    used = 0
    for lo, hi in spans:
        chunk = re.sub(r"[ \t]+", " ", text[lo:hi]).strip()
        room = LLM_INPUT_CHARS - used
        if room <= 0:
            break
        chunk = chunk[:room]
        parts.append(chunk)
        used += len(chunk) + 1
    return "\n---\n".join(parts)


LLM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "entry_type": {
            "type": "string",
            "enum": ["VISA_FREE", "VISA_ON_ARRIVAL", "EVISA", "ETA_REQUIRED", "VISA_REQUIRED", "NO_ADMISSION", "UNKNOWN"],
        },
        "max_stay_days": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_STAY_DAYS},
        "quote": {"type": "string", "maxLength": MAX_QUOTE},
    },
    "required": ["entry_type", "max_stay_days", "quote"],
    "additionalProperties": False,
}


def validate_llm(raw: Any, fetched_text: str, nat_iso2: str) -> EntryParse | None:
    """Validate the LLM's JSON answer against the fetched text. Any failure returns None (= UNKNOWN).

    Rules: JSON parses; `entry_type` is a valid non-UNKNOWN enum; the quote has 20..240 chars, is a whitespace/case
    normalised substring of the FETCHED text (not of the prompt) and names the nationality; the quote carries no
    instruction-like or enum-token text; the keyword map applied to the quote does not contradict `entry_type`;
    `max_stay_days` appears as a number in the quote. URLs and markup in the output are never used.
    """
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError:
            return None
    else:
        data = raw
    if not isinstance(data, dict):
        return None
    et, quote, stay = data.get("entry_type"), data.get("quote"), data.get("max_stay_days")
    if not isinstance(et, str) or not isinstance(quote, str):
        return None
    try:
        req = Requirement(et)
    except ValueError:
        return None
    if req in (Requirement.UNKNOWN, Requirement.NOT_REQUIRED_RESIDENT):
        return None
    quote = quote.strip()
    if not (MIN_QUOTE <= len(quote) <= MAX_QUOTE):
        return None
    if _INJECTION.search(quote):
        return None
    nq = normalise(quote)
    if nq not in normalise(fetched_text):
        return None
    rx = _term_re(nationality_terms(nat_iso2))
    if rx is None or not rx.search(quote):
        return None
    in_quote = keyword_types(quote)
    if in_quote and req not in in_quote:
        return None
    max_stay: int | None = None
    if stay is not None:
        if isinstance(stay, bool) or not isinstance(stay, int) or not 1 <= stay <= MAX_STAY_DAYS:
            return None
        if str(stay) not in re.findall(r"\d+", quote):
            return None
        max_stay = stay
    return EntryParse(req, max_stay, quote)
