"""Deterministic fallbacks (no LLM): brief, per-section deep-link sections, overview."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import pycountry

from app.models.brief import BudgetGuidance, CityStop, Party, ResolvedDates, TripBrief
from app.models.common import (
    AgeGroup,
    Confidence,
    DataSource,
    DatesMode,
    Link,
    LinkKind,
    Money,
    Section,
    Severity,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.result import VISA_DISCLAIMER
from app.models.sections import (
    BudgetSection,
    Channel,
    ChecklistSection,
    CityStay,
    DiningSection,
    EssentialsSection,
    FigureBasis,
    FlightSearchParams,
    FlightSection,
    Health,
    HotelSection,
    ItemKind,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    PackingCategory,
    PlaceRef,
    Requirement,
    Restaurant,
    Safety,
    TimeOfDay,
    TravelerVisa,
    TripType,
    VisaApplication,
    VisaSection,
    VisaStep,
)
from app.services import country_facts
from app.services.budget import flight_figure
from app.services.day_plan import SKIP_DAY_TITLE, DayInfo, day_infos
from app.services.flight_data import resolve_origin_airport
from app.services.flight_figure import best_balance_pick_text
from app.services.link_policy import OfficialDomains, make_link
from app.services.text_util import a_an
from app.tools import deeplinks as dl


def country_name(iso2: str) -> str:
    c = pycountry.countries.get(alpha_2=iso2.upper())
    return (getattr(c, "common_name", None) or c.name) if c else iso2


def party_from_request(req: PlanRequest) -> Party:
    adults = children = infants = 0
    ages: list[int] = []
    for t in req.travelers:
        if t.age_at_departure < 2:
            infants += 1
        elif t.age_at_departure < 12:
            children += 1
            ages.append(t.age_at_departure)
        else:
            adults += 1
    return Party(
        adults=adults, children=children, infants=infants, children_ages=ages, travelers_count=len(req.travelers)
    )


def is_iata(code: str | None) -> bool:
    return code is not None and len(code) == 3 and code.isalpha() and code.isupper()


def google_search_url(q: str) -> str:
    return "https://www.google.com/search?q=" + quote(q)


def deterministic_brief(req: PlanRequest, official: OfficialDomains) -> TripBrief:
    d = req.dates
    if d.mode == DatesMode.EXACT:
        start, end = d.start_date, d.end_date
    else:
        start = d.window_start
        end = start + timedelta(days=d.length_days or 1) if start is not None else None
    assert start is not None and end is not None
    nights = max(1, (end - start).days)
    cities = list(req.destination.cities) or [country_name(req.destination.country)]
    cities = cities[: max(1, nights)]
    base, extra = divmod(nights, len(cities))
    stops: list[CityStop] = []
    cursor = start
    for i, city in enumerate(cities):
        n = base + (1 if i < extra else 0)
        stops.append(
            CityStop(
                city=city,
                country=req.destination.country,
                check_in=cursor,
                check_out=cursor + timedelta(days=n),
                nights=n,
            )
        )
        cursor += timedelta(days=n)
    schengen = req.destination.country if req.destination.country in official.schengen_members else None
    return TripBrief(
        resolved_dates=ResolvedDates(start_date=start, end_date=cursor, nights=nights, rationale=None),
        city_plan=stops,
        origin_iata=origin_iata_for(req),
        schengen_main_destination=schengen,
        party=party_from_request(req),
        skip_dates=list(req.dates.skip_dates),
        budget_guidance=BudgetGuidance(),
        assumptions=["Dates and city split were computed without the planner (fallback)."],
    )


ARRANGED_NOTE = "You told us your stay is arranged. No stays were searched."


def _link(url: str, label: str, kind: LinkKind, official: OfficialDomains) -> Link | None:
    return make_link(url, label, kind, official)


def _compact(links: list[Link | None]) -> list[Link]:
    return [x for x in links if x is not None]


def origin_iata_for(req: PlanRequest) -> str | None:
    """The origin airport: the user's explicit code wins, else resolved from the origin city in the country of
    residence (the request has no separate origin country)."""
    if req.origin.airport_iata:
        return req.origin.airport_iata
    ap = resolve_origin_airport(req.origin.city, req.residence.country)
    return ap.iata if ap else None


def flight_links(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> list[Link]:
    rd = brief.resolved_dates
    origin = brief.origin_iata or origin_iata_for(req) or req.origin.city or ""
    dest = brief.arrival_airport_iata or brief.city_plan[0].airport_iata or brief.city_plan[0].city
    ret_origin = brief.departure_airport_iata or brief.city_plan[-1].airport_iata
    cur = req.budget.currency
    p = brief.party
    cabin = req.preferences.flights.cabin_class
    out: list[Link | None] = []
    open_jaw = bool(ret_origin and ret_origin != dest and is_iata(ret_origin))
    if open_jaw:
        out.append(
            _link(
                dl.google_flights_open_jaw_url(origin, dest, rd.start_date, ret_origin, origin, rd.end_date, cur),  # type: ignore[arg-type]
                "Google Flights (open-jaw)", LinkKind.SEARCH, official,
            )
        )
    else:
        out.append(
            _link(
                dl.google_flights_url(origin, dest, rd.start_date, rd.end_date, p.adults, p.children, p.infants, cabin, cur),
                "Google Flights", LinkKind.SEARCH, official,
            )
        )
    if is_iata(origin) and is_iata(dest):
        for site, fn in dl.FLIGHT_ENGINES:
            if open_jaw:
                out.append(_link(fn(origin, dest, rd.start_date, None, p.adults, p.children_ages, p.infants, cabin), f"{site} outbound", LinkKind.SEARCH, official))
                out.append(_link(fn(ret_origin, origin, rd.end_date, None, p.adults, p.children_ages, p.infants, cabin), f"{site} return", LinkKind.SEARCH, official))  # type: ignore[arg-type]
            else:
                out.append(_link(fn(origin, dest, rd.start_date, rd.end_date, p.adults, p.children_ages, p.infants, cabin), site, LinkKind.SEARCH, official))
        out.append(_link(dl.roame_url(), dl.ROAME_LABEL, LinkKind.SEARCH, official))
    return _compact(out)


def flight_search_params(req: PlanRequest, brief: TripBrief) -> FlightSearchParams:
    rd, p = brief.resolved_dates, brief.party
    dest = brief.arrival_airport_iata or brief.city_plan[0].airport_iata
    ret_origin = brief.departure_airport_iata or brief.city_plan[-1].airport_iata
    open_jaw = bool(ret_origin and dest and ret_origin != dest)
    return FlightSearchParams(
        origin_iata=brief.origin_iata or req.origin.airport_iata,
        destination_iata=dest,
        return_origin_iata=ret_origin if open_jaw else None,
        depart_date=rd.start_date,
        return_date=rd.end_date,
        adults=p.adults,
        children=p.children,
        infants=p.infants,
        cabin_class=req.preferences.flights.cabin_class,
        trip_type=TripType.OPEN_JAW if open_jaw else TripType.ROUND_TRIP,
    )


def flights_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> FlightSection:
    return FlightSection(
        data_source=DataSource.DEEP_LINKS_ONLY,
        search_params=flight_search_params(req, brief),
        options=[],
        search_links=flight_links(req, brief, official),
        tips=["Live prices are not available; compare fares on the linked search sites."],
    )


def hotel_links(req: PlanRequest, brief: TripBrief, stop: CityStop, official: OfficialDomains) -> list[Link]:
    acc = req.preferences.accommodation
    p = brief.party
    country = country_name(stop.country)
    return _compact(
        [
            _link(
                dl.booking_search_url(
                    f"{stop.city}, {country}", stop.check_in, stop.check_out, p.adults + 0, p.children_ages + [1] * p.infants,
                    acc.rooms, acc.min_stars, acc.max_stars, req.budget.currency,
                ),
                f"Hotels in {stop.city} on Booking.com", LinkKind.BOOKING, official,
            ),
            _link(dl.google_hotels_url(stop.city), f"Hotels in {stop.city} on Google Hotels", LinkKind.SEARCH, official),
            _link(dl.google_maps_search_url(f"hotels in {stop.city}"), f"Hotels in {stop.city} on Google Maps", LinkKind.MAP, official),
        ]
    )


def arranged_hotel_section(brief: TripBrief) -> HotelSection:
    """A14.5.2: the stay is arranged by the traveller: one city stay per stop, no recommendations, no search links."""
    return HotelSection(
        data_source=DataSource.DEEP_LINKS_ONLY,
        city_stays=[
            CityStay(city=s.city, check_in=s.check_in, check_out=s.check_out, nights=s.nights, recommendations=[],
                     search_links=[], coverage_note=ARRANGED_NOTE)
            for s in brief.city_plan
        ],
    )


def hotels_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> HotelSection:
    if req.preferences.accommodation.arranged:
        return arranged_hotel_section(brief)
    return HotelSection(
        data_source=DataSource.DEEP_LINKS_ONLY,
        city_stays=[
            CityStay(
                city=s.city, check_in=s.check_in, check_out=s.check_out, nights=s.nights,
                recommendations=[], search_links=hotel_links(req, brief, s, official),
            )
            for s in brief.city_plan
        ],
    )


HYBRID_VISA_SUMMARY = (
    "We could not confirm whether you need a visa, because the curated visa data is not available on this setup. "
    "Use the official sources and links below and verify the visa rules for your passport and residence at the "
    "official source (embassy, consulate or the government portal) before booking. "
    "The app gives guidance, not legal advice, and cannot promise a visa."
)


_FAMILY_SITE = {"VFS_GLOBAL": "vfsglobal.com", "TLSCONTACT": "tlscontact.com", "BLS_INTERNATIONAL": "blsinternational.com"}


def _queries_for_channel(queries: list[str], channel: str) -> list[str]:
    """A8.3b: with a known provider, a search step never names another provider family."""
    keep = _FAMILY_SITE.get(channel)
    if keep is None:
        return queries
    others = [d for d in _FAMILY_SITE.values() if d != keep]
    return [q for q in queries if not any(f"site:{d}" in q for d in others)]


def visa_fallback(
    req: PlanRequest, brief: TripBrief, official: OfficialDomains, *, summary: str | None = None,
    channel: str | None = None,
) -> VisaSection:
    dest, res = req.destination.country, req.residence.country
    dname, rname = country_name(dest), country_name(res)
    portal = official.portals.get(dest)
    steps = []
    queries = dl.visa_search_queries(rname, dname)
    if channel is not None:
        queries = _queries_for_channel(queries, channel)
    for i, q in enumerate(queries[:4], start=1):
        steps.append(
            VisaStep(order=i, title=f"Search: {q}", detail="Open official sources only.", link=_link(google_search_url(q), "Web search", LinkKind.SEARCH, official))
        )
    return VisaSection(
        destination_country=dest,
        residence_country=res,
        summary=summary
        or (
            "We could not confirm the entry requirements. Check the official portal and the embassy or authorized "
            "visa center and verify them before booking. The app gives guidance, not legal advice, and cannot promise a visa."
        ),
        per_traveler=[
            TravelerVisa(
                traveler_ref=t.ref, requirement=Requirement.UNKNOWN, notes="Entry rule not confirmed: see the official portal.",
                confidence=Confidence.LOW,
            )
            for t in req.travelers
        ],
        application=VisaApplication(
            channel=Channel.UNKNOWN,
            official_info_link=_link(portal, f"{dname} official visa information", LinkKind.OFFICIAL, official) if portal else None,
        ),
        steps=steps,
        confidence=Confidence.LOW,
        disclaimer=VISA_DISCLAIMER,
    )


def _maps_link(query: str, label: str, official: OfficialDomains, urls: list[str]) -> Link | None:
    ln = make_link(dl.google_maps_search_url(query), label, LinkKind.MAP, official)
    if ln is not None:
        urls.append(ln.url)
    return ln


# A14.6: one fixed Google Maps search per existing interest tag (the tag file itself is pinned data and is not changed).
_TAG_QUERIES = {
    "hiking": "hiking trails near {city}",
    "museums": "museums in {city}",
    "history": "historic sites in {city}",
    "nightlife": "live music in {city}",
    "food": "local food in {city}",
    "markets": "markets in {city}",
    "nature": "nature near {city}",
    "beaches": "beaches near {city}",
    "flowers_gardens": "gardens in {city}",
}


def _tag_query(tags: Sequence[str], day: int, city: str) -> str | None:
    """The search of the day: the matched tags in vocabulary order, rotated by the day number (None without a match)."""
    usable = [t for t in tags if t in _TAG_QUERIES]
    if not usable:
        return None
    return _TAG_QUERIES[usable[day % len(usable)]].format(city=city)


def rule_day(info: DayInfo, official: OfficialDomains, urls: list[str], tags: Sequence[str] = ()) -> ItineraryDay:
    """The rule-based day for one date (one per calendar day; A10.3 moved it here from tabs). `tags` are closed interest
    tags (A14.6): a FULL day's second line is then a search for one matched tag instead of the generic one."""
    if info.kind == "SKIP":  # A14.5.3: the traveller planned this day: one fixed line, no place, no link, no cost
        return ItineraryDay(
            day_number=info.day, date=info.date, city=info.city, theme=None,
            items=[ItineraryItem(id=f"fb{info.day}s", title=SKIP_DAY_TITLE, item_kind=ItemKind.FREE_TIME)],
        )
    link = _maps_link(f"things to do in {info.city}", f"Things to do in {info.city}", official, urls)
    title, tod = f"Things to do in {info.city}", TimeOfDay.MORNING
    if info.kind == "ARRIVAL":  # A14.6a: the arrival day starts in the afternoon, the departure day ends in the morning
        title, tod = f"After arrival: things to do in {info.city}", TimeOfDay.AFTERNOON
    elif info.kind == "DEPARTURE":
        title, tod = f"Before you leave: things to do in {info.city}", TimeOfDay.MORNING
    items = [ItineraryItem(id=f"fb{info.day}", time_of_day=tod, title=title, place=PlaceRef(name=info.city, map_link=link))]
    if info.kind == "FULL":  # a full day never shows a single line: a second generic, honest search link
        query = _tag_query(tags, info.day, info.city)
        if query is not None:
            text = query[0].upper() + query[1:]
            link2 = _maps_link(query, f"Google Maps: {query}", official, urls)
            items.append(ItineraryItem(
                id=f"fb{info.day}b", time_of_day=TimeOfDay.AFTERNOON, title=text, place=PlaceRef(name=info.city, map_link=link2),
            ))
        else:
            link2 = _maps_link(f"parks and viewpoints in {info.city}", f"Parks and viewpoints in {info.city}", official, urls)
            items.append(
                ItineraryItem(
                    id=f"fb{info.day}b", time_of_day=TimeOfDay.AFTERNOON, title=f"Parks, viewpoints and walks in {info.city}",
                    place=PlaceRef(name=info.city, map_link=link2),
                )
            )
    return ItineraryDay(day_number=info.day, date=info.date, city=info.city, theme="Things to do", items=items)


def rule_tags(req: PlanRequest) -> list[str]:
    """Closed interest tags of a request (interests and travel styles mapped locally; no free text leaves this function)."""
    from app.services import interest_tags as it_tags

    return it_tags.map_interests(req.preferences.interests, [s.value for s in req.preferences.travel_styles])


def itinerary_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> ItinerarySection:
    """A10.3: one rule-based day per calendar day (arrival and departure days get one item, full days two)."""
    tags = rule_tags(req)
    return ItinerarySection(days=[rule_day(i, official, [], tags) for i in day_infos(brief)])


def dining_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> DiningSection:
    diet = " ".join(t.value.lower().replace("_", " ") for t in req.dietary.tags) or "local"
    restaurants = []
    for i, s in enumerate(brief.city_plan, start=1):
        q = f"{diet} restaurants in {s.city}"
        restaurants.append(
            Restaurant(
                id=f"r{i}", name=f"Find {q}", city=s.city, diet_confidence=Confidence.LOW,
                map_link=_link(dl.google_maps_search_url(q), q, LinkKind.MAP, official),
                notes="Search link only; no verified recommendations. Always tell staff about allergies.",
            )
        )
    return DiningSection(restaurants=restaurants)


def essentials_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> EssentialsSection:
    dname, rname = country_name(req.destination.country), country_name(req.residence.country)
    return EssentialsSection(
        health=Health(
            notes="Check health requirements with an official health authority.",
            links=_compact([_link(google_search_url(f"{dname} travel health recommendations"), "Health information search", LinkKind.SEARCH, official)]),
        ),
        safety=Safety(
            advisory_summary="Check your government's travel advisory for the destination.",
            links=_compact([_link(google_search_url(f"{rname} government travel advisory {dname}"), "Travel advisory search", LinkKind.SEARCH, official)]),
        ),
    )


def section_fallback(section: Section, req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> Any:
    builders: dict[Section, Callable[[PlanRequest, TripBrief, OfficialDomains], Any]] = {
        Section.VISA: visa_fallback,
        Section.FLIGHTS: flights_fallback,
        Section.HOTELS: hotels_fallback,
        Section.ITINERARY: itinerary_fallback,
        Section.DINING: dining_fallback,
        Section.ESSENTIALS: essentials_fallback,
    }
    return builders[section](req, brief, official)


def _money_text(m) -> str:
    return f"{m.amount} {m.currency}"


def is_search_row(r: Any) -> bool:
    """A dining row that is only a search link ('Find vegetarian restaurants in X'), not a restaurant idea."""
    return not r.ai_generated and (r.notes or "").startswith("Search link only")


def open_jaw_suggestion(brief: TripBrief, flights: FlightSection | None) -> str | None:
    """A8.8: a labelled suggestion, never priced and never applied. Only for a multi-city ROUND_TRIP whose last stay city
    has a different main airport than the arrival one (a trip already searched as open-jaw needs no hint)."""
    from app.services import flight_data

    if flights is None or flights.search_params is None or flights.search_params.trip_type != TripType.ROUND_TRIP:
        return None
    stops = list(brief.city_plan)
    if len(stops) < 2:
        return None
    first, last = stops[0], stops[-1]
    a_in = flight_data.get_airport(brief.arrival_airport_iata or first.airport_iata) or flight_data.city_airport(first.city, first.country)
    a_out = flight_data.get_airport(last.airport_iata) or flight_data.city_airport(last.city, last.country)
    if a_in is None or a_out is None or a_in.iata == a_out.iata:
        return None
    return (
        f"Suggestion: an open-jaw ticket (into {a_in.city}, home from {a_out.city}) avoids going back to {first.city}. "
        "Not priced or checked."
    )


def trip_title(req: PlanRequest, brief: TripBrief) -> str:
    """Server-built title (A8.10): 'Beirut to Berlin and Munich · 14\u201322 Jun 2027'. The AI title is ignored."""
    from app.services import flight_data

    cities: list[str] = []
    for c in brief.city_plan:
        if c.city not in cities:
            cities.append(c.city)
    joined = cities[0] if len(cities) == 1 else ", ".join(cities[:-1]) + " and " + cities[-1]
    origin = req.origin.city
    if not origin:
        ap = flight_data.get_airport(brief.origin_iata or req.origin.airport_iata)
        origin = ap.city if ap else None
    rd = brief.resolved_dates
    s, e = rd.start_date, rd.end_date
    if s.year == e.year and s.month == e.month:
        span = f"{s.day}\u2013{e.day} {e:%b} {e.year}"
    elif s.year == e.year:
        span = f"{s.day} {s:%b}\u2013{e.day} {e:%b} {e.year}"
    else:
        span = f"{s.day} {s:%b} {s.year}\u2013{e.day} {e:%b} {e.year}"
    head = f"{origin} to {joined}" if origin else f"Trip to {joined}"
    return f"{head} \u00b7 {span}"[:120]


def deterministic_overview(
    req: PlanRequest,
    brief: TripBrief,
    *,
    flights: FlightSection | None = None,
    budget: BudgetSection | None = None,
) -> tuple[str, str]:
    """Rule-based title and summary. Only facts the server computed; prices are always 'unverified'."""
    dname = country_name(req.destination.country)
    rd = brief.resolved_dates
    parts = [
        f"{a_an(str(rd.nights)).capitalize()} {rd.nights}-night trip to {dname} from {rd.start_date.isoformat()} to "
        f"{rd.end_date.isoformat()} for {len(req.travelers)} traveler(s)."
    ]
    if flights is not None and flights.picks_summary:
        parts.append(flights.picks_summary)
    if budget is not None and budget.status is not None:
        parts.append(
            f"Estimated in-scope cost: {_money_text(budget.total_in_scope)} against a budget of "
            f"{_money_text(budget.budget_total)} (unverified estimate)."
        )
    parts.append(
        "Some sections use links instead of live data; verify visa rules, prices and availability "
        "at the official source linked in each section."
    )
    return trip_title(req, brief), " ".join(parts)


def deterministic_highlights(
    req: PlanRequest,
    brief: TripBrief,
    *,
    flights: FlightSection | None = None,
    budget: BudgetSection | None = None,
) -> list[str]:
    out = [
        f"{brief.resolved_dates.nights} nights: {', '.join(c.city for c in brief.city_plan)}"[:200],
        "Visa rules: verify at the official source before booking.",
    ]
    lead = best_balance_pick_text(flights, req.budget.currency) if flights is not None else None  # I1: THE flight figure
    if lead:
        out.append(lead[:200])
    if flights is not None and flights.picks is not None:
        by_id = {o.id: o for o in flights.options}
        for label, pid in (
            ("Cheapest seen", flights.picks.cheapest_id),
            ("Best value", flights.picks.best_value_id),
            ("Most comfortable", flights.picks.most_comfortable_id),
        ):
            o = by_id.get(pid) if pid else None
            if o is not None:
                fig = flight_figure(o) if not lead else None  # one figure: the pick when there is one (I1)
                price = f", about {_money_text(Money(amount=fig[0], currency=fig[1]))} (unverified)" if fig else ""
                if fig and o.figure_basis == FigureBasis.FLOOR:
                    price = f", about {_money_text(Money(amount=fig[0], currency=fig[1]))} (distance-based estimate)"
                    if o.figure_low is not None:  # A11.5c
                        price = (
                            f", about {_money_text(o.figure_low)} to {_money_text(Money(amount=fig[0], currency=fig[1]))}"
                            " (estimate; low end from teaser prices)"
                        )
                stops = ""
                if o.stops == 0:
                    stops = (
                        ". Outbound non-stop (seen in search results, unverified); return not checked"
                        if o.return_stops is None
                        else ". Non-stop both ways (seen in search results, unverified)"
                    )
                out.append(f"{label} flight: {', '.join(o.carriers) or 'carrier not stated'}{price}{stops}"[:200])
    if budget is not None and budget.status is not None:
        if budget.intercity_at_risk:
            out.append(f"Budget status: {budget.status.value} before travel between cities (estimate)")
        else:
            out.append(f"Budget status: {budget.status.value} (estimate)")
    if budget is not None and budget.lean_plan is not None:
        from app.services import lean_plan as lp

        lean = budget.lean_plan
        over = max(Decimal(0), -lean.difference.amount)
        out.append(lp.lean_highlight(lean.total_in_scope.amount, budget.currency, lean.fits, over))
    return out[:7]


def deterministic_checklist(req: PlanRequest, brief: TripBrief) -> ChecklistSection:
    """Generic, honest pre-trip checklist content (the dated timeline is added by postprocess)."""
    docs = [
        "Passports (valid for the whole stay; check the destination's validity rule)",
        "Visa or electronic authorization, if the official source says one is required",
        "Travel insurance policy details",
        "Flight and hotel booking confirmations",
        "Payment cards and some local cash",
    ]
    if any(t.age_group in (AgeGroup.INFANT, AgeGroup.CHILD, AgeGroup.TEEN) for t in req.travelers):
        docs.append("Birth certificates (and a parental consent letter if a minor travels with one adult)")
    electronics = ["Phone and charger"]
    needed = country_facts.adapter_needed(req.residence.country, req.destination.country)
    if needed is True:
        home, dest = country_facts.get(req.residence.country), country_facts.get(req.destination.country)
        assert home is not None and dest is not None
        electronics.append(
            f"Plug adapter (destination uses type {', '.join(dest.plug_types)}; home uses {', '.join(home.plug_types)})"
        )
    elif needed is None:
        electronics.append("Check whether you need a plug adapter")  # False: no adapter line at all
    return ChecklistSection(
        packing_list=[
            PackingCategory(category="Documents and money", items=["Passports", "Cards and cash", "Printed bookings"]),
            PackingCategory(category="Health", items=["Regular medication in original packaging", "Basic first-aid items"]),
            PackingCategory(category="Electronics", items=electronics),
            PackingCategory(category="Clothing", items=["Check the weather forecast before you pack"]),
        ],
        documents_to_carry=docs,
    )


def minors_warning(req: PlanRequest) -> Warning_ | None:
    minors = [t.ref for t in req.travelers if t.age_group in (AgeGroup.INFANT, AgeGroup.CHILD, AgeGroup.TEEN)]
    adults = [t for t in req.travelers if t.age_group in (AgeGroup.ADULT, AgeGroup.SENIOR)]
    if minors and len(adults) == 1:
        return Warning_(
            severity=Severity.INFO,
            code="MINOR_TRAVELING",
            message="A minor travels with one adult: carry a parental consent letter and the birth certificate.",
            traveler_refs=minors,
        )
    return None
