"""LLM-written itinerary, dining and hotels tabs for hybrid mode (PLAN_AMENDMENT_FLIGHTS A2.11.2).

Everything the model sees is built here from enums and numbers (no names, DOB, passports, free text, allergy
text or accessibility data, no URLs). Everything the model returns is untrusted: it is parsed, cleaned, filtered
and mapped onto the existing section models by this module. The model can never supply a URL, a price, a rating,
opening hours or an address; links are built by the server through `tools.deeplinks` and `make_link`.

Validators return a `TabResult`. A rejected tab has `section=None` and an enum `reason`; the caller keeps the
rule-based section. Nothing in here logs prompt or output text.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.agents.base import _load_prompt
from app.agents.runtime import extract_json
from app.config import Settings
from app.models.brief import CityStop, TripBrief
from app.models.common import BudgetScope, Confidence, ContentOrigin, Link, LinkKind, Pace, Section
from app.models.request import PlanRequest
from app.models.sections import (
    CityStay,
    DiningSection,
    HotelRecommendation,
    HotelSection,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    Phrase,
    PlaceRef,
    PlaceSource,
    PriceLevel,
    Restaurant,
    TimeOfDay,
)
from app.orchestration.fallbacks import country_name
from app.orchestration.synthesizer import _DOMAIN_RE, _MD_LINK_RE, _URL_RE, clean_llm_text
from app.services.link_policy import OfficialDomains, make_link
from app.tools import deeplinks as dl

STEP_ITINERARY = "ITINERARY"
STEP_DINING = "DINING"
STEP_HOTELS = "HOTELS"
TAB_STEPS = (STEP_ITINERARY, STEP_DINING, STEP_HOTELS)
SECTION_FOR_STEP: dict[str, Section] = {
    STEP_ITINERARY: Section.ITINERARY,
    STEP_DINING: Section.DINING,
    STEP_HOTELS: Section.HOTELS,
}
PROMPT_FILE = {STEP_ITINERARY: "itinerary_ai.md", STEP_DINING: "dining_ai.md", STEP_HOTELS: "hotels_ai.md"}

# Reject reasons (enum-like strings, safe to log)
R_OK = "OK"
R_INVALID_JSON = "INVALID_JSON"
R_SHAPE = "BAD_SHAPE"
R_TOO_LONG = "TOO_LONG"
R_TOO_FEW_DAYS = "TOO_FEW_DAYS"
R_NO_ITEMS = "NO_ITEMS"
R_DIET = "DIET_VIOLATION"

PAYLOAD_MAX_TOKENS = 300
ITINERARY_MAX_CHARS = 7000
MIN_DAYS_PRESENT = 0.7
DIET_MAX_VIOLATION_RATE = 0.5

AI_LABEL = "AI-suggested, may not exist, verify."
ALLERGY_TIP = "Tell staff about your allergies in writing; menus and recipes change."
UNCHECKED_DIET_NOTE = "Not checked automatically; confirm with the restaurant."

_ITEMS_PER_DAY = {Pace.RELAXED: 2, Pace.BALANCED: 3, Pace.PACKED: 4}
_TIMES = ("MORNING", "MIDDAY", "AFTERNOON", "EVENING")


# ----------------------------------------------------------------------------- results


@dataclass
class TabResult:
    section: Any | None
    reason: str = R_OK
    urls: list[str] = field(default_factory=list)  # every server-built URL in the section (for provenance)
    kept: int = 0
    dropped: int = 0

    @property
    def ok(self) -> bool:
        return self.section is not None


def _reject(reason: str, kept: int = 0, dropped: int = 0) -> TabResult:
    return TabResult(section=None, reason=reason, kept=kept, dropped=dropped)


# ----------------------------------------------------------------------------- text hygiene

_MONEY_WORDS = re.compile(r"[$€£¥₹]|\b(?:price[sd]?|pricing|costs?|costing|fees?|euros?|dollars?|pounds)\b", re.I)
_ISO = r"(?:USD|EUR|GBP|CHF|AED|TRY|JPY|CAD|AUD|LBP|EGP|SAR|INR|MAD|TND|CNY|THB|MXN|BRL|ZAR)"
_MONEY_ISO = re.compile(rf"\b{_ISO}\s?\d|\d\s?{_ISO}\b")
_PCT = re.compile(r"\d\s?%|\bper ?cent\b", re.I)
_LONG_DIGITS = re.compile(r"\d{6,}")
_PHONE = re.compile(r"(?:\d[\s().-]?){9,}")
_CLOCK = re.compile(r"\b\d{1,2}[:h]\d{2}\b|\b\d{1,2}\s?(?:am|pm)\b", re.I)
_SCHEME = re.compile(r"\b(?:javascript|vbscript|data)\s*:", re.I)
_NULLISH = {"", "null", "none", "n/a", "na", "-"}
_RAW_BOUND = 600


def has_forbidden(raw: str) -> bool:
    """True if the raw (uncleaned) text holds a URL, domain, price, percentage, phone number or clock time."""
    raw = raw[:_RAW_BOUND]
    return bool(
        _URL_RE.search(raw)
        or _DOMAIN_RE.search(raw)
        or _MD_LINK_RE.search(raw)
        or _SCHEME.search(raw)
        or _MONEY_WORDS.search(raw)
        or _MONEY_ISO.search(raw)
        or _PCT.search(raw)
        or _LONG_DIGITS.search(raw)
        or _PHONE.search(raw)
        or _CLOCK.search(raw)
    )


def checked(raw: Any, cap: int) -> str | None:
    """Cleaned text, or None when the item must be dropped (non-string, URL, price, percentage, phone, clock time)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        return None
    if has_forbidden(raw):
        return None
    return clean_llm_text(raw[:_RAW_BOUND], cap)


def _nullish(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip().lower() in _NULLISH)


def _total_chars(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, dict):
        return sum(_total_chars(v) for v in value.values())
    if isinstance(value, list):
        return sum(_total_chars(v) for v in value)
    return 0


def _as_int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def _parse(raw: Any) -> dict[str, Any] | None:
    data = extract_json(raw) if isinstance(raw, str) else raw
    return data if isinstance(data, dict) else None


# ----------------------------------------------------------------------------- server-built links


def _maps_link(query: str, label: str, official: OfficialDomains, urls: list[str]) -> Link | None:
    ln = make_link(dl.google_maps_search_url(query), label, LinkKind.MAP, official)
    if ln is not None:
        urls.append(ln.url)
    return ln


def _web_link(query: str, label: str, official: OfficialDomains, urls: list[str]) -> Link | None:
    ln = make_link(dl.web_search_url(query), label, LinkKind.SEARCH, official)
    if ln is not None:
        urls.append(ln.url)
    return ln


def _verify_links(name: str, city: str, official: OfficialDomains, urls: list[str], extra: str = "") -> list[Link]:
    q = f"{name} {city}".strip()
    out = [
        _maps_link(q, f"Google Maps: {name}", official, urls),
        _web_link(f"{q} {extra}".strip(), f"Web search: {name}", official, urls),
    ]
    return [ln for ln in out if ln is not None]


# ----------------------------------------------------------------------------- payload helpers


def compact_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def _party(brief: TripBrief) -> dict[str, int]:
    p = brief.party
    return {"adults": p.adults, "children": p.children, "infants": p.infants}  # never ages


def _city(name: str) -> str:
    return clean_llm_text(name, 40)


def _hotel_figure_usd(iso2: str) -> float | None:
    """Mid-tier hotel room-night figure in USD from the curated cost table (None if unknown or table unavailable)."""
    try:
        from app.services import cost_levels

        rates = cost_levels.lookup(iso2, cost_levels.Tier.MID)
        return float(rates.hotel_room_night) if rates is not None else None
    except Exception:  # noqa: BLE001 - the table is optional here; MID is the neutral default
        return None


def budget_level_value(per_person_night_usd: float, hotel_night_usd: float) -> str:
    """Below 0.7 of the country's hotel figure is LOW, above 1.6 is HIGH, otherwise MID."""
    if hotel_night_usd <= 0:
        return "MID"
    ratio = per_person_night_usd / hotel_night_usd
    if ratio < 0.7:
        return "LOW"
    if ratio > 1.6:
        return "HIGH"
    return "MID"


def budget_level(
    req: PlanRequest, brief: TripBrief, usd_per_unit: float | None, hotel_night_usd: float | None = None
) -> str:
    """LOW/MID/HIGH from the user's budget per person per night (USD) vs the destination's hotel figure."""
    if usd_per_unit is None or usd_per_unit <= 0:
        return "MID"
    hotel = hotel_night_usd if hotel_night_usd is not None else _hotel_figure_usd(req.destination.country)
    if not hotel:
        return "MID"
    n = max(1, len(req.travelers))
    rd = brief.resolved_dates
    nights = max(1, (rd.end_date - rd.start_date).days)
    amount = float(req.budget.amount) * (n if req.budget.scope == BudgetScope.PER_PERSON else 1)
    return budget_level_value(amount * usd_per_unit / n / nights, hotel)


# ----------------------------------------------------------------------------- ITINERARY


@dataclass(frozen=True)
class DayInfo:
    day: int
    date: date
    city: str
    kind: str  # ARRIVAL | FULL | TRANSFER | DEPARTURE


def day_infos(brief: TripBrief) -> list[DayInfo]:
    """One entry per calendar day of the trip (nights + 1). Dates and cities come from the brief only."""
    start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
    total = max(2, (end - start).days + 1)
    stops = list(brief.city_plan)
    out: list[DayInfo] = []
    prev_idx = 0
    for n in range(total):
        d = start + timedelta(days=n)
        idx = 0
        for i, s in enumerate(stops):
            if s.check_in <= d:
                idx = i
        if n == 0:
            kind = "ARRIVAL"
        elif n == total - 1:
            kind = "DEPARTURE"
        elif idx != prev_idx:
            kind = "TRANSFER"
        else:
            kind = "FULL"
        prev_idx = idx
        out.append(DayInfo(day=n + 1, date=d, city=stops[idx].city, kind=kind))
    return out


@dataclass
class ItineraryPlan:
    destination: str
    days: list[DayInfo]
    n_gen: int
    items_per_day: int
    pace: str
    styles: list[str]
    party: dict[str, int]
    budget_level: str
    language: str
    max_tokens: int

    def payload(self) -> dict[str, Any]:
        return {
            "destination": self.destination,
            "days": [{"day": d.day, "city": _city(d.city), "kind": d.kind} for d in self.days[: self.n_gen]],
            "pace": self.pace,
            "styles": self.styles,
            "party": self.party,
            "budget_level": self.budget_level,
            "items_per_day": self.items_per_day,
            "output_language": self.language,
        }


def itinerary_plan(req: PlanRequest, brief: TripBrief, settings: Settings, level: str = "MID") -> ItineraryPlan:
    days = day_infos(brief)
    n_gen = min(len(days), settings.itinerary_ai_max_days)
    ipd = _ITEMS_PER_DAY[req.preferences.pace]
    max_tokens = min(settings.itinerary_max_tokens_cap, 60 + n_gen * (12 + ipd * 24))
    return ItineraryPlan(
        destination=_city(country_name(req.destination.country)),
        days=days,
        n_gen=n_gen,
        items_per_day=ipd,
        pace=req.preferences.pace.value,
        styles=[s.value for s in req.preferences.travel_styles],  # enum tags only; free-text interests are never sent
        party=_party(brief),
        budget_level=level,
        language=req.preferences.output_language,
        max_tokens=max_tokens,
    )


def itinerary_schema() -> dict[str, Any]:
    item = {
        "type": "object",
        "properties": {
            "time": {"type": "string", "enum": list(_TIMES)},
            "title": {"type": "string"},
            "place": {"type": "string"},
            "note": {"type": "string"},
        },
        "required": ["time", "title", "place", "note"],
        "additionalProperties": False,
    }
    day = {
        "type": "object",
        "properties": {
            "day": {"type": "integer"},
            "theme": {"type": "string"},
            "items": {"type": "array", "items": item, "maxItems": 4},
        },
        "required": ["day", "theme", "items"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "days": {"type": "array", "items": day, "maxItems": 30},
            "transport_tips": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        },
        "required": ["days", "transport_tips"],
        "additionalProperties": False,
    }


def rule_day(info: DayInfo, official: OfficialDomains, urls: list[str]) -> ItineraryDay:
    """The rule-based day for one date (same shape as `fallbacks.itinerary_fallback`, one per calendar day)."""
    link = _maps_link(f"things to do in {info.city}", f"Things to do in {info.city}", official, urls)
    return ItineraryDay(
        day_number=info.day,
        date=info.date,
        city=info.city,
        theme="Things to do",
        items=[
            ItineraryItem(
                id=f"fb{info.day}", title=f"Things to do in {info.city}", place=PlaceRef(name=info.city, map_link=link)
            )
        ],
    )


def _itinerary_item(it: Any, info: DayInfo, official: OfficialDomains, urls: list[str]) -> ItineraryItem | None:
    if not isinstance(it, dict):
        return None
    title = checked(it.get("title"), 80)
    note = checked(it.get("note"), 140)
    place_raw = it.get("place")
    place = "" if _nullish(place_raw) else checked(place_raw, 80)
    if not title or note is None or place is None:
        return None
    t = str(it.get("time") or "").strip().upper()
    tod = TimeOfDay(t) if t in _TIMES else TimeOfDay.MORNING
    local: list[str] = []
    place_ref = None
    verify: list[Link] = []
    if place:
        place_ref = PlaceRef(name=place, map_link=_maps_link(f"{place} {info.city}", f"Google Maps: {place}", official, local))
        verify = _verify_links(place, info.city, official, local)
    urls.extend(local)
    return ItineraryItem(
        id="", time_of_day=tod, title=title, description=note or None, place=place_ref, ai_generated=True, verify_links=verify
    )


@dataclass
class DayParse:
    """Valid AI days of one raw output (whole trip or one chunk), before any threshold is applied."""

    days: dict[int, ItineraryDay] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)
    kept: int = 0
    dropped: int = 0
    reason: str = R_OK
    tips: list[str] = field(default_factory=list)


def parse_itinerary_days(
    raw: Any, plan: ItineraryPlan, official: OfficialDomains, allowed: set[int] | None = None, max_items: int | None = None
) -> DayParse:
    """Validate the days of one output. `allowed` limits the day numbers (default 1..n_gen); `max_items` caps items/day."""
    out = DayParse()
    data = _parse(raw)
    if data is None:
        out.reason = R_INVALID_JSON
        return out
    days_raw = data.get("days")
    if not isinstance(days_raw, list):
        out.reason = R_SHAPE
        return out
    if _total_chars(data) > ITINERARY_MAX_CHARS:
        out.reason = R_TOO_LONG
        return out
    allowed = allowed if allowed is not None else set(range(1, plan.n_gen + 1))
    seen: set[int] = set()
    for entry in days_raw[:60]:
        if not isinstance(entry, dict):
            out.dropped += 1
            continue
        d = _as_int(entry.get("day"))
        if d is None or d not in allowed or not 1 <= d <= plan.n_gen or d in seen:
            out.dropped += 1
            continue
        seen.add(d)
        info = plan.days[d - 1]
        cap = plan.items_per_day if info.kind == "FULL" else min(plan.items_per_day, 2)
        if max_items is not None:
            cap = min(cap, max_items)
        items_raw = entry.get("items")
        items: list[ItineraryItem] = []
        day_urls: list[str] = []
        for it in (items_raw if isinstance(items_raw, list) else [])[:12]:
            parsed = _itinerary_item(it, info, official, day_urls) if len(items) < cap else None
            if parsed is None:
                out.dropped += 1
                continue
            parsed.id = f"d{d}i{len(items) + 1}"
            items.append(parsed)
        if not items:
            continue
        theme = checked(entry.get("theme"), 60) or None
        out.days[d] = ItineraryDay(day_number=d, date=info.date, city=info.city, theme=theme, items=items)
        out.urls.extend(day_urls)
        out.kept += len(items)
    tips_raw = data.get("transport_tips")
    out.tips = [t for t in (checked(x, 140) for x in (tips_raw if isinstance(tips_raw, list) else [])[:6]) if t][:4]
    return out


def assemble_itinerary(
    plan: ItineraryPlan,
    ai_days: dict[int, ItineraryDay],
    official: OfficialDomains,
    base: ItinerarySection | None = None,
    *,
    urls: list[str] | None = None,
    tips: list[str] | None = None,
    kept: int = 0,
    dropped: int = 0,
) -> TabResult:
    """Apply the 70% rule over days 1..n_gen and fill every other day with the rule-based day."""
    urls = list(urls or [])
    if not plan.n_gen or len(ai_days) / plan.n_gen < MIN_DAYS_PRESENT:
        return _reject(R_TOO_FEW_DAYS, kept, dropped)
    days = [ai_days[i.day] if i.day in ai_days else rule_day(i, official, urls) for i in plan.days]
    section = ItinerarySection(
        days=days,
        local_transport_daily_estimate=base.local_transport_daily_estimate if base else None,  # cost table, never the model
        local_transport_tips=(tips or []) or (list(base.local_transport_tips) if base else []),
        attribution=base.attribution if base else None,
        content_origin=ContentOrigin.AI_DRAFT,
    )
    return TabResult(section=section, urls=urls, kept=kept, dropped=dropped)


def validate_itinerary(
    raw: Any, plan: ItineraryPlan, official: OfficialDomains, base: ItinerarySection | None = None
) -> TabResult:
    p = parse_itinerary_days(raw, plan, official)
    if p.reason != R_OK:
        return _reject(p.reason)
    return assemble_itinerary(plan, p.days, official, base, urls=p.urls, tips=p.tips, kept=p.kept, dropped=p.dropped)


# ----------------------------------------------------------------------------- itinerary chunks

CHUNK_MAX_ITEMS = 3
_THEMES_SUMMARY_CHARS = 240


def itinerary_chunks(plan: ItineraryPlan, settings: Settings) -> list[list[int]]:
    """Day numbers per call: 1..n_gen in consecutive groups of at most ITINERARY_CHUNK_DAYS."""
    size = max(1, settings.itinerary_chunk_days)
    nums = list(range(1, plan.n_gen + 1))
    return [nums[i : i + size] for i in range(0, len(nums), size)]


def chunk_max_items(plan: ItineraryPlan) -> int:
    return min(plan.items_per_day, CHUNK_MAX_ITEMS)


def chunk_max_tokens(plan: ItineraryPlan, days: list[int], settings: Settings) -> int:
    """About 50 + 30 per item tokens per day plus 40 overhead, clamped to ITINERARY_CHUNK_MAX_TOKENS."""
    raw = 40 + len(days) * (50 + 30 * chunk_max_items(plan))
    return max(100, min(settings.itinerary_chunk_max_tokens, raw))


def themes_summary(themes: list[tuple[int, str]]) -> str:
    """One line of earlier AI themes ("1: Old town; 2: Museums"), built from already cleaned theme strings."""
    line = "; ".join(f"{d}: {t}" for d, t in themes)
    return line[:_THEMES_SUMMARY_CHARS]


def itinerary_chunk_schema(n_days: int, max_items: int) -> dict[str, Any]:
    item = {
        "type": "object",
        "properties": {
            "time": {"type": "string", "enum": list(_TIMES)},
            "title": {"type": "string"},
            "place": {"type": "string"},
            "note": {"type": "string"},
        },
        "required": ["time", "title", "place", "note"],
        "additionalProperties": False,
    }
    day = {
        "type": "object",
        "properties": {
            "day": {"type": "integer"},
            "theme": {"type": "string"},
            "items": {"type": "array", "items": item, "maxItems": max_items},
        },
        "required": ["day", "theme", "items"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"days": {"type": "array", "items": day, "maxItems": n_days}},
        "required": ["days"],
        "additionalProperties": False,
    }


def itinerary_chunk_payload(plan: ItineraryPlan, days: list[int], earlier: str = "") -> dict[str, Any]:
    """Server-built facts for one chunk: enums, numbers and city names only (plus earlier cleaned AI themes)."""
    out: dict[str, Any] = {
        "destination": plan.destination,
        "return_days": days,
        "days": [{"day": d.day, "city": _city(d.city), "kind": d.kind} for d in plan.days if d.day in days],
        "pace": plan.pace,
        "styles": plan.styles,
        "party": plan.party,
        "budget_level": plan.budget_level,
        "items_per_day": chunk_max_items(plan),
        "output_language": plan.language,
    }
    if earlier:
        out["earlier_themes"] = earlier
    return out


def build_itinerary_chunk_prompt(
    plan: ItineraryPlan, days: list[int], earlier: str = "", today: date | None = None
) -> tuple[str, str]:
    today = today or date.today()
    system = _load_prompt("itinerary_chunk_ai.md")
    for k, v in {"{today}": today.isoformat(), "{output_language}": plan.language}.items():
        system = system.replace(k, v)
    facts = compact_json(itinerary_chunk_payload(plan, days, earlier))
    nums = ", ".join(str(d) for d in days)
    return system, f"<trip_facts>\n{facts}\n</trip_facts>\nWrite days {nums} now."


# ----------------------------------------------------------------------------- diet check


@lru_cache(maxsize=1)
def _diet_data() -> dict[str, Any]:
    path = Path(__file__).resolve().parent.parent / "data" / "diet_terms.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _stem(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") else tok


def _tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [_stem(x) for x in re.findall(r"[a-z0-9]+", t)]


@lru_cache(maxsize=1)
def _exempt() -> tuple[frozenset[str], frozenset[tuple[str, ...]]]:
    single: set[str] = set()
    multi: set[tuple[str, ...]] = set()
    for phrase in _diet_data().get("exempt", []):
        toks = tuple(_tokens(str(phrase)))
        if len(toks) == 1:
            single.add(toks[0])
        elif len(toks) == 2:
            multi.add(toks)
    return frozenset(single), frozenset(multi)


@lru_cache(maxsize=16)
def _deny_index(tag: str) -> dict[str, tuple[tuple[str, ...], ...]]:
    data = _diet_data()
    groups = data.get("tags", {}).get(tag, [])
    index: dict[str, list[tuple[str, ...]]] = {}
    for g in groups:
        for term in data.get("groups", {}).get(g, []):
            seq = tuple(_tokens(str(term)))
            if seq:
                index.setdefault(seq[0], []).append(seq)
    return {k: tuple(v) for k, v in index.items()}


def diet_violation(text: str, tags: list[str]) -> bool:
    """True if `text` mentions a forbidden ingredient for any of the diet tags (see data/diet_terms.yaml)."""
    toks = _tokens(text)
    single, multi = _exempt()
    for tag in tags:
        index = _deny_index(tag)
        if not index:
            continue
        for i, tok in enumerate(toks):
            for seq in index.get(tok, ()):
                if tuple(toks[i : i + len(seq)]) != seq:
                    continue
                window = toks[max(0, i - 2) : i]
                if any(w in single for w in window) or (len(window) == 2 and tuple(window) in multi):
                    continue
                end = i + len(seq)
                # the hit is part of an exempt phrase ("meat free", "sans viande"), or is followed by "free" ("dairy free")
                if (i > 0 and (toks[i - 1], toks[i]) in multi) or tuple(toks[i : i + 2]) in multi or toks[end : end + 1] == ["free"]:
                    continue
                return True
    return False


def unchecked_tags(tags: list[str]) -> list[str]:
    unchecked = set(_diet_data().get("unchecked_tags", []))
    return [t for t in tags if t in unchecked]


# ----------------------------------------------------------------------------- DINING

_GENERIC_NOUN = re.compile(
    r"\b(?:restaurants?|spots?|caf[eé]s?|bistros?|cr[eê]peries?|markets?|street food|bakeries|bakery|stalls?|"
    r"eateries|eatery|places)\b",
    re.I,
)


@dataclass
class DiningPlan:
    destination: str
    cities: list[tuple[str, int]]  # canonical brief city, nights
    diet_tags: list[str]
    allergies_present: bool
    budget_level: str
    ideas_per_city: int
    named: bool
    language: str
    max_tokens: int

    def payload(self) -> dict[str, Any]:
        return {
            "destination": self.destination,
            "cities": [{"city": _city(c), "nights": n} for c, n in self.cities],
            "diet_tags": self.diet_tags,
            "allergies_present": self.allergies_present,  # a boolean only; allergy text is never sent
            "budget_level": self.budget_level,
            "ideas_per_city": self.ideas_per_city,
            "output_language": self.language,
        }


def _stay_cities(brief: TripBrief) -> list[tuple[str, int]]:
    merged: dict[str, list[Any]] = {}
    for s in brief.city_plan:
        key = s.city.casefold()
        if key in merged:
            merged[key][1] += s.nights
        else:
            merged[key] = [s.city, s.nights]
    return [(v[0], v[1]) for v in merged.values()]


def dining_plan(req: PlanRequest, brief: TripBrief, settings: Settings, level: str = "MID") -> DiningPlan:
    cities = _stay_cities(brief)
    n = max(1, len(cities))
    cap = settings.dining_max_tokens_cap
    ideas = min(4, max(2, (cap - 200) // (55 * n)))
    max_tokens = min(cap, 80 + n * ideas * 55 + 120)
    return DiningPlan(
        destination=_city(country_name(req.destination.country)),
        cities=cities,
        diet_tags=[t.value for t in req.dietary.tags],
        allergies_present=bool(req.dietary.allergies),
        budget_level=level,
        ideas_per_city=ideas,
        named=settings.llm_allow_named_places,
        language=req.preferences.output_language,
        max_tokens=max_tokens,
    )


def dining_schema() -> dict[str, Any]:
    idea = {
        "type": "object",
        "properties": {
            "city": {"type": "string"},
            "title": {"type": "string"},
            "cuisine": {"type": "string"},
            "area": {"type": "string"},
            "dishes": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
            "note": {"type": "string"},
        },
        "required": ["city", "title", "cuisine", "area", "dishes", "note"],
        "additionalProperties": False,
    }
    phrase = {
        "type": "object",
        "properties": {"language": {"type": "string"}, "phrase": {"type": "string"}, "translation": {"type": "string"}},
        "required": ["language", "phrase", "translation"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "diet_summary": {"type": "string"},
            "ideas": {"type": "array", "items": idea, "maxItems": 24},
            "phrases": {"type": "array", "items": phrase, "maxItems": 4},
            "tips": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        },
        "required": ["diet_summary", "ideas", "phrases", "tips"],
        "additionalProperties": False,
    }


def _diet_words(tags: list[str]) -> str:
    return " ".join(t.lower().replace("_", " ") for t in tags)


def validate_dining(raw: Any, plan: DiningPlan, official: OfficialDomains, base: DiningSection | None = None) -> TabResult:
    data = _parse(raw)
    if data is None:
        return _reject(R_INVALID_JSON)
    ideas_raw = data.get("ideas")
    if not isinstance(ideas_raw, list):
        return _reject(R_SHAPE)
    city_by_key = {c.casefold(): c for c, _ in plan.cities}
    per_city: dict[str, int] = {}
    seen: set[tuple[str, str]] = set()
    cands: list[dict[str, Any]] = []
    dropped = 0
    for it in ideas_raw[:30]:
        if not isinstance(it, dict):
            dropped += 1
            continue
        city = city_by_key.get(str(it.get("city") or "").strip().casefold())
        title = checked(it.get("title"), 80)
        cuisine = checked(it.get("cuisine"), 40)
        area_raw = it.get("area")
        area = "" if _nullish(area_raw) else checked(area_raw, 60)
        note = checked(it.get("note"), 140)
        dishes_raw = it.get("dishes")
        dishes_in = dishes_raw if isinstance(dishes_raw, list) else []
        dishes = [checked(x, 40) for x in dishes_in[:3]]
        if (
            city is None
            or not title
            or cuisine is None
            or area is None
            or note is None
            or any(d is None for d in dishes)
        ):
            dropped += 1
            continue
        if not plan.named and plan.language == "en" and not _GENERIC_NOUN.search(title):
            dropped += 1
            continue
        key = (city.casefold(), title.casefold())
        if key in seen or per_city.get(city, 0) >= plan.ideas_per_city:
            dropped += 1
            continue
        seen.add(key)
        per_city[city] = per_city.get(city, 0) + 1
        cands.append(
            {"city": city, "title": title, "cuisine": cuisine, "area": area, "dishes": [d for d in dishes if d], "note": note}
        )
    ok_ideas = []
    violations = 0
    for c in cands:
        text = " ".join([c["title"], c["cuisine"], *c["dishes"], c["note"]])
        if plan.diet_tags and diet_violation(text, plan.diet_tags):
            violations += 1
        else:
            ok_ideas.append(c)
    if cands and violations / len(cands) > DIET_MAX_VIOLATION_RATE:
        return _reject(R_DIET, len(ok_ideas), dropped + violations)
    if not ok_ideas:
        return _reject(R_DIET if violations else R_NO_ITEMS, 0, dropped + violations)
    dropped += violations

    urls: list[str] = []
    unchecked = unchecked_tags(plan.diet_tags)
    restaurants: list[Restaurant] = []
    for n, c in enumerate(ok_ideas, start=1):
        rcity, name = c["city"], c["title"]
        local: list[str] = []
        if plan.named:
            q = f"{name} {rcity}"
            map_link = _maps_link(q, f"Google Maps: {name}", official, local)
            verify = _verify_links(name, rcity, official, local, "restaurant")
        else:
            q = " ".join(x for x in (_diet_words(plan.diet_tags), c["cuisine"], "restaurant", c["area"], rcity) if x)
            map_link = _maps_link(q, f"Google Maps: {name}", official, local)
            verify = [ln for ln in (_web_link(q, f"Web search: {name}", official, local),) if ln is not None]
        parts = []
        if plan.named:
            parts.append(AI_LABEL)
        if c["dishes"]:
            parts.append("Dishes to look for: " + ", ".join(c["dishes"]) + ".")
        if c["note"]:
            parts.append(c["note"])
        if unchecked:
            parts.append(UNCHECKED_DIET_NOTE)
        urls.extend(local)
        restaurants.append(
            Restaurant(
                id=f"ai_r{n}",
                name=name,
                city=rcity,
                neighborhood=c["area"] or None,
                cuisine=c["cuisine"] or None,
                diet_tags=list(plan.diet_tags),
                diet_confidence=Confidence.LOW,
                price_level=PriceLevel.UNKNOWN,
                map_link=map_link,
                source=PlaceSource.AI_SUGGESTION,
                notes=" ".join(parts) or None,
                ai_generated=True,
                verify_links=verify,
            )
        )

    summary = checked(data.get("diet_summary"), 300) or None
    phrases: list[Phrase] = []
    ph_raw = data.get("phrases")
    for p in (ph_raw if isinstance(ph_raw, list) else [])[:6]:
        if not isinstance(p, dict):
            continue
        lang, phrase, trans = checked(p.get("language"), 30), checked(p.get("phrase"), 80), checked(p.get("translation"), 80)
        if lang and phrase and trans:
            phrases.append(Phrase(language=lang, phrase=phrase, translation=trans))
    tips_raw = data.get("tips")
    tips = [t for t in (checked(x, 140) for x in (tips_raw if isinstance(tips_raw, list) else [])[:6]) if t][:4]
    if unchecked:
        tips.append(UNCHECKED_DIET_NOTE)
    if plan.allergies_present:
        tips.append(ALLERGY_TIP)  # fixed text; the allergy strings never reach the model
    section = DiningSection(
        diet_summary=summary,
        restaurants=[*restaurants, *(base.restaurants if base else [])],  # search entries stay after the ideas
        daily_food_cost_per_person=base.daily_food_cost_per_person if base else None,  # cost table, never the model
        phrases=phrases[:4],
        tips=tips,
        attribution=base.attribution if base else None,
        content_origin=ContentOrigin.AI_DRAFT,
    )
    for r in section.restaurants:  # base search entries already carry server links; add them too
        for ln in (r.map_link,):
            if ln is not None:
                urls.append(ln.url)
    return TabResult(section=section, urls=urls, kept=len(restaurants), dropped=dropped)


# ----------------------------------------------------------------------------- HOTELS


@dataclass
class HotelsPlan:
    destination: str
    stays: list[CityStop]
    accommodation: dict[str, Any]
    party: dict[str, int]
    budget_level: str
    styles: list[str]
    named: bool
    language: str
    max_tokens: int
    children_ages: list[int]
    rooms: int
    min_stars: int | None
    max_stars: int | None
    currency: str
    country_name: str

    def payload(self) -> dict[str, Any]:
        return {
            "destination": self.destination,
            "stays": [{"city": _city(s.city), "nights": s.nights} for s in self.stays],
            "accommodation": self.accommodation,
            "party": self.party,
            "budget_level": self.budget_level,
            "styles": self.styles,
            "output_language": self.language,
        }


def hotels_plan(req: PlanRequest, brief: TripBrief, settings: Settings, level: str = "MID") -> HotelsPlan:
    acc = req.preferences.accommodation
    stays = list(brief.city_plan)[:6]
    p = brief.party
    n = max(1, len(stays))
    return HotelsPlan(
        destination=_city(country_name(req.destination.country)),
        stays=stays,
        accommodation={
            "type": (acc.types[0].value if acc.types else "HOTEL"),
            "min_stars": acc.min_stars,
            "max_stars": acc.max_stars,
            "rooms": acc.rooms,
        },
        party=_party(brief),
        budget_level=level,
        styles=[s.value for s in req.preferences.travel_styles],
        named=settings.llm_allow_named_places,
        language=req.preferences.output_language,
        max_tokens=min(settings.hotels_max_tokens_cap, 40 + n * 3 * 45),
        children_ages=list(p.children_ages) + [1] * p.infants,
        rooms=acc.rooms,
        min_stars=acc.min_stars,
        max_stars=acc.max_stars,
        currency=req.budget.currency,
        country_name=country_name(req.destination.country),
    )


def hotels_schema(named: bool) -> dict[str, Any]:
    if named:
        entry = {
            "type": "object",
            "properties": {"name": {"type": "string"}, "area": {"type": "string"}, "why": {"type": "string"}},
            "required": ["name", "area", "why"],
            "additionalProperties": False,
        }
        key = "hotels"
    else:
        entry = {
            "type": "object",
            "properties": {"name": {"type": "string"}, "why": {"type": "string"}, "good_for": {"type": "string"}},
            "required": ["name", "why", "good_for"],
            "additionalProperties": False,
        }
        key = "areas"
    city = {
        "type": "object",
        "properties": {"city": {"type": "string"}, key: {"type": "array", "items": entry, "maxItems": 3}},
        "required": ["city", key],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"cities": {"type": "array", "items": city, "maxItems": 6}},
        "required": ["cities"],
        "additionalProperties": False,
    }


def validate_hotels(raw: Any, plan: HotelsPlan, official: OfficialDomains, base: HotelSection | None = None) -> TabResult:
    data = _parse(raw)
    if data is None:
        return _reject(R_INVALID_JSON)
    cities_raw = data.get("cities")
    if not isinstance(cities_raw, list):
        return _reject(R_SHAPE)
    key = "hotels" if plan.named else "areas"
    by_city: dict[str, list[HotelRecommendation]] = {}
    urls: list[str] = []
    dropped = 0
    stay_by_key = {s.city.casefold(): s for s in plan.stays}
    n_ai = 0
    for entry in cities_raw[:12]:
        if not isinstance(entry, dict):
            dropped += 1
            continue
        stay = stay_by_key.get(str(entry.get("city") or "").strip().casefold())
        items = entry.get(key)
        if stay is None or not isinstance(items, list) or stay.city in by_city:
            dropped += 1
            continue
        names: set[str] = set()
        recs: list[HotelRecommendation] = []
        for it in items[:6]:
            if len(recs) >= 3:
                dropped += 1
                continue
            rec = _hotel_rec(it, stay, plan, official, names, n_ai + 1, urls)
            if rec is None:
                dropped += 1
                continue
            n_ai += 1
            recs.append(rec)
        if recs:
            by_city[stay.city] = recs
    if not by_city:
        return _reject(R_NO_ITEMS, 0, dropped)
    stays_out: list[CityStay] = []
    src = base.city_stays if base else []
    existing = {s.city.casefold(): s for s in src}
    for s in plan.stays:
        cur = existing.get(s.city.casefold())
        stay_model = cur.model_copy(deep=True) if cur else CityStay(city=s.city, check_in=s.check_in, check_out=s.check_out, nights=s.nights)
        stay_model.recommendations = [*by_city.get(s.city, []), *stay_model.recommendations][:4]
        stays_out.append(stay_model)
    for extra in src:  # keep any stay the plan did not cover
        if extra.city.casefold() not in stay_by_key:
            stays_out.append(extra)
    section = HotelSection(
        data_source=base.data_source if base else HotelSection().data_source,
        city_stays=stays_out,
        content_origin=ContentOrigin.AI_DRAFT,
    )
    return TabResult(section=section, urls=urls, kept=n_ai, dropped=dropped)


def _hotel_rec(
    it: Any,
    stay: CityStop,
    plan: HotelsPlan,
    official: OfficialDomains,
    names: set[str],
    n: int,
    urls: list[str],
) -> HotelRecommendation | None:
    if not isinstance(it, dict):
        return None
    name = checked(it.get("name"), 60)
    why = checked(it.get("why"), 140)
    if not name or why is None:
        return None
    if name.casefold() == stay.city.casefold() or name.casefold() in names:
        return None  # must not repeat the city name alone, and must be unique per city
    local: list[str] = []
    if plan.named:
        area = checked(it.get("area"), 60)
        if area is None:
            return None
        title, hood, why_text = name, area or None, why
        query = f"{name}, {stay.city}, {plan.country_name}"
        verify = _verify_links(name, stay.city, official, local, "hotel")
        map_link = _maps_link(f"{name} {stay.city}", f"Google Maps: {name}", official, local)
    else:
        good_for = checked(it.get("good_for"), 60)
        if good_for is None:
            return None
        title, hood = f"Stay around {name}", name
        why_text = f"{why} Good for: {good_for}." if good_for else why
        query = f"{name}, {stay.city}, {plan.country_name}"
        verify = []
        map_link = _maps_link(f"{name} {stay.city}", f"Google Maps: {name}", official, local)
    booking = make_link(
        dl.booking_search_url(
            query, stay.check_in, stay.check_out, plan.party["adults"], plan.children_ages, plan.rooms,
            plan.min_stars, plan.max_stars, plan.currency,
        ),
        f"Search {name} on Booking.com" if plan.named else f"Search stays around {name} on Booking.com",
        LinkKind.BOOKING,
        official,
    )
    if booking is not None:
        local.append(booking.url)
    names.add(name.casefold())
    urls.extend(local)
    return HotelRecommendation(
        id=f"ai_h{n}",
        name=title,
        neighborhood=hood,
        why=why_text or None,
        links=[booking] if booking is not None else [],
        map_link=map_link,
        ai_generated=True,
        verify_links=verify,
    )


# ----------------------------------------------------------------------------- SYNTH schema and prompts


def synth_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "summary": {"type": "string"},
            "highlights": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
        },
        "required": ["title", "summary", "highlights"],
        "additionalProperties": False,
    }


_DINING_RULE_GENERIC = (
    'Give generic ideas, never restaurant names (for example "vegetarian creperies in the Latin Quarter"). '
    "Every title must say what kind of place it is."
)
_DINING_RULE_NAMED = (
    "Name only well-known restaurants you are sure exist in that city and area. If you are not sure a place exists, "
    'give a generic idea instead (for example "vegetarian bistros near the market"). Never invent names.'
)
_HOTELS_RULE_GENERIC = "Give neighbourhoods (areas) to stay in, never hotel names. Use real area names only."
_HOTELS_RULE_NAMED = (
    "Name only well-known hotels you are sure exist in that city. Never invent names. Put the neighbourhood in area."
)


_HOTELS_SHAPE_AREAS = (
    '{"cities":[{"city":"<city from the facts>","areas":[{"name":"<=60 chars","why":"<=140 chars","good_for":"<=60 chars"}]}]}'
)
_HOTELS_SHAPE_NAMED = (
    '{"cities":[{"city":"<city from the facts>","hotels":[{"name":"<=60 chars","area":"<=60 chars","why":"<=140 chars"}]}]}'
)


def build_prompt(step: str, plan: ItineraryPlan | DiningPlan | HotelsPlan, today: date | None = None) -> tuple[str, str]:
    """(system, user). The user block holds the compact server-built JSON facts only."""
    today = today or date.today()
    named = bool(getattr(plan, "named", False))
    rule = ""
    if step == STEP_DINING:
        rule = _DINING_RULE_NAMED if named else _DINING_RULE_GENERIC
    elif step == STEP_HOTELS:
        rule = _HOTELS_RULE_NAMED if named else _HOTELS_RULE_GENERIC
    system = _load_prompt(PROMPT_FILE[step])
    shape = _HOTELS_SHAPE_NAMED if named else _HOTELS_SHAPE_AREAS
    for k, v in {
        "{today}": today.isoformat(),
        "{output_language}": plan.language,
        "{place_rule}": rule,
        "{hotel_shape}": shape,
    }.items():
        system = system.replace(k, v)
    facts = compact_json(plan.payload())
    task = {STEP_ITINERARY: "itinerary", STEP_DINING: "food ideas", STEP_HOTELS: "where-to-stay suggestions"}[step]
    return system, f"<trip_facts>\n{facts}\n</trip_facts>\nWrite the {task} now."


def schema_for(step: str, named: bool) -> dict[str, Any]:
    if step == STEP_ITINERARY:
        return itinerary_schema()
    if step == STEP_DINING:
        return dining_schema()
    return hotels_schema(named)


__all__ = [
    "AI_LABEL",
    "ALLERGY_TIP",
    "DiningPlan",
    "HotelsPlan",
    "ItineraryPlan",
    "SECTION_FOR_STEP",
    "STEP_DINING",
    "STEP_HOTELS",
    "STEP_ITINERARY",
    "TAB_STEPS",
    "TabResult",
    "budget_level",
    "build_prompt",
    "diet_violation",
    "dining_plan",
    "hotels_plan",
    "itinerary_plan",
    "schema_for",
    "synth_schema",
    "validate_dining",
    "validate_hotels",
    "validate_itinerary",
    "parse_itinerary_days",
    "assemble_itinerary",
    "itinerary_chunks",
    "chunk_max_tokens",
    "chunk_max_items",
    "themes_summary",
    "itinerary_chunk_schema",
    "itinerary_chunk_payload",
    "build_itinerary_chunk_prompt",
]
