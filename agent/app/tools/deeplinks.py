"""Pure deep-link builders (never scrape; only search URLs) and their tool wrappers."""

from __future__ import annotations

from datetime import date
from urllib.parse import quote, urlencode

import pycountry
from pydantic import BaseModel, Field

from app.models.common import CabinClass, Link, LinkKind
from app.services.link_policy import OfficialDomains, make_link
from app.tools.registry import ToolSpec, wrap_data

_CABIN_WORDS = {
    CabinClass.ECONOMY: "",
    CabinClass.PREMIUM_ECONOMY: "premium economy",
    CabinClass.BUSINESS: "business",
    CabinClass.FIRST: "first",
}
_SKY_CABIN = {
    CabinClass.ECONOMY: "economy",
    CabinClass.PREMIUM_ECONOMY: "premiumeconomy",
    CabinClass.BUSINESS: "business",
    CabinClass.FIRST: "first",
}
_KAYAK_CABIN = {
    CabinClass.ECONOMY: "",
    CabinClass.PREMIUM_ECONOMY: "/premium",
    CabinClass.BUSINESS: "/business",
    CabinClass.FIRST: "/first",
}
_MAPS_MODE = {
    "WALK": "walking",
    "METRO": "transit",
    "BUS": "transit",
    "TRAM": "transit",
    "TRAIN": "transit",
    "FERRY": "transit",
    "TAXI": "driving",
    "RIDESHARE": "driving",
    "CAR": "driving",
}


def _qs(params: list[tuple[str, str]]) -> str:
    return urlencode(params, quote_via=quote)


def google_flights_url(
    origin: str,
    dest: str,
    depart: date,
    ret: date | None,
    adults: int = 1,
    children: int = 0,
    infants: int = 0,
    cabin: CabinClass = CabinClass.ECONOMY,
    currency: str = "USD",
    lang: str = "en",
) -> str:
    q = f"Flights from {origin} to {dest} on {depart:%Y-%m-%d}"
    q += f" through {ret:%Y-%m-%d}" if ret else " one way"
    q += f" {adults} adults"
    if children:
        q += f" {children} children"
    if infants:
        q += f" {infants} infants"
    if _CABIN_WORDS[cabin]:
        q += f" {_CABIN_WORDS[cabin]} class"
    return "https://www.google.com/travel/flights?" + _qs([("q", q), ("curr", currency.upper()), ("hl", lang)])


def google_flights_open_jaw_url(
    origin: str,
    dest: str,
    depart: date,
    return_origin: str,
    return_dest: str,
    ret: date,
    currency: str = "USD",
    lang: str = "en",
) -> str:
    q = f"Flights from {origin} to {dest} on {depart:%Y-%m-%d} and from {return_origin} to {return_dest} on {ret:%Y-%m-%d}"
    return "https://www.google.com/travel/flights?" + _qs([("q", q), ("curr", currency.upper()), ("hl", lang)])


def skyscanner_url(
    origin: str,
    dest: str,
    depart: date,
    ret: date | None,
    adults: int = 1,
    children_ages: list[int] | None = None,
    infants: int = 0,
    cabin: CabinClass = CabinClass.ECONOMY,
    prefer_directs: bool = False,
) -> str:
    ages = list(children_ages or []) + [1] * infants
    path = f"https://www.skyscanner.com/transport/flights/{origin.lower()}/{dest.lower()}/{depart:%y%m%d}/"
    if ret:
        path += f"{ret:%y%m%d}/"
    params = [("adultsv2", str(adults))]
    if ages:
        params.append(("childrenv2", "|".join(str(a) for a in ages)))
    params += [
        ("cabinclass", _SKY_CABIN[cabin]),
        ("rtn", "1" if ret else "0"),
        ("preferdirects", "true" if prefer_directs else "false"),
    ]
    return f"{path}?{_qs(params)}"


def kayak_url(
    origin: str,
    dest: str,
    depart: date,
    ret: date | None,
    adults: int = 1,
    children_ages: list[int] | None = None,
    infants: int = 0,
    cabin: CabinClass = CabinClass.ECONOMY,
) -> str:
    ages = list(children_ages or []) + [1] * infants  # infants approximated as age 1
    url = f"https://www.kayak.com/flights/{origin.upper()}-{dest.upper()}/{depart:%Y-%m-%d}"
    if ret:
        url += f"/{ret:%Y-%m-%d}"
    url += _KAYAK_CABIN[cabin] + f"/{adults}adults"
    if ages:
        url += "/children-" + "-".join(str(a) for a in ages)
    return url + "?sort=bestflight_a"


def _kayak_family_url(
    host_path: str,
    origin: str,
    dest: str,
    depart: date,
    ret: date | None,
    adults: int,
    children_ages: list[int] | None,
    infants: int,
    cabin: CabinClass,
) -> str:
    """Momondo and Cheapflights share Kayak's URL scheme (same parent company)."""
    ages = list(children_ages or []) + [1] * infants
    url = f"https://{host_path}/{origin.upper()}-{dest.upper()}/{depart:%Y-%m-%d}"
    if ret:
        url += f"/{ret:%Y-%m-%d}"
    url += _KAYAK_CABIN[cabin] + f"/{adults}adults"
    if ages:
        url += "/children-" + "-".join(str(a) for a in ages)
    return url + "?sort=bestflight_a"


def momondo_url(origin, dest, depart, ret, adults=1, children_ages=None, infants=0, cabin=CabinClass.ECONOMY) -> str:  # type: ignore[no-untyped-def]
    return _kayak_family_url("www.momondo.com/flight-search", origin, dest, depart, ret, adults, children_ages, infants, cabin)


def cheapflights_url(origin, dest, depart, ret, adults=1, children_ages=None, infants=0, cabin=CabinClass.ECONOMY) -> str:  # type: ignore[no-untyped-def]
    return _kayak_family_url("www.cheapflights.com/flight-search", origin, dest, depart, ret, adults, children_ages, infants, cabin)


_EXPEDIA_CABIN = {
    CabinClass.ECONOMY: "economy",
    CabinClass.PREMIUM_ECONOMY: "premiumeconomy",
    CabinClass.BUSINESS: "business",
    CabinClass.FIRST: "first",
}


def expedia_url(origin, dest, depart, ret, adults=1, children_ages=None, infants=0, cabin=CabinClass.ECONOMY) -> str:  # type: ignore[no-untyped-def]
    ages = list(children_ages or []) + [1] * infants
    leg1 = f"from:{origin.upper()},to:{dest.upper()},departure:{depart.month}/{depart.day}/{depart.year}TANYT"
    params = [("trip", "roundtrip" if ret else "oneway"), ("leg1", leg1)]
    if ret:
        params.append(("leg2", f"from:{dest.upper()},to:{origin.upper()},departure:{ret.month}/{ret.day}/{ret.year}TANYT"))
    pax = f"adults:{adults}" + (f",children:{len(ages)}" if ages else "")
    if ages:
        pax += "," + ",".join(f"childrenAge:{a}" for a in ages)
    params += [("passengers", pax), ("options", f"cabinclass:{_EXPEDIA_CABIN[cabin]}"), ("mode", "search")]
    return "https://www.expedia.com/Flights-Search?" + _qs(params)


_KIWI_CABIN = {
    CabinClass.ECONOMY: "M",
    CabinClass.PREMIUM_ECONOMY: "W",
    CabinClass.BUSINESS: "C",
    CabinClass.FIRST: "F",
}


def kiwi_url(origin, dest, depart, ret, adults=1, children_ages=None, infants=0, cabin=CabinClass.ECONOMY) -> str:  # type: ignore[no-untyped-def]
    ages = list(children_ages or [])
    url = f"https://www.kiwi.com/en/search/results/{origin.upper()}/{dest.upper()}/{depart:%Y-%m-%d}/" + (f"{ret:%Y-%m-%d}" if ret else "no-return")
    params = [("adults", str(adults)), ("children", str(len(ages))), ("infants", str(infants)), ("cabinClass", f"{_KIWI_CABIN[cabin]}:true")]
    return url + "?" + _qs(params)


ROAME_LABEL = "Roame (award flights with miles)"


def roame_url() -> str:
    """Award (points/miles) flight search. Link only: no verified route/date deep-link format exists."""
    return "https://roame.travel/"


# Every flight search engine we link to, in display order. Links only: prices are never scraped.
FLIGHT_ENGINES = (
    ("Skyscanner", skyscanner_url),
    ("Kayak", kayak_url),
    ("Momondo", momondo_url),
    ("Cheapflights", cheapflights_url),
    ("Expedia", expedia_url),
    ("Kiwi.com", kiwi_url),
)


def booking_search_url(
    query: str,
    checkin: date,
    checkout: date,
    adults: int = 2,
    children_ages: list[int] | None = None,
    rooms: int = 1,
    min_stars: int | None = None,
    max_stars: int | None = None,
    currency: str = "USD",
    lang: str = "en-us",
) -> str:
    """`query` is "{city}, {country}" or "{hotel name}, {city}"."""
    ages = children_ages or []
    params: list[tuple[str, str]] = [
        ("ss", query),
        ("checkin", f"{checkin:%Y-%m-%d}"),
        ("checkout", f"{checkout:%Y-%m-%d}"),
        ("group_adults", str(adults)),
        ("group_children", str(len(ages))),
    ]
    params += [("age", str(a)) for a in ages]
    params += [("no_rooms", str(rooms)), ("selected_currency", currency.upper()), ("lang", lang)]
    if min_stars or max_stars:
        lo, hi = min_stars or max_stars or 1, max_stars or min_stars or 5
        params.append(("nflt", ";".join(f"class={s}" for s in range(lo, hi + 1))))
    return "https://www.booking.com/searchresults.html?" + _qs(params)


def google_hotels_url(city: str, lang: str = "en") -> str:
    return "https://www.google.com/travel/search?" + _qs([("q", f"hotels in {city}"), ("hl", lang)])


def google_maps_search_url(query: str, place_id: str | None = None) -> str:
    params = [("api", "1"), ("query", query)]
    if place_id:
        params.append(("query_place_id", place_id))
    return "https://www.google.com/maps/search/?" + _qs(params)


def web_search_url(query: str) -> str:
    """Plain Google web search (used by the server for "verify this AI suggestion" links)."""
    return "https://www.google.com/search?" + _qs([("q", query)])


def google_maps_directions_url(origin: str, destination: str, mode: str = "WALK") -> str:
    travel = _MAPS_MODE.get(mode.upper(), "transit")
    return "https://www.google.com/maps/dir/?" + _qs(
        [("api", "1"), ("origin", origin), ("destination", destination), ("travelmode", travel)]
    )


def _iso3(iso2: str) -> str | None:
    c = pycountry.countries.get(alpha_2=iso2.upper())
    return c.alpha_3.lower() if c else None


def vfs_country_page_candidate(residence_iso2: str, dest_iso2: str, lang: str = "en") -> str | None:
    """Pattern-based CANDIDATE only; the visa agent must confirm it via search/fetch before use."""
    res, dst = _iso3(residence_iso2), _iso3(dest_iso2)
    if not res or not dst:
        return None
    return f"https://visa.vfsglobal.com/{res}/{lang}/{dst}/"


PASSPORT_INDEX_CHECKER_URL = "https://www.passportindex.org/travel-visa-checker/"
PASSPORT_INDEX_CHECKER_LABEL = "Check on Passport Index visa checker (indicative, not official)"


def passport_index_checker_link(official: OfficialDomains | None = None) -> Link | None:
    """Plain outbound link to the Passport Index visa checker (A3.2.8). COMMERCIAL, INFO, NO query parameters.

    The caller adds the URL to the run trace (`trace.add_url`) so it passes the provenance check. The app never
    fetches this host.
    """
    return make_link(PASSPORT_INDEX_CHECKER_URL, PASSPORT_INDEX_CHECKER_LABEL, LinkKind.INFO, official)


def visa_search_queries(residence_name: str, dest_name: str, nationality_name: str | None = None) -> list[str]:
    base = f"{dest_name} visa application {residence_name}"
    qs = [f"{base} site:vfsglobal.com", f"{base} site:tlscontact.com", f"{base} site:blsinternational.com"]
    qs.append(f"{dest_name} embassy {residence_name} visa")
    if nationality_name:
        qs.append(f"{dest_name} visa requirements {nationality_name} citizens residing in {residence_name}")
    return qs


# ----------------------------------------------------------------------------- tool wrappers


def _link(label: str, url: str, kind: LinkKind = LinkKind.SEARCH) -> dict[str, str]:
    return {"label": label, "url": url, "kind": kind.value}


class FlightLinksIn(BaseModel):
    origin_iata: str = Field(min_length=3, max_length=3, description="Outbound origin IATA, e.g. DXB")
    destination_iata: str = Field(min_length=3, max_length=3, description="Outbound destination IATA")
    return_origin_iata: str | None = Field(default=None, description="Return flight origin if open-jaw")
    depart_date: date
    return_date: date | None = None
    adults: int = Field(default=1, ge=1, le=9)
    children_ages: list[int] = Field(default_factory=list, max_length=8)
    infants: int = Field(default=0, ge=0, le=4)
    cabin_class: CabinClass = CabinClass.ECONOMY
    currency: str = Field(default="USD", min_length=3, max_length=3)


async def _flight_links(a: FlightLinksIn) -> dict:
    o, d = a.origin_iata.upper(), a.destination_iata.upper()
    kids = len(a.children_ages)
    links = []
    if a.return_origin_iata and a.return_origin_iata.upper() != d and a.return_date:
        ro = a.return_origin_iata.upper()
        links.append(
            _link(
                "Google Flights (open-jaw)",
                google_flights_open_jaw_url(o, d, a.depart_date, ro, o, a.return_date, a.currency),
            )
        )
        for site, fn in FLIGHT_ENGINES:
            links.append(_link(f"{site} outbound {o}-{d}", fn(o, d, a.depart_date, None, a.adults, a.children_ages, a.infants, a.cabin_class)))
            links.append(_link(f"{site} return {ro}-{o}", fn(ro, o, a.return_date, None, a.adults, a.children_ages, a.infants, a.cabin_class)))
        links.append(_link(ROAME_LABEL, roame_url()))
    else:
        links.append(
            _link(
                "Google Flights",
                google_flights_url(o, d, a.depart_date, a.return_date, a.adults, kids, a.infants, a.cabin_class, a.currency),
            )
        )
        for site, fn in FLIGHT_ENGINES:
            links.append(_link(site, fn(o, d, a.depart_date, a.return_date, a.adults, a.children_ages, a.infants, a.cabin_class)))
        links.append(_link(ROAME_LABEL, roame_url()))
    return wrap_data(links)


class HotelLinksIn(BaseModel):
    city: str = Field(max_length=80)
    country_name: str | None = Field(default=None, max_length=80)
    hotel_name: str | None = Field(default=None, max_length=120, description="Set to search one specific hotel")
    check_in: date
    check_out: date
    adults: int = Field(default=2, ge=1, le=9)
    children_ages: list[int] = Field(default_factory=list, max_length=8)
    rooms: int = Field(default=1, ge=1, le=5)
    min_stars: int | None = Field(default=None, ge=1, le=5)
    max_stars: int | None = Field(default=None, ge=1, le=5)
    currency: str = Field(default="USD", min_length=3, max_length=3)


async def _hotel_links(a: HotelLinksIn) -> dict:
    place = f"{a.city}, {a.country_name}" if a.country_name else a.city
    if a.hotel_name:
        q = f"{a.hotel_name}, {a.city}"
        links = [
            _link(
                f"Search {a.hotel_name} on Booking.com",
                booking_search_url(q, a.check_in, a.check_out, a.adults, a.children_ages, a.rooms, None, None, a.currency),
                LinkKind.BOOKING,
            ),
            _link(f"{a.hotel_name} on Google Maps", google_maps_search_url(q), LinkKind.MAP),
        ]
    else:
        links = [
            _link(
                f"Hotels in {a.city} on Booking.com",
                booking_search_url(place, a.check_in, a.check_out, a.adults, a.children_ages, a.rooms, a.min_stars, a.max_stars, a.currency),
                LinkKind.BOOKING,
            ),
            _link(f"Hotels in {a.city} on Google Hotels", google_hotels_url(a.city)),
        ]
    return wrap_data(links)


class MapLinkIn(BaseModel):
    query: str = Field(max_length=200, description="Place name and city, e.g. 'Louvre Museum Paris'")
    place_id: str | None = Field(default=None, max_length=200, description="Google place_id if known")


async def _map_link(a: MapLinkIn) -> dict:
    return wrap_data([_link(f"Map: {a.query[:80]}", google_maps_search_url(a.query, a.place_id), LinkKind.MAP)])


class DirectionsIn(BaseModel):
    origin: str = Field(max_length=200)
    destination: str = Field(max_length=200)
    mode: str = Field(default="WALK", description="WALK, METRO, BUS, TRAM, TRAIN, TAXI, RIDESHARE, FERRY or CAR")


async def _directions_link(a: DirectionsIn) -> dict:
    return wrap_data(
        [_link(f"Directions to {a.destination[:80]}", google_maps_directions_url(a.origin, a.destination, a.mode), LinkKind.DIRECTIONS)]
    )


class VisaCandidatesIn(BaseModel):
    residence_iso2: str = Field(min_length=2, max_length=2)
    destination_iso2: str = Field(min_length=2, max_length=2)


async def _visa_candidates(a: VisaCandidatesIn) -> dict:
    url = vfs_country_page_candidate(a.residence_iso2, a.destination_iso2)
    data = []
    if url:
        data.append({**_link("VFS Global candidate page", url), "note": "pattern-based; confirm via search"})
    return wrap_data(data)


def deeplink_tools() -> dict[str, ToolSpec]:
    return {
        "build_flight_search_links": ToolSpec(
            "build_flight_search_links",
            "Build Google Flights, Skyscanner and Kayak search links for the chosen route and dates.",
            FlightLinksIn,
            _flight_links,
            "Building flight search links",
        ),
        "build_hotel_search_links": ToolSpec(
            "build_hotel_search_links",
            "Build Booking.com / Google Hotels search links for a city or one specific hotel.",
            HotelLinksIn,
            _hotel_links,
            "Building hotel search links",
        ),
        "build_map_link": ToolSpec(
            "build_map_link", "Build a Google Maps search link for a place.", MapLinkIn, _map_link, "Building map links"
        ),
        "build_directions_link": ToolSpec(
            "build_directions_link",
            "Build a Google Maps directions link between two places.",
            DirectionsIn,
            _directions_link,
            "Building directions links",
        ),
        "build_visa_center_candidates": ToolSpec(
            "build_visa_center_candidates",
            "Return candidate visa-center URLs (pattern-based, NOT confirmed). Confirm via search before use.",
            VisaCandidatesIn,
            _visa_candidates,
            "Looking up visa centers",
        ),
    }
