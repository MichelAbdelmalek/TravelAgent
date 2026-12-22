import asyncio
import dataclasses
import json
import logging
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import SecretStr

from app.models.brief import CityStop, Party, ResolvedDates, TripBrief
from app.models.common import CabinClass, Money
from app.models.request import PlanRequest
from app.models.sections import FareLeg, FareSkip, FareSkipReason, FareSource, FxRate
from app.services.cache import ResultCache
from app.services.fare_service import (
    FARES_CACHE,
    FareService,
    RequestCap,
    _from_dict,
    _to_dict,
    build_fare_service,
    fare_query,
)
from app.tools.fares.base import FareOffer, FareQuery, FareUnavailable

AV, DU = FareSource.AVIASALES_CACHED, FareSource.DUFFEL_LIVE
EX = Path(__file__).parents[2] / "contracts" / "examples" / "plan-request.json"
MARKER_NAME = "Zorbaldo"


def make_req(*, exact=True, minors=False, notes=None):
    d = json.loads(EX.read_text())
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["dates"] = (
        {"mode": "EXACT", "start_date": "2027-05-12", "end_date": "2027-05-22"} if exact else d["dates"]
    )
    if not minors:
        d["travelers"] = d["travelers"][:1]
    if notes:
        d["preferences"]["notes"] = notes
    return PlanRequest.model_validate(d)


def make_brief(*, open_jaw=False, ages=(), infants=0, dest="BER", adults=1):
    stop = CityStop(city="Berlin", country="DE", check_in=date(2027, 5, 12), check_out=date(2027, 5, 22),
                    nights=10, airport_iata=dest)
    return TripBrief(
        resolved_dates=ResolvedDates(start_date=date(2027, 5, 12), end_date=date(2027, 5, 22), nights=10),
        city_plan=[stop],
        origin_iata="BEY",
        arrival_airport_iata=dest,
        departure_airport_iata="MUC" if open_jaw else dest,
        party=Party(adults=adults, children=len(ages), infants=infants, children_ages=list(ages)),
    )


def off(amount, stops, source=AV, ccy="USD", out_t="2027-05-12T08:00", ref=None):
    return FareOffer(
        source=source,
        price_per_person=Money(amount=Decimal(amount), currency=ccy),
        price_total=None,
        outbound=FareLeg(from_iata="BEY", to_iata="BER", stops=stops, depart_at_local=out_t, carriers=["LH"]),
        inbound=FareLeg(from_iata="BER", to_iata="BEY", stops=stops, depart_at_local="2027-05-22T09:00", carriers=["LH"]),
        checked_bags=None, cabin_bag=None, seen_at=None, expires_at=None,
        book_url="https://www.aviasales.com/search/X?marker=777" if source == AV else None,
        offer_ref=ref,
    )


class FakeClient:
    def __init__(self, source=AV, offers=(), exc=None, sleep=0.0):
        self.source, self.offers, self.exc, self.sleep, self.calls, self.queries = source, list(offers), exc, sleep, 0, []

    async def search(self, q: FareQuery):
        self.calls += 1
        self.queries.append(q)
        if self.sleep:
            await asyncio.sleep(self.sleep)
        if self.exc:
            raise self.exc
        return list(self.offers)


class FakeFx:
    def __init__(self, rates=None):
        self.rates = rates or {}

    async def rate(self, a, b):
        if a == b:
            return FxRate(**{"from": a}, to=b, rate=1.0, source="identity")
        r = self.rates.get((a, b))
        return None if r is None else FxRate(**{"from": a}, to=b, rate=r, source="t")


class SlowFx(FakeFx):
    async def rate(self, a, b):
        await asyncio.sleep(30)


LIVE = {"fare_sources_enabled": True, "duffel_token": SecretStr("duffel_live_x"), "duffel_env": "live"}


def svc(settings, clients, cache=True, live=True, **upd):
    s = settings.model_copy(update={**(LIVE if live else {}), **upd})
    return FareService(clients, settings=s, fx=FakeFx(), cache=ResultCache({}) if cache else None)


async def test_flexible_dates_use_brief_dates(settings):
    req, brief = make_req(exact=False), make_brief()
    q = fare_query(req, brief)
    assert isinstance(q, FareQuery)
    assert q.depart == brief.resolved_dates.start_date
    assert q.ret == brief.resolved_dates.end_date


async def test_flexible_dates_are_priced(settings):
    req, brief = make_req(exact=False), make_brief()
    c = FakeClient(offers=[off(400, 1)])
    assert await svc(settings, [c]).picks_for(req, brief) is not None
    assert c.calls >= 1


async def test_open_jaw_not_eligible(settings):
    req, brief = make_req(), make_brief(open_jaw=True)
    assert fare_query(req, brief) == (None, FareSkipReason.OPEN_JAW)
    c = FakeClient(offers=[off(400, 1)])
    assert await svc(settings, [c]).picks_for(req, brief) is None
    assert c.calls == 0


async def test_no_airport_not_eligible(settings):
    req, brief = make_req(), make_brief(dest=None)
    assert fare_query(req, brief) == (None, FareSkipReason.NO_AIRPORT)
    assert await svc(settings, [FakeClient()]).picks_for(req, brief) is None


def test_query_maps_party_cabin_currency():
    q = fare_query(make_req(), make_brief(adults=2, ages=(8,), infants=1))
    assert isinstance(q, FareQuery)
    assert (q.origin, q.dest, q.depart, q.ret) == ("BEY", "BER", date(2027, 5, 12), date(2027, 5, 22))
    assert (q.adults, q.child_ages, q.infants, q.cabin, q.currency) == (2, (8,), 1, "ECONOMY", "USD")


async def test_minors_skip_aviasales(settings):
    c = FakeClient(AV, offers=[off(400, 1)])
    out = await svc(settings, [c]).picks_for(make_req(minors=True), make_brief(ages=(8,)))
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.PARTY_HAS_MINORS)]
    assert c.calls == 0 and out.search.asked == []


async def test_flexible_with_children_still_skips_aviasales(settings):
    c = FakeClient(AV, offers=[off(400, 1)])
    req = make_req(exact=False, minors=True)
    out = await svc(settings, [c]).picks_for(req, make_brief(ages=(8,)))
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.PARTY_HAS_MINORS)]
    assert c.calls == 0


async def test_business_cabin_skips_aviasales_but_not_duffel(settings):
    """I2: Aviasales cached prices are economy; a business plan never asks it and records why."""
    req = make_req()
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={
        "flights": req.preferences.flights.model_copy(update={"cabin_class": CabinClass.BUSINESS})})})
    av, du = FakeClient(AV, offers=[off(400, 1)]), FakeClient(DU, offers=[off(900, 0, source=DU)])
    out = await svc(settings, [av, du]).picks_for(req, make_brief())
    assert av.calls == 0 and du.calls == 1
    assert FareSkip(source=AV, reason=FareSkipReason.CABIN_NOT_SUPPORTED) in out.search.skipped
    assert out.search.asked == [DU] and all(p.source == DU for p in out.picks)


async def test_economy_still_asks_aviasales(settings):
    av = FakeClient(AV, offers=[off(400, 1)])
    out = await svc(settings, [av]).picks_for(make_req(), make_brief())
    assert av.calls == 1 and out.picks and out.search.asked == [AV]


async def test_infants_skip_aviasales(settings):
    out = await svc(settings, [FakeClient(AV, offers=[off(400, 1)])]).picks_for(make_req(), make_brief(infants=1))
    assert out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.PARTY_HAS_MINORS)]


async def test_picks_built_from_offers(settings):
    out = await svc(settings, [FakeClient(offers=[off(500, 1), off(380, 2, out_t="b"), off(610, 0, out_t="c")])]).picks_for(
        make_req(), make_brief())
    assert [p.id for p in out.picks] == ["fp_1", "fp_2", "fp_3"]
    assert out.search.asked == [AV] and out.search.answered == [AV] and out.search.skipped == []
    assert out.urls == ["https://www.aviasales.com/search/X?marker=777"] * 3 and out.offer_refs == {}


async def test_one_source_fails_other_answers(settings):
    bad = FakeClient(DU, exc=RuntimeError("boom"))
    good = FakeClient(AV, offers=[off(400, 1)])
    out = await svc(settings, [bad, good]).picks_for(make_req(), make_brief())
    assert out.search.skipped == [FareSkip(source=DU, reason=FareSkipReason.ERROR)]
    assert out.search.answered == [AV] and out.search.asked == [DU, AV] and out.picks


async def test_fare_unavailable_reason_kept(settings):
    bad = FakeClient(AV, exc=FareUnavailable(FareSkipReason.BUDGET_SPENT))
    out = await svc(settings, [bad]).picks_for(make_req(), make_brief())
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.BUDGET_SPENT)]


async def test_no_offers_is_no_result(settings):
    out = await svc(settings, [FakeClient(AV, offers=[])]).picks_for(make_req(), make_brief())
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.NO_RESULT)]
    assert out.search.answered == []


async def test_unconvertible_source_is_skipped(settings):
    out = await svc(settings, [FakeClient(AV, offers=[off(400, 1, ccy="EUR")])]).picks_for(make_req(), make_brief())
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.NOT_CONVERTIBLE)]


async def test_deadline_gives_timeout_and_no_picks(settings):
    slow = FakeClient(AV, offers=[off(400, 1)], sleep=30)
    out = await svc(settings, [slow], fare_deadline_s=0.05).picks_for(make_req(), make_brief())
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.TIMEOUT)]


async def test_second_call_served_from_cache(settings, caplog):
    c = FakeClient(offers=[off(400, 1)])
    s = svc(settings, [c])
    with caplog.at_level(logging.INFO):
        first = await s.picks_for(make_req(), make_brief())
        second = await s.picks_for(make_req(), make_brief())
    assert c.calls == 1
    assert [p.model_dump() for p in first.picks] == [p.model_dump() for p in second.picks]
    recs = [r for r in caplog.records if r.getMessage() == "fare_picks"]
    assert [r.cached for r in recs] == [False, True] and recs[1].requests == 0 and recs[0].requests == 2


async def test_cache_not_used_when_ttl_zero(settings):
    c = FakeClient(offers=[off(400, 1)])
    s = svc(settings, [c], fare_cache_ttl_s=0)
    await s.picks_for(make_req(), make_brief())
    await s.picks_for(make_req(), make_brief())
    assert c.calls == 2


async def test_duffel_results_never_cached(settings):
    c = FakeClient(DU, offers=[off(400, 0, source=DU, ref="off_1")])
    s = svc(settings, [c])
    out = await s.picks_for(make_req(), make_brief())
    await s.picks_for(make_req(), make_brief())
    assert c.calls == 2 and out.offer_refs == {"fp_1": "off_1"}


async def test_cache_key_has_no_marker_or_token(settings):
    cache = ResultCache({})
    s = FareService([FakeClient(offers=[off(400, 1)])], settings=settings.model_copy(update={
        "travelpayouts_token": SecretStr("tp-tok-123"), "travelpayouts_marker": "777"}), fx=FakeFx(), cache=cache)
    await s.picks_for(make_req(), make_brief())
    keys = list(cache._caches[FARES_CACHE].keys())
    assert keys and all("tp-tok-123" not in k and "777" not in k for k in keys)
    stored = " ".join(v.model_dump_json() for v in cache._caches[FARES_CACHE].values())
    assert "tp-tok-123" not in stored and "marker=777" in stored  # book url is kept, token never


async def test_cancellation_propagates(settings):
    c = FakeClient(AV, exc=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await svc(settings, [c, FakeClient(DU, offers=[off(400, 1, source=DU)])]).picks_for(make_req(), make_brief())


async def test_no_pii_in_logs(settings, caplog):
    c = FakeClient(offers=[off(412, 1)], exc=None)
    req = make_req(notes=MARKER_NAME)
    with caplog.at_level(logging.DEBUG):
        await svc(settings, [c]).picks_for(req, make_brief())
        await svc(settings, [FakeClient(AV, exc=RuntimeError("BEY BER 412"))]).picks_for(req, make_brief())
    allowed = {"event", "source", "status", "reason", "items_kept", "items_dropped", "seconds", "requests", "cached"}
    recs = [r for r in caplog.records if r.name.startswith("app.services.fare")]
    assert recs
    std = set(logging.LogRecord("n", 1, "p", 1, "m", None, None).__dict__) | {"message", "asctime", "taskName"}
    text = ""
    for r in recs:
        extra = {k: v for k, v in r.__dict__.items() if k not in std}
        assert set(extra) <= allowed
        text += r.getMessage() + " " + " ".join(f"{k}={v}" for k, v in extra.items() if k not in ("seconds", "items_kept", "items_dropped", "requests")) + " "
    for bad in (MARKER_NAME, "BEY", "BER", "412", "tp-tok", "2027", "http", "off_"):
        assert bad not in text


async def test_deadline_bounds_fx_conversion_too(settings):
    s = FareService(
        [FakeClient(AV, offers=[off(400, 1, ccy="EUR")])],
        settings=settings.model_copy(update={"fare_deadline_s": 0.2}),
        fx=SlowFx(),
        cache=None,
    )
    t0 = asyncio.get_running_loop().time()
    out = await s.picks_for(make_req(), make_brief())
    assert asyncio.get_running_loop().time() - t0 < 2
    assert out.picks == [] and out.search.skipped == [FareSkip(source=AV, reason=FareSkipReason.TIMEOUT)]


async def test_day_prices_cap_enforced(settings):
    class DP(FakeClient):
        async def day_prices(self, *a):
            self.calls += 1
            return {}

    c = DP()
    s = svc(settings, [c])
    cap = RequestCap(2)
    for _ in range(2):
        await s.day_prices("BEY", "BER", "2027-05", 10, "USD", cap)
    res = await s.day_prices("BEY", "BER", "2027-05", 10, "USD", cap)
    assert res.prices == {} and res.reason == FareSkipReason.BUDGET_SPENT and c.calls == 2


async def test_day_prices_no_client_returns_reason(settings):
    res = await svc(settings, [FakeClient()]).day_prices("BEY", "BER", "2027-05", 10, "USD", RequestCap(1))
    assert res.prices == {} and res.reason == FareSkipReason.NOT_CONFIGURED


async def test_day_prices_timeout_and_error_return_reason(settings):
    class Slow(FakeClient):
        async def day_prices(self, *a):
            await asyncio.sleep(30)

    class Boom(FakeClient):
        async def day_prices(self, *a):
            raise RuntimeError("x")

    class Unavail(FakeClient):
        async def day_prices(self, *a):
            raise FareUnavailable(FareSkipReason.BREAKER_OPEN)

    r = await svc(settings, [Slow()], fare_deadline_s=0.05).day_prices("A", "B", "2027-05", 10, "USD", RequestCap(1))
    assert r.prices == {} and r.reason == FareSkipReason.TIMEOUT
    r = await svc(settings, [Boom()]).day_prices("A", "B", "2027-05", 10, "USD", RequestCap(1))
    assert r.prices == {} and r.reason == FareSkipReason.ERROR
    r = await svc(settings, [Unavail()]).day_prices("A", "B", "2027-05", 10, "USD", RequestCap(1))
    assert r.reason == FareSkipReason.BREAKER_OPEN


async def test_day_prices_success_has_no_reason(settings):
    class DP(FakeClient):
        async def day_prices(self, *a):
            return {date(2027, 5, 1): off(100, 0)}

    r = await svc(settings, [DP()]).day_prices("A", "B", "2027-05", 10, "USD", RequestCap(1))
    assert r.reason is None and list(r.prices) == [date(2027, 5, 1)]


def test_build_service_none_when_flag_off(settings):
    assert build_fare_service(None, settings, None, None) is None
    on = settings.model_copy(update={"fare_sources_enabled": True})  # no token: still nothing enabled
    assert build_fare_service(None, on, None, None) is None


def test_build_service_wires_aviasales(settings):
    on = settings.model_copy(update={"fare_sources_enabled": True, "travelpayouts_token": SecretStr("t"),
                                     "travelpayouts_marker": "m"})
    cache = ResultCache({})
    s = build_fare_service(None, on, None, cache)
    assert isinstance(s, FareService) and FARES_CACHE in cache._caches


# -- Duffel in the picks (Task 16) --------------------------------------------------------------------------------
def duo(amount, source, *, ref=None, out_t="2027-05-12T08:35", in_t="2027-05-22T18:10"):
    o = off(amount, 0, source=source, out_t=out_t, ref=ref)
    inb = o.inbound.model_copy(update={"depart_at_local": in_t, "carriers": ["TK"]})
    return FareOffer(**{**o.__dict__, "outbound": o.outbound.model_copy(update={"carriers": ["TK"]}), "inbound": inb})


async def test_duffel_and_aviasales_same_flight_merged(settings):
    d = duo(430, DU, ref="off_0000AbCdEf")
    a = duo(412, AV)
    out = await svc(settings, [FakeClient(AV, offers=[a]), FakeClient(DU, offers=[d])]).picks_for(make_req(), make_brief())
    assert len(out.picks) == 1
    assert out.picks[0].source == DU and out.picks[0].price_per_person.amount == 430


async def test_offer_ref_follows_the_pick_not_a_rematch(settings):
    """M3: two Duffel offers with the same outbound and price but a different return keep their own ids."""
    a = off(400, 0, source=DU, ref="off_A")
    a = FareOffer(**{**a.__dict__, "inbound": a.inbound.model_copy(update={"stops": 1})})
    b = off(400, 0, source=DU, ref="off_B")
    b = FareOffer(**{**b.__dict__, "inbound": b.inbound.model_copy(update={"depart_at_local": "2027-05-22T19:00"})})
    out = await svc(settings, [FakeClient(DU, offers=[a, b])]).picks_for(make_req(), make_brief())
    assert [p.id for p in out.picks] == ["fp_1", "fp_2"]
    assert out.offer_refs == {"fp_1": "off_A", "fp_2": "off_B"}


async def test_duffel_not_live_skipped(settings):
    du = FakeClient(DU, offers=[duo(430, DU, ref="off_0000AbCdEf")])
    out = await svc(settings, [du, FakeClient(AV, offers=[duo(412, AV)])], live=False,
                    fare_sources_enabled=True, duffel_token=SecretStr("duffel_test_x")).picks_for(make_req(), make_brief())
    assert FareSkip(source=DU, reason=FareSkipReason.NOT_LIVE) in out.search.skipped
    assert du.calls == 0 and out.search.answered == [AV] and out.picks


async def test_duffel_picks_get_offer_refs_not_links(settings):
    out = await svc(settings, [FakeClient(DU, offers=[duo(430, DU, ref="off_0000AbCdEf")])]).picks_for(make_req(), make_brief())
    assert out.offer_refs == {"fp_1": "off_0000AbCdEf"}
    assert out.picks[0].book_link is None and out.urls == []
    assert "off_0000AbCdEf" not in out.picks[0].model_dump_json() + out.search.model_dump_json()


async def test_book_via_agent_follows_links_flag(settings):
    c = lambda: FakeClient(DU, offers=[duo(430, DU, ref="off_0000AbCdEf")])  # noqa: E731
    off_ = await svc(settings, [c()], duffel_links_enabled=False).picks_for(make_req(), make_brief())
    on = await svc(settings, [c()], duffel_links_enabled=True).picks_for(make_req(), make_brief())
    assert off_.picks[0].book_via_agent is False and on.picks[0].book_via_agent is True


async def test_duffel_child_party_allowed(settings):
    av = FakeClient(AV, offers=[duo(412, AV)])
    du = FakeClient(DU, offers=[duo(430, DU, ref="off_0000AbCdEf")])
    out = await svc(settings, [av, du]).picks_for(make_req(minors=True), make_brief(ages=(8,)))
    assert FareSkip(source=AV, reason=FareSkipReason.PARTY_HAS_MINORS) in out.search.skipped
    assert out.search.answered == [DU] and av.calls == 0 and du.calls == 1


async def test_duffel_results_not_cached(settings):
    du = FakeClient(DU, offers=[duo(430, DU, ref="off_0000AbCdEf")])
    s = svc(settings, [du])
    await s.picks_for(make_req(), make_brief())
    await s.picks_for(make_req(), make_brief())
    assert du.calls == 2


def test_build_service_wires_duffel(settings):
    on = settings.model_copy(update={"fare_sources_enabled": True, "duffel_token": SecretStr("duffel_test_x")})
    s = build_fare_service(None, on, None, None)
    assert isinstance(s, FareService) and [c.source for c in s._clients] == [DU]


# ---- nearby dates (contract 1.20): only the hub caller opts in -------------------------------------------------
def off_nearby(amount, differ=True):
    return dataclasses.replace(off(amount, 0), dates_differ=differ)


async def test_main_pair_never_gets_nearby(settings):
    c = FakeClient(offers=[off(400, 1)])
    s = svc(settings, [c], cache=False)
    await s.picks_for(make_req(), make_brief())
    await s.picks_for(make_req(), make_brief(), nearby=True)
    assert c.queries[0].nearby_depart_days is None and c.queries[0].nearby_length_days is None
    assert (c.queries[1].nearby_depart_days, c.queries[1].nearby_length_days) == (7, 3)


async def test_nearby_ids_from_offers(settings):
    out = await svc(settings, [FakeClient(offers=[off_nearby(300)])]).picks_for(make_req(), make_brief(), nearby=True)
    assert out.nearby_ids == frozenset({out.picks[0].id})
    out = await svc(settings, [FakeClient(offers=[off_nearby(300, differ=False)])]).picks_for(
        make_req(), make_brief(), nearby=True)
    assert out.nearby_ids == frozenset()


async def test_cache_key_differs_with_window(settings):
    c = FakeClient(offers=[off_nearby(300)])
    s = svc(settings, [c])
    await s.picks_for(make_req(), make_brief(), nearby=True)
    main = await s.picks_for(make_req(), make_brief())
    assert c.calls == 2 and main.nearby_ids == frozenset({main.picks[0].id})  # fake ignores the window; the call was made


async def test_cached_nearby_offer_keeps_flag(settings):
    c = FakeClient(offers=[off_nearby(300)])
    s = svc(settings, [c])
    await s.picks_for(make_req(), make_brief(), nearby=True)
    second = await s.picks_for(make_req(), make_brief(), nearby=True)
    assert c.calls == 1 and second.nearby_ids == frozenset({second.picks[0].id})


def test_cached_dict_without_dates_differ_loads_false():
    d = _to_dict(off(400, 1))
    d.pop("dates_differ")
    assert _from_dict(d).dates_differ is False
    assert _from_dict(_to_dict(off_nearby(300))).dates_differ is True


async def test_log_counts_three_requests_for_month_fallback(settings, caplog):
    for client in (FakeClient(offers=[off_nearby(300)]), FakeClient()):
        with caplog.at_level(logging.INFO):
            caplog.clear()
            await svc(settings, [client], cache=False).picks_for(make_req(), make_brief(), nearby=True)
        rec = [r for r in caplog.records if r.getMessage() == "fare_picks"][0]
        assert rec.requests == 3
    caplog.clear()
    with caplog.at_level(logging.INFO):
        await svc(settings, [FakeClient(offers=[off(400, 1)])], cache=False).picks_for(
            make_req(), make_brief(), nearby=True)
    assert [r for r in caplog.records if r.getMessage() == "fare_picks"][0].requests == 2


async def test_exact_fares_win_over_cheaper_nearby_from_another_source(settings):
    exact = duo(430, DU, ref="off_0000AbCdEf")
    near = dataclasses.replace(duo(250, AV, out_t="2027-05-15T07:00", in_t="2027-05-25T18:10"), dates_differ=True)
    out = await svc(settings, [FakeClient(AV, offers=[near]), FakeClient(DU, offers=[exact])]).picks_for(
        make_req(), make_brief(), nearby=True)
    assert out.picks and all(p.source == DU for p in out.picks)
    assert out.nearby_ids == frozenset()


async def test_only_nearby_offers_are_kept_and_marked(settings):
    near = dataclasses.replace(duo(250, AV, out_t="2027-05-15T07:00", in_t="2027-05-25T18:10"), dates_differ=True)
    out = await svc(settings, [FakeClient(AV, offers=[near]), FakeClient(DU)]).picks_for(
        make_req(), make_brief(), nearby=True)
    assert out.picks and out.nearby_ids == frozenset(p.id for p in out.picks)
