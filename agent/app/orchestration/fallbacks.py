"""Deterministic fallbacks (no LLM): brief, per-section deep-link sections, overview."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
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
    FlightSearchParams,
    FlightSection,
    Health,
    HotelSection,
    ItineraryDay,
    ItineraryItem,
    ItinerarySection,
    PackingCategory,
    PlaceRef,
    Requirement,
    Restaurant,
    Safety,
    TravelerVisa,
    TripType,
    VisaApplication,
    VisaSection,
    VisaStep,
)
from app.services.link_policy import OfficialDomains, make_link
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
        origin_iata=req.origin.airport_iata,
        schengen_main_destination=schengen,
        party=party_from_request(req),
        budget_guidance=BudgetGuidance(),
        assumptions=["Dates and city split were computed without the planner (fallback)."],
    )


def _link(url: str, label: str, kind: LinkKind, official: OfficialDomains) -> Link | None:
    return make_link(url, label, kind, official)


def _compact(links: list[Link | None]) -> list[Link]:
    return [x for x in links if x is not None]


def flight_links(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> list[Link]:
    rd = brief.resolved_dates
    origin = brief.origin_iata or req.origin.airport_iata or req.origin.city or ""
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


def hotels_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> HotelSection:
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


def visa_fallback(
    req: PlanRequest, brief: TripBrief, official: OfficialDomains, *, summary: str | None = None
) -> VisaSection:
    dest, res = req.destination.country, req.residence.country
    dname, rname = country_name(dest), country_name(res)
    portal = official.portals.get(dest)
    steps = []
    queries = dl.visa_search_queries(rname, dname)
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
                traveler_ref=t.ref, requirement=Requirement.UNKNOWN, notes="Not determined - verify on official sites.",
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


def itinerary_fallback(req: PlanRequest, brief: TripBrief, official: OfficialDomains) -> ItinerarySection:
    days = []
    for i, s in enumerate(brief.city_plan, start=1):
        link = _link(dl.google_maps_search_url(f"things to do in {s.city}"), f"Things to do in {s.city}", LinkKind.MAP, official)
        days.append(
            ItineraryDay(
                day_number=i, date=s.check_in, city=s.city, theme="Things to do",
                items=[ItineraryItem(id=f"fb{i}", title=f"Things to do in {s.city}", place=PlaceRef(name=s.city, map_link=link))],
            )
        )
    return ItinerarySection(days=days)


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
        f"A {rd.nights}-night trip to {dname} from {rd.start_date.isoformat()} to {rd.end_date.isoformat()} "
        f"for {len(req.travelers)} traveler(s)."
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
    return f"Trip to {dname}", " ".join(parts)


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
    if flights is not None and flights.picks is not None:
        by_id = {o.id: o for o in flights.options}
        for label, pid in (
            ("Cheapest seen", flights.picks.cheapest_id),
            ("Best value", flights.picks.best_value_id),
            ("Most comfortable", flights.picks.most_comfortable_id),
        ):
            o = by_id.get(pid) if pid else None
            if o is not None:
                price = f", about {_money_text(o.price)} (unverified)" if o.price else ""
                out.append(f"{label} flight: {', '.join(o.carriers) or 'route strategy'}{price}"[:200])
    if budget is not None and budget.status is not None:
        out.append(f"Budget status: {budget.status.value} (estimate)")
    return out[:6]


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
    return ChecklistSection(
        packing_list=[
            PackingCategory(category="Documents and money", items=["Passports", "Cards and cash", "Printed bookings"]),
            PackingCategory(category="Health", items=["Regular medication in original packaging", "Basic first-aid items"]),
            PackingCategory(category="Electronics", items=["Phone and charger", "Plug adapter for the destination"]),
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
