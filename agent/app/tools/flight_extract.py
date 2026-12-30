"""Deterministic price extraction for flight research (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.5.5).

No LLM, no network. Every input is bounded and every regex is linear on bounded input:

* currency tokens are located with one simple alternation, then the number next to the sym is
  matched on a short (<= 40 char) slice, so cost is O(tokens * 40) and tokens are capped;
* HTML is scanned with ``str.find`` and tag-shaped regexes with a bounded body (no lazy ``.*?``);
* JSON-LD blocks are capped in size (100 KB), count (20) and depth (20).

``PriceObservation`` objects are built here but never trusted for picks until
``flag_outliers`` has run. ``amount_converted`` is left for the caller (FxService).
"""

from __future__ import annotations

import html as html_lib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from statistics import median
from typing import Any
from urllib.parse import urlsplit

from app.models.common import Money, Source
from app.models.sections import BagsStated, ExtractionMethod, ObservedTripKind, PriceObservation, PriceScope
from app.services import flight_data as fd
from app.services.flight_figure import CABIN_MULTIPLIERS  # noqa: F401  (single table, A8.1)

# ----------------------------------------------------------------------------- bounds

MAX_HTML_CHARS = 2_000_000
MAX_PAGE_TEXT_CHARS = 200_000
MAX_SNIPPET_CHARS = 300
MAX_JSONLD_BLOCK_CHARS = 100_000
MAX_JSONLD_BLOCKS = 20
MAX_JSON_DEPTH = 20
MAX_JSON_NODES = 5_000
MAX_SCRIPT_TAGS_SCANNED = 200
MAX_CURRENCY_TOKENS = 500
MAX_OBSERVATIONS = 100
MAX_TAGS_SCANNED = 20_000
MAX_CONTEXT_CHARS = 160
MAX_AMOUNT = Decimal("1000000")

OUTLIER_USD_PER_KM = (Decimal("0.02"), Decimal("1.2"))
OUTLIER_MEDIAN_FACTOR = Decimal(3)

# ----------------------------------------------------------------------------- currency tables

_ISO = (
    "USD EUR GBP AED CAD AUD NZD CHF JPY CNY INR SGD HKD SAR QAR KWD BHD OMR EGP TRY ZAR BRL MXN "
    "THB MYR IDR PHP KRW SEK NOK DKK PLN CZK HUF MAD JOD ILS"
).split()
ISO_CODES: frozenset[str] = frozenset(_ISO)

_PREFIXED_DOLLAR = {
    "US$": "USD",
    "CA$": "CAD",
    "C$": "CAD",
    "A$": "AUD",
    "AU$": "AUD",
    "NZ$": "NZD",
    "S$": "SGD",
    "HK$": "HKD",
}
_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}
_DOLLAR_TLD = {
    "au": "AUD",
    "ca": "CAD",
    "nz": "NZD",
    "sg": "SGD",
    "hk": "HKD",
    "mx": "MXN",
    "us": "USD",
}
_DOLLAR_LOCALE = {"AU": "AUD", "CA": "CAD", "NZ": "NZD", "SG": "SGD", "HK": "HKD", "MX": "MXN", "US": "USD"}
_YEN_TLD = {"cn": "CNY", "jp": "JPY"}
ASSUMED_USD = "$_assumed_usd"

_ISO_ALT = "|".join(_ISO)
# One sym: longest dollar prefixes first, then single symbols, then ISO codes with letter guards.
_CUR_TOKEN = re.compile(
    r"(?P<cur>US\$|CA\$|AU\$|NZ\$|HK\$|C\$|A\$|S\$|[$€£¥₹]|(?<![A-Za-z])(?:" + _ISO_ALT + r")(?![A-Za-z]))"
)

# Number: grouped thousands (bounded to 3 groups) or a plain run of <= 7 digits, optional decimals.
_AMT = r"(?:\d{1,3}(?:[,.   ]\d{3}){1,3}(?:[.,]\d{1,2})?|\d{1,7}(?:[.,]\d{1,2})?)"
_AMT_RE = re.compile(r"(?P<amt>" + _AMT + r")")
_PREFIX_AMT_RE = re.compile(r"\s{0,2}(?P<amt>" + _AMT + r")")
_SUFFIX_AMT_RE = re.compile(r"(?P<amt>" + _AMT + r")\s{0,2}$")
_RANGE_RE = re.compile(
    r"\s{0,2}(?:-|–|—|to)\s{0,2}(?:US\$|CA\$|AU\$|NZ\$|HK\$|C\$|A\$|S\$|[$€£¥₹])?\s{0,2}(?P<amt>"
    + _AMT
    + r")"
)

_REJECT_AFTER = re.compile(
    r"\s{0,2}(?:miles?\b|mi\b|points?\b|pts\b|avios\b|km\b|%|/\s?(?:mo|month)\b|per\s{1,3}month\b)", re.I
)
_REJECT_NEAR = re.compile(r"tax(?:es)?\s{1,3}only|taxes\s{1,3}and\s{1,3}fees\s{1,3}only", re.I)

_ROUND_RE = re.compile(r"round[\s-]?trip|roundtrip|\breturn\b|\br/t\b", re.I)
_ONEWAY_RE = re.compile(r"one[\s-]?way|oneway|\bsingle\b|\bo/w\b", re.I)

_TAG_RE = re.compile(r"<[^<>]{0,2000}>")
_OPEN_TAG_RE = re.compile(r"<[A-Za-z][^<>]{0,2000}>")
_ATTR_RE = re.compile(r"([A-Za-z][A-Za-z0-9_:-]{0,40})\s{0,3}=\s{0,3}(?:\"([^\"]{0,2000})\"|'([^']{0,2000})')")
_WS_RE = re.compile(r"\s+")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")

_JSONLD_TYPES = frozenset({"Offer", "AggregateOffer", "Flight", "Product"})
_PRICE_KEYS = ("price", "lowPrice")


# ----------------------------------------------------------------------------- results


@dataclass
class ExtractionResult:
    observations: list[PriceObservation] = field(default_factory=list)
    # Codes such as "$_assumed_usd" the caller merges into the section's `missing` list.
    missing: list[str] = field(default_factory=list)


# ----------------------------------------------------------------------------- helpers


def sanitize_context(raw: str, limit: int = MAX_CONTEXT_CHARS) -> str:
    """Plain text only: entities decoded, script/style bodies and tags removed, <> dropped."""
    s = html_lib.unescape(raw[:4000])
    s = _strip_blocks(s, ("script", "style"))
    s = _TAG_RE.sub(" ", s)
    s = s.replace("<", " ").replace(">", " ")
    s = _CTRL_RE.sub(" ", s)
    s = _WS_RE.sub(" ", s).strip()
    return s[:limit]


def _strip_blocks(text: str, names: Iterable[str], max_blocks: int = 200) -> str:
    """Remove <name ...>...</name> blocks using str.find (linear, no backtracking)."""
    out = text
    for name in names:
        low = out.lower()
        parts: list[str] = []
        pos = 0
        opener, closer = "<" + name, "</" + name
        for _ in range(max_blocks):
            i = low.find(opener, pos)
            if i < 0:
                break
            j = low.find(closer, i)
            if j < 0:
                parts.append(out[pos:i])
                pos = len(out)
                break
            k = low.find(">", j)
            parts.append(out[pos:i])
            pos = len(out) if k < 0 else k + 1
        parts.append(out[pos:])
        out = " ".join(parts)
    return out


def html_to_text(html: str, limit: int = MAX_PAGE_TEXT_CHARS) -> str:
    """Visible-ish text of an HTML document (scripts/styles dropped), bounded."""
    s = _strip_blocks(html[:MAX_HTML_CHARS], ("script", "style", "noscript"))
    s = _TAG_RE.sub(" ", s)
    s = html_lib.unescape(s)
    s = _CTRL_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()[:limit]


_GROUPED_RE = re.compile(r"\d{1,7}|\d{1,3}(?:[,. ]\d{3}){1,3}")


def _grouped(s: str) -> bool:
    return _GROUPED_RE.fullmatch(s) is not None


def parse_amount(raw: str) -> Decimal | None:
    """Parse '1,234.56', '1.234,56', '1 234', '1.234', '850', '12,5' into a Decimal.

    A lone separator followed by exactly three digits is a thousands separator; followed by one
    or two digits it is a decimal separator. With both kinds present the last one is the decimal.
    """
    s = raw.strip().replace(" ", " ").replace(" ", " ")
    if not s or len(s) > 24 or not s[0].isdigit() or not s[-1].isdigit():
        return None
    has_comma, has_dot = "," in s, "." in s
    try:
        if has_comma and has_dot:
            dec = "," if s.rfind(",") > s.rfind(".") else "."
            int_part, frac = s.rsplit(dec, 1)
            if not (1 <= len(frac) <= 2) or not _grouped(int_part):
                return None
            s = re.sub(r"[,. ]", "", int_part) + "." + frac
        elif has_comma or has_dot:
            sep = "," if has_comma else "."
            n = s.count(sep)
            int_part, tail = s.rsplit(sep, 1)
            if n > 1 or len(tail) == 3:
                if not _grouped(s):
                    return None
                s = re.sub(r"[,. ]", "", s)
            elif len(tail) <= 2 and _grouped(int_part):
                s = re.sub(r"[ ]", "", int_part) + "." + tail
            else:
                return None
        else:
            if not _grouped(s):
                return None
            s = s.replace(" ", "")
        value = Decimal(s)
    except InvalidOperation:
        return None
    if value <= 0 or value > MAX_AMOUNT:
        return None
    return value.quantize(Decimal("0.01")) if value != value.to_integral() else value


def _host_of(source: Source) -> str:
    if source.domain:
        return source.domain.lower()
    try:
        return (urlsplit(source.url).hostname or "").lower()
    except ValueError:
        return ""


def _tld_of(host: str) -> str:
    return host.rsplit(".", 1)[-1] if "." in host else ""


def _resolve_currency(sym: str, host: str, locale: str | None, missing: set[str] | None) -> str | None:
    """Map a regex currency sym to an ISO code; '$' and '¥' are resolved from host/locale."""
    if sym in ISO_CODES:
        return sym
    if sym in _PREFIXED_DOLLAR:
        return _PREFIXED_DOLLAR[sym]
    if sym in _SYMBOLS:
        return _SYMBOLS[sym]
    tld = _tld_of(host)
    if sym == "¥":
        return _YEN_TLD.get(tld, "JPY")
    if sym == "$":
        if tld in _DOLLAR_TLD:
            return _DOLLAR_TLD[tld]
        if locale and re.search(r"[-_]", locale):
            region = re.split(r"[-_]", locale)[-1].upper()
            if region in _DOLLAR_LOCALE:
                return _DOLLAR_LOCALE[region]
        if missing is not None:
            missing.add(ASSUMED_USD)
        return "USD"
    return None


def _guess_trip_kind(window: str, center: int) -> ObservedTripKind:
    """Nearest trip-kind phrase within the window (caller passes a +-40 char window)."""
    best: tuple[int, ObservedTripKind] | None = None
    for rx, kind in ((_ROUND_RE, ObservedTripKind.ROUND_TRIP), (_ONEWAY_RE, ObservedTripKind.ONE_WAY)):
        for m in rx.finditer(window):
            d = abs(m.start() - center)
            if best is None or d < best[0]:
                best = (d, kind)
    return best[1] if best else ObservedTripKind.UNKNOWN


def _make(
    amount: Decimal,
    currency: str,
    source: Source,
    method: ExtractionMethod,
    context: str,
    trip_kind: ObservedTripKind,
) -> PriceObservation | None:
    try:
        return PriceObservation(
            amount=Money(amount=amount, currency=currency),
            trip_kind=trip_kind,
            source=source,
            extraction=method,
            context=sanitize_context(context),
        )
    except ValueError:
        return None


def _dedupe(obs: list[PriceObservation]) -> list[PriceObservation]:
    seen: set[tuple[Decimal, str, str, str]] = set()
    out: list[PriceObservation] = []
    for o in obs:
        key = (o.amount.amount, o.amount.currency, o.trip_kind.value, o.extraction.value)
        if key in seen:
            continue
        seen.add(key)
        out.append(o)
        if len(out) >= MAX_OBSERVATIONS:
            break
    return out


# ----------------------------------------------------------------------------- A16: facts stated next to a price

WINDOW_SNIPPET = 80
WINDOW_PAGE = 120
_DETAIL_TEXT_CAP = 2000
_MON = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_NONSTOP_WORD = re.compile(r"\bnon[\s-]?stop\b|\bdirect\b", re.I)
_NEG_BEFORE = re.compile(r"\b(?:no|not|without)\s{1,3}$", re.I)
_STOPS_RE = re.compile(r"\b(\d|one|two|three)\s{1,3}stops?\b", re.I)
_STOP_WORDS = {"one": 1, "two": 2, "three": 3}
_VIA_RE = re.compile(r"\s{0,2}(?:in|via|at)\s{1,3}([A-Z][A-Za-z.'-]{1,25}(?:\s{1,2}[A-Z][A-Za-z.'-]{1,25}){0,2})(?:\s{0,2}\(([A-Z]{3})\))?")
_VIA_CODE_RE = re.compile(r"\s{0,2}(?:in|via|at)\s{1,3}\(?([A-Z]{3})\)?\b")
_DURATION_RE = re.compile(
    r"\b(\d{1,2})\s{0,2}(?:h|hr|hrs|hours?)\b(?:\s{0,2}(\d{1,2})\s{0,2}(?:m|min|mins|minutes?)\b)?", re.I
)
_TIMES_RE = re.compile(
    r"\b(\d{1,2}):(\d{2})\s{0,2}([ap]m)?\s{0,2}(?:-|–|—|to)\s{0,2}(\d{1,2}):(\d{2})\s{0,2}([ap]m)?(\s{0,2}\+\s{0,2}1\b)?",
    re.I,
)
_BAG_PATTERNS: tuple[tuple[re.Pattern[str], BagsStated], ...] = (
    (re.compile(r"checked\s{1,3}bag(?:gage)?s?\s{1,3}(?:is\s{1,3}|are\s{1,3})?included|\b\d{1,2}\s{0,2}kg\s{1,3}(?:checked\s{1,3})?(?:bag(?:gage)?\s{1,3})?included", re.I), BagsStated.CHECKED_INCLUDED),
    (re.compile(r"carry[\s-]?on\s{1,3}only|hand\s{1,3}bag(?:gage)?\s{1,3}only|cabin\s{1,3}bag\s{1,3}only|personal\s{1,3}item\s{1,3}only", re.I), BagsStated.CABIN_ONLY),
    (re.compile(r"bag(?:gage)?s?\s{1,3}not\s{1,3}included|no\s{1,3}checked\s{1,3}bag", re.I), BagsStated.NOT_INCLUDED),
)
_PP_RE = re.compile(r"\bper\s{1,3}(?:person|adult|passenger|traveller|traveler)\b|\bpp\b|\bp\.p\.", re.I)
_TOTAL_N_RE = re.compile(r"\bfor\s{1,3}(\d{1,2})\s{1,3}(?:travell?ers|passengers|adults|people|persons)\b", re.I)
_TOTAL_RE = re.compile(r"\btotal\b", re.I)
_DATES_RE = re.compile(
    rf"\b({_MON})[a-z]{{0,6}}\.?\s{{0,2}}(\d{{1,2}})(?:\s{{0,2}}(?:-|–|to)\s{{0,2}}(?:(?:{_MON})[a-z]{{0,6}}\.?\s{{0,2}})?\d{{1,2}})?\b",
    re.I,
)
_MON_LIST = _MON.split("|")


@dataclass(frozen=True)
class Details:
    """Facts stated in the text around one price. Every field is None/empty unless the text states it."""

    carriers: tuple[str, ...] = ()
    stops: int | None = None
    via_iata: tuple[str, ...] = ()
    duration_minutes: int | None = None
    depart_time: str | None = None
    arrive_time: str | None = None
    arrive_next_day: bool | None = None
    bags: BagsStated | None = None
    scope: PriceScope | None = None
    scope_stated: bool = False
    scope_n: int | None = None
    travel_dates_text: str | None = None


@lru_cache
def _place_index() -> dict[str, str | None]:
    """Exact lower-case city or short airport name -> IATA; None when the name is ambiguous."""
    idx: dict[str, str | None] = {}
    for a in fd.load_airports().values():
        names = {a.city.lower()}
        short = fd.airport_short_name(a.iata)
        if short:
            names.add(short.lower())
        for n in names:
            if n in idx and idx[n] != a.iata:
                idx[n] = None
            else:
                idx.setdefault(n, a.iata)
    return idx


def _resolve_via(text: str, end: int) -> str | None:
    m = _VIA_CODE_RE.match(text, end, min(len(text), end + 40))
    if m and fd.get_airport(m.group(1)) is not None:
        return m.group(1)
    m = _VIA_RE.match(text, end, min(len(text), end + 80))
    if not m:
        return None
    if m.group(2) and fd.get_airport(m.group(2)) is not None:
        return m.group(2)
    words = m.group(1).split()
    for n in range(len(words), 0, -1):
        hit = _place_index().get(" ".join(words[:n]).lower())
        if hit:
            return hit
    return None


def _hhmm(h: str, mnt: str, ampm: str | None) -> str | None:
    hh, mm = int(h), int(mnt)
    if mm > 59:
        return None
    if ampm:
        if not 1 <= hh <= 12:
            return None
        hh = hh % 12 + (12 if ampm.lower() == "pm" else 0)
    elif hh > 23:
        return None
    return f"{hh:02d}:{mm:02d}"


def extract_details(
    text: str,
    price_span: tuple[int, int],
    *,
    whole: bool = False,
    page: bool = False,
    other_spans: Iterable[tuple[int, int]] = (),
    month: str | None = None,
    carriers_fn: Any = None,
) -> Details:
    """Facts stated near ONE price (A16.2.2). Window: the whole text when `whole` (a snippet holding exactly one price),
    else +-80 chars (+-120 for page text) around the price. If another price lies inside the window, nothing can be tied
    to this price and an empty `Details` is returned. Bounded, linear regexes on at most 2000 chars; nothing is inferred."""
    text = text[:_DETAIL_TEXT_CAP]
    a, b = price_span
    if whole:
        lo, hi = 0, len(text)
    else:
        w = WINDOW_PAGE if page else WINDOW_SNIPPET
        lo, hi = max(0, a - w), min(len(text), b + w)
    for s, e in other_spans:
        if (s, e) != (a, b) and s < hi and lo < e:
            return Details()
    win = text[lo:hi]
    center = (a + b) // 2 - lo

    carriers: tuple[str, ...] = ()
    if carriers_fn is not None:
        carriers = tuple(carriers_fn(win)[:2])

    stops: int | None = None
    via: tuple[str, ...] = ()
    m = _STOPS_RE.search(win)
    if m:
        v = m.group(1).lower()
        stops = _STOP_WORDS.get(v) if v in _STOP_WORDS else int(v)
        if stops == 1:
            hit = _resolve_via(win, m.end())
            via = (hit,) if hit else ()
    else:
        for nm in _NONSTOP_WORD.finditer(win):
            if not _NEG_BEFORE.search(win[max(0, nm.start() - 8):nm.start()]):
                stops = 0
                break

    duration: int | None = None
    dm = _DURATION_RE.search(win)
    if dm:
        mins = int(dm.group(1)) * 60 + (int(dm.group(2)) if dm.group(2) else 0)
        duration = mins if 20 <= mins <= 2880 else None

    dep = arr = None
    next_day: bool | None = None
    tm = _TIMES_RE.search(win)
    if tm:
        dep, arr = _hhmm(tm.group(1), tm.group(2), tm.group(3)), _hhmm(tm.group(4), tm.group(5), tm.group(6))
        if dep is None or arr is None:
            dep = arr = None
        elif tm.group(7):
            next_day = True

    bags: BagsStated | None = None
    best: int | None = None
    for rx, kind in _BAG_PATTERNS:
        for bm in rx.finditer(win):
            d = abs(bm.start() - center)
            if best is None or d < best:
                best, bags = d, kind

    scope: PriceScope | None = None
    stated = False
    n: int | None = None
    nm2 = _TOTAL_N_RE.search(win)
    if nm2 and int(nm2.group(1)) >= 1:
        scope, stated, n = PriceScope.TOTAL_ALL_TRAVELERS, True, int(nm2.group(1))
    elif _PP_RE.search(win):
        scope, stated = PriceScope.PER_PERSON, True
    elif _TOTAL_RE.search(win):
        scope, stated = PriceScope.TOTAL_ALL_TRAVELERS, True

    dates: str | None = None
    if month:
        mon = _MON_LIST[int(month.split("-")[1]) - 1].lower()
        for dmm in _DATES_RE.finditer(win):
            if dmm.group(1).lower() == mon:
                dates = re.sub(r"\s+", " ", dmm.group(0)).strip()[:40]
                break

    return Details(carriers, stops, via, duration, dep, arr, next_day, bags, scope, stated, n, dates)


def apply_details(o: PriceObservation, d: Details) -> PriceObservation:
    """Attach stated facts. TOTAL with a stated N is divided by N; TOTAL with no N cannot be a per-person figure, so the
    observation is flagged and never enters a range."""
    upd: dict[str, Any] = {
        "carriers": list(d.carriers), "stops": d.stops, "via_iata": list(d.via_iata),
        "duration_minutes": d.duration_minutes, "depart_time": d.depart_time, "arrive_time": d.arrive_time,
        "arrive_next_day": d.arrive_next_day, "bags": d.bags, "scope_stated": d.scope_stated,
        "travel_dates_text": d.travel_dates_text,
    }
    if d.scope is PriceScope.TOTAL_ALL_TRAVELERS:
        if d.scope_n:
            per = (o.amount.amount / d.scope_n).quantize(Decimal("0.01"))
            upd["amount"] = Money(amount=per, currency=o.amount.currency)
            upd["scope"] = PriceScope.PER_PERSON
            upd["context"] = sanitize_context(f"Shown for {d.scope_n} travellers, divided by {d.scope_n}. {o.context}")
        else:
            upd["scope"] = PriceScope.TOTAL_ALL_TRAVELERS
            upd["outlier"] = True
    elif d.scope is PriceScope.PER_PERSON:
        upd["scope"] = PriceScope.PER_PERSON
    try:
        return o.model_copy(update=upd)
    except ValueError:
        return o


# ----------------------------------------------------------------------------- regex extraction


def _regex_scan(
    text: str,
    source: Source,
    method: ExtractionMethod,
    locale: str | None,
    missing: set[str] | None,
    month: str | None = None,
    carriers_fn: Any = None,
) -> list[PriceObservation]:
    host = _host_of(source)
    out: list[PriceObservation] = []
    used_spans: list[tuple[int, int]] = []
    spans_for: list[tuple[int, int]] = []

    def taken(a: int, b: int) -> bool:
        return any(a < e and s < b for s, e in used_spans)

    for count, tok in enumerate(_CUR_TOKEN.finditer(text)):
        if count >= MAX_CURRENCY_TOKENS or len(out) >= MAX_OBSERVATIONS:
            break
        sym = tok.group("cur")
        cur_pos = tok.start()
        pre = _PREFIX_AMT_RE.match(text, tok.end(), min(len(text), tok.end() + 40))
        amounts: list[tuple[str, int, int]] = []
        if pre:
            amounts.append((pre.group("amt"), pre.start("amt"), pre.end("amt")))
            rng = _RANGE_RE.match(text, pre.end("amt"), min(len(text), pre.end("amt") + 40))
            if rng:
                amounts.append((rng.group("amt"), rng.start("amt"), rng.end("amt")))
        else:
            lo = max(0, cur_pos - 24)
            suf = _SUFFIX_AMT_RE.search(text[lo:cur_pos])
            if suf:
                amounts.append((suf.group("amt"), lo + suf.start("amt"), lo + suf.end("amt")))
        for raw, a, b in amounts:
            if taken(a, b):
                continue
            value = parse_amount(raw)
            if value is None:
                continue
            if _REJECT_AFTER.match(text, b, min(len(text), b + 20)):
                continue
            win_lo, win_hi = max(0, a - 60), min(len(text), b + 60)
            window = text[win_lo:win_hi]
            if _REJECT_NEAR.search(window):
                continue
            currency = _resolve_currency(sym, host, locale, missing)
            if currency is None:
                continue
            lo40, hi40 = max(0, a - 40), min(len(text), b + 40)
            kind = _guess_trip_kind(text[lo40:hi40], a - lo40)
            o = _make(value, currency, source, method, window, kind)
            if o is not None:
                used_spans.append((a, b))
                spans_for.append((a, b))
                out.append(o)
    return _with_details(text, out, spans_for, method, month, carriers_fn)


def _with_details(
    text: str, obs: list[PriceObservation], spans: list[tuple[int, int]], method: ExtractionMethod,
    month: str | None, carriers_fn: Any,
) -> list[PriceObservation]:
    whole = method is ExtractionMethod.SNIPPET_REGEX and len(obs) == 1
    out: list[PriceObservation] = []
    for i, (o, sp) in enumerate(zip(obs, spans, strict=True)):
        d = extract_details(
            text, sp, whole=whole, page=method is not ExtractionMethod.SNIPPET_REGEX, other_spans=spans, month=month,
            carriers_fn=carriers_fn,
        )
        o = apply_details(o, d)
        if month and _names_other_month(text, i, spans, month):
            o = o.model_copy(update={"names_other_month": True})
        out.append(o)
    return out


_MONTH_WORD_RE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b",
    re.I,
)
_MONTH_NEAR = 60
_MONTH_PREFIXES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _names_other_month(text: str, i: int, spans: list[tuple[int, int]], month: str) -> bool:
    """True when the month word nearest to price `i` (before it, else after it; within 60 chars and never past a
    neighbouring price) is not the scanned month "YYYY-MM". One snippet that lists several months with a price each must
    not give every month the cheapest price (month hint only)."""
    try:
        want = int(month[5:7])
    except ValueError:
        return False
    a, b = spans[i]
    lo = spans[i - 1][1] if i > 0 else 0
    hi = spans[i + 1][0] if i + 1 < len(spans) else len(text)
    before = list(_MONTH_WORD_RE.finditer(text[max(lo, a - _MONTH_NEAR):a]))
    if before:
        word = before[-1].group(1)
    else:
        m = _MONTH_WORD_RE.search(text[b:min(hi, b + _MONTH_NEAR)])
        if m is None:
            return False
        word = m.group(1)
    return _MONTH_PREFIXES.index(word[:3].lower()) + 1 != want


def extract_snippet_regex(
    text: str, source: Source, *, locale: str | None = None, missing: set[str] | None = None,
    month: str | None = None, carriers_fn: Any = None,
) -> list[PriceObservation]:
    """Regex extraction over a SearXNG snippet (first 300 chars only)."""
    if not text:
        return []
    return _dedupe(_regex_scan(text[:MAX_SNIPPET_CHARS], source, ExtractionMethod.SNIPPET_REGEX, locale, missing, month, carriers_fn))


def extract_page_regex(
    text: str, source: Source, *, locale: str | None = None, missing: set[str] | None = None,
    month: str | None = None, carriers_fn: Any = None,
) -> list[PriceObservation]:
    """Regex extraction over page text (first 200 KB only)."""
    if not text:
        return []
    return _dedupe(_regex_scan(text[:MAX_PAGE_TEXT_CHARS], source, ExtractionMethod.PAGE_REGEX, locale, missing, month, carriers_fn))


# ----------------------------------------------------------------------------- JSON-LD


def _jsonld_blocks(html: str) -> list[str]:
    """Collect <script type=application/ld+json> bodies with find(); oversize blocks are skipped."""
    low = html.lower()
    blocks: list[str] = []
    pos = 0
    for _ in range(MAX_SCRIPT_TAGS_SCANNED):
        i = low.find("<script", pos)
        if i < 0 or len(blocks) >= MAX_JSONLD_BLOCKS:
            break
        gt = low.find(">", i)
        if gt < 0:
            break
        end = low.find("</script", gt)
        close = len(low) if end < 0 else end
        pos = close + 1
        head = low[i : gt + 1]
        if len(head) > 2000 or "ld+json" not in head:
            continue
        body = html[gt + 1 : close]
        if len(body) > MAX_JSONLD_BLOCK_CHARS:
            continue
        blocks.append(body.strip())
    return blocks


def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int | float):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return None
        return d if 0 < d <= MAX_AMOUNT else None
    if isinstance(v, str) and len(v) <= 24:
        s = v.strip()
        try:
            d = Decimal(s)
        except InvalidOperation:
            return parse_amount(s)
        return d if 0 < d <= MAX_AMOUNT else None
    return None


def _types(node: dict[str, Any]) -> set[str]:
    t = node.get("@type")
    if isinstance(t, str):
        return {t.rsplit("/", 1)[-1]}
    if isinstance(t, list):
        return {x.rsplit("/", 1)[-1] for x in t if isinstance(x, str)}
    return set()


def _text_field(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _iso_hhmm(v: Any) -> tuple[str | None, str | None]:
    """'2027-05-12T08:35:00+02:00' -> ('2027-05-12', '08:35'); anything else -> (None, None)."""
    if not isinstance(v, str):
        return None, None
    m = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})", v[:40])
    return (m.group(1), f"{m.group(2)}:{m.group(3)}") if m else (None, None)


def _flight_details(node: dict[str, Any]) -> Details:
    """A16 T4: times, provider and nothing else, only when the Flight node states them."""
    d_date, dep = _iso_hhmm(node.get("departureTime"))
    a_date, arr = _iso_hhmm(node.get("arrivalTime"))
    if dep is None or arr is None:
        dep = arr = None
    next_day = True if (d_date and a_date and a_date > d_date and dep and arr) else None
    prov = node.get("provider") or node.get("airline")
    name = _text_field(prov.get("name")) if isinstance(prov, dict) else ""
    name = sanitize_context(name, 60)
    return Details(carriers=(name,) if name else (), depart_time=dep, arrive_time=arr, arrive_next_day=next_day)


def _walk_jsonld(doc: Any) -> list[tuple[Decimal, str, str, Details]]:
    """Iterative walk with depth guard; returns (amount, currency, context, flight details). Depth > 20 rejects all."""
    found: list[tuple[Decimal, str, str, Details]] = []
    # (node, depth, inherited currency, inherited context, inherited flight details)
    stack: list[tuple[Any, int, str, str, Details]] = [(doc, 1, "", "", Details())]
    visited = 0
    while stack:
        node, depth, cur, ctx, det = stack.pop()
        visited += 1
        if depth > MAX_JSON_DEPTH:
            return []
        if visited > MAX_JSON_NODES:
            break
        if isinstance(node, list):
            stack.extend((x, depth + 1, cur, ctx, det) for x in node if isinstance(x, dict | list))
            continue
        if not isinstance(node, dict):
            continue
        types = _types(node)
        node_cur = _text_field(node.get("priceCurrency")) or cur
        spec = node.get("priceSpecification")
        spec_d = spec[0] if isinstance(spec, list) and spec and isinstance(spec[0], dict) else spec
        node_ctx = ctx
        node_det = det
        if "Flight" in types:
            node_det = _flight_details(node)
        if types & {"Flight", "Product"}:
            name = _text_field(node.get("name"))
            dep = node.get("departureAirport")
            arr = node.get("arrivalAirport")
            route = ""
            if isinstance(dep, dict) and isinstance(arr, dict):
                route = f"{_text_field(dep.get('iataCode'))} to {_text_field(arr.get('iataCode'))}"
            node_ctx = " ".join(p for p in (name, route, _text_field(node.get("description"))[:80]) if p)
        if types & {"Offer", "AggregateOffer"}:
            offer_ctx = " ".join(p for p in (node_ctx, _text_field(node.get("name"))) if p) or "Offer"
            price_src: dict[str, Any] = node
            currency = node_cur
            if isinstance(spec_d, dict):
                if not any(node.get(k) is not None for k in _PRICE_KEYS):
                    price_src = spec_d
                currency = _text_field(spec_d.get("priceCurrency")) or currency
            for key in _PRICE_KEYS:
                amount = _num(price_src.get(key))
                if amount is not None and currency:
                    found.append((amount, currency, offer_ctx, node_det))
                    break
        stack.extend((v, depth + 1, node_cur, node_ctx, node_det) for v in node.values() if isinstance(v, dict | list))
    return found


def extract_json_ld(html: str, source: Source) -> list[PriceObservation]:
    out: list[PriceObservation] = []
    for body in _jsonld_blocks(html[:MAX_HTML_CHARS]):
        try:
            doc = json.loads(body)
        except (ValueError, RecursionError):
            continue
        for amount, currency, ctx, det in _walk_jsonld(doc):
            if len(currency) != 3 or not currency.isalpha():
                continue
            kind = _guess_trip_kind(ctx, 0) if ctx else ObservedTripKind.UNKNOWN
            o = _make(amount, currency.upper(), source, ExtractionMethod.JSON_LD, ctx, kind)
            if o is not None:
                out.append(apply_details(o, det))
    return _dedupe(out)


# ----------------------------------------------------------------------------- microdata


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): m.group(2) if m.group(2) is not None else (m.group(3) or "") for m in _ATTR_RE.finditer(tag)}


def extract_microdata(html: str, source: Source) -> list[PriceObservation]:
    """itemprop=price (or lowPrice) paired with the nearest itemprop=priceCurrency."""
    html = html[:MAX_HTML_CHARS]
    prices: list[tuple[int, str, str]] = []  # (pos, raw value, context)
    currencies: list[tuple[int, str]] = []
    for n, m in enumerate(_OPEN_TAG_RE.finditer(html)):
        if n >= MAX_TAGS_SCANNED or (len(prices) >= 50 and len(currencies) >= 50):
            break
        tag = m.group(0)
        if "itemprop" not in tag.lower():
            continue
        a = _attrs(tag)
        prop = a.get("itemprop", "").strip().lower()
        if prop not in ("price", "lowprice", "pricecurrency"):
            continue
        value = a.get("content") or html[m.end() : m.end() + 40].split("<", 1)[0]
        value = html_lib.unescape(value).strip()
        if prop == "pricecurrency":
            currencies.append((m.start(), value.upper()))
        elif len(prices) < 50:
            ctx = html[max(0, m.start() - 80) : m.start()]
            prices.append((m.start(), value, ctx))
    out: list[PriceObservation] = []
    for pos, raw, ctx in prices:
        cur = None
        for cpos, c in sorted(currencies, key=lambda x: abs(x[0] - pos)):
            if abs(cpos - pos) <= 600 and len(c) == 3 and c.isalpha():
                cur = c
            break
        amount = _num(raw)
        if cur is None or amount is None:
            continue
        text_ctx = sanitize_context(ctx) or "microdata price"
        o = _make(amount, cur, source, ExtractionMethod.MICRODATA, text_ctx, _guess_trip_kind(text_ctx, 0))
        if o is not None:
            out.append(o)
    return _dedupe(out)


# ----------------------------------------------------------------------------- combined entry


def extract_from_html(
    html: str, source: Source, *, locale: str | None = None, month: str | None = None, carriers_fn: Any = None
) -> ExtractionResult:
    """JSON-LD, then microdata, then (only if neither found anything) regex over the page text."""
    html = html[:MAX_HTML_CHARS]
    missing: set[str] = set()
    obs = extract_json_ld(html, source) + extract_microdata(html, source)
    if not obs:
        obs = extract_page_regex(
            html_to_text(html), source, locale=locale, missing=missing, month=month, carriers_fn=carriers_fn
        )
    return ExtractionResult(_dedupe(obs), sorted(missing))


def extract_from_snippet(
    text: str, source: Source, *, locale: str | None = None, month: str | None = None, carriers_fn: Any = None
) -> ExtractionResult:
    missing: set[str] = set()
    obs = extract_snippet_regex(text, source, locale=locale, missing=missing, month=month, carriers_fn=carriers_fn)
    return ExtractionResult(obs, sorted(missing))


# ----------------------------------------------------------------------------- outlier filter


def _comparable(o: PriceObservation) -> tuple[Decimal, str]:
    m = o.amount_converted or o.amount
    return m.amount, m.currency


def flag_outliers(
    observations: list[PriceObservation],
    *,
    distance_km: float | None = None,
    cabin: str = "ECONOMY",
    usd_per_unit: Decimal | float | None = None,
) -> list[PriceObservation]:
    """Return copies with ``outlier`` set (A2.5.5 step 5). Outliers are kept, never picked.

    Compared value = ``amount_converted`` if present, else ``amount``. One-way values are doubled
    to a round-trip equivalent. Rules:

    * range: with ``distance_km``, a value outside ``[0.02, 1.2] USD/km x distance x 2 x cabin``
      is flagged. ``usd_per_unit`` is the USD value of one unit of the compared currency
      (default 1 when the currency is USD, otherwise the range check is skipped for that item);
    * median: within each currency (needs 3+ items), a value above 3x the median is flagged.
    """
    mult = CABIN_MULTIPLIERS.get(cabin.upper(), Decimal(1))
    flags = [False] * len(observations)
    rt_values: list[tuple[Decimal, str]] = []
    for o in observations:
        v, c = _comparable(o)
        rt_values.append((v * 2 if o.trip_kind == ObservedTripKind.ONE_WAY else v, c))

    if distance_km and distance_km > 0:
        base = Decimal(str(distance_km)) * 2 * mult
        lo, hi = OUTLIER_USD_PER_KM[0] * base, OUTLIER_USD_PER_KM[1] * base
        for i, (v, c) in enumerate(rt_values):
            if c == "USD":
                rate = Decimal(1) if usd_per_unit is None else Decimal(str(usd_per_unit))
            elif usd_per_unit is not None:
                rate = Decimal(str(usd_per_unit))
            else:
                continue
            usd = v * rate
            if usd < lo or usd > hi:
                flags[i] = True

    by_cur: dict[str, list[int]] = {}
    for i, (_, c) in enumerate(rt_values):
        by_cur.setdefault(c, []).append(i)
    for idxs in by_cur.values():
        if len(idxs) < 3:
            continue
        med = Decimal(str(median([rt_values[i][0] for i in idxs])))
        for i in idxs:
            if rt_values[i][0] > OUTLIER_MEDIAN_FACTOR * med:
                flags[i] = True

    return [o.model_copy(update={"outlier": o.outlier or f}) for o, f in zip(observations, flags, strict=True)]
