"""Deterministic menu parsing (A6.5b step 1 pre-pass). Pure: price tokens, diet keyword lines, menu link discovery.

The LLM (MENU_READ) never sees a whole page: only the diet-keyword and price lines selected here, at most 2 000 chars.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from html.parser import HTMLParser
from statistics import median
from urllib.parse import urljoin, urlsplit

from app.models.sections import PriceLevel
from app.services.cost_levels import CostRates

MAX_LINE = 200
MAX_LLM_CHARS = 2000
MIN_DISH_PRICE = Decimal("1")
MAX_DISH_PRICE = Decimal("500")
DISH_SHARE_OF_MEAL = Decimal("0.6")  # a main dish costs about 60% of a three-course meal's per-meal budget

_CCY = {"€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP", "$": "USD", "USD": "USD", "CHF": "CHF", "₺": "TRY", "TL": "TRY",
        "TRY": "TRY", "AED": "AED", "SAR": "SAR", "EGP": "EGP", "LBP": "LBP", "JOD": "JOD", "MAD": "MAD", "SEK": "SEK", "NOK": "NOK",
        "DKK": "DKK", "PLN": "PLN", "CZK": "CZK", "¥": "JPY", "JPY": "JPY", "THB": "THB", "₹": "INR", "INR": "INR"}
_SYM = "|".join(re.escape(k) for k in sorted(_CCY, key=len, reverse=True))
_NUM = r"(\d{1,3}(?:[.,]\d{2})?|\d{1,3}(?:[.,]\d{3})*)"
_PRICE_AFTER = re.compile(rf"(?<![\d.,]){_NUM}\s?({_SYM})(?![A-Za-z])")
_PRICE_BEFORE = re.compile(rf"(?<![A-Za-z])({_SYM})\s?{_NUM}(?![\d.,]?\d)")

# Positive diet keywords with common local-language aliases, by DietTag value. Whole-word, accent-insensitive.
DIET_KEYWORDS: dict[str, tuple[str, ...]] = {
    "VEGAN": ("vegan", "végétalien", "vegetalien", "vegano", "plant-based", "plant based"),
    "VEGETARIAN": ("vegetarian", "végétarien", "vegetarien", "vegetariano", "vegetarisch", "veggie"),
    "HALAL": ("halal", "hallal", "حلال"),
    "KOSHER": ("kosher", "casher", "kasher"),
    "GLUTEN_FREE": ("gluten-free", "gluten free", "sans gluten", "sin gluten", "glutenfrei", "senza glutine"),
    "LACTOSE_FREE": ("lactose-free", "lactose free", "sans lactose", "sin lactosa", "laktosefrei", "senza lattosio"),
}
_MENU_HINT = re.compile(r"(?i)menu|carte|speisekarte|men[uú]|food|cuisine|speisen")
_SKIP_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".doc", ".docx", ".zip")


def _fold(s: str) -> str:
    import unicodedata

    t = unicodedata.normalize("NFKD", s)
    return "".join(c for c in t if not unicodedata.combining(c)).casefold()


def _to_decimal(raw: str) -> Decimal | None:
    s = raw.strip()
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):  # thousands separators: 1.250 / 1,250
        s = re.sub(r"[.,]", "", s)
    else:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except ArithmeticError:
        return None


def price_tokens(text: str) -> list[tuple[Decimal, str]]:
    """(amount, ISO currency) for every price-looking token with a currency marker, 1..500 only."""
    out: list[tuple[Decimal, str]] = []
    for m in _PRICE_AFTER.finditer(text):
        amt, ccy = _to_decimal(m.group(1)), _CCY.get(m.group(2))
        if amt is not None and ccy and MIN_DISH_PRICE <= amt <= MAX_DISH_PRICE:
            out.append((amt, ccy))
    for m in _PRICE_BEFORE.finditer(text):
        amt, ccy = _to_decimal(m.group(2)), _CCY.get(m.group(1))
        if amt is not None and ccy and MIN_DISH_PRICE <= amt <= MAX_DISH_PRICE:
            out.append((amt, ccy))
    return out


@dataclass(frozen=True)
class PriceStats:
    currency: str
    low: Decimal
    median: Decimal
    high: Decimal
    count: int


def price_stats(tokens: Iterable[tuple[Decimal, str]], min_count: int = 3) -> PriceStats | None:
    """Min/median/max in the dominant currency; None below `min_count` tokens (a single price proves nothing)."""
    by: dict[str, list[Decimal]] = {}
    for amt, ccy in tokens:
        by.setdefault(ccy, []).append(amt)
    if not by:
        return None
    ccy = max(by, key=lambda c: (len(by[c]), c))
    vals = sorted(by[ccy])
    if len(vals) < min_count:
        return None
    return PriceStats(ccy, vals[0], Decimal(str(median(vals))), vals[-1], len(vals))


def price_level(median_usd: Decimal, rates: CostRates | None, tiers: tuple[CostRates, CostRates, CostRates] | None = None) -> PriceLevel:
    """Map a median dish price (USD) to a PriceLevel using `food_pp_day / 3` of the budget/mid/high tiers of the country.

    `tiers` = (budget, mid, high) CostRates for the same country; without them (no table) the level stays UNKNOWN.
    """
    if tiers is None:
        return PriceLevel.UNKNOWN
    b, m, h = (t.food_pp_day / 3 * DISH_SHARE_OF_MEAL for t in tiers)
    if median_usd <= b:
        return PriceLevel.BUDGET
    if median_usd <= m:
        return PriceLevel.MODERATE
    if median_usd <= h:
        return PriceLevel.EXPENSIVE
    return PriceLevel.VERY_EXPENSIVE


@dataclass
class MenuLines:
    diet_lines: list[tuple[str, frozenset[str]]] = field(default_factory=list)  # (line, diet tags it mentions)
    price_lines: list[str] = field(default_factory=list)

    def llm_text(self) -> str:
        """At most 2 000 chars: diet lines first, then price lines."""
        out: list[str] = []
        used = 0
        for line in [ln for ln, _ in self.diet_lines] + self.price_lines:
            if used + len(line) + 1 > MAX_LLM_CHARS:
                break
            out.append(line)
            used += len(line) + 1
        return "\n".join(out)


def diet_tags_in(line: str) -> frozenset[str]:
    f = _fold(line)
    hits = set()
    for tag, words in DIET_KEYWORDS.items():
        for w in words:
            if re.search(rf"(?<![a-z0-9]){re.escape(_fold(w))}(?:e|s|es|ne|nes)?(?![a-z0-9])", f):
                hits.add(tag)
                break
    return frozenset(hits)


def menu_lines(text: str, max_diet: int = 12, max_price: int = 12) -> MenuLines:
    """Diet-keyword lines and price lines from page text (one line each, <=200 chars, de-duplicated)."""
    res = MenuLines()
    seen: set[str] = set()
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if len(line) < 3 or len(line) > MAX_LINE or line.lower() in seen:
            continue
        tags = diet_tags_in(line)
        if tags and len(res.diet_lines) < max_diet:
            seen.add(line.lower())
            res.diet_lines.append((line, tags))
        elif price_tokens(line) and len(res.price_lines) < max_price:
            seen.add(line.lower())
            res.price_lines.append(line)
    return res


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None and len(self._text) < 20:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._text).strip()))
            self._href = None


def find_menu_link(html: str, base_url: str) -> str | None:
    """First same-host https link whose anchor text or path looks like a menu. PDFs and images are skipped (link only)."""
    base = urlsplit(base_url)
    p = _Links()
    try:
        p.feed(html[:600_000])
    except Exception:  # noqa: BLE001 - malformed HTML: no link
        return None
    for href, text in p.links[:400]:
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = urljoin(base_url, href)
        u = urlsplit(url)
        if u.scheme != "https" or (u.hostname or "").lower() != (base.hostname or "").lower() or u.username or u.password:
            continue
        if u.path.lower().endswith(_SKIP_EXT) or u.path.rstrip("/") == base.path.rstrip("/"):
            continue
        if _MENU_HINT.search(text) or _MENU_HINT.search(u.path):
            return url.split("#", 1)[0]
    return None
