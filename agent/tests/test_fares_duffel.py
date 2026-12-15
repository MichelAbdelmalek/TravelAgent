"""Duffel client against HAND-WRITTEN fixtures (UNVERIFIED shape; Task 21 replaces them with recorded responses)."""

import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.models.common import Money
from app.models.sections import FareSkipReason, FareSource
from app.services import netguard
from app.tools.fares.base import FareGate, FareQuery, FareUnavailable
from app.tools.fares.duffel import DuffelClient, parse_offers

PUBLIC_IP = "93.184.216.34"
FIX = Path(__file__).parent / "fixtures" / "fares"
DF = FareSource.DUFFEL_LIVE
Q = FareQuery("BEY", "BER", date(2027, 5, 12), date(2027, 5, 22), adults=2, child_ages=(8,), currency="EUR")
JSON_H = {"content-type": "application/json"}
OR_PATH = "/air/offer_requests"
TOKEN = "duffel_live_x"  # noqa: S105


def load_fixture(name: str) -> dict:
    return json.loads((FIX / name).read_text())


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


def _gate():
    return FareGate(max_per_hour=60, breaker_ttl_s=900)


def _client(settings, http=None, *, token=TOKEN, env="live", gate=None):
    s = settings.model_copy(
        update={"duffel_token": SecretStr(token), "duffel_env": env, "fare_sources_enabled": True}
    )
    return DuffelClient(http, s, gate or _gate())


def test_parse_offer_fields():
    o = parse_offers(load_fixture("duffel_offer_request_live.json"))[0]
    assert o.price_total == Money(amount=Decimal("1240.00"), currency="EUR") and o.price_per_person.amount == Decimal("620.00")
    assert o.outbound.stops == 1 and o.outbound.via_iata == ["IST"] and o.outbound.flight_numbers == ["TK827", "TK1723"]
    assert o.outbound.depart_at_local == "2027-05-12T08:35" and o.checked_bags == 1 and o.offer_ref == "off_0000AbCdEf"
    assert o.source == DF and o.cabin_bag is True and o.outbound.arrive_at_local == "2027-05-12T14:55"
    assert o.outbound.carriers == ["TK"] and o.inbound is not None and o.inbound.carriers == ["LH"]
    assert o.expires_at is not None and o.book_url is None


def test_second_offer_has_no_checked_bag():
    o = parse_offers(load_fixture("duffel_offer_request_live.json"))[1]
    assert o.checked_bags == 0 and o.outbound.stops == 0 and o.outbound.via_iata == []


def test_test_mode_offers_dropped_unless_allowed():
    body = load_fixture("duffel_offer_request.json")
    assert parse_offers(body) == []
    o = parse_offers(body, allow_test=True)
    assert len(o) == 1 and o[0].outbound.carrier_names == ["Duffel Airways"] and o[0].outbound.carriers == ["ZZ"]


def test_garbage_bodies_give_empty():
    for body in ({}, {"data": "x"}, {"data": {"offers": "x"}}, {"data": {"offers": [1, None, {"id": "x"}]}}):
        assert parse_offers(body, allow_test=True) == []


@respx.mock
async def test_body_carries_only_codes_dates_counts_cabin(settings):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(
        201, json=load_fixture("duffel_offer_request_live.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(Q)
    assert len(offers) == 2 and route.call_count == 1
    req = route.calls[0].request
    body = json.loads(req.content)["data"]
    assert set(body) == {"slices", "passengers", "cabin_class", "max_connections"}
    assert body["passengers"] == [{"type": "adult"}, {"type": "adult"}, {"age": 8}]
    assert body["cabin_class"] == "economy" and body["max_connections"] == 1
    assert body["slices"] == [
        {"origin": "BEY", "destination": "BER", "departure_date": "2027-05-12"},
        {"origin": "BER", "destination": "BEY", "departure_date": "2027-05-22"},
    ]
    qs = parse_qs(urlsplit(str(req.url)).query)
    assert qs["return_offers"] == ["true"] and qs["supplier_timeout"] == ["10000"]


@respx.mock
async def test_headers_version_and_bearer(settings):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(
        201, json=load_fixture("duffel_offer_request_live.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        await _client(settings, http).search(Q)
    h = route.calls[0].request.headers
    assert h["Duffel-Version"] == "v2" and h["Authorization"] == f"Bearer {TOKEN}"
    assert h["Content-Type"] == "application/json" and h["Accept"] == "application/json"
    assert TOKEN not in str(route.calls[0].request.url)


@respx.mock
async def test_test_offers_never_returned_when_not_live_ready(settings):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(
        201, json=load_fixture("duffel_offer_request.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http, token="duffel_test_x").search(Q) == []  # noqa: S106
        assert await _client(settings, http, env="test").search(Q) == []
    assert route.call_count == 0


@respx.mock
async def test_live_ready_drops_live_mode_false_offers(settings):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(
        201, json=load_fixture("duffel_offer_request.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).search(Q) == []
    assert route.call_count == 1


@respx.mock
async def test_get_offer_ok_and_gone(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path="/air/offers/off_0000AbCdEf").respond(
        200, json=load_fixture("duffel_offer.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        c = _client(settings, http)
        o = await c.get_offer("off_0000AbCdEf")
        assert o is not None and o.offer_ref == "off_0000AbCdEf" and o.price_total is not None
        for status in (404, 410, 422):
            route.respond(status, json=load_fixture("duffel_offer_404.json"), headers=JSON_H)
            assert await c.get_offer("off_0000AbCdEf") is None
        assert await c.get_offer("../../etc") is None  # malformed id: no call


@respx.mock
async def test_get_offer_makes_no_call_when_not_live_ready(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path="/air/offers/off_0000AbCdEf").respond(
        200, json=load_fixture("duffel_offer.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http, env="test").get_offer("off_0000AbCdEf") is None
    assert route.call_count == 0


async def test_not_configured_raises(settings):
    s = settings.model_copy(update={"duffel_token": SecretStr(TOKEN), "duffel_env": "live", "fare_sources_enabled": True})
    with pytest.raises(FareUnavailable) as e:
        await DuffelClient(None, s, _gate()).search(Q)
    assert e.value.reason == FareSkipReason.NOT_CONFIGURED


@respx.mock
async def test_429_trips_breaker(settings):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(429, json={}, headers=JSON_H)
    gate = _gate()
    async with httpx.AsyncClient() as http:
        c = _client(settings, http, gate=gate)
        with pytest.raises(FareUnavailable) as e:
            await c.search(Q)
        assert e.value.reason == FareSkipReason.BREAKER_OPEN
        with pytest.raises(FareUnavailable):
            await c.search(Q)
    assert route.call_count == 1 and gate.acquire(DF) == FareSkipReason.BREAKER_OPEN


@respx.mock
@pytest.mark.parametrize("failure", ["500", "timeout", "401"])
async def test_failures_raise_error_and_trip(settings, failure):
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH)
    if failure == "timeout":
        route.side_effect = httpx.ConnectTimeout("t")
    else:
        route.respond(int(failure), json={}, headers=JSON_H)
    gate = _gate()
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await _client(settings, http, gate=gate).search(Q)
    assert e.value.reason == FareSkipReason.ERROR and gate.acquire(DF) == FareSkipReason.BREAKER_OPEN


@respx.mock
async def test_duffel_token_never_logged(settings, caplog):
    caplog.set_level(logging.DEBUG)
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH)
    route.respond(401, json={"errors": [{"message": f"bad token {TOKEN}"}]}, headers=JSON_H)
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await _client(settings, http).search(Q)
        assert TOKEN not in str(e.value) and TOKEN not in repr(e.value)
        route.side_effect = httpx.ConnectError("boom")
        with pytest.raises(FareUnavailable):
            await _client(settings, http).search(Q)
        route.side_effect = None
        route.respond(201, json=load_fixture("duffel_offer_request_live.json"), headers=JSON_H)
        await _client(settings, http).search(Q)
    assert TOKEN not in caplog.text and "off_0000" not in caplog.text and "BEY" not in caplog.text
    assert any(r.getMessage() == "fare_source" for r in caplog.records)
    assert all(set(r.__dict__) & {"token", "url", "offer_id", "price"} == set() for r in caplog.records)


@respx.mock
async def test_oversize_response_does_not_trip_breaker(settings):
    big = {"data": {"offers": [], "pad": "x" * 1_200_000}}  # over the old 1 MB cap: accepted now
    route = respx.route(method="POST", host=PUBLIC_IP, path=OR_PATH).respond(201, json=big, headers=JSON_H)
    gate = _gate()
    async with httpx.AsyncClient() as http:
        c = _client(settings, http, gate=gate)
        assert await c.search(Q) == []
        route.respond(201, json={"data": {"pad": "x" * 9_000_000}}, headers=JSON_H)
        with pytest.raises(FareUnavailable) as e:
            await c.search(Q)
        assert e.value.reason == FareSkipReason.ERROR and gate.acquire(DF) is None  # breaker not tripped
        route.respond(201, json=load_fixture("duffel_offer_request_live.json"), headers=JSON_H)
        assert len(await c.search(Q)) == 2
    assert route.call_count == 3


@respx.mock
async def test_offer_id_with_trailing_newline_rejected_without_call(settings):
    route = respx.route(method="GET", host=PUBLIC_IP).respond(200, json=load_fixture("duffel_offer.json"), headers=JSON_H)
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).get_offer("off_ABCD1234\n") is None
    assert route.call_count == 0


def test_huge_total_never_raises():
    body = load_fixture("duffel_offer_request_live.json")
    body["data"]["offers"][0]["total_amount"] = "9" * 60
    offers = parse_offers(body)
    assert [o.offer_ref for o in offers] == ["off_0000ZyXwVu"]


@respx.mock
async def test_get_offer_with_other_id_returns_none(settings):
    respx.route(method="GET", host=PUBLIC_IP, path="/air/offers/off_0000Other1").respond(
        200, json=load_fixture("duffel_offer.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).get_offer("off_0000Other1") is None
