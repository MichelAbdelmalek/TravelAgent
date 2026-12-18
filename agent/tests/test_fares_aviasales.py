import dataclasses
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
from app.tools.fares import aviasales
from app.tools.fares.aviasales import AviasalesClient, nearby_offers, parse_prices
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


# --- nearby dates (month fallback) ---------------------------------------------------------------------------
# shape from a real response 2026-12-18, hand-written, not recorded verbatim
NQ = FareQuery("CAI", "CDG", date(2027, 3, 10), date(2027, 3, 15), adults=1, currency="USD", nearby_depart_days=7, nearby_length_days=3)
EMPTY = {"data": [], "currency": "usd", "success": True}
TODAY = date(2026, 12, 18)


def _row(dep="2027-03-10T08:15:00+02:00", ret="2027-03-18T14:40:00+01:00", link="/search/CAI1003CDG18031", **kw):
    row = {
        "origin_airport": "CAI",
        "destination_airport": "CDG",
        "price": 247,
        "departure_at": dep,
        "return_at": ret,
        "transfers": 0,
        "return_transfers": 0,
        "airline": "AF",
        "flight_number": "501",
        "duration_to": 285,
        "duration_back": 290,
        "link": link,
    }
    row.update(kw)
    return {"data": [row], "currency": "usd", "success": True}


def _route(bodies):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    route.side_effect = [b if isinstance(b, httpx.Response) else httpx.Response(200, json=b, headers=JSON_H) for b in bodies]
    return route


@respx.mock
async def test_month_fallback_when_both_exact_empty(settings):
    route = _route([EMPTY, EMPTY, _row()])
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(NQ)
    assert route.call_count == 3
    assert len(offers) == 1
    o = offers[0]
    assert o.dates_differ is True
    assert o.outbound.depart_at_local[:10] == "2027-03-10"
    assert o.inbound.depart_at_local[:10] == "2027-03-18"
    assert o.price_per_person.amount == Decimal("247")
    qs = {k: v[0] for k, v in parse_qs(urlsplit(str(route.calls[2].request.url)).query).items()}
    assert qs == {
        "origin": "CAI",
        "destination": "CDG",
        "departure_at": "2027-03",
        "one_way": "false",
        "direct": "false",
        "sorting": "price",
        "currency": "usd",
        "limit": "30",
        "page": "1",
    }


@respx.mock
async def test_no_fallback_without_window(settings):
    route = _route([EMPTY, EMPTY, _row()])
    q = FareQuery("CAI", "CDG", date(2027, 3, 10), date(2027, 3, 15), adults=1, currency="USD")
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).search(q) == []
    assert route.call_count == 2


@respx.mock
async def test_no_fallback_when_exact_has_rows(settings):
    route = _route([_row(dep="2027-03-10T08:15:00", ret="2027-03-15T14:40:00"), EMPTY, _row()])
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(NQ)
    assert route.call_count == 2
    assert offers and all(o.dates_differ is False for o in offers)


@respx.mock
async def test_no_fallback_when_second_exact_failed(settings):
    route = _route([EMPTY, httpx.Response(500, json={}, headers=JSON_H), _row()])
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable):
            await _client(settings, http).search(NQ)
    assert route.call_count == 2


@respx.mock
async def test_no_fallback_one_way(settings):
    route = _route([EMPTY, EMPTY, _row()])
    q = FareQuery("CAI", "CDG", date(2027, 3, 10), None, adults=1, currency="USD", nearby_depart_days=7, nearby_length_days=3)
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).search(q) == []
    assert route.call_count == 2


@respx.mock
@pytest.mark.parametrize(
    "month_body",
    [EMPTY, _row(return_at=None), _row(dep="2027-03-10", ret="2027-03-18"), _row(ret="2027-03-18")],
)
async def test_month_empty_and_rows_without_return_or_times_dropped(settings, month_body):
    _route([EMPTY, EMPTY, month_body])
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http).search(NQ) == []


def _offer_for(dep, ret, settings=None):
    body = _row(dep=dep, ret=ret)
    q = FareQuery("CAI", "CDG", date(2027, 3, 10), date(2027, 3, 15), adults=1, currency="USD")
    return parse_prices(body, q, base=BASE)


def test_window_bounds():
    q = NQ
    keep = _offer_for("2027-03-17T08:00:00", "2027-03-20T09:00:00")  # +7 days, length 3
    assert len(nearby_offers(keep, q, today=TODAY)) == 1
    far = _offer_for("2027-03-18T08:00:00", "2027-03-21T09:00:00")  # +8 days
    assert nearby_offers(far, q, today=TODAY) == []
    long3 = _offer_for("2027-03-10T08:00:00", "2027-03-18T09:00:00")  # length 8 vs 5
    assert len(nearby_offers(long3, q, today=TODAY)) == 1
    q2 = FareQuery("CAI", "CDG", q.depart, q.ret, adults=1, currency="USD", nearby_depart_days=7, nearby_length_days=2)
    assert nearby_offers(long3, q2, today=TODAY) == []
    past = _offer_for("2027-03-10T08:00:00", "2027-03-15T09:00:00")
    assert nearby_offers(past, q, today=date(2027, 3, 11)) == []
    assert len(nearby_offers(past, q, today=date(2027, 3, 10))) == 1
    back_first = _offer_for("2027-03-12T08:00:00", "2027-03-12T09:00:00")
    assert nearby_offers(back_first, q, today=TODAY) == []


def test_nearby_offers_caps_at_ten():
    one = _offer_for("2027-03-10T08:00:00", "2027-03-15T09:00:00")[0]
    assert len(nearby_offers([one] * 15, NQ, today=TODAY)) == 10


@respx.mock
async def test_exact_dates_in_month_row_not_marked(settings):
    _route([EMPTY, EMPTY, _row(dep="2027-03-10T08:15:00", ret="2027-03-15T14:40:00")])
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(NQ)
    assert len(offers) == 1 and offers[0].dates_differ is False


@respx.mock
async def test_time_guard_skips_month_request(settings, monkeypatch):
    route = _route([EMPTY, EMPTY, _row()])
    clock = {"t": 1000.0}
    monkeypatch.setattr(aviasales.time, "monotonic", lambda: clock["t"])
    used = settings.fare_deadline_s - settings.fare_timeout_s + 1
    async with httpx.AsyncClient() as http:
        client = _client(settings, http)
        orig = client._get
        calls = {"n": 0}

        async def slow_get(path, params):
            calls["n"] += 1
            if calls["n"] == 2:
                clock["t"] += used  # the exact requests together used this long
            return await orig(path, params)

        client._get = slow_get  # type: ignore[method-assign]
        assert await client.search(NQ) == []
    assert route.call_count == 2


@respx.mock
async def test_nearby_book_link_keeps_host_and_marker(settings):
    _route([EMPTY, EMPTY, _row()])
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http, marker="777").search(NQ)
    assert urlsplit(offers[0].book_url).hostname == "www.aviasales.com"
    assert parse_qs(urlsplit(offers[0].book_url).query)["marker"] == ["777"]
    _route([EMPTY, EMPTY, _row(link="//evil.example/x")])
    async with httpx.AsyncClient() as http:
        offers = await _client(settings, http).search(NQ)
    assert len(offers) == 1 and offers[0].book_url is None


def test_cache_key_unchanged_without_window():
    key = Q.cache_key(AV)
    assert key == "5581d79f446cf7cc5883b6de188cd0baa5226a6aef95b389062046f4367038e3"
    assert NQ.cache_key(AV) != FareQuery("CAI", "CDG", NQ.depart, NQ.ret, adults=1, currency="USD").cache_key(AV)


def test_cache_key_differs_by_window():
    plain = FareQuery("CAI", "CDG", NQ.depart, NQ.ret, adults=1, currency="USD")
    other = dataclasses.replace(NQ, nearby_depart_days=5)
    other_len = dataclasses.replace(NQ, nearby_length_days=2)
    keys = {q.cache_key(AV) for q in (plain, NQ, other, other_len)}
    assert len(keys) == 4


@respx.mock
@pytest.mark.parametrize("status", [500, 429])
async def test_month_request_failure_counts_as_no_fares_and_follows_breaker_rules(settings, status, caplog):
    caplog.set_level(logging.INFO)
    route = _route([EMPTY, EMPTY, httpx.Response(status, json={}, headers=JSON_H)])
    gate = _gate()
    async with httpx.AsyncClient() as http:
        assert await _client(settings, http, gate=gate).search(NQ) == []
    assert route.call_count == 3
    assert gate.acquire(AV) == FareSkipReason.BREAKER_OPEN
    assert any(getattr(r, "status", "") == "month_failed" for r in caplog.records)


@respx.mock
async def test_month_request_refused_by_budget_still_raises(settings):
    route = _route([EMPTY, EMPTY, _row()])
    gate = FareGate(max_per_hour=2, breaker_ttl_s=900)
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await _client(settings, http, gate=gate).search(NQ)
    assert e.value.reason == FareSkipReason.BUDGET_SPENT
    assert route.call_count == 2


@respx.mock
async def test_first_exact_request_failure_still_raises(settings):
    _route([httpx.Response(500, json={}, headers=JSON_H)])
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable):
            await _client(settings, http).search(NQ)


async def _search_with_elapsed(settings, monkeypatch, used):
    route = _route([EMPTY, EMPTY, _row()])
    clock = {"t": 1000.0}
    monkeypatch.setattr(aviasales.time, "monotonic", lambda: clock["t"])
    async with httpx.AsyncClient() as http:
        client = _client(settings, http)
        orig = client._get
        calls = {"n": 0}

        async def slow_get(path, params):
            calls["n"] += 1
            if calls["n"] == 2:
                clock["t"] += used
            return await orig(path, params)

        client._get = slow_get  # type: ignore[method-assign]
        out = await client.search(NQ)
    return out, route


@respx.mock
async def test_time_guard_keeps_two_second_margin(settings, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    # inside the old limit (elapsed + timeout <= deadline), outside the new one (+ 2 s margin)
    used = settings.fare_deadline_s - settings.fare_timeout_s - 0.5
    out, route = await _search_with_elapsed(settings, monkeypatch, used)
    assert out == [] and route.call_count == 2
    recs = [r for r in caplog.records if getattr(r, "status", "") == "month_skipped"]
    assert len(recs) == 1 and recs[0].reason == "time_guard"


@respx.mock
async def test_time_guard_allows_month_just_inside_margin(settings, monkeypatch):
    used = settings.fare_deadline_s - settings.fare_timeout_s - aviasales.MONTH_MARGIN_S - 0.1
    out, route = await _search_with_elapsed(settings, monkeypatch, used)
    assert route.call_count == 3 and len(out) == 1
