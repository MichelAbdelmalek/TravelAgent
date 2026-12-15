"""Flexible-dates scan prices days from Aviasales per-day prices when enabled (Task 12). Offline."""

from __future__ import annotations

import dataclasses
import logging
from datetime import date
from decimal import Decimal

from app.models.common import JobStatus, Money
from app.models.common import CabinClass
from app.models.request import PlanRequest
from app.models.sections import FareLeg, FareSkipReason, FareSource, FxRate
from app.services import flight_date_scan as fds
from app.services.cache import ResultCache
from app.services.fare_service import FareService
from app.tools.fares.base import FareOffer, FareUnavailable
from app.tools.flight_research import ResearchRequest

from .test_flight_scan_hitl import CROSS, MARKER_NAME, FixtureWeb, env, flex_req

AV = FareSource.AVIASALES_CACHED


def adults_only(**kw) -> PlanRequest:
    d = flex_req(**kw).model_dump(mode="json")
    d["travelers"] = d["travelers"][:1]
    return PlanRequest.model_validate(d)


def offer(amount, *, out_stops=0, back_stops=0, ccy="USD", carrier="LH") -> FareOffer:
    return FareOffer(
        source=AV, price_per_person=Money(amount=Decimal(amount), currency=ccy), price_total=None,
        outbound=FareLeg(from_iata="DXB", to_iata="BER", stops=out_stops, carriers=[carrier]),
        inbound=FareLeg(from_iata="BER", to_iata="DXB", stops=back_stops, carriers=[carrier]),
        checked_bags=None, cabin_bag=None, seen_at=None, expires_at=None, book_url=None, offer_ref=None,
    )


class FakeAviasales:
    source = AV

    def __init__(self, prices: dict[date, FareOffer] | None = None, exc: Exception | None = None) -> None:
        self.prices = prices or {}
        self.exc = exc
        self.calls: list[str] = []

    async def search(self, q):  # pragma: no cover - not used by the scan
        return []

    async def day_prices(self, origin, dest, month, length_days, currency):
        self.calls.append(month)
        if self.exc is not None:
            raise self.exc
        return {d: o for d, o in self.prices.items() if d.strftime("%Y-%m") == month}


class Fx:
    async def rate(self, a, b):
        return FxRate(**{"from": a}, to=b, rate=1.0 if a == b else 2.0, source="t")


def service(settings, client, *, cache=True, fx=None) -> FareService:
    return FareService([client], settings=settings, fx=fx, cache=ResultCache({}) if cache else None)


def base_rr() -> ResearchRequest:
    return ResearchRequest(origin_iata="DXB", dest_iata="BER", month="2027-03", target_currency="USD")


def cfg(settings, **kw):
    return settings.model_copy(update={"flight_scan_enabled": True, "flight_research_host_spacing_s": 1.0, **kw})


async def scan(settings, monkeypatch, web, req, fares=None, cache=None, fx=None, **kw):
    monkeypatch.setattr(fds, "research_flights", web.research)
    return await fds.scan_dates(base_rr(), req, web=web, settings=cfg(settings, **kw), fx=fx, cache=cache, fares=fares)


AV_PRICES = {date(2027, 3, 1): offer(380), date(2027, 3, 13): offer(420, out_stops=1, back_stops=2)}


async def test_scan_prefers_aviasales_day_prices(settings, monkeypatch):
    web, av = FixtureWeb(prices={1: (900, 1)}), FakeAviasales(AV_PRICES)
    out = await scan(settings, monkeypatch, web, adults_only(), fares=service(settings, av))
    by_day = {p.start.day: p for p in out.priced}
    assert by_day[1].price.amount == Decimal(380) and by_day[1].price.currency == "USD"
    assert by_day[13].stops == 2 and by_day[13].carriers == ("LH",) and by_day[13].end == date(2027, 3, 20)
    assert web.events.count("scan") == 3 and av.calls == ["2027-03"] and out.checked == 5  # 5 candidates - 2 by Aviasales


async def test_scan_budget_spent_falls_back_to_web(settings, monkeypatch):
    web = FixtureWeb(prices={1: (900, 1)})
    av = FakeAviasales(exc=FareUnavailable(FareSkipReason.BUDGET_SPENT))
    out = await scan(settings, monkeypatch, web, adults_only(), fares=service(settings, av))
    plain = await scan(settings, monkeypatch, FixtureWeb(prices={1: (900, 1)}), adults_only())
    assert web.scan_searches == 5 and out == plain


async def test_scan_breaker_open_and_error_fall_back(settings, monkeypatch):
    for exc in (FareUnavailable(FareSkipReason.BREAKER_OPEN), RuntimeError("boom")):
        web = FixtureWeb()
        await scan(settings, monkeypatch, web, adults_only(), fares=service(settings, FakeAviasales(exc=exc)))
        assert web.scan_searches == 5


async def test_scan_minors_do_not_use_aviasales(settings, monkeypatch):
    web, av = FixtureWeb(), FakeAviasales(AV_PRICES)
    await scan(settings, monkeypatch, web, flex_req(), fares=service(settings, av))  # the example has a 7-year-old
    assert av.calls == [] and web.scan_searches == 5


async def test_scan_without_fares_unchanged(settings, monkeypatch):
    a = await scan(settings, monkeypatch, FixtureWeb(prices={7: (300, 1)}), adults_only())
    b = await scan(settings, monkeypatch, FixtureWeb(prices={7: (300, 1)}), adults_only(), fares=None)
    assert a == b and [p.start.day for p in a.priced] == [7]


async def test_scan_one_call_per_month_and_cached(settings, monkeypatch):
    web, av = FixtureWeb(), FakeAviasales({date(2027, 3, 20): offer(300), date(2027, 4, 8): offer(310)})
    fares = service(settings, av)
    req = adults_only(**CROSS)
    out = await scan(settings, monkeypatch, web, req, fares=fares)
    assert sorted(av.calls) == ["2027-03", "2027-04"] and len(out.priced) == 2
    await scan(settings, monkeypatch, FixtureWeb(), req, fares=fares)  # same months again: served from the cache
    assert sorted(av.calls) == ["2027-03", "2027-04"]


async def test_scan_converts_and_skips_unconvertible(settings, monkeypatch):
    prices = {date(2027, 3, 1): offer(190, ccy="EUR"), date(2027, 3, 13): offer(100, ccy="XXX")}

    class Fx2(Fx):
        async def rate(self, a, b):
            return None if a == "XXX" else await super().rate(a, b)

    web = FixtureWeb(prices={13: (555, 1)})
    out = await scan(settings, monkeypatch, web, adults_only(), fares=service(settings, FakeAviasales(prices)), fx=Fx2())
    by_day = {p.start.day: p.price.amount for p in out.priced}
    assert by_day[1] == Decimal("380.00") and by_day[13] == Decimal(555)  # 13 March unconvertible: web path
    assert web.scan_searches == 4


async def test_scan_question_uses_aviasales_prices(settings, monkeypatch, orchestrator_cls):
    web, av = FixtureWeb(), FakeAviasales(AV_PRICES)
    svc, store, orch, http, llm = await env(settings, monkeypatch, web)
    svc.fares = service(settings, av)
    job = store.create(adults_only())
    try:
        await orch.run(job)
    finally:
        await http.aclose()
    assert job.status == JobStatus.AWAITING_INPUT and job.question.code == "DATES_FLIGHT"
    got = [(c.price.amount, c.price.currency, c.figure_basis) for c in job.question.choices]
    assert got == [(Decimal(380), "USD", "OBSERVED"), (Decimal(420), "USD", "OBSERVED")]
    assert web.scan_searches == 3


async def test_scan_logs_no_pii(caplog, settings, monkeypatch):
    caplog.set_level(logging.INFO)
    await scan(settings, monkeypatch, FixtureWeb(), adults_only(), fares=service(settings, FakeAviasales(AV_PRICES)))
    rec = [r for r in caplog.records if getattr(r, "event", "") == "flight_scan"][0]
    assert rec.fare_dates == 2
    std = set(logging.LogRecord("n", 0, "p", 0, "m", (), None).__dict__) | {"message", "asctime"}
    text = "\n".join(r.getMessage() + " " + " ".join(str(v) for k, v in r.__dict__.items() if k not in std)
                     for r in caplog.records if r.getMessage().startswith("flight_scan"))
    for bad in (MARKER_NAME, "380", "2027-03", "DXB", "BER", "http"):
        assert bad not in text


def test_fare_dates_key_is_allowed_in_json_logs():
    from app.logging_setup import ALLOWED_EXTRA

    assert "fare_dates" in ALLOWED_EXTRA


async def test_scan_business_cabin_does_not_use_aviasales(settings, monkeypatch):
    """I2: no Aviasales call for a non-economy plan; the scan falls back to the web."""
    web, av = FixtureWeb(), FakeAviasales(AV_PRICES)
    req = adults_only()
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={
        "flights": req.preferences.flights.model_copy(update={"cabin_class": CabinClass.BUSINESS})})})
    await scan(settings, monkeypatch, web, req, fares=service(settings, av))
    assert av.calls == [] and web.scan_searches == 5


def test_leg_stops_unknown_inbound_is_none():
    """M7: an unstated return leg is unknown, not zero stops."""
    o = offer(300, out_stops=1)
    unknown_back = dataclasses.replace(o, inbound=o.inbound.model_copy(update={"stops": None}))
    assert fds._leg_stops(unknown_back) is None
    assert fds._leg_stops(offer(300, out_stops=1, back_stops=2)) == 2


async def test_scan_unknown_stops_dropped_when_a_limit_is_set(settings, monkeypatch):
    o = offer(380)
    unknown = dataclasses.replace(o, inbound=o.inbound.model_copy(update={"stops": None}))
    req = adults_only()
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={
        "flights": req.preferences.flights.model_copy(update={"max_stops": 1})})})
    web, av = FixtureWeb(prices={1: (900, 1)}), FakeAviasales({date(2027, 3, 1): unknown})
    out = await scan(settings, monkeypatch, web, req, fares=service(settings, av))
    assert web.scan_searches == 5  # the unknown-stops fare was not used: that day went to the web
    assert all(p.price.amount != Decimal(380) for p in out.priced)
