"""Travel between stay cities (A8.8). Pure: no network, no LLM.

`intercity_legs` lists one leg per pair of consecutive stays in different cities, with a rough rail distance
(great-circle between the airports.csv coordinates x RAIL_DETOUR_FACTOR). `transfer_item` builds the itinerary item
for it; `rail_cost_usd` gives the per-person planning figure from the cost table (None when the table has no figure,
never a guess). A rail operator link is link-only (a fixed home page, no dates, no city names); beyond RAIL_MAX_KM or
without an operator row the item says "compare train, bus and flights" with one search link (city names only).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.models.brief import TripBrief
from app.models.common import LinkKind, Money
from app.models.sections import ItemKind, ItineraryItem, TimeOfDay
from app.services import cost_levels as cl
from app.services import flight_data
from app.services.link_policy import OfficialDomains, make_link
from app.tools import deeplinks as dl


@dataclass(frozen=True)
class Leg:
    from_city: str
    to_city: str
    from_country: str
    to_country: str
    date: dt.date
    distance_km: int | None


def intercity_legs(brief: TripBrief, detour_factor: float = 1.25) -> list[Leg]:
    legs: list[Leg] = []
    stops = list(brief.city_plan)
    for a, b in zip(stops, stops[1:], strict=False):
        if a.city.casefold() == b.city.casefold():
            continue
        ca = flight_data.city_coords(a.city, a.country, a.airport_iata)
        cb = flight_data.city_coords(b.city, b.country, b.airport_iata)
        km = None
        if ca is not None and cb is not None:
            km = round(flight_data.great_circle_km(ca[0], ca[1], cb[0], cb[1]) * detour_factor)
        legs.append(Leg(a.city, b.city, a.country, b.country, b.check_in, km))
    return legs


def rail_operator(leg: Leg, official: OfficialDomains, rail_max_km: int) -> dict[str, str] | None:
    """The operator row when rail is the suggested mode: both countries have one, and the distance is known and short
    enough. The operator of the origin country is shown (a same-country leg is the common case)."""
    if leg.distance_km is None or leg.distance_km > rail_max_km:
        return None
    ops = official.rail_operators
    if leg.from_country.upper() not in ops or leg.to_country.upper() not in ops:
        return None
    return ops[leg.from_country.upper()]


def rail_rate_usd_per_km(leg: Leg, tier: cl.Tier) -> Decimal | None:
    """Rate of the destination country when both match, else of the origin country; None when the table has none."""
    r = cl.intercity_rail_rate(leg.from_country, tier)
    r2 = cl.intercity_rail_rate(leg.to_country, tier)
    if leg.from_country.upper() == leg.to_country.upper():
        return r
    return max(r, r2) if r is not None and r2 is not None else None


def rail_cost_usd(leg: Leg, tier: cl.Tier) -> Decimal | None:
    rate = rail_rate_usd_per_km(leg, tier)
    if rate is None or leg.distance_km is None:
        return None
    return (rate * leg.distance_km).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def transfer_item(
    leg: Leg, official: OfficialDomains, urls: list[str], *, rail_max_km: int, tier: cl.Tier = cl.Tier.MID,
    day: int = 0,
) -> ItineraryItem:
    op = rail_operator(leg, official, rail_max_km)
    when = leg.date.strftime("%-d %b %Y") if hasattr(leg.date, "strftime") else str(leg.date)
    if op is not None and leg.distance_km is not None:
        title = f"Train {leg.from_city} to {leg.to_city} (about {leg.distance_km} km)"
        desc = f"Rough planning figure; check times and fares on {op['name']}. Travel day: {when}."
        link = make_link(op["url"], f"{op['name']} (check times and fares)", LinkKind.TICKETS, official)
        cost_usd = rail_cost_usd(leg, tier)
        cost = Money(amount=Decimal(round(cost_usd)), currency="USD") if cost_usd is not None else None
    else:
        title = f"Travel {leg.from_city} to {leg.to_city}: compare train, bus and flights"
        desc = f"Check the options and fares yourself. Travel day: {when}."
        link = make_link(
            dl.web_search_url(f"{leg.from_city} to {leg.to_city}"), f"Search: {leg.from_city} to {leg.to_city}", LinkKind.SEARCH,
            official,
        )
        cost = None
    if link is not None:
        urls.append(link.url)
    return ItineraryItem(
        id=f"tr{day}", time_of_day=TimeOfDay.MORNING, title=title[:200], description=desc, estimated_cost=cost,
        booking_link=link, ai_generated=False, item_kind=ItemKind.TRANSFER, distance_km=leg.distance_km,
    )
