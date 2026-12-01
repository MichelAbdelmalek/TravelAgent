"""Amadeus Self-Service client (test environment by default) and its agent tools.

Only codes, dates and counts are ever sent. No names or personal data.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import date
from typing import Any

import httpx
from pydantic import BaseModel, Field
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt, wait_random_exponential

from app.config import Settings
from app.tools.providers import FlightProvider, HotelProvider
from app.tools.registry import ToolSpec, truncate, wrap_data

_DUR_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?$")


class AmadeusUnavailable(Exception):
    pass


def _cancellation_text(offer: dict[str, Any]) -> str | None:
    cancellations = (offer.get("policies") or {}).get("cancellations") or []
    if not cancellations:
        return None
    desc = cancellations[0].get("description")
    return desc.get("text") if isinstance(desc, dict) else None


class _Retryable(Exception):
    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__("retryable")
        self.retry_after = retry_after


def parse_iso_duration(value: str | None) -> int | None:
    """PT7H15M -> 435, P1DT2H -> 1560."""
    if not value:
        return None
    m = _DUR_RE.match(value)
    if not m:
        return None
    d, h, mi = (int(x) if x else 0 for x in m.groups())
    return d * 1440 + h * 60 + mi


class AmadeusClient(FlightProvider, HotelProvider):
    def __init__(self, http: httpx.AsyncClient, settings: Settings) -> None:
        assert settings.amadeus_client_id and settings.amadeus_client_secret
        self._http = http
        self._base = settings.amadeus_base_url.rstrip("/")
        self._id = settings.amadeus_client_id.get_secret_value()
        self._secret = settings.amadeus_client_secret.get_secret_value()
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def _get_token(self, force: bool = False) -> str:
        async with self._lock:
            if not force and self._token and time.monotonic() < self._expires_at:
                return self._token
            resp = await self._http.post(
                f"{self._base}/v1/security/oauth2/token",
                data={"grant_type": "client_credentials", "client_id": self._id, "client_secret": self._secret},
                timeout=20.0,
            )
            if resp.status_code != 200:
                raise AmadeusUnavailable("token request failed")
            body = resp.json()
            token: str = body["access_token"]
            self._token = token
            self._expires_at = time.monotonic() + max(30, int(body.get("expires_in", 1799)) - 60)
            return token

    async def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        refreshed = False

        async def _once() -> dict[str, Any]:
            nonlocal refreshed
            token = await self._get_token()
            resp = await self._http.get(
                f"{self._base}{path}", params=params, headers={"Authorization": f"Bearer {token}"}, timeout=20.0
            )
            if resp.status_code == 401 and not refreshed:
                refreshed = True
                await self._get_token(force=True)
                return await _once()
            if resp.status_code == 429 or resp.status_code >= 500:
                ra = resp.headers.get("retry-after")
                raise _Retryable(float(ra) if ra and ra.replace(".", "", 1).isdigit() else None)
            if resp.status_code >= 400:
                raise AmadeusUnavailable(f"http {resp.status_code}")
            return resp.json()  # type: ignore[no-any-return]

        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(3),
                wait=wait_random_exponential(multiplier=1, max=10),
                retry=retry_if_exception(lambda e: isinstance(e, _Retryable | httpx.TransportError)),
                reraise=True,
            ):
                with attempt:
                    return await _once()
        except (_Retryable, httpx.HTTPError) as exc:
            raise AmadeusUnavailable("provider unavailable") from exc
        raise AmadeusUnavailable("provider unavailable")  # pragma: no cover

    # ------------------------------------------------------------------ endpoints
    async def search_locations(self, keyword: str, sub_type: str = "CITY,AIRPORT") -> list[dict[str, Any]]:
        data = await self._request(
            "/v1/reference-data/locations", {"subType": sub_type, "keyword": keyword, "page[limit]": 5}
        )
        return [
            {
                "iata": x.get("iataCode"),
                "name": truncate(x.get("name"), 100),
                "city_code": (x.get("address") or {}).get("cityCode"),
                "country_code": (x.get("address") or {}).get("countryCode"),
                "sub_type": x.get("subType"),
            }
            for x in data.get("data", [])
        ]

    async def flight_offers(
        self,
        origin: str,
        destination: str,
        depart_date: date,
        return_date: date | None,
        adults: int,
        children: int,
        infants: int,
        travel_class: str,
        non_stop: bool,
        currency: str,
        max_results: int,
        airlines: list[str] | None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "originLocationCode": origin,
            "destinationLocationCode": destination,
            "departureDate": depart_date.isoformat(),
            "adults": adults,
            "travelClass": travel_class,
            "nonStop": str(non_stop).lower(),
            "currencyCode": currency,
            "max": min(max_results, 20),
        }
        if return_date:
            params["returnDate"] = return_date.isoformat()
        if children:
            params["children"] = children
        if infants:
            params["infants"] = infants
        if airlines:
            params["includedAirlineCodes"] = ",".join(airlines)
        data = await self._request("/v2/shopping/flight-offers", params)
        carriers = (data.get("dictionaries") or {}).get("carriers", {})
        out = []
        for offer in data.get("data", []):
            itineraries = []
            for it in offer.get("itineraries", []):
                segs = []
                for s in it.get("segments", []):
                    code = s.get("carrierCode", "")
                    segs.append(
                        {
                            "carrier_code": code,
                            "carrier_name": carriers.get(code),
                            "number": f"{code}{s.get('number', '')}",
                            "from_iata": (s.get("departure") or {}).get("iataCode"),
                            "to_iata": (s.get("arrival") or {}).get("iataCode"),
                            "depart_at_local": (s.get("departure") or {}).get("at", "")[:16],
                            "arrive_at_local": (s.get("arrival") or {}).get("at", "")[:16],
                            "duration_minutes": parse_iso_duration(s.get("duration")),
                        }
                    )
                itineraries.append({"duration_minutes": parse_iso_duration(it.get("duration")), "segments": segs})
            price = offer.get("price") or {}
            out.append(
                {
                    "offer_ref": offer.get("id"),
                    "price_total": price.get("grandTotal") or price.get("total"),
                    "currency": price.get("currency"),
                    "itineraries": itineraries,
                    "validating_airline_codes": offer.get("validatingAirlineCodes", []),
                    "seats_left": offer.get("numberOfBookableSeats"),
                }
            )
        return out

    async def hotels_by_city(self, city_code: str, ratings: list[int], radius_km: int = 5) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "cityCode": city_code,
            "radius": radius_km,
            "radiusUnit": "KM",
            "hotelSource": "ALL",
        }
        if ratings:
            params["ratings"] = ",".join(str(r) for r in ratings)
        data = await self._request("/v1/reference-data/locations/hotels/by-city", params)
        return [
            {
                "hotel_id": h.get("hotelId"),
                "name": truncate(h.get("name"), 120),
                "lat": (h.get("geoCode") or {}).get("latitude"),
                "lng": (h.get("geoCode") or {}).get("longitude"),
            }
            for h in data.get("data", [])[:30]
        ]

    async def hotel_offers(
        self,
        hotel_ids: list[str],
        check_in: date,
        check_out: date,
        adults: int,
        rooms: int,
        currency: str,
    ) -> list[dict[str, Any]]:
        data = await self._request(
            "/v3/shopping/hotel-offers",
            {
                "hotelIds": ",".join(hotel_ids[:20]),
                "checkInDate": check_in.isoformat(),
                "checkOutDate": check_out.isoformat(),
                "adults": adults,
                "roomQuantity": rooms,
                "currency": currency,
                "bestRateOnly": "true",
            },
        )
        out = []
        for entry in data.get("data", []):
            hotel = entry.get("hotel") or {}
            offers = entry.get("offers") or []
            if not offers:
                continue
            o = offers[0]
            price = o.get("price") or {}
            out.append(
                {
                    "hotel_id": hotel.get("hotelId"),
                    "name": truncate(hotel.get("name"), 120),
                    "lat": hotel.get("latitude"),
                    "lng": hotel.get("longitude"),
                    "offer_total": price.get("total"),
                    "currency": price.get("currency"),
                    "room_desc": truncate(((o.get("room") or {}).get("description") or {}).get("text"), 200),
                    "board_type": o.get("boardType"),
                    "cancellation_hint": truncate(_cancellation_text(o), 200),
                }
            )
        return out


# ----------------------------------------------------------------------------- tools


class LocationSearchIn(BaseModel):
    keyword: str = Field(min_length=2, max_length=60, description="City or airport name")
    sub_type: str = Field(default="CITY,AIRPORT", description="CITY, AIRPORT or CITY,AIRPORT")


class FlightOffersIn(BaseModel):
    origin: str = Field(min_length=3, max_length=3, description="Origin IATA code")
    destination: str = Field(min_length=3, max_length=3, description="Destination IATA code")
    depart_date: date
    return_date: date | None = None
    adults: int = Field(default=1, ge=1, le=9)
    children: int = Field(default=0, ge=0, le=8)
    infants: int = Field(default=0, ge=0, le=4)
    cabin: str = Field(default="ECONOMY", description="ECONOMY, PREMIUM_ECONOMY, BUSINESS or FIRST")
    non_stop: bool = False
    currency: str = Field(default="USD", min_length=3, max_length=3)
    max_results: int = Field(default=10, ge=1, le=20)
    airlines: list[str] = Field(default_factory=list, max_length=5)


class HotelsByCityIn(BaseModel):
    city_code: str = Field(min_length=3, max_length=3, description="IATA city code, e.g. PAR")
    ratings: list[int] = Field(default_factory=list, description="Star ratings, e.g. [3,4]")
    radius_km: int = Field(default=5, ge=1, le=30)


class HotelOffersIn(BaseModel):
    hotel_ids: list[str] = Field(min_length=1, max_length=20)
    check_in: date
    check_out: date
    adults: int = Field(default=2, ge=1, le=9)
    rooms: int = Field(default=1, ge=1, le=5)
    currency: str = Field(default="USD", min_length=3, max_length=3)


def _guard(fn):
    async def wrapper(args):
        try:
            return wrap_data(await fn(args))
        except (AmadeusUnavailable, httpx.HTTPError):
            return {"error": "provider_unavailable"}

    return wrapper


def amadeus_tools(client: FlightProvider | HotelProvider | AmadeusClient) -> dict[str, ToolSpec]:
    async def loc(a: LocationSearchIn):
        return await client.search_locations(a.keyword, a.sub_type)  # type: ignore[union-attr]

    async def flights(a: FlightOffersIn):
        return await client.flight_offers(  # type: ignore[union-attr]
            a.origin.upper(), a.destination.upper(), a.depart_date, a.return_date, a.adults, a.children,
            a.infants, a.cabin.upper(), a.non_stop, a.currency.upper(), a.max_results,
            [x.upper() for x in a.airlines] or None,
        )

    async def hotels(a: HotelsByCityIn):
        return await client.hotels_by_city(a.city_code.upper(), a.ratings, a.radius_km)  # type: ignore[union-attr]

    async def offers(a: HotelOffersIn):
        return await client.hotel_offers(a.hotel_ids, a.check_in, a.check_out, a.adults, a.rooms, a.currency.upper())  # type: ignore[union-attr]

    return {
        "amadeus_location_search": ToolSpec(
            "amadeus_location_search", "Look up IATA city/airport codes by name.", LocationSearchIn, _guard(loc), "Looking up airports"
        ),
        "amadeus_flight_offers": ToolSpec(
            "amadeus_flight_offers",
            "Search live flight offers (indicative test data). Prices are totals for all travelers.",
            FlightOffersIn,
            _guard(flights),
            "Querying flight offers",
        ),
        "amadeus_hotels_by_city": ToolSpec(
            "amadeus_hotels_by_city", "List hotels in a city by IATA city code.", HotelsByCityIn, _guard(hotels), "Listing hotels"
        ),
        "amadeus_hotel_offers": ToolSpec(
            "amadeus_hotel_offers", "Get best-rate offers for up to 20 hotel ids.", HotelOffersIn, _guard(offers), "Querying hotel offers"
        ),
    }
