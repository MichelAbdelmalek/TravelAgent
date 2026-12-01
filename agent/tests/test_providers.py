"""Amadeus, Google Places and FX provider clients (HTTP mocked with respx; no network)."""

from __future__ import annotations

import datetime as dt

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.config import Settings
from app.services.fx import FxService
from app.tools.amadeus import AmadeusClient, AmadeusUnavailable, parse_iso_duration
from app.tools.places import PLACES_URL, PlacesClient, PlacesUnavailable

AMA = "https://ama.test"


@pytest.fixture
def ama_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "amadeus_client_id": SecretStr("id-123"),
            "amadeus_client_secret": SecretStr("secret-456"),
            "amadeus_base_url": AMA,
        }
    )


def _token(expires: int = 1799) -> httpx.Response:
    return httpx.Response(200, json={"access_token": "tok-1", "expires_in": expires})


# ----------------------------------------------------------------------------- Amadeus

@pytest.mark.parametrize(
    ("value", "minutes"),
    [("PT2H30M", 150), ("PT45M", 45), ("PT10H", 600), ("P1DT2H", 1560), (None, None), ("garbage", None)],
)
def test_parse_iso_duration(value, minutes):
    assert parse_iso_duration(value) == minutes


@respx.mock
async def test_amadeus_flight_offers_parsed_and_token_cached(ama_settings):
    tok = respx.post(f"{AMA}/v1/security/oauth2/token").mock(return_value=_token())
    route = respx.get(f"{AMA}/v2/shopping/flight-offers").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "1",
                        "price": {"grandTotal": "512.30", "currency": "EUR"},
                        "numberOfBookableSeats": 4,
                        "validatingAirlineCodes": ["AF"],
                        "itineraries": [
                            {
                                "duration": "PT5H10M",
                                "segments": [
                                    {
                                        "carrierCode": "AF",
                                        "number": "565",
                                        "departure": {"iataCode": "BEY", "at": "2027-04-10T08:05:00"},
                                        "arrival": {"iataCode": "CDG", "at": "2027-04-10T11:15:00"},
                                        "duration": "PT5H10M",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "dictionaries": {"carriers": {"AF": "AIR FRANCE"}},
            },
        )
    )
    async with httpx.AsyncClient() as http:
        c = AmadeusClient(http, ama_settings)
        kwargs = dict(
            origin="BEY", destination="CDG", depart_date=dt.date(2027, 4, 10), return_date=dt.date(2027, 4, 20),
            adults=2, children=1, infants=0, travel_class="ECONOMY", non_stop=False, currency="EUR",
            max_results=50, airlines=["AF"],
        )
        offers = await c.flight_offers(**kwargs)
        await c.flight_offers(**kwargs)

    assert tok.call_count == 1  # token reused
    params = route.calls[0].request.url.params
    assert params["max"] == "20" and params["returnDate"] == "2027-04-20" and params["children"] == "1"
    assert "infants" not in params and params["includedAirlineCodes"] == "AF"
    assert route.calls[0].request.headers["Authorization"] == "Bearer tok-1"
    o = offers[0]
    assert o["price_total"] == "512.30" and o["currency"] == "EUR" and o["seats_left"] == 4
    seg = o["itineraries"][0]["segments"][0]
    assert seg["number"] == "AF565" and seg["carrier_name"] == "AIR FRANCE" and seg["duration_minutes"] == 310


@respx.mock
async def test_amadeus_refreshes_token_once_on_401(ama_settings):
    tok = respx.post(f"{AMA}/v1/security/oauth2/token").mock(return_value=_token())
    respx.get(f"{AMA}/v1/reference-data/locations").mock(
        side_effect=[
            httpx.Response(401),
            httpx.Response(200, json={"data": [{"iataCode": "PAR", "name": "PARIS", "subType": "CITY",
                                                 "address": {"cityCode": "PAR", "countryCode": "FR"}}]}),
        ]
    )
    async with httpx.AsyncClient() as http:
        res = await AmadeusClient(http, ama_settings).search_locations("Paris")
    assert tok.call_count == 2
    assert res == [{"iata": "PAR", "name": "PARIS", "city_code": "PAR", "country_code": "FR", "sub_type": "CITY"}]


@respx.mock
async def test_amadeus_token_failure_is_unavailable(ama_settings):
    respx.post(f"{AMA}/v1/security/oauth2/token").mock(return_value=httpx.Response(401))
    async with httpx.AsyncClient() as http:
        with pytest.raises(AmadeusUnavailable):
            await AmadeusClient(http, ama_settings).search_locations("Paris")


@respx.mock
async def test_amadeus_4xx_is_unavailable_without_retry(ama_settings):
    respx.post(f"{AMA}/v1/security/oauth2/token").mock(return_value=_token())
    route = respx.get(f"{AMA}/v1/reference-data/locations/hotels/by-city").mock(return_value=httpx.Response(400))
    async with httpx.AsyncClient() as http:
        with pytest.raises(AmadeusUnavailable):
            await AmadeusClient(http, ama_settings).hotels_by_city("PAR", [4, 5])
    assert route.call_count == 1


@respx.mock
async def test_amadeus_hotel_offers_skips_entries_without_offers(ama_settings):
    respx.post(f"{AMA}/v1/security/oauth2/token").mock(return_value=_token())
    respx.get(f"{AMA}/v3/shopping/hotel-offers").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {"hotel": {"hotelId": "H1", "name": "No Offer Inn"}, "offers": []},
                    {
                        "hotel": {"hotelId": "H2", "name": "Hotel Lumiere", "latitude": 48.86, "longitude": 2.35},
                        "offers": [
                            {
                                "price": {"total": "820.00", "currency": "EUR"},
                                "boardType": "BREAKFAST",
                                "room": {"description": {"text": "Double room"}},
                            }
                        ],
                    },
                ]
            },
        )
    )
    async with httpx.AsyncClient() as http:
        res = await AmadeusClient(http, ama_settings).hotel_offers(
            ["H1", "H2"], dt.date(2027, 4, 10), dt.date(2027, 4, 15), 2, 1, "EUR"
        )
    assert len(res) == 1
    assert res[0]["hotel_id"] == "H2" and res[0]["offer_total"] == "820.00" and res[0]["board_type"] == "BREAKFAST"


# ----------------------------------------------------------------------------- Places

@respx.mock
async def test_places_key_in_header_not_url_and_parsed(settings):
    s = settings.model_copy(update={"google_places_api_key": SecretStr("places-key-xyz")})
    route = respx.post(PLACES_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "places": [
                    {
                        "id": "p1",
                        "displayName": {"text": "Green Table"},
                        "formattedAddress": "1 Rue X, Paris",
                        "location": {"latitude": 48.85, "longitude": 2.34},
                        "rating": 4.6,
                        "userRatingCount": 812,
                        "priceLevel": "PRICE_LEVEL_MODERATE",
                        "googleMapsUri": "https://maps.google.com/?cid=1",
                        "servesVegetarianFood": True,
                        "regularOpeningHours": {"weekdayDescriptions": ["Monday: 12–3 PM"]},
                    }
                ]
            },
        )
    )
    async with httpx.AsyncClient() as http:
        res = await PlacesClient(http, s).search_text("vegan restaurant Paris", max_results=50, lat=48.8, lng=2.3)
    req = route.calls[0].request
    assert "places-key-xyz" not in str(req.url)
    assert req.headers["X-Goog-Api-Key"] == "places-key-xyz"
    assert "places.googleMapsUri" in req.headers["X-Goog-FieldMask"]
    import json as _json
    body = _json.loads(req.content)
    assert body["pageSize"] == 10 and "locationBias" in body
    assert res[0]["name"] == "Green Table" and res[0]["serves_vegetarian"] is True
    assert res[0]["weekday_hours"] == ["Monday: 12–3 PM"]


@respx.mock
async def test_places_errors_raise_unavailable(settings):
    s = settings.model_copy(update={"google_places_api_key": SecretStr("k")})
    respx.post(PLACES_URL).mock(return_value=httpx.Response(403))
    async with httpx.AsyncClient() as http:
        with pytest.raises(PlacesUnavailable):
            await PlacesClient(http, s).search_text("x")
    respx.post(PLACES_URL).mock(side_effect=httpx.ConnectError("boom"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(PlacesUnavailable):
            await PlacesClient(http, s).search_text("x")


# ----------------------------------------------------------------------------- FX

FX = "https://fx.test"


async def test_fx_identity_needs_no_http():
    async with httpx.AsyncClient() as http:
        r = await FxService(http, FX).rate("eur", "EUR")
    assert r is not None and r.rate == 1.0 and r.source == "identity"


@respx.mock
async def test_fx_success_is_cached():
    route = respx.get(f"{FX}/latest").mock(
        return_value=httpx.Response(200, json={"date": "2026-11-27", "rates": {"USD": 1.0832}})
    )
    async with httpx.AsyncClient() as http:
        svc = FxService(http, FX + "/")
        a = await svc.rate("EUR", "USD")
        b = await svc.rate("eur", "usd")
    assert route.call_count == 1
    assert a == b and a is not None and a.rate == pytest.approx(1.0832) and a.as_of == dt.date(2026, 11, 27)


@respx.mock
async def test_fx_failure_returns_none_and_is_not_cached():
    route = respx.get(f"{FX}/latest").mock(
        side_effect=[httpx.Response(500), httpx.Response(200, json={"date": "bad", "rates": {"USD": 1.1}})]
    )
    async with httpx.AsyncClient() as http:
        svc = FxService(http, FX)
        assert await svc.rate("EUR", "USD") is None
        r = await svc.rate("EUR", "USD")
    assert route.call_count == 2
    assert r is not None and r.as_of is None
