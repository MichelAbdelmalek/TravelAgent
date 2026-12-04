"""The lean plan helpers (A7.2): itinerary trim, shorter-trip suggestion, honest statements and trade-offs.

Pure and deterministic: no network, no LLM, no clock. The cost lines themselves are computed by
`BudgetCalculator.compute(profile=LEAN)`; this module trims the itinerary the user actually sees, never changes
dates, day count or cities, and never introduces a place name that is not in its input.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.models.common import Money
from app.models.sections import (
    ItemKind,
    ItineraryItem,
    ItinerarySection,
    LeanDay,
    LeanItem,
    LeanTradeOff,
    LeanTradeOffCode,
    ShorterTrip,
    TimeOfDay,
)
from app.services.day_plan import SKIP_DAY_TITLE
from app.services.flight_data import great_circle_km
from app.services.interest_tags import match_text

MAX_ITEMS_PER_LEAN_DAY = 5
SHORTER_TRIP_NOTE = "A suggestion only: your dates are unchanged. The flight price for a different return date was not checked."
LEAN_FIGURES_NOTE = "Realistic minimum for these dates, at the cheapest sensible level (rough planning figures)."
LEAN_FIGURES_NOTE_LOW = (
    "Lowest plausible for these dates: the flight is the lowest round-trip teaser seen, not a dated fare "
    "(rough planning figures)."
)
FREE_TIME_TITLE = "Free time: walk and explore {city} (no paid entries)"
_BIG = Decimal(10**9)


@dataclass(frozen=True)
class LeanParams:
    enabled: bool = True
    trigger: str = "OVER_OR_WITHIN"  # OVER | OVER_OR_WITHIN
    max_paid_per_day: int = 1
    max_daytrip_days: int = 2
    cluster_km: int = 10
    min_nights: int = 2
    activity_factor: Decimal = Decimal("0.5")
    peak_factor: Decimal = Decimal("1.15")

    @classmethod
    def from_settings(cls, s: Any) -> LeanParams:
        return cls(
            enabled=bool(s.lean_plan_enabled),
            trigger=str(s.lean_plan_trigger),
            max_paid_per_day=int(s.lean_max_paid_per_day),
            max_daytrip_days=int(s.lean_max_daytrip_days),
            cluster_km=int(s.lean_cluster_km),
            min_nights=int(s.lean_min_nights),
            activity_factor=Decimal(str(s.lean_activity_factor)),
            peak_factor=Decimal(str(s.lean_peak_factor)),
        )


# ----------------------------------------------------------------------------- formatting


def money_text(amount: Decimal, ccy: str) -> str:
    """'USD 1,234' (whole units, HALF_UP): the only money format used in server-built lean statements."""
    return f"{ccy} {amount.quantize(Decimal(1), rounding=ROUND_HALF_UP):,}"


def pct(numerator: Decimal, denominator: Decimal) -> int:
    """Integer percentage, HALF_UP, uncapped."""
    if denominator <= 0:
        return 0
    return int((numerator / denominator * 100).to_integral_value(rounding=ROUND_HALF_UP))


# ----------------------------------------------------------------------------- itinerary trim


@dataclass
class TrimResult:
    days: list[LeanDay]
    dropped_paid_titles: list[str] = field(default_factory=list)
    dropped_total: int = 0
    daytrips_limited: bool = False
    daytrip_days: int = 0
    unknown_kept: int = 0  # items kept with a cost that is not known (A8.9a)


NEUTRAL, FREE, PAID, UNKNOWN = "NEUTRAL", "FREE", "PAID", "UNKNOWN"
_TRANSFER_TITLE = re.compile(r"(?i)\b(transfer|airport|train|travel to)\b")
_NEUTRAL_TITLE = re.compile(r"(?i)\b(check[- ]?in(?:to)?|check[- ]?out|transfer|arrival|arrive|departure|depart|airport|breakfast|lunch|dinner|meal)\b")
DEFAULT_FREE_CLASSES = frozenset({
    "leisure=park", "leisure=garden", "historic=memorial", "historic=monument", "tourism=viewpoint", "place=square",
    "highway=pedestrian",
})
_FREE_CLASSES: frozenset[str] = DEFAULT_FREE_CLASSES  # set per job by `trim_itinerary` (LEAN_FREE_OSM_CLASSES)


def classify(item: ItineraryItem, free_classes: frozenset[str] | None = None) -> str:
    """A8.9a. NEUTRAL: logistics, transfers and meals (always kept, never counted). FREE: cost 0 or an OSM class that is
    free to enter. PAID: cost > 0. UNKNOWN: anything else (kept up to the pace cap, labelled cost unknown)."""
    if item.item_kind in (ItemKind.TRANSFER, ItemKind.LOGISTICS, ItemKind.MEAL) or _NEUTRAL_TITLE.search(item.title or ""):
        return NEUTRAL
    c = item.estimated_cost
    if c is not None and c.amount == 0:
        return FREE
    oc = item.verification.osm_class if item.verification is not None else None
    if oc is not None and oc in (free_classes if free_classes is not None else _FREE_CLASSES):
        return FREE
    if c is not None and c.amount > 0:
        return PAID
    return UNKNOWN


def _is_free(item: ItineraryItem) -> bool:
    return classify(item) == FREE


def _cost_key(item: ItineraryItem) -> Decimal:
    return item.estimated_cost.amount if item.estimated_cost is not None else _BIG


def _coords(item: ItineraryItem) -> tuple[float, float] | None:
    v = item.verification
    if v is not None and v.lat is not None and v.lon is not None:
        return v.lat, v.lon
    return None


def _score(item: ItineraryItem, tags: set[str]) -> int:
    if not tags:
        return 0
    text = f"{item.title} {item.place.name if item.place else ''}"
    return len(match_text(text) & tags)


def _verified(item: ItineraryItem) -> bool:
    return item.verification is not None and item.verification.status.value == "VERIFIED"


def _lean_item(item: ItineraryItem, kind: str | None = None) -> LeanItem:
    kind = kind or classify(item)
    cost = item.estimated_cost
    neutral = kind == NEUTRAL
    # A9.8a: a NEUTRAL item (transfer, meal, logistics) keeps its own cost and is never shown as free or charged as an
    # activity; FREE items still get cost 0 when none is known.
    if kind == FREE and cost is None:
        cost = Money(amount=Decimal(0), currency="USD")
    is_transfer = item.item_kind == ItemKind.TRANSFER or bool(_TRANSFER_TITLE.search(item.title or ""))
    return LeanItem(
        source_item_id=item.id or None,
        title=item.title,
        time_of_day=item.time_of_day,
        place_name=item.place.name if item.place else None,
        estimated_cost=cost,
        day_trip=item.day_trip,
        distance_km=item.distance_km,
        rule_based=False,
        cost_unknown=kind == UNKNOWN,
        neutral=neutral,
        not_priced=neutral and is_transfer and cost is None,
    )


def trim_itinerary(
    itinerary: ItinerarySection,
    day_kinds: Mapping[int, str],
    interest_tags: list[str] | tuple[str, ...],
    params: LeanParams,
    items_per_day: int = 3,
) -> TrimResult:
    """Trim the final itinerary to a lean one. Dates, day count and cities never change; no place is invented."""
    global _FREE_CLASSES
    tags = set(interest_tags)
    days = list(itinerary.days)
    try:
        from app.config import get_settings

        _FREE_CLASSES = get_settings().lean_free_classes
    except Exception:  # noqa: BLE001 - settings need secrets; direct callers use the documented defaults
        _FREE_CLASSES = DEFAULT_FREE_CLASSES
    unknown_kept = 0

    # 1. which days may stay day-trip days
    cand: list[tuple[int, int]] = []  # (-score, day_number)
    for d in days:
        if day_kinds.get(d.day_number, "FULL") in ("ARRIVAL", "DEPARTURE"):
            continue
        trips = [i for i in d.items if i.day_trip]
        if trips:
            cand.append((-max(_score(i, tags) for i in trips), d.day_number))
    keep_trip_days = {n for _, n in sorted(cand)[: params.max_daytrip_days]}

    out: list[LeanDay] = []
    dropped_titles: list[str] = []
    dropped_total = 0
    limited = False
    for d in days:
        kind = day_kinds.get(d.day_number, "FULL")
        if kind == "SKIP":  # A14.5.3: the traveller's own day stays as it is, with no cost and nothing to trim
            out.append(LeanDay(
                day_number=d.day_number, date=d.date, city=d.city, kind=kind, dropped_item_ids=[],
                items=[LeanItem(title=SKIP_DAY_TITLE, time_of_day=TimeOfDay.MORNING, estimated_cost=None, rule_based=True, neutral=True)],
            ))
            continue
        all_items = list(d.items)
        neutral = [i for i in all_items if classify(i) == NEUTRAL]  # always kept, never counted
        items = [i for i in all_items if classify(i) != NEUTRAL]
        if d.day_number not in keep_trip_days:
            if any(i.day_trip for i in items):
                limited = True
            items = [i for i in items if not i.day_trip]
        anchor: ItineraryItem | None = None
        if d.day_number in keep_trip_days:
            trips = [i for i in items if i.day_trip]
            anchor = max(trips, key=lambda i: (_score(i, tags), -items.index(i)))
            a_xy = _coords(anchor)
            kept_pool = []
            for i in items:
                if i is anchor:
                    kept_pool.append(i)
                    continue
                xy = _coords(i)
                if xy is not None and a_xy is not None:
                    if great_circle_km(xy[0], xy[1], a_xy[0], a_xy[1]) <= params.cluster_km:
                        kept_pool.append(i)
                elif xy is None and _is_free(i):
                    kept_pool.append(i)
            items = kept_pool
        free = [i for i in items if classify(i) == FREE]
        paid = [i for i in items if classify(i) == PAID]
        unknown = [i for i in items if classify(i) == UNKNOWN]
        kept_free = free[: max(0, items_per_day)]
        ranked = sorted(
            paid,
            key=lambda i: (-_score(i, tags), 0 if _verified(i) else 1, _cost_key(i), items.index(i)),
        )
        kept_paid: list[ItineraryItem] = []  # the paid cap (LEAN_MAX_PAID_PER_DAY) applies to PAID items only
        if anchor is not None and classify(anchor) == PAID and params.max_paid_per_day >= 1:
            kept_paid.append(anchor)
            ranked = [i for i in ranked if i is not anchor]
        for i in ranked:
            if len(kept_paid) >= params.max_paid_per_day:
                break
            kept_paid.append(i)
        if anchor is not None and classify(anchor) == FREE and anchor not in kept_free:
            kept_free = [anchor, *kept_free[: max(0, items_per_day - 1)]]
        room = max(0, items_per_day - len(kept_free) - len(kept_paid))  # UNKNOWN items fill the pace cap, in order
        kept_unknown = unknown[:room]
        if anchor is not None and classify(anchor) == UNKNOWN and anchor not in kept_unknown:
            kept_unknown = [anchor, *kept_unknown[: max(0, room - 1)]] if room else [anchor]
        unknown_kept += len(kept_unknown)
        kept_ids = {id(i) for i in kept_free + kept_paid + kept_unknown}
        kept_core = [i for i in items if id(i) in kept_ids][:MAX_ITEMS_PER_LEAN_DAY]
        kept_core_ids = {id(i) for i in kept_core}
        kept = [i for i in all_items if id(i) in kept_core_ids or id(i) in {id(n) for n in neutral}]
        from app.orchestration.tabs import _is_filler  # local: orchestration imports services

        dropped = [
            i for i in all_items if id(i) not in {id(k) for k in kept} and not _is_filler(i, d.city)
        ]  # A11.3b: search lines are neither kept nor counted as left out
        dropped_total += len(dropped)
        dropped_titles.extend(i.title for i in dropped if classify(i) == PAID)  # paid activities only (A8.9a)
        lean_items = [_lean_item(i) for i in kept]
        if not lean_items:
            lean_items = [
                LeanItem(
                    title=FREE_TIME_TITLE.format(city=d.city), time_of_day=TimeOfDay.MORNING, estimated_cost=None,
                    rule_based=True,
                )
            ]
        out.append(
            LeanDay(
                day_number=d.day_number, date=d.date, city=d.city, kind=kind, items=lean_items,
                dropped_item_ids=[i.id for i in dropped if i.id],
            )
        )
    n_trip = sum(1 for ld in out if any(i.day_trip for i in ld.items))
    return TrimResult(out, dropped_titles, dropped_total, limited, n_trip, unknown_kept)


def free_time_days(day_infos_: list[Any]) -> list[LeanDay]:
    """No itinerary at all: every day is one generic free-time item. Used when the section is missing."""
    return [
        LeanDay(
            day_number=di.day, date=di.date, city=di.city, kind=di.kind,
            items=[LeanItem(title=SKIP_DAY_TITLE if di.kind == "SKIP" else FREE_TIME_TITLE.format(city=di.city),
                            time_of_day=TimeOfDay.MORNING, rule_based=True)],
        )
        for di in day_infos_
    ]


# ----------------------------------------------------------------------------- shorter trip


def shorter_trip(
    *,
    gap: Decimal,
    per_night: Decimal,
    nights: int,
    end_date: date,
    lean_total: Decimal,
    budget_total: Decimal,
    currency: str,
    min_nights: int,
) -> ShorterTrip | None:
    """Fewest nights to cut so the lean plan fits, only when at least max(min_nights, ceil(nights/2)) remain."""
    if gap <= 0 or per_night <= 0 or nights <= 0:
        return None
    cut = math.ceil(gap / per_night)
    if cut < 1 or nights - cut < max(min_nights, math.ceil(nights / 2)):
        return None
    new_total = max(Decimal(0), lean_total - per_night * cut)
    return ShorterTrip(
        nights_cut=cut,
        new_nights=nights - cut,
        suggested_end_date=end_date - timedelta(days=cut),
        total_in_scope=Money(amount=new_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), currency=currency),
        fits=new_total <= budget_total,
        note=SHORTER_TRIP_NOTE,
    )


# ----------------------------------------------------------------------------- statements


def fit_explanation(budget: Decimal, total: Decimal, currency: str, top: list[tuple[str, int]]) -> str:
    """'Your budget of B covers P% of this plan as written (T). The biggest costs are a (x%) and b (y%).'"""
    covers = pct(budget, total)
    text = f"Your budget of {money_text(budget, currency)} covers {covers}% of this plan as written ({money_text(total, currency)})."
    if len(top) >= 2:
        text += f" The biggest costs are {top[0][0]} ({top[0][1]}%) and {top[1][0]} ({top[1][1]}%)."
    elif top:
        text += f" The biggest cost is {top[0][0]} ({top[0][1]}%)."
    return text


def true_minimum_statement(lean_total: Decimal, budget: Decimal, currency: str, shorter: ShorterTrip | None) -> str:
    base = f"Even the lean version costs about {money_text(lean_total, currency)} ({pct(lean_total, budget)}% of your budget)."
    if shorter is not None:
        tail = (
            f"For these dates plan on at least {money_text(lean_total, currency)}, or consider a trip of "
            f"{shorter.new_nights} nights (ending {shorter.suggested_end_date.isoformat()}, about "
            f"{money_text(shorter.total_in_scope.amount, currency)})."
        )
    else:
        tail = f"For these dates plan on at least {money_text(lean_total, currency)}, or raise the budget."
    return f"{base} {tail}"


def lean_highlight(lean_total: Decimal, currency: str, fits: bool, over_by: Decimal) -> str:
    verdict = "fits" if fits else f"still over by {money_text(over_by, currency)}"
    return f"Lean version: about {money_text(lean_total, currency)} ({verdict})"


def trade_off(code: LeanTradeOffCode, text: str, saving: Money | None = None) -> LeanTradeOff:
    return LeanTradeOff(code=code, text=text[:200], saving=saving)


def titles_text(titles: list[str], limit: int = 3) -> str:
    shown = [re.sub(r"\s+", " ", t).strip() for t in titles[:limit]]
    more = f" and {len(titles) - limit} more" if len(titles) > limit else ""
    return ", ".join(shown) + more


# ----------------------------------------------------------------------------- the lean intro (fixed template, A8.9b)

_TRADE_OFF_PHRASE = {
    LeanTradeOffCode.HOSTEL_BED: "a dorm bed instead of a hotel room",
    LeanTradeOffCode.CHEAPEST_FLIGHT: "the cheapest flight option",
    LeanTradeOffCode.ACTIVITIES_DROPPED: "fewer paid activities",
    LeanTradeOffCode.CHEAP_FOOD: "supermarket and street food",
    LeanTradeOffCode.DAY_TRIPS_LIMITED: "fewer day trips",
    LeanTradeOffCode.TRANSPORT_EXCLUDED: "day-trip transport not included",
}
WITHIN_CLOSE_OPENING = "Your plan fits the budget with little margin; here is a lower-cost version."


def intro_template(lean: Any, section: Any) -> str:
    """The lean plan's intro, a FIXED template filled with computed figures only (user decision: no AI text).
    `lean` is the LeanPlan, `section` the as-planned BudgetSection."""
    ccy = lean.total_in_scope.currency
    total = lean.total_in_scope.amount
    budget = section.budget_total.amount
    p = lean.share_of_budget_pct if lean.share_of_budget_pct is not None else pct(total, budget)
    verdict = "it fits" if lean.fits else f"still over by {money_text(max(Decimal(0), total - budget), ccy)}"
    phrases = [_TRADE_OFF_PHRASE[t.code] for t in lean.trade_offs if t.code in _TRADE_OFF_PHRASE][:3]
    head = f"A lower-cost version of the same dates: about {money_text(total, ccy)} ({p}% of your budget), {verdict}."
    if section.status is not None and section.status.value == "WITHIN":
        head = f"{WITHIN_CLOSE_OPENING} About {money_text(total, ccy)} ({p}% of your budget), {verdict}."
    changes = f" Main changes: {'; '.join(phrases)}." if phrases else ""
    return f"{head}{changes} Your dates are unchanged."
