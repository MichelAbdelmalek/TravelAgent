"""Provider protocols so Amadeus can be swapped for another flight/hotel API."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol


class FlightProvider(Protocol):
    async def search_locations(self, keyword: str, sub_type: str = "CITY,AIRPORT") -> list[dict[str, Any]]: ...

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
    ) -> list[dict[str, Any]]: ...


class HotelProvider(Protocol):
    async def hotels_by_city(
        self, city_code: str, ratings: list[int], radius_km: int
    ) -> list[dict[str, Any]]: ...

    async def hotel_offers(
        self,
        hotel_ids: list[str],
        check_in: date,
        check_out: date,
        adults: int,
        rooms: int,
        currency: str,
    ) -> list[dict[str, Any]]: ...
