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
from app.tools.fares.aviasales import AviasalesClient, parse_prices
from app.tools.fares.base import FareGate, FareQuery, FareUnavailable

PUBLIC_IP = "93.184.216.34"
FIX = Path(__file__).parent / "fixtures" / "fares"
BASE = "https://www.aviasales.com"
AV = FareSource.AVIASALES_CACHED
Q = FareQuery("BEY", "BER", date(2027, 5, 12), date(2027, 5, 22), adults=2, currency="USD")
PATH = "/aviasales/v3/prices_for_dates"
JSON_H = {"content-type": "application/json"}


def load_fixture(name: str) -> dict:
    return json.loads((FIX / name).read_text())


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


def _gate():
    return FareGate(max_per_hour=60, breaker_ttl_s=900)


def _client(settings, http=None, *, marker="777", token="tp-tok-123", gate=None):  # noqa: S107
    s = settings.model_copy(update={"travelpayouts_token": SecretStr(token), "travelpayouts_marker": marker})
    return AviasalesClient(http, s, gate or _gate())


def test_parse_prices_maps_fixture():
    offers = parse_prices(load_fixture("aviasales_bey_ber_any.json"), Q, base=BASE)
    o = offers[0]
    assert o.source == FareSource.AVIASALES_CACHED and o.price_per_person == Money(amount=Decimal("412"), currency="USD")
    assert o.price_total == Money(amount=Decimal("824"), currency="USD")  # Q has adults=2
    assert o.outbound.stops == 1 and o.outbound.carriers == ["TK"] and o.outbound.carrier_names == ["Turkish Airlines"]
    assert o.outbound.arrive_at_local is None and o.outbound.via_iata == [] and o.checked_bags is None
    assert o.cabin_bag is None and o.seen_at is None and o.expires_at is None and o.offer_ref is None
    assert o.outbound.flight_numbers == ["TK1234"] and o.outbound.depart_at_local == "2027-05-12T08:30"
    assert o.outbound.duration_minutes == 780
    assert (o.outbound.from_iata, o.outbound.to_iata) == ("BEY", "BER")
    assert o.inbound is not None and (o.inbound.from_iata, o.inbound.to_iata) == ("BER", "BEY")
    assert o.inbound.stops == 1 and o.inbound.duration_minutes == 720 and o.inbound.depart_at_local == "2027-05-22T14:10"
    assert o.book_url == f"{BASE}/search/BEY1205BER22051?t=TK16000000001600000000000001"  # no marker in parse


def test_unknown_carrier_shows_code_and_date_only_has_no_time():
    o = parse_prices(load_fixture("aviasales_bey_ber_any.json"), Q, base=BASE)[1]
    assert o.outbound.carriers == ["ZZ"] and o.outbound.carrier_names == ["ZZ"]
    assert o.outbound.depart_at_local is None and o.outbound.stops == 2


def test_other_currency_is_kept_as_stated():
    o = parse_prices(load_fixture("aviasales_eur.json"), Q, base=BASE)[0]
    assert o.price_per_person.currency == "EUR" and o.price_total == Money(amount=Decimal("760"), currency="EUR")


def test_bad_rows_and_bad_links_dropped():
    offers = parse_prices(load_fixture("aviasales_bad_links.json"), Q, base=BASE)
    # B3Y (invalid IATA), missing price and negative price rows are dropped
    assert [o.price_per_person.amount for o in offers] == [400, 401, 402, 403, 404]
    assert [o.book_url for o in offers] == [None, None, None, None, f"{BASE}/search/OK?t=1"]


def test_garbage_bodies_give_empty():
    for body in ({}, {"data": "x"}, {"success": False, "data": [{"price": 1}]}, {"data": [1, None, "a"]}):
        assert parse_prices(body, Q, base=BASE) == []


def test_book_link_rejects_offsite_paths(settings):
    c = _client(settings)
    for bad in ("//evil.example/x", "https://evil.example/", "/\\evil.example", "/a@evil.example", "", None, "/a:b"):
        assert c.book_url(bad) is None
    assert c.book_url("/search/BEY1205BER22051?t=ab") == "https://www.aviasales.com/search/BEY1205BER22051?t=ab&marker=777"
    # an existing marker is replaced, never doubled
    assert c.book_url("/search/X?marker=1&t=ab") == "https://www.aviasales.com/search/X?t=ab&marker=777"


@respx.mock
async def test_search_sends_only_allowed_params(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH).respond(
        200, json=load_fixture("aviasales_bey_ber_any.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(Q)
    assert route.call_count == 2
    directs = []
    for call in route.calls:
        qs = parse_qs(urlsplit(str(call.request.url)).query)
        assert set(qs) == {"origin", "destination", "departure_at", "return_at", "one_way", "direct", "currency", "sorting", "limit", "page"}
        assert qs["currency"] == ["usd"] and qs["origin"] == ["BEY"] and qs["departure_at"] == ["2027-05-12"]
        assert qs["return_at"] == ["2027-05-22"] and qs["one_way"] == ["false"]
        assert qs["sorting"] == ["price"] and qs["limit"] == ["10"] and qs["page"] == ["1"]
        directs.append(qs["direct"][0])
        assert call.request.headers["X-Access-Token"] == "tp-tok-123"
        assert "token" not in qs and "tp-tok-123" not in str(call.request.url)
    assert directs == ["false", "true"]
    assert offers and all(o.book_url and "marker=777" in o.book_url for o in offers if o.book_url)
    assert all("777" not in repr(o.price_per_person) for o in offers)


@respx.mock
async def test_second_call_failure_keeps_first_results(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    route.side_effect = [
        httpx.Response(200, json=load_fixture("aviasales_bey_ber_any.json"), headers=JSON_H),
        httpx.Response(500, json={}, headers=JSON_H),
    ]
    gate = _gate()
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http, gate=gate).search(Q)
    assert len(offers) == 2 and gate.acquire(AV) == FareSkipReason.BREAKER_OPEN


async def test_not_configured_makes_no_call(settings):
    c = AviasalesClient(None, settings, _gate())
    with pytest.raises(FareUnavailable) as e:
        await c.search(Q)
    assert e.value.reason == FareSkipReason.NOT_CONFIGURED


@respx.mock
async def test_429_trips_breaker_and_raises(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH).respond(429, json={"error": "slow"}, headers=JSON_H)
    gate = _gate()
    async with httpx.AsyncClient() as http:
        c = _client(settings, http, gate=gate)
        with pytest.raises(FareUnavailable) as e:
            await c.search(Q)
        assert e.value.reason == FareSkipReason.BREAKER_OPEN
        assert gate.acquire(AV) == FareSkipReason.BREAKER_OPEN
        with pytest.raises(FareUnavailable) as e2:  # breaker open: no further request
            await c.search(Q)
    assert e2.value.reason == FareSkipReason.BREAKER_OPEN and route.call_count == 1


@respx.mock
@pytest.mark.parametrize("failure", ["500", "html429", "timeout", "401"])
async def test_500_and_timeout_raise_error(settings, failure):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    if failure == "500":
        route.respond(500, json={}, headers=JSON_H)
    elif failure == "html429":  # non-JSON body: fare_json raises ERROR and the status is lost; still trips
        route.respond(429, content=b"<html>slow</html>", headers={"content-type": "text/html"})
    elif failure == "401":
        route.respond(401, json={"error": "bad"}, headers=JSON_H)
    else:
        route.side_effect = httpx.ConnectTimeout("t")
    gate = _gate()
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await _client(settings, http, gate=gate).search(Q)
    assert e.value.reason == FareSkipReason.ERROR
    assert gate.acquire(AV) == FareSkipReason.BREAKER_OPEN


@respx.mock
async def test_success_false_or_empty_returns_empty(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    route.respond(200, json=load_fixture("aviasales_empty.json"), headers=JSON_H)
    gate = _gate()
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http, gate=gate).search(Q) == []
        route.respond(200, json={"success": False, "data": [{"price": 1}]}, headers=JSON_H)
        assert await _client(settings, http, gate=gate).search(Q) == []
    assert gate.acquire(AV) is None  # an empty answer does not trip the breaker


@respx.mock
async def test_token_and_marker_never_logged(settings, caplog):
    caplog.set_level(logging.DEBUG)
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    route.respond(401, json={"error": "invalid token tp-tok-123 marker 777"}, headers=JSON_H)
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await _client(settings, http).search(Q)
        assert "tp-tok-123" not in str(e.value) and "777" not in str(e.value)
        route.side_effect = httpx.ConnectError("boom")
        with pytest.raises(FareUnavailable):
            await _client(settings, http).search(Q)
        route.side_effect = None
        route.respond(200, json=load_fixture("aviasales_bey_ber_any.json"), headers=JSON_H)
        await _client(settings, http).search(Q)
    assert "tp-tok-123" not in caplog.text and "777" not in caplog.text
    assert any(r.getMessage() == "fare_source" for r in caplog.records)
    assert all(set(r.__dict__) & {"token", "marker", "url"} == set() for r in caplog.records)


@respx.mock
async def test_day_prices_maps_grouped_fixture(settings):
    route = respx.route(method="GET", host=PUBLIC_IP, path="/aviasales/v3/grouped_prices").respond(
        200, json=load_fixture("aviasales_grouped.json"), headers=JSON_H
    )
    async with httpx.AsyncClient() as http:
        days = await _client(settings, http).day_prices("BEY", "BER", "2027-03", 7, "USD")
    qs = parse_qs(urlsplit(str(route.calls.last.request.url)).query)
    assert qs["group_by"] == ["departure_at"] and qs["min_trip_duration"] == ["7"] == qs["max_trip_duration"]
    assert qs["departure_at"] == ["2027-03"] and qs["currency"] == ["usd"] and "token" not in qs
    assert route.calls.last.request.headers["X-Access-Token"] == "tp-tok-123"
    assert set(days) == {date(2027, 3, 1), date(2027, 3, 2)}
    o = days[date(2027, 3, 1)]
    assert o.price_per_person == Money(amount=Decimal("380"), currency="USD") and o.outbound.stops == 1
    assert o.book_url and o.book_url.endswith("&marker=777")


async def test_day_prices_rejects_bad_arguments(settings):
    c = _client(settings)
    for args in (("BE", "BER", "2027-03", 7, "USD"), ("BEY", "BER", "2027-3", 7, "USD"), ("BEY", "BER", "2027-03", 0, "USD"), ("BEY", "BER", "2027-03", 7, "US")):
        with pytest.raises(FareUnavailable):
            await c.day_prices(*args)
