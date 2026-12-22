"""Task 7: fare picks on the Flights section (hybrid/deterministic pipeline, both orchestrators)."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from app.agents.base import AgentContext
from app.agents.flights import FlightAgent
from app.models.common import Link, LinkKind, Money
from app.models.request import PlanRequest
from app.models.sections import (
    FareLeg,
    FarePick,
    FarePickLabel,
    FareSearch,
    FareSource,
    FlightSection,
    PriceBasis,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services import netguard
from app.services.fare_service import FareOutcome, build_fare_service
from app.services.link_policy import load_official_domains
from app.services.usage import UsageTracker
from app.tools.fares import base as fares_base
from app.tools.web import WebToolkit

from .conftest import load_example, orchestrator_class
from .test_flights_agent_hybrid import DummyRuntime, option, patch_research, research_result
from .test_orchestrator_hybrid import FakeLLM, make_env

BOOK = "https://www.aviasales.com/search/BEY1205BER1905?marker=777"


def pick(i: int, url: str | None = BOOK, labels=(FarePickLabel.CHEAPEST,)) -> FarePick:
    return FarePick(
        id=f"fp_{i}",
        labels=list(labels),
        source=FareSource.AVIASALES_CACHED,
        price_basis=PriceBasis.OBSERVED_UNVERIFIED,
        price_per_person=Money(amount=Decimal(300 + i), currency="USD"),
        outbound=FareLeg(from_iata="BEY", to_iata="BER", stops=0),
        inbound=FareLeg(from_iata="BER", to_iata="BEY", stops=0),
        book_link=Link(url=url, label="Book", kind=LinkKind.BOOKING) if url else None,
    )


def three_picks(url: str | None = BOOK) -> FareOutcome:
    picks = [pick(1, url, (FarePickLabel.BEST_BALANCE,)), pick(2, url), pick(3, url, (FarePickLabel.NON_STOP,))]
    return FareOutcome(
        picks=picks,
        search=FareSearch(asked=[FareSource.AVIASALES_CACHED], answered=[FareSource.AVIASALES_CACHED]),
        offer_refs={"fp_1": "off_123"},
        urls=[url] if url else [],
    )


class FakeFares:
    def __init__(self, outcome: FareOutcome | None = None, exc: Exception | None = None) -> None:
        self.outcome, self.exc, self.calls = outcome, exc, 0

    async def picks_for(self, req, brief):
        self.calls += 1
        if self.exc:
            raise self.exc
        return self.outcome


async def build(settings, monkeypatch, fares, extra_option_urls=()):
    official = load_official_domains()
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    brief = deterministic_brief(req, official)
    patch_research(monkeypatch, research_result([option(1, 300, stops=1, dur=700), option(2, 500, stops=0)], observations=2))
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official, fares=fares)
        return await FlightAgent(ctx).build_deterministic(req, brief)


async def test_picks_added_above_unchanged_options(settings, monkeypatch):
    base = (await build(settings, monkeypatch, None)).section_model
    res = await build(settings, monkeypatch, FakeFares(three_picks()))
    withp = res.section_model
    assert len(withp.fare_picks) == 3 and withp.fare_search is not None
    assert [o.model_dump() for o in withp.options] == [o.model_dump() for o in base.options]
    assert withp.picks == base.picks
    # I1: the Best balance pick leads the summary; the web sentences stay, without a second price
    assert withp.picks_summary.startswith("Best balance fare pick:") and "around 301 USD" in withp.picks_summary
    assert "300 USD" not in withp.picks_summary
    assert res.fare_offer_refs == {"fp_1": "off_123"}


async def test_no_fare_service_section_identical(settings, monkeypatch):
    a = (await build(settings, monkeypatch, None)).section_model
    b = (await build(settings, monkeypatch, FakeFares(None))).section_model
    assert a.model_dump(exclude={"research"}) == b.model_dump(exclude={"research"})
    assert a.fare_picks == [] and a.fare_search is None


async def test_book_link_survives_provenance(settings, monkeypatch):
    s = (await build(settings, monkeypatch, FakeFares(three_picks()))).section_model
    link = s.fare_picks[0].book_link
    assert link is not None and link.url.startswith("https://www.aviasales.com/") and link.kind == LinkKind.BOOKING


async def test_offsite_book_url_dropped(settings, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    s = (await build(settings, monkeypatch, FakeFares(three_picks("https://evil.example/x")))).section_model
    assert len(s.fare_picks) == 3 and all(p.book_link is None for p in s.fare_picks)
    assert any(r.getMessage() == "link_dropped" for r in caplog.records)


async def test_fares_exception_keeps_today(settings, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    base = (await build(settings, monkeypatch, None)).section_model
    res = await build(settings, monkeypatch, FakeFares(exc=RuntimeError("boom")))
    s = res.section_model
    assert s.fare_picks == [] and s.fare_search is None
    assert s.model_dump(exclude={"research"}) == base.model_dump(exclude={"research"})
    assert res.fare_offer_refs == {}
    rec = [r for r in caplog.records if r.getMessage() == "fare_picks_failed"]
    assert rec and "boom" not in str(rec[0].__dict__)


@pytest.mark.parametrize("orch", ["classic", "graph"])
async def test_both_orchestrators_carry_picks(settings, monkeypatch, orch):
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    svc, store, _o, http = await make_env(settings, monkeypatch, FakeLLM())
    svc.fares = FakeFares(three_picks())
    orchestrator = orchestrator_class(orch)(svc)
    job = store.create(req)
    try:
        await orchestrator.run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    fl_sec = job.result.flights
    assert isinstance(fl_sec, FlightSection) and len(fl_sec.fare_picks) == 3
    assert job.fare_offers == {"fp_1": "off_123"}
    assert "off_123" not in job.result.model_dump_json()


# ---- Task 11: end to end with the real AviasalesClient and FareService, HTTP mocked ----

FIX = Path(__file__).parent / "fixtures" / "fares"
PUBLIC_IP = "93.184.216.34"
PATH = "/aviasales/v3/prices_for_dates"
JSON_H = {"content-type": "application/json"}


@pytest.fixture
def stub_dns(monkeypatch):
    async def fake(host):
        return [PUBLIC_IP]

    monkeypatch.setattr(netguard, "resolve_host", fake)
    monkeypatch.setattr(fares_base, "_SHARED", None)  # fresh process-wide gate per test


def e2e_req() -> PlanRequest:
    d = load_example("plan-request.json")
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["destination"] = {"country": "DE", "cities": ["Berlin"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-05-12", "end_date": "2027-05-22"}
    adult = dict(d["travelers"][0])
    d["travelers"] = [adult, {**adult, "ref": "t2"}]
    return PlanRequest.model_validate(d)


async def e2e_section(settings, monkeypatch, http, *, token: bool, flag: bool = True):
    official = load_official_domains()
    s = settings.model_copy(update={
        "fare_sources_enabled": flag,
        "travelpayouts_token": SecretStr("tp-tok-123") if token else None,
        "travelpayouts_marker": "777" if token else None,
    })
    req = e2e_req()
    brief = deterministic_brief(req, official)
    patch_research(monkeypatch, research_result([option(1, 300, stops=1, dur=700), option(2, 500, stops=0)], observations=2))
    fares = build_fare_service(http, s, None, None)
    web = WebToolkit(s, http, UsageTracker(10**9), official)
    ctx = AgentContext(settings=s, runtime=DummyRuntime(), web=web, official=official, fares=fares)
    return (await FlightAgent(ctx).build_deterministic(req, brief)).section_model


def fx(name: str) -> dict:
    return json.loads((FIX / name).read_text())


@respx.mock
async def test_e2e_aviasales_fixture_bey_ber(settings, monkeypatch, stub_dns):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH)
    route.side_effect = [
        httpx.Response(200, json=fx("aviasales_bey_ber_any.json"), headers=JSON_H),
        httpx.Response(200, json=fx("aviasales_bey_ber_direct.json"), headers=JSON_H),
    ]
    async with httpx.AsyncClient() as http:
        s = await e2e_section(settings, monkeypatch, http, token=True)
    assert route.call_count == 2
    assert [p.labels[0] for p in s.fare_picks] == [
        FarePickLabel.BEST_BALANCE, FarePickLabel.CHEAPEST, FarePickLabel.NON_STOP,
    ]
    assert s.fare_search is not None and s.fare_search.answered == [FareSource.AVIASALES_CACHED]
    for p in s.fare_picks:
        assert p.book_link is not None and p.book_link.url.startswith("https://www.aviasales.com/")
        assert "marker=777" in p.book_link.url and "tp-tok-123" not in p.book_link.url


async def test_e2e_tokens_removed_tab_unchanged(settings, monkeypatch, stub_dns):
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=False) as m:
            route = m.route()
            on = await e2e_section(settings, monkeypatch, http, token=False, flag=True)
            assert route.call_count == 0
        off = await e2e_section(settings, monkeypatch, http, token=False, flag=False)
    assert on.fare_picks == [] and on.fare_search is None
    assert on.model_dump(exclude={"research"}) == off.model_dump(exclude={"research"})


@respx.mock
async def test_e2e_provider_down_tab_unchanged(settings, monkeypatch, stub_dns):
    route = respx.route(method="GET", host=PUBLIC_IP, path=PATH).respond(503, json={}, headers=JSON_H)
    async with httpx.AsyncClient() as http:
        down = await e2e_section(settings, monkeypatch, http, token=True)
        base = await e2e_section(settings, monkeypatch, http, token=False, flag=False)
    assert route.call_count >= 1
    assert down.fare_picks == []
    assert down.fare_search is None  # picks-only gate (5ac36f3): an outage leaves no trace on the section
    assert [o.model_dump() for o in down.options] == [o.model_dump() for o in base.options]
    assert down.picks == base.picks and down.picks_summary == base.picks_summary


# ---- flexible-dates basis notice -------------------------------------------------------------------------------------

def test_flex_text_pins_wording():
    from datetime import date

    from app.agents.flights import flex_basis_text

    assert flex_basis_text(date(2027, 6, 1), date(2027, 6, 8)) == (
        "Fares are for 1 Jun 2027 to 8 Jun 2027, the dates this plan uses. "
        "Other dates in your flexible window may cost less.")


def _flex_dates(mode: str, window_start: str = "2099-06-01"):
    from app.models.request import Dates

    if mode == "EXACT":
        return Dates.model_validate({"mode": "EXACT", "start_date": "2099-06-01", "end_date": "2099-06-08"})
    return Dates.model_validate({"mode": "FLEXIBLE", "window_start": window_start, "window_end": "2099-06-20", "length_days": 7})


async def _run_dates(settings, monkeypatch, fares, mode, window_start="2099-06-01", **flags):
    from tests.test_flight_choices_agent import _req

    req = _req()
    req = req.model_copy(update={"dates": _flex_dates(mode, window_start)})
    settings = settings.model_copy(update=flags)
    official = load_official_domains()
    brief = deterministic_brief(req, official)
    patch_research(monkeypatch, research_result([option(1, 300, stops=1, dur=700)], observations=1))
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official, fares=fares)
        return req, brief, await FlightAgent(ctx).build_deterministic(req, brief)


def _flex_warnings(res):
    return [w for w in res.warnings if w.code == "FLIGHT_FARES_FLEX_BASIS"]


async def test_flex_basis_notice_added_for_flexible_with_fares(settings, monkeypatch):
    from app.agents.flights import flex_basis_text
    from app.models.common import Severity

    req, brief, res = await _run_dates(settings, monkeypatch, FakeFares(three_picks()), "FLEXIBLE")
    ws = _flex_warnings(res)
    assert len(ws) == 1 and ws[0].severity == Severity.INFO
    rd = brief.resolved_dates
    assert ws[0].message == flex_basis_text(rd.start_date, rd.end_date)


async def test_flex_basis_notice_after_window_start_moved(settings, monkeypatch):
    # DATES_START answers move window_start later while the request stays FLEXIBLE
    req, brief, res = await _run_dates(settings, monkeypatch, FakeFares(three_picks()), "FLEXIBLE", window_start="2099-06-10")
    ws = _flex_warnings(res)
    rd = brief.resolved_dates
    assert len(ws) == 1
    assert f"{rd.start_date.day} {rd.start_date:%b %Y}" in ws[0].message
    assert f"{rd.end_date.day} {rd.end_date:%b %Y}" in ws[0].message
    assert "start of your" not in ws[0].message


async def test_no_flex_basis_notice_when_all_choices_are_nearby(settings, monkeypatch):
    from tests.test_flight_choices_agent import NearbyHubs

    class NoMain(NearbyHubs):
        async def picks_for(self, req, brief, **kw):
            out = await super().picks_for(req, brief, **kw)
            return None if len(self.arrivals) == 1 else out

    _, _, res = await _run_dates(settings, monkeypatch, NoMain(), "FLEXIBLE", flight_hubs_enabled=True)
    s = res.section_model
    assert s.fare_picks == [] and s.flight_choices and all(c.dates_differ for c in s.flight_choices)
    assert _flex_warnings(res) == []


async def test_flex_basis_notice_added_for_hub_choices(settings, monkeypatch):
    from tests.test_flight_choices_agent import HubFares

    class NoMain(HubFares):
        async def picks_for(self, req, brief, **kw):
            out = await super().picks_for(req, brief)
            if len(self.arrivals) == 1:
                return None
            return out

    _, _, res = await _run_dates(settings, monkeypatch, NoMain(), "FLEXIBLE", flight_hubs_enabled=True)
    assert res.section_model.fare_picks == [] and res.section_model.flight_choices
    assert len(_flex_warnings(res)) == 1


async def test_no_flex_basis_notice_for_exact_dates(settings, monkeypatch):
    _, _, res = await _run_dates(settings, monkeypatch, FakeFares(three_picks()), "EXACT")
    assert res.section_model.fare_picks and _flex_warnings(res) == []


async def test_no_flex_basis_notice_when_no_fare_found(settings, monkeypatch):
    _, _, res = await _run_dates(settings, monkeypatch, FakeFares(None), "FLEXIBLE")
    assert res.section_model.fare_picks == [] and _flex_warnings(res) == []
