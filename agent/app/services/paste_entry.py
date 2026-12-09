"""Reads the ENTRY RULE for one nationality from official page text that a PERSON pasted (visa paste, option B).

Pure: no network, no LLM, no I/O. The text is untrusted: it is normalised (`paste_extract.normalize_paste`) and read with
the same deterministic parser as the fetched pages, with `ordinary_only=True` so that a sentence about diplomatic,
service, official, special or consular passports is never read as the ordinary rule. Nothing here stores or logs the text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.models.sections import Requirement
from app.services.paste_extract import normalize_paste
from app.tools import entry_parse as ep

MAX_QUOTE = 300
_NEGATED = re.compile(r"\b(?:not true|untrue|false|incorrect|myth|no longer|not the case)\b", re.IGNORECASE)


class PasteMissing(StrEnum):
    NATIONALITY_NOT_NAMED = "NATIONALITY_NOT_NAMED"
    RULE_NOT_CLEAR = "RULE_NOT_CLEAR"
    CONFLICTING_SENTENCES = "CONFLICTING_SENTENCES"


@dataclass(frozen=True)
class EntryRead:
    found: bool
    entry_type: Requirement | None
    max_stay_days: int | None
    quote: str | None  # verbatim substring of `normalize_paste(text)`, at most MAX_QUOTE characters
    missing: tuple[PasteMissing, ...]


def _cap(quote: str) -> str:
    if len(quote) <= MAX_QUOTE:
        return quote
    cut = quote[:MAX_QUOTE]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut).rstrip()


def _missing(why: PasteMissing) -> EntryRead:
    return EntryRead(found=False, entry_type=None, max_stay_days=None, quote=None, missing=(why,))


def read_entry(text: str, nationality: str) -> EntryRead:
    norm = normalize_paste(text)
    nat = nationality.strip().upper()
    parsed = ep.parse_official_text(norm, nat, ordinary_only=True)
    if parsed is None:
        low = norm.casefold()
        named = any(t.casefold() in low for t in ep.nationality_terms(nat))
        return _missing(PasteMissing.RULE_NOT_CLEAR if named else PasteMissing.NATIONALITY_NOT_NAMED)
    if parsed.conflict:
        return _missing(PasteMissing.CONFLICTING_SENTENCES)
    # the sentence that names the nationality must itself state the rule, once and not negated (a keyword in a
    # neighbouring sentence about another nationality, or "it is not true that ...", is not the rule)
    sentence = parsed.quote or ""
    if ep.keyword_types(sentence) != {parsed.entry_type} or _NEGATED.search(sentence):
        return _missing(PasteMissing.RULE_NOT_CLEAR)
    quote = _cap(parsed.quote) if parsed.quote else None
    if quote is not None and quote not in norm:
        quote = None  # a quote that is not word for word in the paste is never shown
    return EntryRead(found=True, entry_type=parsed.entry_type, max_stay_days=parsed.max_stay_days, quote=quote, missing=())
