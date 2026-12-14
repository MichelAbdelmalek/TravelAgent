from datetime import date

import httpx
import pytest
import respx

from app.models.sections import FareSkipReason, FareSource
from app.services import netguard
from app.tools.fares.base import FareGate, FareQuery, FareUnavailable, fare_json, shared_fare_gate

PUBLIC_IP = "93.184.216.34"
HOSTS = frozenset({"api.travelpayouts.com"})
AV = FareSource.AVIASALES_CACHED


@pytest.fixture
def resolver(monkeypatch):
    table: dict[str, list[str]] = {}

    async def fake(host):
        return table.get(host, [PUBLIC_IP])

    monkeypatch.setattr(netguard, "resolve_host", fake)
    return table


def _gate(t, max_per_hour=2):
    return FareGate(max_per_hour=max_per_hour, breaker_ttl_s=900, clock=lambda: t[0])


def test_gate_counts_and_refuses_when_spent():
    t = [0.0]
    g = _gate(t)
    assert g.acquire(AV) is None and g.acquire(AV) is None
    assert g.acquire(AV) == FareSkipReason.BUDGET_SPENT
    t[0] = 3601.0
    assert g.acquire(AV) is None


@respx.mock
async def test_budget_spent_refuses_without_call(resolver):
    route = respx.get(f"https://{PUBLIC_IP}/x").respond(200, json={})
    g = _gate([0.0], max_per_hour=1)
    assert g.acquire(AV) is None
    assert g.acquire(AV) == FareSkipReason.BUDGET_SPENT  # caller stops here, never reaches fare_json
    assert not route.called


def test_breaker_open_then_closes_after_ttl():
    t = [0.0]
    g = _gate(t, max_per_hour=100)
    g.trip(AV)
    t[0] = 899.0
    assert g.acquire(AV) == FareSkipReason.BREAKER_OPEN
    t[0] = 900.0
    assert g.acquire(AV) is None


def test_refused_acquire_is_not_counted():
    t = [0.0]
    g = _gate(t, max_per_hour=2)
    g.trip(AV)
    for _ in range(5):
        assert g.acquire(AV) == FareSkipReason.BREAKER_OPEN
    assert g.remaining(AV) == 2


def test_sources_have_separate_budgets():
    g = _gate([0.0])
    g.acquire(AV)
    g.acquire(AV)
    assert g.remaining(AV) == 0
    assert g.remaining(FareSource.DUFFEL_LIVE) == 2
    g.trip(AV)
    assert g.acquire(FareSource.DUFFEL_LIVE) is None


def test_shared_gate_is_one_instance(settings):
    assert shared_fare_gate(settings) is shared_fare_gate(settings)


async def test_fare_json_refuses_other_host(resolver):
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await fare_json(http, "GET", "https://evil.example/x", allowed_hosts=HOSTS, headers={}, body=None, timeout=1)
    assert e.value.reason == FareSkipReason.ERROR
    assert str(e.value) == "ERROR"


async def test_fare_json_refuses_http_scheme(resolver):
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable):
            await fare_json(http, "GET", "http://api.travelpayouts.com/x", allowed_hosts=HOSTS, headers={}, body=None, timeout=1)


@respx.mock
async def test_fare_json_returns_status_and_dict(resolver):
    respx.get(f"https://{PUBLIC_IP}/ok").respond(200, json={"a": 1}, headers={"content-type": "application/json"})
    async with httpx.AsyncClient() as http:
        status, data = await fare_json(
            http, "GET", "https://api.travelpayouts.com/ok", allowed_hosts=HOSTS, headers={}, body=None, timeout=1
        )
    assert (status, data) == (200, {"a": 1})


@respx.mock
async def test_fare_json_does_not_follow_redirect(resolver):
    respx.get(f"https://{PUBLIC_IP}/r").respond(302, headers={"location": "https://evil.example/y"})
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await fare_json(http, "GET", "https://api.travelpayouts.com/r", allowed_hosts=HOSTS, headers={}, body=None, timeout=1)
    assert e.value.reason == FareSkipReason.ERROR


@respx.mock
async def test_fare_json_posts_json_body(resolver):
    route = respx.post(f"https://{PUBLIC_IP}/p").respond(200, json={"ok": True}, headers={"content-type": "application/json"})
    async with httpx.AsyncClient() as http:
        await fare_json(
            http, "POST", "https://api.travelpayouts.com/p", allowed_hosts=HOSTS,
            headers={"Content-Type": "application/json"}, body={"data": {"a": 1}}, timeout=1,
        )
    assert route.calls.last.request.content == b'{"data":{"a":1}}'


async def test_fare_json_private_ip_blocked(resolver):
    resolver["api.travelpayouts.com"] = ["10.0.0.5"]
    async with httpx.AsyncClient() as http:
        with pytest.raises(FareUnavailable) as e:
            await fare_json(http, "GET", "https://api.travelpayouts.com/x", allowed_hosts=HOSTS, headers={}, body=None, timeout=1)
    assert e.value.reason == FareSkipReason.ERROR


@respx.mock
async def test_fare_json_non_json_body(resolver):
    respx.get(f"https://{PUBLIC_IP}/h").respond(200, content=b"<html>", headers={"content-type": "text/html"})
    respx.get(f"https://{PUBLIC_IP}/bad").respond(200, content=b"{nope", headers={"content-type": "application/json"})
    respx.get(f"https://{PUBLIC_IP}/lst").respond(200, content=b"[1]", headers={"content-type": "application/json"})
    async with httpx.AsyncClient() as http:
        for p in ("h", "bad", "lst"):
            with pytest.raises(FareUnavailable) as e:
                await fare_json(http, "GET", f"https://api.travelpayouts.com/{p}", allowed_hosts=HOSTS, headers={}, body=None, timeout=1)
            assert e.value.reason == FareSkipReason.ERROR


@respx.mock
async def test_fare_json_error_status_with_json_is_returned(resolver):
    respx.get(f"https://{PUBLIC_IP}/e").respond(429, json={"error": "slow"}, headers={"content-type": "application/json"})
    async with httpx.AsyncClient() as http:
        status, data = await fare_json(
            http, "GET", "https://api.travelpayouts.com/e", allowed_hosts=HOSTS, headers={}, body=None, timeout=1
        )
    assert status == 429 and data == {"error": "slow"}


def test_cache_key_has_no_secret_and_differs_by_source():
    q = FareQuery("BEY", "BER", date(2027, 5, 12), date(2027, 5, 22), 2)
    assert q.cache_key(AV) != q.cache_key(FareSource.DUFFEL_LIVE)
    assert len(q.cache_key(FareSource.DUFFEL_LIVE)) == 64
    assert q.cache_key(AV) == q.cache_key(AV)
