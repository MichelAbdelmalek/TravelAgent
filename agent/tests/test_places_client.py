import json
import logging
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.services import netguard
from app.services.places_budget import PlacesBudget
from app.services.politeness import CircuitBreaker
from app.tools.places import (
    FIELD_MASK,
    PlaceKind,
    PlacesClient,
    PlacesSkip,
    PlacesUnavailable,
    parse_places,
)

PUBLIC_IP = "93.184.216.34"
KEY = "AIza-test-key-0123456789"
FIX = Path(__file__).parent / "fixtures" / "places"
PATH = "/v1/places:searchText"
JSON_H = {"content-type": "application/json"}
Q = "hotels in Paris, France"


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


@pytest.fixture
def budget(tmp_path):
    return PlacesBudget(tmp_path / "u.json", cap=5)


@pytest.fixture
def breaker():
    return CircuitBreaker(ttl_s=900)


def make(settings, budget, breaker, *, flag=True, key=KEY):
    s = settings.model_copy(update={"places_flag": flag, "google_places_api_key": SecretStr(key) if key else None})
    return PlacesClient(httpx.AsyncClient(), s, budget, breaker)


@pytest.fixture
def client(settings, budget, breaker):
    return make(settings, budget, breaker)


def route():
    return respx.route(method="POST", host=PUBLIC_IP, path=PATH)


async def call(c):
    return await c.text_search(Q, PlaceKind.HOTEL, language="en", page_size=10)


def test_parse_length_bounds():
    base = "https://www.google.com/maps?cid="

    def url(n):
        return base + "1" * (n - len(base))

    def one(uri):
        return parse_places({"places": [{"id": "a", "displayName": {"text": "A"}, "googleMapsUri": uri}]})[0].maps_uri

    assert one(url(2048)) == url(2048)
    assert one(url(2049)) is None
    ok = parse_places({"places": [{"id": "i" * 300, "displayName": {"text": "A"}}]})
    assert [x.place_id for x in ok] == ["i" * 300]
    assert parse_places({"places": [{"id": "i" * 301, "displayName": {"text": "A"}}]}) == []

    def summ(reviews, flag="https://www.google.com/f"):
        return parse_places({"places": [{"id": "a", "displayName": {"text": "A"}, "reviewSummary": {
            "text": {"text": "s"}, "disclosureText": {"text": "d"}, "reviewsUri": reviews, "flagContentUri": flag}}]})[0].summary

    assert summ(url(2048)) is not None
    assert summ(url(2049)) is None
    assert summ("https://www.google.com/m", url(2049)) is None


@respx.mock
async def test_request_shape(client):
    r = route().respond(200, json=load("text_search_hotels.json"), headers=JSON_H)
    got = await call(client)
    req = r.calls.last.request
    assert req.headers["host"] == "places.googleapis.com"
    assert "key" not in str(req.url) and KEY not in str(req.url)
    assert req.headers["X-Goog-Api-Key"] == KEY
    assert req.headers["X-Goog-FieldMask"] == FIELD_MASK
    assert json.loads(req.content) == {
        "textQuery": Q,
        "includedType": "lodging",
        "pageSize": 10,
        "languageCode": "en",
    }
    assert [p.name for p in got] == ["Hotel Lumiere", "Hotel du Parc", "Petit Sommeil"]


@respx.mock
async def test_reserve_counts_before_call(client, budget):
    route().respond(200, json=load("text_search_hotels.json"), headers=JSON_H)
    await call(client)
    assert budget.used() == 1


@respx.mock
async def test_cap_reached_no_call(settings, tmp_path, breaker):
    b = PlacesBudget(tmp_path / "u.json", cap=1)
    c = make(settings, b, breaker)
    r = route().respond(200, json={"places": []}, headers=JSON_H)
    await call(c)
    with pytest.raises(PlacesUnavailable) as e:
        await call(c)
    assert e.value.reason is PlacesSkip.CAP_REACHED and r.call_count == 1


@respx.mock
async def test_store_error_no_call(settings, tmp_path, breaker):
    c = make(settings, PlacesBudget(tmp_path / "missing" / "u.json", cap=5), breaker)
    r = route().respond(200, json={"places": []}, headers=JSON_H)
    with pytest.raises(PlacesUnavailable) as e:
        await call(c)
    assert e.value.reason is PlacesSkip.STORE_ERROR and r.call_count == 0


@respx.mock
@pytest.mark.parametrize("status", [400, 403, 429, 500, 503])
async def test_http_error_counts_and_trips(client, budget, status):
    r = route().respond(status, json={"error": "x"}, headers=JSON_H)
    with pytest.raises(PlacesUnavailable) as e:
        await call(client)
    assert e.value.reason is PlacesSkip.HTTP_ERROR and budget.used() == 1
    with pytest.raises(PlacesUnavailable) as e2:
        await call(client)
    assert e2.value.reason is PlacesSkip.BREAKER_OPEN and r.call_count == 1 and budget.used() == 1


@respx.mock
async def test_timeout_counts_and_trips(client, budget):
    r = route()
    r.side_effect = httpx.ConnectTimeout("t")
    with pytest.raises(PlacesUnavailable) as e:
        await call(client)
    assert e.value.reason is PlacesSkip.TIMEOUT and budget.used() == 1
    with pytest.raises(PlacesUnavailable) as e2:
        await call(client)
    assert e2.value.reason is PlacesSkip.BREAKER_OPEN and r.call_count == 1


@respx.mock
@pytest.mark.parametrize("body", [b"not json", b'["a"]', b'{"places": "x"}', b'{"places": [1]}'])
async def test_bad_json_and_non_dict(client, body):
    route().respond(200, content=body, headers=JSON_H)
    with pytest.raises(PlacesUnavailable) as e:
        await call(client)
    assert e.value.reason is PlacesSkip.BAD_RESPONSE


@respx.mock
async def test_no_places_key_is_empty(client):
    route().respond(200, json={}, headers=JSON_H)
    assert await call(client) == []


@respx.mock
async def test_redirect_not_followed(client):
    r = route().respond(302, headers={"location": "https://evil.example.com/x"})
    other = respx.route(host="evil.example.com").respond(200, json={"places": []})
    with pytest.raises(PlacesUnavailable) as e:
        await call(client)
    assert e.value.reason is PlacesSkip.HTTP_ERROR and r.call_count == 1 and other.call_count == 0


@respx.mock
async def test_disabled_and_key_missing(settings, budget, breaker):
    r = route().respond(200, json={"places": []}, headers=JSON_H)
    with pytest.raises(PlacesUnavailable) as e:
        await call(make(settings, budget, breaker, flag=False))
    assert e.value.reason is PlacesSkip.DISABLED
    with pytest.raises(PlacesUnavailable) as e2:
        await call(make(settings, budget, breaker, key=""))
    assert e2.value.reason is PlacesSkip.KEY_MISSING
    assert budget.used() == 0 and r.call_count == 0


def test_parse_hotels_fixture():
    p = parse_places(load("text_search_hotels.json"))[0]
    assert (p.place_id, p.rating, p.count, p.price_level) == ("h1", 4.5, 1200, "PRICE_LEVEL_EXPENSIVE")
    assert len(p.reviews) == 5 and p.reviews[0].author == "Reviewer 0"
    assert p.reviews[0].author_uri == "https://www.google.com/maps/contrib/0"
    assert p.summary is not None and p.summary.disclosure == "Summarized with Gemini"
    assert p.maps_uri == "https://maps.google.com/?cid=h1"


def test_parse_attractions_fixture():
    got = parse_places(load("text_search_attractions.json"))
    assert len(got) == 20 and got[-1].count is None and got[0].count == 25000


def test_parse_caps_reviews_at_five():
    body = load("text_search_hotels.json")
    base = body["places"][0]["reviews"][0]
    body["places"][0]["reviews"] = [base] * 9
    assert len(parse_places(body)[0].reviews) == 5


def test_parse_edge_fixture():
    got = parse_places(load("text_search_edge.json"))
    p = {x.name: x for x in got}
    assert "no-name" not in str(got) and len(got) == 6
    assert p["Quiet Inn"].reviews == () and p["Quiet Inn"].summary is None
    assert p["Half Summary Cafe"].summary is None
    assert p["Markup Bar"].reviews[0].text == "<script>alert(1)</script><b>x</b>"
    assert p["Markup Bar"].reviews[0].author_uri is None
    assert p["Off Host"].maps_uri is None
    assert [r.text for r in p["Long Review Place"].reviews] == ["short ok"]
    assert (p["Bad Numbers"].rating, p["Bad Numbers"].count) == (None, None)
    assert all(len(r.text) <= 600 for x in p.values() for r in x.reviews)


def test_parse_url_rules():
    def one(uri):
        return parse_places({"places": [{"id": "a", "displayName": {"text": "A"}, "googleMapsUri": uri}]})[0].maps_uri

    assert one("https://www.google.com/maps?cid=1") == "https://www.google.com/maps?cid=1"
    for bad in ("http://www.google.com/m", "https://u@www.google.com/m", "https://www.google.com:8443/m",
                "https://google.com.evil.com/m", "javascript:alert(1)", ""):
        assert one(bad) is None


def test_parse_long_name_dropped_and_summary_limit():
    body = {"places": [
        {"id": "a", "displayName": {"text": "N" * 121}},
        {"id": "b", "displayName": {"text": "B"}, "reviewSummary": {
            "text": {"text": "s" * 1001}, "disclosureText": {"text": "d"},
            "reviewsUri": "https://www.google.com/m", "flagContentUri": "https://www.google.com/f"}},
    ]}
    got = parse_places(body)
    assert [x.place_id for x in got] == ["b"] and got[0].summary is None


@respx.mock
async def test_logs_have_no_query_names_or_key(client, caplog):
    route().respond(200, json=load("text_search_edge.json"), headers=JSON_H)
    with caplog.at_level(logging.DEBUG):
        await call(client)
    text = caplog.text
    assert "places_call kind=lodging status=200 kept=6" in text
    for secret in ("Paris", "Quiet Inn", "Markup Bar", "alert(1)", KEY):
        assert secret not in text


@respx.mock
async def test_error_logs_have_no_key(client, caplog):
    route().respond(403, json={"error": KEY}, headers=JSON_H)
    with caplog.at_level(logging.DEBUG), pytest.raises(PlacesUnavailable):
        await call(client)
    assert KEY not in caplog.text and "places_call kind=lodging status=403" in caplog.text
