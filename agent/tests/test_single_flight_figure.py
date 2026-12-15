"""Final review I1: once fare picks exist the Best balance pick is the ONLY flight figure in the plan."""

from __future__ import annotations

import json
from decimal import Decimal

import httpx

from app.agents.base import AgentContext
from app.agents.flights import FlightAgent
from app.models.common import BudgetItem, Money
from app.models.request import PlanRequest
from app.models.sections import (
    FareLeg,
    FarePick,
    FarePickLabel,
    FareSearch,
    FareSource,
    FlightPicks,
    FlightSection,
    PriceBasis,
)
from app.orchestration.fallbacks import deterministic_brief, deterministic_highlights
from app.orchestration.synthesizer import flights_summary_payload
from app.services.budget import BudgetCalculator
from app.services.fare_service import FareOutcome
from app.services.link_policy import load_official_domains
from app.services.usage import UsageTracker
from app.tools.web import WebToolkit

from .conftest import load_example
from .test_budget import FakeFx, req_with
from .test_budget_fare_picks import pick, web_option
from .test_flights_agent_hybrid import DummyRuntime, option, patch_research, research_result
from .test_flights_fare_picks import FakeFares


def _best_balance_380() -> FareOutcome:
    p = FarePick(
        id="fp_1", labels=[FarePickLabel.BEST_BALANCE], source=FareSource.AVIASALES_CACHED,
        price_basis=PriceBasis.OBSERVED_UNVERIFIED, price_per_person=Money(amount=Decimal(380), currency="USD"),
        outbound=FareLeg(from_iata="BEY", to_iata="BER", stops=1, carriers=["LH"]),
    )
    return FareOutcome(
        picks=[p], search=FareSearch(asked=[FareSource.AVIASALES_CACHED], answered=[FareSource.AVIASALES_CACHED]),
        offer_refs={}, urls=[],
    )


async def _section(settings, monkeypatch) -> FlightSection:
    official = load_official_domains()
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    brief = deterministic_brief(req, official)
    patch_research(monkeypatch, research_result([option(1, 777, carriers=("MS",), stops=0), option(2, 888, stops=1)], observations=2))
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official, fares=FakeFares(_best_balance_380()))
        return (await FlightAgent(ctx).build_deterministic(req, brief)).section_model


def _no_web_price(text: str) -> None:
    assert "777" not in text and "888" not in text, text


async def test_summary_payload_highlights_and_budget_all_show_the_pick(settings, monkeypatch):
    s = await _section(settings, monkeypatch)
    # the deterministic summary leads with the pick and carries no web price
    assert s.picks_summary and "380" in s.picks_summary
    _no_web_price(s.picks_summary)
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    # LLM facts
    payload = json.dumps(flights_summary_payload(req, s), default=str)
    assert "380" in payload
    _no_web_price(payload)
    # fallback highlights
    brief = deterministic_brief(req, load_official_domains())
    hl = " | ".join(deterministic_highlights(req, brief, flights=s))
    assert "380" in hl
    _no_web_price(hl)


async def test_budget_line_and_savings_tip_follow_the_pick():
    req = req_with(amount=Decimal(100))  # far over budget, so the savings tips are built
    brief = deterministic_brief(req, load_official_domains())
    f = FlightSection(
        options=[web_option(777, "w1"), web_option(700, "w2")],
        picks=FlightPicks(cheapest_id="w2", best_value_id="w1"),
        fare_picks=[pick(FarePickLabel.BEST_BALANCE, 380)],
    )
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=f)
    ln = next(x for x in b.lines if x.category == BudgetItem.FLIGHTS)
    assert ln.amount.amount == Decimal(380) * len(req.travelers)
    assert "Best balance fare pick" in ln.description
    assert not any("cheapest flight" in t for t in b.savings_tips)
