"""Multi-airport flight choices: one fare search per hub airport of the destination country, ranked together.

Each hub is asked through `FareService.picks_for` (the same eligibility, cache, per-source budget and breaker as the
main pair). The shared hourly request budget lives in the fare gates: a hub that comes back with `BUDGET_SPENT` ends
the loop and the result says so. Nothing here logs dates, prices, offer ids, URLs or names; only codes and IATA.
Pick ids are renumbered `fp_4` onward, so they never clash with the main fare picks `fp_1` to `fp_3`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from app.models.brief import TripBrief
from app.models.request import PlanRequest
from app.models.sections import (
    FarePick,
    FareSkipReason,
    FlightChoice,
    FlightNotice,
    FlightNoticeCode,
)
from app.orchestration.fallbacks import origin_iata_for
from app.services import flight_data as fd
from app.services.fare_service import FareOutcome, fare_query

logger = logging.getLogger(__name__)

MAX_CHOICES = 6
FIRST_CHOICE_ID = 4  # fp_1..fp_3 belong to the main fare picks
_CHEAPEST, _FEWEST_STOPS, _BEST_PER_HOUR = "CHEAPEST", "FEWEST_STOPS", "BEST_PER_HOUR"


class _Fares(Protocol):
    async def picks_for(self, req: PlanRequest, brief: TripBrief) -> FareOutcome | None: ...


@dataclass
class ChoicesOutcome:
    choices: list[FlightChoice] = field(default_factory=list)
    notice: FlightNotice | None = None
    offer_refs: dict[str, str] = field(default_factory=dict)  # choice pick id -> Duffel offer id (never leaves the agent)
    urls: list[str] = field(default_factory=list)  # Book URLs for the provenance check


# ---- ranking (pure) --------------------------------------------------------------------------------------------
def _price(p: FarePick) -> Decimal:
    return Decimal((p.price_converted or p.price_per_person).amount)


def _stops(p: FarePick) -> int | None:
    legs = [p.outbound.stops] + ([p.inbound.stops] if p.inbound else [])
    return None if any(s is None for s in legs) else sum(s for s in legs if s is not None)


def _hours(p: FarePick) -> Decimal | None:
    legs = [p.outbound.duration_minutes] + ([p.inbound.duration_minutes] if p.inbound else [])
    if any(m is None for m in legs) or not any(legs):
        return None
    return Decimal(sum(m for m in legs if m is not None)) / 60


def _per_hour(p: FarePick) -> Decimal | None:
    h = _hours(p)
    return _price(p) / h if h else None


_BIG = Decimal(10**9)


def rank_choices(rows: list[FlightChoice]) -> list[FlightChoice]:
    """Interleave the best rows of three orderings (cheapest, fewest stops, lowest price per travel hour), without
    repeats, keep the first six. Ties: fewer stops, then the order of `rows` (hub order). Each row's `rank_reasons`
    names the orderings it leads."""
    if not rows:
        return []
    idx = list(range(len(rows)))
    st = [_stops(r.pick) for r in rows]
    pr = [_price(r.pick) for r in rows]
    ph = [_per_hour(r.pick) for r in rows]
    big = 99
    orders = {
        _CHEAPEST: sorted(idx, key=lambda i: (pr[i], st[i] if st[i] is not None else big, i)),
        _FEWEST_STOPS: sorted(idx, key=lambda i: (st[i] if st[i] is not None else big, pr[i], i)),
        _BEST_PER_HOUR: sorted(idx, key=lambda i: (ph[i] if ph[i] is not None else _BIG, st[i] if st[i] is not None else big, i)),
    }
    leads: dict[int, list[str]] = {}
    for key, order in orders.items():
        top = order[0]
        known = {_CHEAPEST: True, _FEWEST_STOPS: st[top] is not None, _BEST_PER_HOUR: ph[top] is not None}[key]
        if known:
            leads.setdefault(top, []).append(key)
    seen: list[int] = []
    for pos in range(len(rows)):
        for order in orders.values():
            if order[pos] not in seen:
                seen.append(order[pos])
    return [rows[i].model_copy(update={"rank_reasons": leads.get(i, [])}) for i in seen[:MAX_CHOICES]]


# ---- search ----------------------------------------------------------------------------------------------------
def _pick_key(p: FarePick) -> tuple | None:
    """Same rule as `fare_picks.dedupe_key`: carriers of the outbound plus both departure times; None (never merged)
    unless both times are stated."""
    out_t = p.outbound.depart_at_local
    in_t = p.inbound.depart_at_local if p.inbound else None
    if not out_t or not in_t:
        return None
    return (tuple(p.outbound.carriers), out_t, in_t)


def _notice(code: FlightNoticeCode, text: str) -> FlightNotice:
    return FlightNotice(code=code, text=text)


def _first_reason(outcome: FareOutcome) -> FareSkipReason | None:
    reasons = [s.reason for s in outcome.search.skipped]
    return next((r for r in reasons if r != FareSkipReason.BUDGET_SPENT), reasons[0] if reasons else None)


async def build_flight_choices(
    req: PlanRequest,
    brief: TripBrief,
    fares: _Fares,
    hubs: list[fd.Airport],
    max_choices: int = MAX_CHOICES,
    *,
    deadline_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> ChoicesOutcome:
    origin = (brief.origin_iata or origin_iata_for(req) or "").upper()
    if not origin:
        return ChoicesOutcome(notice=_notice(
            FlightNoticeCode.NO_ORIGIN_AIRPORT,
            "No airport is known for the departure city, so airports at the destination were not compared. "
            "Enter the departure airport code to compare them."))
    if not hubs:
        return ChoicesOutcome(notice=_notice(
            FlightNoticeCode.NO_DEST_AIRPORT,
            "No main airports are known for the destination country, so airports were not compared."))

    started = clock()
    rows: list[FlightChoice] = []  # choices still carrying the local id picks_for gave
    refs_by_local: dict[tuple[str, str], str] = {}  # (hub IATA, the id picks_for gave) -> Duffel offer id
    seen_keys: set[tuple] = set()
    asked = 0
    budget_cut = False
    last_reason: FareSkipReason | None = None
    for i, hub in enumerate(hubs):
        if hub.iata.upper() == origin:
            continue
        if asked and deadline_s is not None and clock() - started >= deadline_s:
            budget_cut = True  # overall time spent: keep what was found, do not ask the remaining hubs
            last_reason = FareSkipReason.TIMEOUT
            break
        hub_brief = brief.model_copy(update={"arrival_airport_iata": hub.iata, "departure_airport_iata": hub.iata})
        asked += 1
        try:
            outcome = await fares.picks_for(req, hub_brief)
        except Exception:  # noqa: BLE001 - fares must never fail the plan; CancelledError is not an Exception
            logger.warning("flight_choices_failed", extra={"event": "flight_choices_failed", "reason": "service_error", "airport": hub.iata})
            last_reason = FareSkipReason.ERROR
            continue
        if outcome is None:
            q = fare_query(req, hub_brief)
            last_reason = q[1] if isinstance(q, tuple) else FareSkipReason.NOT_CONFIGURED
            break  # eligibility does not depend on the hub: asking the others would give the same answer
        for p in outcome.picks:
            key = _pick_key(p)
            if key is not None:
                if key in seen_keys:
                    continue
                seen_keys.add(key)
            rows.append(FlightChoice(airport_iata=hub.iata, airport_city=hub.city or None, pick=p))
            if p.id in outcome.offer_refs:
                refs_by_local[(hub.iata, p.id)] = outcome.offer_refs[p.id]
        if any(s.reason == FareSkipReason.BUDGET_SPENT for s in outcome.search.skipped):
            budget_cut = bool(not outcome.picks or i < len(hubs) - 1)
            last_reason = FareSkipReason.BUDGET_SPENT
            break
        if not outcome.picks:
            last_reason = _first_reason(outcome) or FareSkipReason.NO_RESULT

    ranked = rank_choices(rows)[: max(0, min(max_choices, MAX_CHOICES))]
    choices: list[FlightChoice] = []
    refs: dict[str, str] = {}
    urls: list[str] = []
    for n, c in enumerate(ranked, start=FIRST_CHOICE_ID):
        new_id = f"fp_{n}"
        ref = refs_by_local.get((c.airport_iata, c.pick.id))
        if ref:
            refs[new_id] = ref
        if c.pick.book_link is not None:
            urls.append(c.pick.book_link.url)
        choices.append(c.model_copy(update={"pick": c.pick.model_copy(update={"id": new_id})}))

    notice: FlightNotice | None = None
    if budget_cut:
        notice = _notice(
            FlightNoticeCode.BUDGET_CUT_SHORT,
            "The time or hourly limit for fare searches was reached, so not every airport was compared."
            if choices else "The time or hourly limit for fare searches was reached, so airports were not compared.")
    elif not choices:
        why = last_reason.value if last_reason else FareSkipReason.NO_RESULT.value
        notice = _notice(FlightNoticeCode.NO_FARES, f"No fares were found at the destination airports (reason: {why}).")
    logger.info("flight_choices", extra={
        "event": "flight_choices", "hubs_asked": asked, "items_kept": len(choices),
        "reason": notice.code.value if notice else "OK",
    })
    return ChoicesOutcome(choices=choices, notice=notice, offer_refs=refs, urls=urls)
