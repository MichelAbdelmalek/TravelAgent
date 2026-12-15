"""Click-time Duffel Links session: checks, allowlist, limiter, privacy (Task 18). Fixtures are hand-written."""

import datetime as dt
import json
import logging
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.config import Settings
from app.jobs.store import JobStore
from app.models.common import Money
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.models.sections import FareLeg, FarePick, FarePickLabel, FareSource, FlightSection, PriceBasis
from app.services import netguard
from app.services.fare_links import FareLinkError, LinkLimiter, create_book_link
from app.tools.fares.base import FareGate
from app.tools.fares.duffel import DuffelClient

from .conftest import load_example

PUBLIC_IP = "93.184.216.34"
FIX = Path(__file__).parent / "fixtures" / "fares"
JSON_H = {"content-type": "application/json"}
OFFER = "off_0000AbCdEf"
LINK = "https://links.duffel.com/s/abc"
BASE = "https://plans.example"


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)


def _settings(settings: Settings, **kw) -> Settings:
    base = {
        "duffel_token": SecretStr("duffel_live_x"), "duffel_env": "live", "fare_sources_enabled": True,
        "duffel_links_enabled": True, "web_public_base_url": BASE,
    }
    return settings.model_copy(update={**base, **kw})


def _job(per_person="620.00", cur="EUR", pick_id="fp_1", offer=OFFER):
    store = JobStore(3600, 10_000)
    job = store.create(PlanRequest.model_validate(load_example("plan-request.json")))
    result = PlanResult.model_validate(load_example("plan-result.json"))
    pick = FarePick(
        id=pick_id, labels=[FarePickLabel.CHEAPEST], source=FareSource.DUFFEL_LIVE, price_basis=PriceBasis.QUOTED,
        price_per_person=Money(amount=Decimal(per_person), currency=cur),
        outbound=FareLeg(from_iata="BEY", to_iata="BER"),
    )
    result.flights = (result.flights or FlightSection()).model_copy(update={"fare_picks": [pick]})
    job.result = result
    job.fare_offers = {pick_id: offer}
    return job


def _limiter():
    return LinkLimiter(5, 60)


def _mock(url=LINK, offer_json=None):
    offer = respx.route(method="GET", host=PUBLIC_IP, path=f"/air/offers/{OFFER}").respond(
        200, json=offer_json or _fixture_offer(), headers=JSON_H
    )
    sess = respx.route(method="POST", host=PUBLIC_IP, path="/links/sessions").respond(
        201, json={"data": {"url": url}}, headers=JSON_H
    )
    return offer, sess


async def _create(settings, job=None, pick_id="fp_1", limiter=None, **kw):
    s = _settings(settings, **kw)
    async with httpx.AsyncClient() as http:
        duffel = DuffelClient(http, s, FareGate(60, 900))
        return await create_book_link(job or _job(), pick_id, duffel=duffel, settings=s, limiter=limiter or _limiter(), http=http)


@respx.mock
async def test_happy_path_returns_allowlisted_url(settings):
    _mock()
    out = await _create(settings)
    assert out.url == LINK


@respx.mock
async def test_expired_or_changed_offer_is_409(settings):
    offer, sess = _mock()
    offer.respond(404, json={"errors": []}, headers=JSON_H)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "OFFER_EXPIRED"
    body = _fixture_offer()
    body["data"]["expires_at"] = "2020-01-01T00:00:00Z"
    _mock(offer_json=body)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "OFFER_EXPIRED"
    body = json.loads((FIX / "duffel_offer.json").read_text())
    body["data"]["total_amount"] = "1300.00"
    _mock(offer_json=body)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "OFFER_EXPIRED"
    body["data"]["total_amount"], body["data"]["total_currency"] = "1240.00", "USD"
    _mock(offer_json=body)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "OFFER_EXPIRED"
    assert sess.call_count == 0


@respx.mock
@pytest.mark.parametrize(
    "u",
    [
        "https://evil.example/s", "http://links.duffel.com/s", "https://u@links.duffel.com/s",
        "https://links.duffel.com:8443/s", "https://links.duffel.com.evil.example/s",
        "https://links.duffel.com./s", "https://links.duffel.com@evil.example/s", "https://links.duffel.com\\@evil.example/s",
        "", "javascript:alert(1)",
    ],
)
async def test_links_url_off_allowlist_refused(settings, u):
    _mock(url=u)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "FARE_LINK_UNAVAILABLE"


@respx.mock
async def test_links_url_not_a_string_refused(settings):
    _, sess = _mock()
    sess.respond(201, json={"data": {"url": ["https://links.duffel.com/s"]}}, headers=JSON_H)
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "FARE_LINK_UNAVAILABLE"
    sess.respond(201, json={"data": "x"}, headers=JSON_H)
    with pytest.raises(FareLinkError):
        await _create(settings)


@respx.mock
async def test_rate_limit_per_job_and_overall(settings):
    _, sess = _mock()
    lim = _limiter()
    job = _job()
    for _ in range(5):
        await _create(settings, job=job, limiter=lim)
    with pytest.raises(FareLinkError) as e:
        await _create(settings, job=job, limiter=lim)
    assert e.value.code == "FARE_LINK_RATE_LIMITED"
    assert sess.call_count == 5  # the refused call spent no Duffel request
    lim2 = LinkLimiter(5, 2)
    await _create(settings, job=_job(), limiter=lim2)
    await _create(settings, job=_job(), limiter=lim2)
    with pytest.raises(FareLinkError) as e:
        await _create(settings, job=_job(), limiter=lim2)
    assert e.value.code == "FARE_LINK_RATE_LIMITED"


def test_limiter_window_slides_with_injected_clock():
    now = [0.0]
    lim = LinkLimiter(1, 10, clock=lambda: now[0])
    j = uuid4()
    assert lim.allow(j) and not lim.allow(j)
    now[0] = 3601.0
    assert lim.allow(j)


@respx.mock
@pytest.mark.parametrize("kw", [{"duffel_links_enabled": False}, {"duffel_env": "test"}, {"duffel_token": SecretStr("duffel_test_x")}])
async def test_links_disabled_or_not_live_unavailable(settings, kw):
    offer, sess = _mock()
    with pytest.raises(FareLinkError) as e:
        await _create(settings, **kw)
    assert e.value.code == "FARE_LINK_UNAVAILABLE"
    assert offer.call_count == 0 and sess.call_count == 0


@respx.mock
async def test_unknown_pick_404(settings):
    offer, _ = _mock()
    with pytest.raises(FareLinkError) as e:
        await _create(settings, pick_id="fp_9")
    assert e.value.code == "NOT_FOUND"
    job = _job()
    job.result = None
    with pytest.raises(FareLinkError) as e:
        await _create(settings, job=job)
    assert e.value.code == "NOT_FOUND"
    assert offer.call_count == 0


@respx.mock
async def test_reference_is_not_job_id_and_no_pii(settings):
    _, sess = _mock()
    job = _job()
    await _create(settings, job=job)
    body = json.loads(sess.calls.last.request.content)
    d = body["data"]
    assert set(d) == {
        "reference", "success_url", "failure_url", "abandonment_url", "traveller_currency",
        "markup_amount", "markup_currency", "flights", "stays",
    }
    assert d["reference"] != str(job.job_id) and d["reference"] != job.job_id.hex and len(d["reference"]) == 32
    UUID(hex=d["reference"])
    base = f"{BASE}/plans/{job.job_id}/flights"
    assert (d["success_url"], d["failure_url"], d["abandonment_url"]) == (
        f"{base}?booked=1", f"{base}?book_failed=1", f"{base}?book_abandoned=1")
    assert d["traveller_currency"] == "EUR" and d["markup_amount"] == "0" and d["markup_currency"] == "EUR"
    assert d["flights"] == {"enabled": "true"} and d["stays"] == {"enabled": "false"}


@respx.mock
async def test_logs_have_no_url_or_ids(settings, caplog):
    _mock()
    caplog.set_level(logging.DEBUG)
    job = _job()
    await _create(settings, job=job)
    # httpx's own request lines are silenced in production (logging_setup); check the app's loggers
    text = " ".join(str(r.__dict__) for r in caplog.records if r.name.startswith("app."))
    assert any(r.name == "app.services.fare_links" for r in caplog.records)
    for forbidden in ("links.duffel.com", "off_", str(job.job_id), "duffel_live_x", "620", "1240"):
        assert forbidden not in text


def _future() -> str:
    """An expiry one day ahead of the real clock (M1: a fixed date would start failing once it has passed)."""
    return (dt.datetime.now(dt.UTC) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fixture_offer() -> dict:
    body = json.loads((FIX / "duffel_offer.json").read_text())
    body["data"]["expires_at"] = _future()
    return body


def _offer_body(total="1240.00", cur="EUR", expires="", drop_total=False, passengers=2):
    body = _fixture_offer()
    d = body["data"]
    d["total_amount"], d["total_currency"], d["expires_at"] = total, cur, expires or _future()
    if expires is None:
        del d["expires_at"]
    d["passengers"] = d["passengers"][:passengers]
    return body


@respx.mock
async def test_missing_total_on_pick_uses_recomputed_total(settings):
    _mock()
    job = _job()  # the pick has no price_total
    assert (await _create(settings, job=job)).url == LINK  # 620.00 x 2 == 1240.00
    # 1240.01 for 2 passengers quantizes to 620.00 per person: per-person equal, total differs by one cent
    _, sess = _mock(offer_json=_offer_body(total="1240.01"))
    sess.reset()
    with pytest.raises(FareLinkError) as e:
        await _create(settings, job=job)
    assert e.value.code == "OFFER_EXPIRED" and sess.call_count == 0


@respx.mock
async def test_missing_total_on_offer_never_falls_through(settings):
    job = _job()
    job.result.flights.fare_picks[0] = job.result.flights.fare_picks[0].model_copy(
        update={"price_total": Money(amount=Decimal("1240.01"), currency="EUR")}
    )
    _, sess = _mock()  # offer total 1240.00 -> differs from the pick's 1240.01
    with pytest.raises(FareLinkError) as e:
        await _create(settings, job=job)
    assert e.value.code == "OFFER_EXPIRED" and sess.call_count == 0


def test_same_price_missing_both_totals_is_not_equal():
    from app.services.fare_links import _same_price
    from app.tools.fares.duffel import parse_offers

    offer = parse_offers(_fixture_offer() | {"data": {"offers": [_fixture_offer()["data"]]}})[0]
    pick = _job().result.flights.fare_picks[0]
    assert _same_price(pick, offer)
    no_total = type(offer)(**{**offer.__dict__, "price_total": None})
    assert not _same_price(pick, no_total)  # n not derivable: expired, never "equal"


@respx.mock
async def test_offer_without_expiry_is_expired(settings):
    _, sess = _mock(offer_json=_offer_body(expires=None))
    with pytest.raises(FareLinkError) as e:
        await _create(settings)
    assert e.value.code == "OFFER_EXPIRED" and sess.call_count == 0


@pytest.mark.parametrize("url", ["https://plans.example", "http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"])
def test_public_base_url_ok(settings, url):
    assert _settings(settings, web_public_base_url=url) is not None
    Settings(**{**settings.model_dump(), "duffel_links_enabled": True, "web_public_base_url": url})


@pytest.mark.parametrize(
    "url",
    ["http://example.com", "https://u:p@plans.example", "https://u@plans.example", "https://plans.example/?a=1",
     "https://plans.example/#x", "ftp://plans.example", "https://", "http://127.0.0.1.evil.example"],
)
def test_public_base_url_bad_rejected_when_links_on(settings, url):
    with pytest.raises(ValueError):
        Settings(**{**settings.model_dump(), "duffel_links_enabled": True, "web_public_base_url": url})
    Settings(**{**settings.model_dump(), "duffel_links_enabled": False, "web_public_base_url": url})  # off: not checked
