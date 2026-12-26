"""LLM-written itinerary, dining and hotels tabs for hybrid mode (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.11.2).

Everything the model sees is built here from enums and numbers (no names, DOB, passports, free text, allergy
text or accessibility data, no URLs). Everything the model returns is untrusted: it is parsed, cleaned, filtered
and mapped onto the existing section models by this module. The model can never supply a URL, a price, a rating,
opening hours or an address; links are built by the server through `tools.deeplinks` and `make_link`.

Validators return a `TabResult`. A rejected tab has `section=None` and an enum `reason`; the caller keeps the
rule-based section. Nothing in here logs prompt or output text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.agents.base import _load_prompt
from app.agents.runtime import extract_json
from app.config import Settings
from app.models.brief import CityStop, TripBrief
from app.models.common import Confidence, ContentOrigin, Link, LinkKind, Pace, Section, Severity, Warning_
from app.models.request import PlanRequest
from app.models.sections import (
    CityStay,
    DiningSection,
    HotelRecommendation,
    HotelSection,
    ItemKind,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    Phrase,
    PlaceRef,
    PlaceSource,
    PlaceVerification,
    PriceLevel,
    Restaurant,
    TimeOfDay,
    VerifyStatus,
)
from app.orchestration import fallbacks
from app.orchestration.fallbacks import country_name, is_search_row
from app.orchestration.synthesizer import (
    _DOMAIN_RE,
    _MD_LINK_RE,
    _URL_RE,
    cjk_output,
    clean_llm_text,
    has_foreign_script,
)
from app.services import cost_levels as cl
from app.services import interest_tags as it_tags
from app.services import place_match, transfers
from app.services.budget_tier import (  # noqa: F401  (A7.1: one tier function; re-exported)
    budget_level,
)
from app.services.day_plan import DayInfo, day_infos  # noqa: F401  (re-exported)
from app.services.link_policy import OfficialDomains, make_link, make_source
from app.tools import deeplinks as dl
from app.tools.nearby_candidates import NearbyCandidate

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
R_DIET_DATA = "DIET_DATA_UNVERIFIED"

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


def checked(raw: Any, cap: int, *, keep_cjk: bool = False) -> str | None:
    """Cleaned text, or None when the item must be dropped (non-string, URL, price, percentage, phone, clock time)."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        return None
    if has_forbidden(raw):
        return None
    return clean_llm_text(raw[:_RAW_BOUND], cap, keep_cjk=keep_cjk)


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


_maps_link = fallbacks._maps_link  # A10.3: moved to fallbacks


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


logger = logging.getLogger(__name__)


def _city(name: str) -> str:
    return clean_llm_text(name, 40)


# ----------------------------------------------------------------------------- ITINERARY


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
    interest_tags: list[str] = field(default_factory=list)  # closed vocabulary only (A7.5); never the raw interest text
    nearby: dict[str, list[NearbyCandidate]] = field(default_factory=dict)  # casefolded stay city -> OSM candidates
    gen_days: list[int] = field(default_factory=list)  # day numbers sent to the model: never a SKIP day (A14.5.3)

    def gen_infos(self) -> list[DayInfo]:
        want = set(self.gen_days)
        return [d for d in self.days if d.day in want]

    def nearby_facts(self, days: list[DayInfo] | None = None) -> list[dict[str, Any]]:
        """[{city, items: [{n, name, kind, distance_km}]}] for the stay cities of `days` (default: all days)."""
        cities: list[str] = []
        for d in days if days is not None else self.days:
            if d.city.casefold() not in [c.casefold() for c in cities]:
                cities.append(d.city)
        out = []
        for c in cities:
            cands = self.nearby.get(c.casefold(), [])
            if cands:
                out.append({
                    "city": _city(c),
                    "items": [{"n": x.n, "name": x.name, "kind": x.kind, "distance_km": x.distance_km} for x in cands],
                })
        return out

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "destination": self.destination,
            "days": [{"day": d.day, "city": _city(d.city), "kind": d.kind} for d in self.gen_infos()],
            "pace": self.pace,
            "styles": self.styles,
            "party": self.party,
            "budget_level": self.budget_level,
            "items_per_day": self.items_per_day,
            "output_language": self.language,
        }
        if self.interest_tags:
            out["interest_tags"] = self.interest_tags
        facts = self.nearby_facts(self.gen_infos())
        if facts:
            out["nearby_candidates"] = facts
        return out


def itinerary_plan(
    req: PlanRequest, brief: TripBrief, settings: Settings, level: str = "MID",
    nearby: dict[str, list[NearbyCandidate]] | None = None,
) -> ItineraryPlan:
    days = day_infos(brief)
    gen_days = [d.day for d in days if d.kind != "SKIP"][: settings.itinerary_ai_max_days]  # SKIP days never reach the model
    n_gen = len(gen_days)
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
        # free text is mapped to the closed vocabulary locally; only tags leave this function
        interest_tags=interest_tags_for(req),
        nearby=nearby or {},
        gen_days=gen_days,
    )


def interest_tags_for(req: PlanRequest) -> list[str]:
    return it_tags.map_interests(req.preferences.interests, [s.value for s in req.preferences.travel_styles])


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


rule_day = fallbacks.rule_day  # A10.3: moved to fallbacks (re-exported so existing imports keep working)


def _itinerary_item(
    it: Any, info: DayInfo, official: OfficialDomains, urls: list[str], *, keep_cjk: bool = False
) -> ItineraryItem | None:
    if not isinstance(it, dict):
        return None
    title = checked(it.get("title"), 80, keep_cjk=keep_cjk)
    note = checked(it.get("note"), 140, keep_cjk=keep_cjk)
    place_raw = it.get("place")
    place = "" if _nullish(place_raw) else checked(place_raw, 80, keep_cjk=keep_cjk)
    if isinstance(place_raw, str) and has_foreign_script(place_raw, keep_cjk):
        place = ""  # A12.4a: a place with a foreign-script character gets no place and no map link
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


_TRANSFER_TEXT = re.compile(r"(?i)\b(transfer|travel to|train to|journey to|arriv(?:e|al) in)\b")


@dataclass
class UsedPlaces:
    """Normalised place names already used (A7.5). Repeats on FULL days are dropped; one FULL day may repeat a place
    of an ARRIVAL or DEPARTURE day. Shared across chunks by the caller; `display` feeds `earlier_places`."""

    full: set[str] = field(default_factory=set)
    edge: set[str] = field(default_factory=set)
    display: list[str] = field(default_factory=list)

    def earlier_text(self, limit: int = 10) -> list[str]:
        return self.display[-limit:]


def norm_place(name: str) -> str:
    return place_match.fold(name)


def _match_candidate(place: str, cands: list[NearbyCandidate]) -> NearbyCandidate | None:
    key = norm_place(place)
    return next((c for c in cands if norm_place(c.name) == key), None)


def _candidate_item(it_: ItineraryItem, c: NearbyCandidate, official: OfficialDomains, urls: list[str], today: date) -> None:
    """A day trip taken from the OSM candidate list: verified by construction (found on OpenStreetMap)."""
    it_.day_trip = True
    it_.distance_km = c.distance_km
    src = make_source(c.osm_url, f"OpenStreetMap: {c.name}"[:200], official)
    link = make_link(c.osm_url, "OpenStreetMap", LinkKind.MAP, official)
    urls.append(c.osm_url)
    it_.verification = PlaceVerification(
        status=VerifyStatus.VERIFIED, checked_on=today, sources=[x for x in [src] if x], osm_link=link,
        matched_name=c.name, lat=c.lat, lon=c.lon,
    )


_GARDEN_THEME = re.compile(r"(?i)\b(garden|gardens|flower|flowers|park|parks)\b")


@dataclass
class DayParse:
    """Valid AI days of one raw output (whole trip or one chunk), before any threshold is applied."""

    days: dict[int, ItineraryDay] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)
    kept: int = 0
    dropped: int = 0
    reason: str = R_OK
    tips: list[str] = field(default_factory=list)
    dropped_themes: int = 0  # A9.3, log only


def parse_itinerary_days(
    raw: Any, plan: ItineraryPlan, official: OfficialDomains, allowed: set[int] | None = None, max_items: int | None = None,
    used: UsedPlaces | None = None,
) -> DayParse:
    """Validate the days of one output. `allowed` limits the day numbers (default 1..n_gen); `max_items` caps items/day."""
    out = DayParse()
    kc = cjk_output(plan.language)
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
    gen = set(plan.gen_days)
    allowed = allowed if allowed is not None else set(gen)
    used = used if used is not None else UsedPlaces()
    today = date.today()
    seen: set[int] = set()
    for entry in days_raw[:60]:
        if not isinstance(entry, dict):
            out.dropped += 1
            continue
        d = _as_int(entry.get("day"))
        if d is None or d not in allowed or d not in gen or d in seen:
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
        cands = plan.nearby.get(info.city.casefold(), [])
        day_places: set[str] = set()
        pending: list[tuple[str, str, bool]] = []  # (key, display name, edge_repeat) of the place items kept so far
        for it in (items_raw if isinstance(items_raw, list) else [])[:12]:
            parsed = _itinerary_item(it, info, official, day_urls, keep_cjk=kc) if len(items) < cap else None
            if parsed is None:
                out.dropped += 1
                continue
            if info.kind == "TRANSFER" and _TRANSFER_TEXT.search(parsed.title):
                out.dropped += 1  # the server inserts its own transfer item (A8.7d)
                continue
            edge_repeat = False
            if parsed.place is not None:
                key = norm_place(parsed.place.name)
                # a place never repeats on FULL days (nor twice in one day); edge days may repeat each other
                if key in day_places or (info.kind == "FULL" and key in used.full):
                    out.dropped += 1
                    continue
                day_places.add(key)
                edge_repeat = info.kind == "FULL" and key in used.edge
                cand = _match_candidate(parsed.place.name, cands)
                if cand is not None:
                    _candidate_item(parsed, cand, official, day_urls, today)
                pending.append((key, parsed.place.name, edge_repeat))
            parsed.id = f"d{d}i{len(items) + 1}"
            items.append(parsed)
        # A8.7a: a FULL day whose only place anchors are repeats of an ARRIVAL/DEPARTURE place is not a real day
        if info.kind == "FULL" and pending and all(rep for _, _, rep in pending):
            repeat_keys = {k for k, _, _ in pending}
            kept_items = [x for x in items if x.place is None or norm_place(x.place.name) not in repeat_keys]
            out.dropped += len(items) - len(kept_items)
            items = kept_items
            for n_, x in enumerate(items, start=1):
                x.id = f"d{d}i{n_}"
            pending = []
        for key, name, _rep in pending:
            (used.full if info.kind == "FULL" else used.edge).add(key)
            used.display.append(name)
        if not items:
            continue
        theme = checked(entry.get("theme"), 60, keep_cjk=kc) or None
        if theme and _GARDEN_THEME.search(theme) and not ({"nature", "flowers_gardens"} & set(plan.interest_tags)):
            theme = None  # A9.3: a garden/park theme needs the nature or flowers_gardens interest (was prompt-only)
            out.dropped_themes += 1
        out.days[d] = ItineraryDay(day_number=d, date=info.date, city=info.city, theme=theme, items=items)
        out.urls.extend(day_urls)
        out.kept += len(items)
    tips_raw = data.get("transport_tips")
    out.tips = [t for t in (checked(x, 140, keep_cjk=kc) for x in (tips_raw if isinstance(tips_raw, list) else [])[:6]) if t][:4]
    return out


def _rule_fill(day: ItineraryDay, info: DayInfo, plan: ItineraryPlan, official: OfficialDomains, urls: list[str]) -> None:
    """A FULL AI day with fewer than min(2, items_per_day) items gets the generic rule-based search items (A7.5)."""
    want = min(2, plan.items_per_day)
    if info.kind != "FULL" or len(day.items) >= want:
        return
    for extra in rule_day(info, official, urls).items:
        if len(day.items) >= want:
            break
        if all(extra.title != x.title for x in day.items):
            extra.id = f"{extra.id}x"
            day.items.append(extra)


def _candidate_day_trip_item(
    c: NearbyCandidate, info: DayInfo, official: OfficialDomains, urls: list[str], item_id: str
) -> ItineraryItem:
    """The day-trip item of an OSM candidate (server-built from sanitised OSM data; no model involved)."""
    link = _maps_link(f"{c.name} {info.city}", f"Google Maps: {c.name}", official, urls)
    if c.source == "seasonal":  # A10.7b: dates from the curated row, stated as on the organiser's own site
        desc = f"{c.detail or ''} Found on OpenStreetMap near {info.city}. Check transport before you go.".strip()
    else:
        desc = f"Found on OpenStreetMap near {info.city}. Check opening days and transport before you go."
    item = ItineraryItem(
        id=item_id, time_of_day=TimeOfDay.MORNING, title=f"Day trip: {c.name}", description=desc[:600],
        place=PlaceRef(name=c.name, map_link=link),
    )
    _candidate_item(item, c, official, urls, date.today())
    if c.source == "seasonal" and c.source_url:
        item.event_source = make_source(c.source_url, "Organiser's page", official)
        urls.append(c.source_url)
    return item


def add_nearby_to_rule_itinerary(
    section: ItinerarySection, infos: list[DayInfo], nearby: dict[str, list[NearbyCandidate]], tags: list[str],
    official: OfficialDomains, urls: list[str],
) -> bool:
    """Deterministic mode (A7.5): the top OSM candidate becomes a day trip on the first FULL day of the rule-based
    itinerary. Server-built from sanitised OSM data; no model involved. True when an item was added."""
    first = next((i for i in infos if i.kind == "FULL"), None)
    cands = [c for c in nearby.get(first.city.casefold(), []) if c.open_on(first.date)] if first is not None else []
    if first is None or not cands:  # A10.7b: a seasonal place is only used on a day inside its opening window
        return False
    if len(section.days) != len(infos):  # the L0 itinerary has one line per city: expand it to one rule-based day per date
        section.days = [rule_day(i, official, urls, tags) for i in infos]
    day = next((d for d in section.days if d.day_number == first.day), None)
    if day is None or any(i.day_trip for i in day.items):
        return False
    day.items = [x for x in day.items if not _is_filler(x, first.city)]  # A11.3b: no search lines beside the trip
    day.items.insert(0, _candidate_day_trip_item(cands[0], first, official, urls, f"fb{first.day}n"))
    day.items = day.items[:MAX_DAY_ITEMS]
    section.interest_tags = list(tags)
    return True


MAX_DAY_ITEMS = 4


def relocate_wrong_city(
    section: ItinerarySection, infos: list[DayInfo], results: Mapping[str, Any], official: OfficialDomains, urls: list[str],
) -> tuple[int, int]:
    """A9.3. Items whose place check found the name in ANOTHER stay city of the trip move to a FULL day of that city
    (fewest real places, earliest day; before the filler items), or are dropped when no such day has room. A source
    FULL day left without a real place gets the rule-based items. Returns (moved, dropped): counts only."""
    pending: list[tuple[int, ItineraryItem, str]] = []
    for d in section.days:
        for i, it in enumerate(d.items):
            r = results.get(f"i:{d.day_number}:{i}")
            if r is not None and getattr(r, "other_city", None):
                pending.append((d.day_number, it, str(r.other_city)))
    if not pending:
        return 0, 0
    by_day = {d.day_number: d for d in section.days}
    info_by_day = {i.day: i for i in infos}
    moving = {id(it) for _, it, _ in pending}
    for d in section.days:
        d.items = [x for x in d.items if id(x) not in moving]
    moved = dropped = 0
    for _src, it, other in pending:
        name = it.place.name if it.place is not None else ""
        targets = []
        for info in infos:
            day = by_day.get(info.day)
            if day is None or info.kind != "FULL" or info.city.casefold() != other.casefold():
                continue
            if len(day.items) >= MAX_DAY_ITEMS or any(x.place is not None and norm_place(x.place.name) == norm_place(name) for x in day.items):
                continue
            real = sum(1 for x in day.items if x.place is not None and not _is_filler(x, info.city))
            targets.append((real, info.day, day, info))
        if not targets:
            dropped += 1
            continue
        _, _, day, info = min(targets, key=lambda t: (t[0], t[1]))
        if it.place is not None:
            it.place.map_link = _maps_link(f"{name} {other}", f"Google Maps: {name}", official, urls)
            it.verify_links = _verify_links(name, other, official, urls)
        at = next((k for k, x in enumerate(day.items) if _is_filler(x, info.city)), len(day.items))
        day.items.insert(at, it)
        moved += 1
    for d in section.days:  # a FULL day emptied of real places goes back to the rule-based items
        src_info = info_by_day.get(d.day_number)
        if src_info is not None and src_info.kind == "FULL" and not any(not _is_filler(x, d.city) for x in d.items):
            d.items = rule_day(src_info, official, urls).items
    return moved, dropped


_TOD_ORDER = {
    TimeOfDay.MORNING: 0, TimeOfDay.MIDDAY: 1, TimeOfDay.AFTERNOON: 2, TimeOfDay.EVENING: 3, TimeOfDay.NIGHT: 4,
}


def sort_day_items(section: ItinerarySection) -> int:
    """A11.3a. Stable per-day order: transfers first, then Morning to Night, items with no time last. Returns the number
    of days whose order changed."""
    def key(x: ItineraryItem) -> int:
        if x.item_kind == ItemKind.TRANSFER:
            return -1
        return _TOD_ORDER.get(x.time_of_day, 5) if x.time_of_day is not None else 5

    n = 0
    for d in section.days:
        new = sorted(d.items, key=key)
        if any(a is not b for a, b in zip(new, d.items, strict=True)):
            d.items = new
            n += 1
    return n


def _is_filler(it_: ItineraryItem, city: str) -> bool:
    """A rule-based search line ('Things to do in X'), not a real place."""
    return not it_.ai_generated and not it_.day_trip and (
        it_.id.startswith("fb") or it_.place is None or norm_place(it_.place.name) == norm_place(city)
    )


def ensure_day_trip(
    section: ItinerarySection, infos: list[DayInfo], nearby: dict[str, list[NearbyCandidate]], min_nights: int,
    official: OfficialDomains, urls: list[str], tags: Sequence[str] = (),
) -> int:
    """A8.7c: a stay of at least `min_nights` nights with candidates and no day trip gets exactly one, on the FULL day
    with the fewest real places (ties: the later day). Never on ARRIVAL, DEPARTURE or TRANSFER days. Returns the number
    of day trips added. The AI or rule-based itinerary is already final when this runs."""
    if not infos or not nearby:
        return 0
    if len(section.days) != len(infos):
        section.days = [rule_day(i, official, urls, tags) for i in infos]
    by_day = {d.day_number: d for d in section.days}
    added = 0
    cities: list[str] = []
    for i in infos:
        if i.city.casefold() not in [c.casefold() for c in cities]:
            cities.append(i.city)
    for city in cities:
        cands = nearby.get(city.casefold(), [])
        nights = sum(1 for i in infos if i.city.casefold() == city.casefold() and i.kind != "DEPARTURE")
        city_days = [i for i in infos if i.city.casefold() == city.casefold()]
        if not cands or nights < min_nights:
            continue
        if any(by_day[i.day].items and any(x.day_trip for x in by_day[i.day].items) for i in city_days if i.day in by_day):
            continue
        full_all = [i for i in city_days if i.kind == "FULL" and i.day in by_day]
        used = {norm_place(x.place.name) for d in section.days for x in d.items if x.place is not None}
        cand, full = None, []
        for c in cands:  # the first unused candidate that has a FULL day inside its window (A10.7b)
            ok = [i for i in full_all if c.open_on(i.date)]
            if norm_place(c.name) not in used and ok:
                cand, full = c, ok
                break
        if cand is None:
            continue
        target = min(full, key=lambda i: (sum(1 for x in by_day[i.day].items if x.place is not None and not _is_filler(x, city)), -i.day))
        day = by_day[target.day]
        day.items = [x for x in day.items if not _is_filler(x, city)]
        day.items.insert(0, _candidate_day_trip_item(cand, target, official, urls, f"d{target.day}dt"))
        day.items = day.items[:MAX_DAY_ITEMS]
        if not day.theme:
            day.theme = "Day trip"
        added += 1
    return added


def insert_transfers(
    section: ItinerarySection, infos: list[DayInfo], legs: list[transfers.Leg], official: OfficialDomains,
    urls: list[str], *, rail_max_km: int, tier: cl.Tier = cl.Tier.MID, tags: Sequence[str] = (),
) -> int:
    """A8.7d / A8.8: the server puts its own transfer item first on each TRANSFER day (the day a new stay starts).
    Items the model wrote about the same journey are dropped. Returns the number of items inserted."""
    if not legs or not infos:
        return 0
    if len(section.days) != len(infos):
        section.days = [rule_day(i, official, urls, tags) for i in infos]
    by_day = {d.day_number: d for d in section.days}
    n = 0
    for leg in legs:
        info = next((i for i in infos if i.date == leg.date and i.kind == "TRANSFER"), None)
        day = by_day.get(info.day) if info is not None else None
        if info is None or day is None or any(x.item_kind == ItemKind.TRANSFER for x in day.items):
            continue
        item = transfers.transfer_item(leg, official, urls, rail_max_km=rail_max_km, tier=tier, day=info.day)
        rest = [x for x in day.items if not _TRANSFER_TEXT.search(x.title)]
        day.items = [item, *rest][: MAX_DAY_ITEMS]
        n += 1
    return n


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
    min_present: float = MIN_DAYS_PRESENT,
) -> TabResult:
    """Apply the 70% rule (`min_present`) over days 1..n_gen and fill every other day with the rule-based day. A caller
    passes 0.0 only when the step stopped for time and no chunk was invalid (A11.4): any AI day is then accepted."""
    urls = list(urls or [])
    if not plan.n_gen or not ai_days or len(ai_days) / plan.n_gen < min_present:
        return _reject(R_TOO_FEW_DAYS, kept, dropped)
    days = [ai_days[i.day] if i.day in ai_days else rule_day(i, official, urls, plan.interest_tags) for i in plan.days]
    for day, info in zip(days, plan.days, strict=True):
        _rule_fill(day, info, plan, official, urls)
    section = ItinerarySection(
        days=days,
        interest_tags=list(plan.interest_tags),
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
    """Day numbers per call: the model-eligible days (never a SKIP day) in groups of at most ITINERARY_CHUNK_DAYS."""
    size = max(1, settings.itinerary_chunk_days)
    nums = list(plan.gen_days)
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


def itinerary_chunk_payload(
    plan: ItineraryPlan, days: list[int], earlier: str = "", earlier_places: list[str] | None = None
) -> dict[str, Any]:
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
    if plan.interest_tags:
        out["interest_tags"] = plan.interest_tags
    here = {d.city.casefold() for d in plan.days if d.day in days}
    others: list[str] = []
    for d in plan.days:
        if d.city.casefold() not in here and _city(d.city) not in others:
            others.append(_city(d.city))
    if others:
        out["other_stays"] = others[:6]  # A9.3: city names only, so the model does not borrow places from them
    facts = plan.nearby_facts([d for d in plan.days if d.day in days])
    if facts:
        out["nearby_candidates"] = facts
    if earlier_places:
        out["earlier_places"] = [pm_clean(n) for n in earlier_places[-10:]]
    return out


def pm_clean(name: str) -> str:
    return place_match.sanitize_name(name) or ""


def build_itinerary_chunk_prompt(
    plan: ItineraryPlan, days: list[int], earlier: str = "", today: date | None = None,
    earlier_places: list[str] | None = None,
) -> tuple[str, str]:
    today = today or date.today()
    system = _load_prompt("itinerary_chunk_ai.md")
    for k, v in {"{today}": today.isoformat(), "{output_language}": plan.language}.items():
        system = system.replace(k, v)
    facts = compact_json(itinerary_chunk_payload(plan, days, earlier, earlier_places))
    nums = ", ".join(str(d) for d in days)
    return system, f"<trip_facts>\n{facts}\n</trip_facts>\nWrite days {nums} now."


def _restaurant_group(r: Restaurant) -> int:
    if is_search_row(r):
        return 5
    v = r.verification
    if r.id.startswith(("osm_r", "web_r")):  # A10.5: web rows (map-confirmed) rank like OSM rows
        return 0 if v is not None and any("=only" in e for e in v.diet_evidence) else 1
    if v is not None and v.status is VerifyStatus.VERIFIED:
        menu_hit = r.menu is not None and (bool(r.menu.mentions) or any(dd.fits for dd in r.menu.dishes))
        return 2 if (v.diet_evidence or menu_hit) else 3
    return 4


def order_restaurants(dining: DiningSection, diets: list[str]) -> bool:  # noqa: ARG001
    """A9.6. Stable order: OSM `only` rows, other OSM rows, AI names verified WITH diet evidence, verified without,
    unverified (kept and flagged), search rows last. True when the order changed."""
    before = [r.id for r in dining.restaurants]
    dining.restaurants = sorted(dining.restaurants, key=_restaurant_group)
    return before != [r.id for r in dining.restaurants]


# ----------------------------------------------------------------------------- diet check


class DietDataError(RuntimeError):
    """diet_terms.yaml failed its pinned checksum (A8.6): a dining tab without its deny-lists is unsafe for diets."""


@lru_cache(maxsize=1)
def _diet_data() -> dict[str, Any]:
    base = Path(__file__).resolve().parent.parent / "data"
    raw = (base / "diet_terms.yaml").read_bytes()
    try:
        pinned = None
        for line in (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#") and parts[1].lstrip("*") == "diet_terms.yaml":
                pinned = parts[0].lower()
    except OSError as exc:
        raise DietDataError("CHECKSUMS unreadable") from exc
    if not pinned or hashlib.sha256(raw).hexdigest() != pinned:
        raise DietDataError("diet_terms.yaml checksum missing or mismatched")
    return yaml.safe_load(raw)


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
    country_iso: str = ""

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
        country_iso=req.destination.country,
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
    return {
        "type": "object",
        "properties": {
            "diet_summary": {"type": "string"},
            "ideas": {"type": "array", "items": idea, "maxItems": 24},
            "tips": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        },
        "required": ["diet_summary", "ideas", "tips"],
        "additionalProperties": False,
    }


_PHRASE_DIETS = {
    "VEGETARIAN": ("vegetarian", "vegetarisch", "vegetarien", "vegetariano", "vegetariana", "vegetarisk"),
    "VEGAN": ("vegan", "vegano", "vegana", "vegetalien", "vegetalienne"),
    "HALAL": ("halal",),
    "KOSHER": ("kosher", "casher"),
    "GLUTEN_FREE": ("gluten", "glutenfrei", "glutenvrij"),
    "LACTOSE_FREE": ("lactose", "laktose"),
    "PESCATARIAN": ("pescatarian", "pescetarian", "pescetarisch"),
}


def phrase_ok(phrase: str, translation: str, diet_tags: list[str]) -> bool:
    """A diet phrase is kept only when it differs from its translation (not an untranslated copy) and names no diet
    the traveller did not choose (A7.8 R7)."""
    if place_match.fold(phrase) == place_match.fold(translation):
        return False
    text = f" {place_match.fold(phrase)} {place_match.fold(translation)} "
    for tag, words in _PHRASE_DIETS.items():
        if tag not in diet_tags and any(f" {w}" in text for w in words):
            return False
    return True


def _camel_split(text: str) -> str:
    return re.sub(r"(?<=[a-z\u00e0-\u00ff])(?=[A-Z])", " ", text)


@lru_cache(maxsize=1)
def _generic_words() -> frozenset[str]:
    return frozenset(w for x in _diet_data().get("generic_name_words", []) for w in _tokens(str(x)))


def is_generic_name(name: str, city: str, area: str = "") -> bool:
    """A8.6: True when every token of an AI restaurant name is a generic word, the stay city or its area (CamelCase is
    split first): 'Vegetarian Bistro at Mitte', 'Green Garden Bistro', 'EcoBistro Bavaria'."""
    toks = _tokens(_camel_split(name))
    if not toks:
        return True
    allowed = _generic_words() | set(_tokens(_camel_split(city))) | set(_tokens(_camel_split(area)))
    return all(t in allowed for t in toks)


def over_restricts(text: str, tags: list[str]) -> bool:
    """A8.6: wording that claims more than the chosen diet ('dairy-free' for a vegetarian). Only applies when
    VEGETARIAN is set and neither VEGAN nor LACTOSE_FREE is."""
    if "VEGETARIAN" not in tags or "VEGAN" in tags or "LACTOSE_FREE" in tags:
        return False
    toks = _tokens(text)
    for term in _diet_data().get("over_restriction", {}).get("VEGETARIAN", []):
        seq = _tokens(str(term))
        if seq and any(toks[i : i + len(seq)] == seq for i in range(len(toks))):
            return True
    # "without ... dairy" with a gap of at most 3 tokens
    for i, t in enumerate(toks):
        if t == "without" and "dairy" in toks[i + 1 : i + 5]:
            return True
    return False


def diet_phrases(country_iso: str, tags: list[str]) -> list[Phrase]:
    """Diet phrases from data/diet_terms.yaml for the destination's first language (country_facts.yaml). Nothing when
    there is no row. The model never writes phrases."""
    from app.services import country_facts

    lang = country_facts.phrase_language(country_iso)
    if lang is None:
        return []
    data = _diet_data()
    rows = (data.get("phrases") or {}).get(lang) or {}
    name = (data.get("language_names") or {}).get(lang, lang)
    out: list[Phrase] = []
    for tag in ("VEGAN", "VEGETARIAN"):
        if tag not in tags:
            continue
        for phrase, trans in rows.get(tag, []):
            out.append(Phrase(language=str(name), phrase=str(phrase), translation=str(trans)))
    return out[:4]


def _diet_words(tags: list[str]) -> str:
    return " ".join(t.lower().replace("_", " ") for t in tags)


def validate_dining(raw: Any, plan: DiningPlan, official: OfficialDomains, base: DiningSection | None = None) -> TabResult:
    try:
        _diet_data()
    except (DietDataError, OSError, yaml.YAMLError):
        return _reject(R_DIET_DATA)  # fail closed: no deny-lists, no AI dining tab
    kc = cjk_output(plan.language)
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
        title = checked(it.get("title"), 80, keep_cjk=kc)
        cuisine = checked(it.get("cuisine"), 40, keep_cjk=kc)
        area_raw = it.get("area")
        area = "" if _nullish(area_raw) or (isinstance(area_raw, str) and has_foreign_script(area_raw, kc)) else checked(area_raw, 60, keep_cjk=kc)
        if isinstance(it.get("title"), str) and has_foreign_script(it["title"], kc):
            dropped += 1  # A12.4a: a restaurant name with a foreign-script character is dropped
            continue
        note = checked(it.get("note"), 140, keep_cjk=kc)
        dishes_raw = it.get("dishes")
        dishes_in = dishes_raw if isinstance(dishes_raw, list) else []
        dishes = [checked(x, 40, keep_cjk=kc) for x in dishes_in[:3]]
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
        if plan.named and (is_generic_name(title, city, area or "") or over_restricts(" ".join([title, cuisine, *(d or "" for d in dishes), note]), plan.diet_tags)):
            dropped += 1
            continue
        if not plan.named and over_restricts(" ".join([title, cuisine, *(d or "" for d in dishes), note]), plan.diet_tags):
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

    summary = checked(data.get("diet_summary"), 300, keep_cjk=kc) or None
    if summary:  # drop the sentences that over-restrict ("dairy-free" for a vegetarian), keep the rest
        kept_sentences = [x for x in re.split(r"(?<=[.!?])\s+", summary) if not over_restricts(x, plan.diet_tags)]
        summary = " ".join(kept_sentences) or None
    phrases = diet_phrases(plan.country_iso, plan.diet_tags) if plan.diet_tags else []  # table rows only (A8.6)
    tips_raw = data.get("tips")
    tips = [t for t in (checked(x, 140, keep_cjk=kc) for x in (tips_raw if isinstance(tips_raw, list) else [])[:6]) if t][:4]
    tips = [t for t in tips if not over_restricts(t, plan.diet_tags)]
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
            "stays": [{"stay": i, "city": _city(s.city), "nights": s.nights} for i, s in enumerate(self.stays, start=1)],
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
        named=settings.llm_allow_named_places and settings.hotels_named,  # A9.5: areas by default
        language=req.preferences.output_language,
        max_tokens=min(settings.hotels_max_tokens_cap, 40 + n * settings.hotels_tokens_per_city),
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
        "properties": {
            "stay": {"type": "integer", "minimum": 1, "maximum": 6},
            "city": {"type": "string"},
            key: {"type": "array", "items": entry, "maxItems": 3},
        },
        "required": ["stay", "city", key],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"cities": {"type": "array", "items": city, "maxItems": 6}},
        "required": ["cities"],
        "additionalProperties": False,
    }


def resolve_stay(entry: dict[str, Any], stays: list[CityStop]) -> CityStop | None:
    """A8.5: which planned stay an AI entry belongs to. Order: a valid 1-based `stay` index (it must not contradict a
    city the entry names that clearly matches another stay), the folded city, a city alias (München -> Munich), a
    prefix match ('Munich, Germany')."""
    from app.services import country_facts

    raw_city = str(entry.get("city") or "").strip()
    idx = entry.get("stay")
    if isinstance(idx, int) and not isinstance(idx, bool) and 1 <= idx <= len(stays):
        return stays[idx - 1]
    fold = place_match.fold
    want = fold(raw_city)
    if not want:
        return None
    for st in stays:
        if fold(st.city) == want:
            return st
    for st in stays:
        alias = country_facts.city_alias(st.country, raw_city)
        if alias is not None and fold(alias) == fold(st.city):
            return st
    for local, plan_name in country_facts.all_aliases().items():
        if local == want:
            for st in stays:
                if fold(st.city) == fold(plan_name):
                    return st
    for st in stays:
        c = fold(st.city)
        if c and (want.startswith(c + " ") or want.startswith(c + ",")):
            return st
    return None


COVERAGE_NOTE = "No AI suggestions for {city} this time. Use the areas and search links below."
COVERAGE_AREAS = ("City centre", "Near the main railway station")
CODE_HOTELS_UNCOVERED = "HOTELS_CITY_UNCOVERED"


def ensure_hotel_coverage(section: HotelSection, official: OfficialDomains) -> tuple[list[str], list[Warning_]]:
    """A8.5: a stay never ends up silently empty. A stay without any recommendation gets two server-built area entries
    ('City centre', 'Near the main railway station') with Google Maps search links, a coverage note and one INFO
    warning. Returns (urls to register for provenance, warnings). Idempotent."""
    urls: list[str] = []
    warns: list[Warning_] = []
    for stay in section.city_stays:
        if stay.recommendations or stay.coverage_note == fallbacks.ARRANGED_NOTE:  # A14.5.2: arranged stays stay empty
            continue
        for label in COVERAGE_AREAS:
            local: list[str] = []
            ml = _maps_link(f"hotels {label} {stay.city}", f"Google Maps: {label.lower()}, {stay.city}", official, local)
            urls.extend(local)
            stay.recommendations.append(
                HotelRecommendation(
                    id=f"cov_{stay.check_in.isoformat()}_{len(stay.recommendations) + 1}",
                    name=label, neighborhood=label, type=None, ai_generated=False, map_link=ml,
                    why="An area to search in; not a specific hotel.",
                )
            )
        stay.coverage_note = COVERAGE_NOTE.format(city=stay.city)[:200]
        warns.append(
            Warning_(
                severity=Severity.INFO, code=CODE_HOTELS_UNCOVERED,
                message=f"No hotel suggestions for {stay.city[:60]} this time: use the areas and search links.",
            )
        )
    return urls, warns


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
    unmatched = 0
    for entry in cities_raw[:12]:
        if not isinstance(entry, dict):
            dropped += 1
            continue
        stay = resolve_stay(entry, plan.stays)
        items = entry.get(key)
        if stay is None:
            unmatched += 1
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
    if unmatched:
        logger.info("hotels_city_unmatched n=%d", unmatched)  # a count only: no names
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
    kc = cjk_output(plan.language)
    if isinstance(it.get("name"), str) and has_foreign_script(it["name"], kc):
        return None  # A12.4a
    name = checked(it.get("name"), 60, keep_cjk=kc)
    why = checked(it.get("why"), 140, keep_cjk=kc)
    if not name or why is None:
        return None
    if name.casefold() == stay.city.casefold() or name.casefold() in names:
        return None  # must not repeat the city name alone, and must be unique per city
    local: list[str] = []
    if plan.named:
        area_raw = it.get("area")
        area = "" if isinstance(area_raw, str) and has_foreign_script(area_raw, kc) else checked(area_raw, 60, keep_cjk=kc)
        if area is None:
            return None
        title, hood, why_text = name, area or None, why
        query = f"{name}, {stay.city}, {plan.country_name}"
        verify = _verify_links(name, stay.city, official, local, "hotel")
        map_link = _maps_link(f"{name} {stay.city}", f"Google Maps: {name}", official, local)
    else:
        good_for = checked(it.get("good_for"), 60, keep_cjk=kc)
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
    'give a generic idea instead (for example "vegetarian bistros near the market"). Never invent names. '
    "A restaurant does not have to be fully vegetarian: a place with good vegetarian dishes counts. Name the dishes to order."
)
_HOTELS_RULE_GENERIC = "Give neighbourhoods (areas) to stay in, never hotel names. Use real area names only."
_HOTELS_RULE_NAMED = (
    "Name only well-known hotels you are sure exist in that city. Never invent names. Put the neighbourhood in area. "
    "Match budget_level: for MID name mid-range hotels (no luxury or 5-star landmark hotels); "
    "for LOW name hostels, budget chains or guest houses."
)


_HOTELS_SHAPE_AREAS = (
    '{"cities":[{"stay":<number from the facts>,"city":"<city from the facts>","areas":[{"name":"<=60 chars","why":"<=140 chars","good_for":"<=60 chars"}]}]}'
)
_HOTELS_SHAPE_NAMED = (
    '{"cities":[{"stay":<number from the facts>,"city":"<city from the facts>","hotels":[{"name":"<=60 chars","area":"<=60 chars","why":"<=140 chars"}]}]}'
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
