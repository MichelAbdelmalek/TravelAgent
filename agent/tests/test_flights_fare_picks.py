"""Task 7: fare picks on the Flights section (hybrid/deterministic pipeline, both orchestrators)."""

from __future__ import annotations

import logging
from decimal import Decimal

import httpx
import pytest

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
from app.services.fare_service import FareOutcome
from app.services.link_policy import load_official_domains
from app.services.usage import UsageTracker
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
    assert withp.picks == base.picks and withp.picks_summary == base.picks_summary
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
