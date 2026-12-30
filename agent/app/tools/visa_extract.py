"""Deterministic extraction from official visa pages (docs/process/PLAN_AMENDMENT_VISA.md A3.3.4). No LLM, no network.

A `SourceProfile` (built from a `visa_sources.yaml` entry) names a heading regex (`anchor`). The first `h1`-`h4`
heading matching it starts a block; list items (or table rows, or paragraphs for fee and delay pages) are collected
until the next heading of the same or higher level. Everything is bounded:

* only the first `MAX_HTML_CHARS` (1 MB) of the page is parsed, by the stdlib `html.parser`; `script`, `style`,
  `template`, `noscript` and `iframe` content is dropped; open-tag depth is capped; node count is capped;
* at most `max_items` (40) items of 250 characters each, whitespace normalised, control characters removed;
* every regex runs on a short bounded slice (heading text <= 200 chars, fee/delay windows <= 121 chars) and the
  curated anchor is refused when it looks like a nested quantifier;
* alias matching is a token-set containment test, linear in the number of tokens.

Output is data only: the extractor never decides a requirement or a number. A changed page (content hash differs from
the curated `content_hash`) is reported so the caller can downgrade the curated items backed by it to VERIFY.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any

from pydantic import BaseModel, Field

from app.services.visa_kb import KbEntry

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- bounds

MAX_HTML_CHARS = 1_000_000
MAX_NODES = 6_000
MAX_DEPTH = 100
MAX_ITEMS = 40
MAX_ITEM_CHARS = 250
MAX_HEADING_CHARS = 200
MAX_ANCHOR_CHARS = 200
MAX_HITS = 200  # fee/delay keyword hits examined
WINDOW = 60
ALIAS_THRESHOLD = 0.8

KINDS = frozenset({"DOC_LIST", "FEES", "PROCESSING"})
CONTAINERS = frozenset({"list_after_heading", "table_after_heading"})
_SKIP_TAGS = frozenset({"script", "style", "template", "iframe", "svg"})
_VOID = frozenset({"br", "hr", "img", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"})
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
_TEXT_TAGS = frozenset({"li", "p", "td", "th", *_HEADINGS})
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_WS_RE = re.compile(r"\s+")
# a group containing a quantifier that is itself quantified: the classic catastrophic-backtracking shape
_NESTED_QUANT_RE = re.compile(r"\([^()]*[+*][^()]*\)\s*[+*{]")


class ProfileError(ValueError):
    """The curated profile is unusable (bad kind, container or anchor)."""


# ----------------------------------------------------------------------------- models


class FeeFact(BaseModel):
    amount: Decimal
    currency: str = Field(max_length=3)
    context: str = Field(max_length=160)


class DelayFact(BaseModel):
    days: int
    context: str = Field(max_length=160)


class ExtractedFacts(BaseModel):
    """What was read from one official page. No page body is kept. This is the object the research cache stores."""

    source_id: str
    final_url: str
    kind: str
    items: list[str] = Field(default_factory=list)
    content_hash: str | None = None  # sha256 of the normalised block, None when nothing was extracted
    fees: list[FeeFact] = Field(default_factory=list)
    delays: list[DelayFact] = Field(default_factory=list)
    checked: date | None = None
    fetched_at: datetime | None = None  # UTC time of the live read


@dataclass(frozen=True)
class SourceProfile:
    id: str
    url: str
    kind: str
    anchor: str
    container: str = "list_after_heading"
    max_items: int = MAX_ITEMS
    lang: str | None = None
    content_hash: str | None = None
    last_checked: date | None = None
    fetch: bool = False
    title: str = ""

    @classmethod
    def from_entry(cls, entry: KbEntry) -> SourceProfile:
        d = entry.data
        try:
            max_items = int(d.get("max_items", MAX_ITEMS))
        except (TypeError, ValueError):
            max_items = MAX_ITEMS
        return cls(
            id=entry.id,
            url=str(d.get("url", "")),
            kind=str(d.get("kind", "DOC_LIST")),
            anchor=str(d.get("anchor", "")),
            container=str(d.get("container", "list_after_heading")),
            max_items=max(1, min(max_items, MAX_ITEMS)),
            lang=d.get("lang"),
            content_hash=(str(d["content_hash"]).lower() if d.get("content_hash") else None),
            last_checked=entry.last_checked,
            fetch=bool(d.get("fetch", False)),
            title=str(d.get("title", ""))[:120],
        )


def compile_anchor(anchor: str) -> re.Pattern[str]:
    """Compile the curated heading regex, refusing long or backtracking-prone patterns."""
    if not anchor or len(anchor) > MAX_ANCHOR_CHARS or _NESTED_QUANT_RE.search(anchor):
        raise ProfileError("anchor is empty, too long or has a nested quantifier")
    try:
        return re.compile(anchor)
    except re.error as exc:
        raise ProfileError("anchor is not a valid regex") from exc


# ----------------------------------------------------------------------------- text helpers


def clean_text(text: str, limit: int = MAX_ITEM_CHARS) -> str:
    text = _CTRL_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > limit // 2 else cut).rstrip(" ,;:-") + "..."


def fold(text: str) -> str:
    """Casefolded, accent-stripped text (linear)."""
    nfd = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in nfd if not unicodedata.combining(c))


# ----------------------------------------------------------------------------- HTML scan


@dataclass
class _Node:
    kind: str  # "h" | "li" | "p" | "tr"
    level: int
    text: str


class _Scanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.nodes: list[_Node] = []
        self._skip_tag: str | None = None  # inside script/style/...: only this tag name is counted
        self._skip_n = 0
        self._stack: list[list[Any]] = []  # [tag, parts]
        self._row: list[str] | None = None
        self._row_has_td = False
        self._full = False

    def _emit(self, node: _Node) -> None:
        if len(self.nodes) >= MAX_NODES:
            self._full = True
            return
        self.nodes.append(node)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._full or tag in _VOID:
            return
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_n += 1
            return
        if tag in _SKIP_TAGS:
            self._skip_tag, self._skip_n = tag, 1
            return
        if tag == "tr":
            self._row, self._row_has_td = [], False
        elif tag in _TEXT_TAGS:
            if len(self._stack) >= MAX_DEPTH:
                del self._stack[0]  # depth guard: forget the outermost open tag instead of growing
            self._stack.append([tag, []])

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        return  # self-closing tags carry no text

    def _pop_li(self) -> None:
        _, parts = self._stack.pop()
        text = clean_text("".join(parts), 2000)
        if text:
            self._emit(_Node("li", 0, text))

    def handle_endtag(self, tag: str) -> None:
        if self._full or tag in _VOID:
            return
        if self._skip_tag is not None:
            if tag == self._skip_tag:
                self._skip_n -= 1
                if self._skip_n <= 0:
                    self._skip_tag, self._skip_n = None, 0
            return
        if tag == "tr":
            if self._row is not None and self._row_has_td:
                cells = [c for c in self._row if c]
                if cells:
                    self._emit(_Node("tr", 0, " | ".join(cells)))
            self._row = None
            return
        if tag in ("ul", "ol"):
            while self._stack and self._stack[-1][0] == "li":  # tolerate list items that were never closed
                self._pop_li()
            return
        if tag not in _TEXT_TAGS:
            return
        for i in range(len(self._stack) - 1, -1, -1):  # tolerate unclosed inner tags
            if self._stack[i][0] == tag:
                del self._stack[i + 1:]
                break
        else:
            return
        _, parts = self._stack.pop()
        text = clean_text("".join(parts), 2000)
        if not text:
            return
        if tag in _HEADINGS:
            self._emit(_Node("h", _HEADINGS[tag], text))
        elif tag in ("td", "th"):
            if self._row is not None:
                self._row.append(text)
                self._row_has_td = self._row_has_td or tag == "td"
        else:
            parent = self._stack[-1][0] if self._stack else None
            if parent in ("li", "td", "th", "p"):
                self._stack[-1][1].append(" " + text + " ")  # nested li/p: the text also belongs to the parent
            if tag == "li" or parent is None:
                self._emit(_Node(tag, 0, text))

    def handle_data(self, data: str) -> None:
        if self._full or self._skip_tag is not None or not self._stack:
            return
        self._stack[-1][1].append(data)


def scan_html(html_text: str) -> list[_Node]:
    scanner = _Scanner()
    try:
        scanner.feed(html_text[:MAX_HTML_CHARS])
        scanner.close()
    except Exception:  # noqa: BLE001 - a malformed page must never crash a job
        logger.info("visa page parse aborted")
    return scanner.nodes


# ----------------------------------------------------------------------------- block extraction


def block_hash(items: Sequence[str]) -> str | None:
    if not items:
        return None
    norm = "\n".join(_WS_RE.sub(" ", fold(i)).strip() for i in items)
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def extract_items(nodes: Sequence[_Node], profile: SourceProfile) -> list[str]:
    pattern = compile_anchor(profile.anchor)
    if profile.kind not in KINDS or profile.container not in CONTAINERS:
        raise ProfileError("unknown kind or container")
    start = None
    for i, n in enumerate(nodes):
        if n.kind == "h" and pattern.search(n.text[:MAX_HEADING_CHARS]):
            start = i
            break
    if start is None:
        return []
    level = nodes[start].level
    wanted = {"tr"} if profile.container == "table_after_heading" else {"li"}
    if profile.kind in ("FEES", "PROCESSING"):
        wanted = {"li", "tr", "p"}
    out: list[str] = []
    seen: set[str] = set()
    for n in nodes[start + 1:]:
        if n.kind == "h" and n.level <= level:
            break
        if n.kind in wanted:
            text = clean_text(n.text)
            key = fold(text)
            if text and key not in seen:
                seen.add(key)
                out.append(text)
                if len(out) >= profile.max_items:
                    break
    return out


# ----------------------------------------------------------------------------- fees and delays

_CUR = r"(?:EUR|USD|GBP|CAD|AED|CHF|JPY|THB|TRY|EGP|€|\$|£)"
_NUM = r"\d{1,5}(?:[.,]\d{1,2})?"
_FEE_RE = re.compile(rf"({_CUR})\s?({_NUM})|({_NUM})\s?(euros?|{_CUR})", re.IGNORECASE)
_DELAY_RE = re.compile(
    r"(\d{1,3})\s{0,3}(?:jours? ouvres?|jours? ouvrables?|jours?|days?|calendar days?|working days?)", re.IGNORECASE
)
_FEE_WORDS = ("frais", "fee", "tarif", "droit", "price", "cost", "montant", "redevance")
_DELAY_WORDS = ("delai", "processing", "traitement", "decision", "within", "dans un delai")
_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP", "euro": "EUR", "euros": "EUR"}


def _windows(text: str, words: Iterable[str]) -> list[str]:
    """Slices of `text` within WINDOW chars of a keyword (str.find only, bounded hits)."""
    low = text  # already folded by the caller
    out: list[str] = []
    for w in words:
        pos, hits = 0, 0
        while hits < MAX_HITS:
            i = low.find(w, pos)
            if i < 0:
                break
            out.append(low[max(0, i - WINDOW): i + len(w) + WINDOW])
            pos = i + len(w)
            hits += 1
    return out


def _to_decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return None


def parse_fees(items: Sequence[str]) -> list[FeeFact]:
    out: list[FeeFact] = []
    seen: set[tuple[Decimal, str]] = set()
    for item in items:
        folded = fold(item)
        for win in _windows(folded, _FEE_WORDS):
            for m in _FEE_RE.finditer(win):
                cur_raw = (m.group(1) or m.group(4) or "").lower()
                amt = _to_decimal(m.group(2) or m.group(3) or "")
                cur = _SYMBOLS.get(cur_raw, cur_raw.upper())
                if amt is None or amt <= 0 or amt > 100_000 or len(cur) != 3 or (amt, cur) in seen:
                    continue
                seen.add((amt, cur))
                out.append(FeeFact(amount=amt, currency=cur, context=clean_text(item, 160)))
                if len(out) >= 20:
                    return out
    return out


def parse_delays(items: Sequence[str]) -> list[DelayFact]:
    out: list[DelayFact] = []
    seen: set[int] = set()
    for item in items:
        folded = fold(item)
        for win in _windows(folded, _DELAY_WORDS):
            for m in _DELAY_RE.finditer(win):
                days = int(m.group(1))
                if not 0 < days <= 365 or days in seen:
                    continue
                seen.add(days)
                out.append(DelayFact(days=days, context=clean_text(item, 160)))
                if len(out) >= 20:
                    return out
    return out


def reconcile_number(extracted: Sequence[Decimal | int], curated: Decimal | int | None) -> tuple[Decimal | int | None, bool]:
    """(value to show, conflict). An extracted value is shown only if it equals the curated one or none is curated.

    With a curated value that no extracted value equals, the curated value is kept and conflict is True (the caller
    shows both and the `VISA_SOURCE_CHANGED` warning). With several extracted values and no curated one, none is
    chosen (ambiguous): (None, False).
    """
    if curated is None:
        uniq = list(dict.fromkeys(extracted))
        return (uniq[0], False) if len(uniq) == 1 else (None, False)
    if not extracted:
        return curated, False
    return curated, not any(Decimal(str(e)) == Decimal(str(curated)) for e in extracted)


# ----------------------------------------------------------------------------- page entry point


def extract_page(
    html_text: str, profile: SourceProfile, *, final_url: str | None = None, today: date | None = None,
    fetched_at: datetime | None = None,
) -> ExtractedFacts:
    """Parse one page into `ExtractedFacts`. `items` is empty when the anchor heading is absent (JS shell, wrong page)."""
    nodes = scan_html(html_text)
    items = extract_items(nodes, profile)
    return ExtractedFacts(
        source_id=profile.id,
        final_url=final_url or profile.url,
        kind=profile.kind,
        items=items,
        content_hash=block_hash(items),
        fees=parse_fees(items) if profile.kind == "FEES" else [],
        delays=parse_delays(items) if profile.kind == "PROCESSING" else [],
        checked=today or (fetched_at.date() if fetched_at else date.today()),
        fetched_at=fetched_at,
    )


def page_changed(facts: ExtractedFacts, profile: SourceProfile) -> bool:
    """True when a baseline hash exists and the extracted block no longer matches it."""
    return bool(facts.items) and profile.content_hash is not None and facts.content_hash != profile.content_hash


# ----------------------------------------------------------------------------- alias matching

_STOP = frozenset(
    "de du des la le les l d un une et ou a au aux en pour par sur the an and or of to for in on with your votre vos".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> frozenset[str]:
    return frozenset(t for t in _TOKEN_RE.findall(fold(text)[:600]) if t not in _STOP)


@dataclass(frozen=True)
class DocAliases:
    doc_id: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class MatchResult:
    matched: dict[str, str]  # doc_id -> the official item text that confirms it
    unmatched: tuple[str, ...]  # "Also listed on the official page"


def match_documents(items: Sequence[str], catalogue: Iterable[DocAliases], threshold: float = ALIAS_THRESHOLD) -> MatchResult:
    """An item confirms a document when at least `threshold` of an alias's tokens appear in the item (accent-folded).

    The first alias hit wins per item; a document keeps its first confirming item. Linear in total tokens.
    """
    alias_tokens = [(d.doc_id, [t for a in d.aliases if (t := tokens(a))]) for d in catalogue]
    matched: dict[str, str] = {}
    unmatched: list[str] = []
    for item in items:
        item_tokens = tokens(item)
        hit: str | None = None
        for doc_id, alist in alias_tokens:
            if any(len(a & item_tokens) / len(a) >= threshold for a in alist):
                hit = doc_id
                break
        if hit is None:
            unmatched.append(item)
        else:
            matched.setdefault(hit, item)
    return MatchResult(matched=matched, unmatched=tuple(unmatched))
