"""Convert, dedupe and rank fare offers into up to three picks (Best balance, Cheapest, Non-stop).

Pure apart from the awaited FX call: no network of its own and no logging (no prices, IATA codes or offer ids).
Ranking uses only the traveller's total price in the plan currency, stops and times; never commission or markup.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from app.models.common import Link, LinkKind, Money
from app.models.sections import FarePick, FarePickLabel, FareSource, PriceBasis
from app.tools.fares.base import FareOffer

if TYPE_CHECKING:
    from app.services.fx import FxService

_CENT = Decimal("0.01")
_PRICED = tuple[FareOffer, Decimal]


def _q(v: Decimal) -> Decimal:
    return v.quantize(_CENT, rounding=ROUND_HALF_UP)


async def convert_offers(
    offers: list[FareOffer], currency: str, fx: FxService | None
) -> tuple[list[_PRICED], int]:
    """Per-person amount of each offer in `currency`; an offer that cannot be converted is dropped (counted)."""
    currency = currency.upper()
    rates: dict[str, Decimal | None] = {}
    out: list[_PRICED] = []
    dropped = 0
    for o in offers:
        src = o.price_per_person.currency.upper()
        if src == currency:
            out.append((o, _q(o.price_per_person.amount)))
            continue
        if src not in rates:
            r = await fx.rate(src, currency) if fx is not None else None
            rates[src] = Decimal(str(r.rate)) if r is not None and r.rate > 0 else None
        rate = rates[src]
        if rate is None:
            dropped += 1
            continue
        out.append((o, _q(o.price_per_person.amount * rate)))
    return out, dropped


def dedupe_key(o: FareOffer) -> tuple | None:
    """Carriers of the outbound plus both departure times; None (never merged) unless both times are stated."""
    out_t = o.outbound.depart_at_local
    in_t = o.inbound.depart_at_local if o.inbound else None
    if not out_t or not in_t:
        return None
    return (tuple(o.outbound.carriers), out_t, in_t)


def _source_rank(o: FareOffer) -> int:
    return 0 if o.source == FareSource.DUFFEL_LIVE else 1


def _sort_key(item: tuple[int, _PRICED]) -> tuple:
    idx, (o, price) = item
    return (price, _source_rank(o), o.outbound.depart_at_local or "￿", idx)


def _max_stops(o: FareOffer) -> int | None:
    legs = [o.outbound.stops] + ([o.inbound.stops] if o.inbound else [])
    if any(s is None for s in legs):
        return None
    return max(s for s in legs if s is not None)


def _dedupe(priced: list[_PRICED]) -> list[tuple[int, _PRICED]]:
    kept: dict[tuple | int, tuple[int, _PRICED]] = {}
    for idx, item in enumerate(priced):
        key = dedupe_key(item[0])
        slot: tuple | int = key if key is not None else idx
        cur = kept.get(slot)
        if cur is None:
            kept[slot] = (idx, item)
            continue
        cand = (_source_rank(item[0]), item[1], idx)
        have = (_source_rank(cur[1][0]), cur[1][1], cur[0])
        if cand < have:
            kept[slot] = (idx, item)
    return sorted(kept.values(), key=lambda t: t[0])


def _aware(v: datetime | None) -> datetime | None:
    if v is not None and v.tzinfo is None:
        return v.replace(tzinfo=UTC)  # a naive provider time is UTC
    return v


def build_fare_picks(priced: list[_PRICED], currency: str) -> list[FarePick]:
    return [p for p, _ in build_fare_picks_with_offers(priced, currency)]


def build_fare_picks_with_offers(priced: list[_PRICED], currency: str) -> list[tuple[FarePick, FareOffer]]:
    """Each pick with the source offer it was built from (M3: the offer id is carried, never re-matched)."""
    items = _dedupe(priced)
    if not items:
        return []
    ranked = sorted(items, key=_sort_key)

    best: tuple[int, _PRICED] | None = None
    within = [it for it in ranked if (m := _max_stops(it[1][0])) is not None and m <= 1]
    if within:
        best = within[0]
    else:
        known = [it for it in ranked if _max_stops(it[1][0]) is not None]
        if known:
            fewest = min(_max_stops(it[1][0]) for it in known)  # type: ignore[type-var]
            best = next(it for it in known if _max_stops(it[1][0]) == fewest)
    cheapest = ranked[0]
    nonstop = next((it for it in ranked if _max_stops(it[1][0]) == 0), None)

    order: list[tuple[int, _PRICED]] = []
    labels: dict[int, list[FarePickLabel]] = {}
    for label, it in (
        (FarePickLabel.BEST_BALANCE, best),
        (FarePickLabel.CHEAPEST, cheapest),
        (FarePickLabel.NON_STOP, nonstop),
    ):
        if it is None:
            continue
        if it[0] not in labels:
            labels[it[0]] = []
            order.append(it)
        labels[it[0]].append(label)

    currency = currency.upper()
    rows: list[tuple[FarePick, FareOffer]] = []
    for n, (idx, (o, converted)) in enumerate(order, start=1):
        differs = o.price_per_person.currency.upper() != currency
        rows.append((
            FarePick(
                id=f"fp_{n}",
                labels=labels[idx],
                source=o.source,
                price_basis=PriceBasis.QUOTED
                if o.source == FareSource.DUFFEL_LIVE
                else PriceBasis.OBSERVED_UNVERIFIED,
                price_per_person=o.price_per_person,
                price_total=o.price_total,
                price_converted=Money(amount=converted, currency=currency) if differs else None,
                outbound=o.outbound,
                inbound=o.inbound,
                checked_bags_included=o.checked_bags,
                cabin_bag_included=o.cabin_bag,
                seen_at=_aware(o.seen_at),
                expires_at=_aware(o.expires_at),
                book_link=Link(url=o.book_url, label="Book", kind=LinkKind.BOOKING) if o.book_url else None,
            ),
            o,
        ))
    return rows
