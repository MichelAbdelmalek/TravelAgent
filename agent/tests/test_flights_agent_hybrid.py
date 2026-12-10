"""T13: FlightAgent.build_deterministic and the agentic finalize (research mocked, no network)."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal

import httpx
import pytest

from app.agents import flights as fl
from app.agents.base import AgentContext
from app.agents.flights import FlightAgent
from app.agents.trace import RunTrace
from app.models.common import DataSource, Money, Trust
from app.models.request import PlanRequest
from app.models.sections import (
    FlightOption,
    FlightResearch,
    FlightSection,
    OfferKind,
    PriceObservation,
    PriceScope,
    RouteFacts,
    StopsBasis,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.link_policy import load_official_domains, make_source, process_links
from app.services.usage import UsageTracker
from app.tools.flight_research import FlightResearchResult
from app.tools.web import WebToolkit

from .conftest import load_example

NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)


def usd(x) -> Money:
    return Money(amount=Decimal(str(x)), currency="USD")


def option(i: int, price, carriers=("EK",), stops=0, **kw) -> FlightOption:
    return FlightOption(
        id=f"r{i}", price=usd(price) if price is not None else None, carriers=list(carriers), stops=stops,
        stops_basis=StopsBasis.STATED if stops is not None else StopsBasis.UNKNOWN, duration_is_estimated=False,
        total_duration_minutes=kw.pop("dur", 420), **kw,
    )


def research_result(options, observations=0, urls=()) -> FlightResearchResult:
    return FlightResearchResult(
        options=options,
        research=FlightResearch(searches_run=4, pages_checked=2, observations=observations, generated_at=NOW),
        route_facts=RouteFacts(distance_km=5240, nonstop_estimate_minutes=450, nonstop_carriers=["EK", "AF"]),
        urls=list(urls),
    )


class DummyRuntime:
    async def run(self, **kw):  # pragma: no cover - never used on the deterministic path
        raise AssertionError("LLM must not be called")


@pytest.fixture
async def env(settings):
    official = load_official_domains()
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    brief = deterministic_brief(req, official)
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official)
        yield ctx, req, brief


def patch_research(monkeypatch, result, captured=None):
    async def fake(rr, **kw):
        if captured is not None:
            captured.append((rr, kw))
        return result

    monkeypatch.setattr(fl, "research_flights", fake)


async def test_picks_scores_and_labels_computed(env, monkeypatch):
    ctx, req, brief = env
    patch_research(monkeypatch, research_result([option(1, 300, stops=1, dur=700), option(2, 500, stops=0, dur=420), option(3, None, carriers=("QR",))], observations=2))
    res = await FlightAgent(ctx).build_deterministic(req, brief)
    s = res.section_model
    assert isinstance(s, FlightSection)
    assert s.picks.cheapest_id == "r1"
    assert s.picks.best_value_id in {"r1", "r2"}
    assert s.picks.most_comfortable_id is not None
    assert all(o.value_score is not None for o in s.options if o.price)
    assert s.options[0].labels and s.scoring.version
    assert s.data_source == DataSource.WEB_SEARCH
    assert s.route_facts.distance_km == 5240 and s.research.searches_run == 4
    assert all(o.price_is_indicative for o in s.options)
    assert "not live quotes" in s.research.note and any("unverified" in t.lower() for t in s.tips)
    assert len(s.search_links) >= 7  # all engines


async def test_no_data_path(env, monkeypatch):
    ctx, req, brief = env
    patch_research(monkeypatch, research_result([]))
    s = (await FlightAgent(ctx).build_deterministic(req, brief)).section_model
    assert s.options == []
    assert s.picks.cheapest_id is None and s.picks.best_value_id is None and s.picks.most_comfortable_id is None
    assert "No flight prices or schedules" in s.research.note
    assert s.search_links and s.tips and "No flight prices" in s.tips[0]


async def test_research_crash_is_no_data(env, monkeypatch):
    ctx, req, brief = env

    async def boom(rr, **kw):
        raise RuntimeError("x")

    monkeypatch.setattr(fl, "research_flights", boom)
    s = (await FlightAgent(ctx).build_deterministic(req, brief)).section_model
    assert s.options == [] and s.search_links and "No flight prices" in s.research.note
    assert s.data_source == DataSource.DEEP_LINKS_ONLY


async def test_options_capped_at_8(env, monkeypatch):
    ctx, req, brief = env
    patch_research(monkeypatch, research_result([option(i, 300 + i * 10) for i in range(1, 12)], observations=3))
    s = (await FlightAgent(ctx).build_deterministic(req, brief)).section_model
    assert len(s.options) == 8
    # agentic finalize also caps at 8 (was 5)
    draft = FlightSection(options=[option(i, None) for i in range(1, 12)])
    out = FlightAgent(ctx).finalize(draft, RunTrace(), req, brief)
    assert len(out.options) == 8


async def test_request_is_pii_free(env, monkeypatch):
    ctx, req, brief = env
    cap: list = []
    patch_research(monkeypatch, research_result([]), cap)
    await FlightAgent(ctx).build_deterministic(req, brief)
    rr, _ = cap[0]
    fields = {f.name for f in dataclasses.fields(rr)}
    assert fields == {"origin_iata", "dest_iata", "month", "cabin", "return_origin_iata", "round_trip", "target_currency", "alt_dest_iata", "depart_date", "return_date"}
    assert len(rr.origin_iata) == 3 and len(rr.dest_iata) == 3 and len(rr.month) == 7
    blob = repr(rr).lower()
    for t in req.travelers:
        assert t.ref not in blob or len(t.ref) < 3
    for field in ("first_name", "last_name", "name", "birth"):
        assert field not in blob


async def test_airline_links_commercial_and_registered(env, monkeypatch):
    ctx, req, brief = env
    patch_research(monkeypatch, research_result([option(1, 400, carriers=("EK",)), option(2, 450, carriers=("QR", "XX"))], observations=2))
    res = await FlightAgent(ctx).build_deterministic(req, brief)
    s = res.section_model
    assert {ln.domain for ln in s.airline_links} >= {"emirates.com", "qatarairways.com"}
    assert all(ln.trust == Trust.COMMERCIAL for ln in s.airline_links)
    for ln in [*s.airline_links, *s.search_links]:
        assert ln.url in res.trace.seen_urls
    # a second provenance pass over the finished section removes nothing
    before = len(s.airline_links), len(s.search_links)
    process_links(s, res.trace.seen_urls, ctx.official)
    assert (len(s.airline_links), len(s.search_links)) == before


async def test_observation_urls_survive_provenance(env, monkeypatch):
    ctx, req, brief = env
    src = make_source("https://www.emirates.com/fares", "Emirates fares")
    ob = PriceObservation(amount=usd(420), source=src)
    o1 = option(1, 420, price_observations=[ob])
    patch_research(monkeypatch, research_result([o1], observations=1))
    res = await FlightAgent(ctx).build_deterministic(req, brief)
    assert res.section_model.options[0].price_observations[0].source.url == src.url


async def test_airline_links_fall_back_to_route_carriers(env, monkeypatch):
    ctx, req, brief = env
    patch_research(monkeypatch, research_result([]))
    s = (await FlightAgent(ctx).build_deterministic(req, brief)).section_model
    assert {ln.domain for ln in s.airline_links} >= {"emirates.com", "airfrance.com"}


async def test_agentic_finalize_scores_and_guards_prices(env):
    ctx, req, brief = env
    agent = FlightAgent(ctx)
    tools = {t.name: t for t in agent.tools(req, brief)}
    assert "research_flight_prices" in tools
    schema = tools["research_flight_prices"].to_openai()["function"]["parameters"]
    assert set(schema["properties"]) <= {"origin_iata", "dest_iata"}  # no personal fields

    draft = FlightSection(options=[option(1, 400, price_scope=PriceScope.PER_PERSON), option(2, 9999, carriers=("QR",), price_scope=PriceScope.PER_PERSON), option(3, None, carriers=("AF",))])
    agent._research_holder.append(research_result([], observations=1))
    agent._research_holder[0].observations = [PriceObservation(amount=usd(400), amount_converted=usd(400), source=make_source("https://www.emirates.com/x", "t"))]
    out = agent.finalize(draft, RunTrace(), req, brief)
    prices = {o.id: o.price for o in out.options}
    assert prices["r1"] is not None  # plausible price kept
    invented = [o for o in out.options if o.carriers == ["QR"]][0]
    assert invented.price is None  # 9999 not backed by research
    assert out.picks is not None and out.scoring is not None
    assert all(o.comfort_score is not None for o in out.options)
    assert out.research.generated_at == NOW


async def test_agentic_finalize_without_research_drops_prices_but_scores(env):
    ctx, req, brief = env
    draft = FlightSection(options=[option(1, 400), option(2, 450)])
    out = FlightAgent(ctx).finalize(draft, RunTrace(), req, brief)
    assert all(o.price is None for o in out.options)
    assert out.picks is not None and out.picks.most_comfortable_id is not None
    assert out.data_source == DataSource.DEEP_LINKS_ONLY


async def test_agentic_amadeus_prices_kept(env):
    ctx, req, brief = env
    trace = RunTrace()
    trace.tool_counts["amadeus_flight_offers"] = 1
    out = FlightAgent(ctx).finalize(FlightSection(options=[option(1, 400)]), trace, req, brief)
    assert out.options[0].price is not None and out.data_source == DataSource.AMADEUS



# ------------------------------------------------------------------ A16 (cycle 10)


def _rethymno_brief(brief):
    first = brief.city_plan[0]
    first.city, first.country, first.airport_iata = "Rethymno", "GR", None
    return brief


async def test_rethymno_compares_chq_and_her(env, monkeypatch):
    """T9: the stay city has no airport of its own, so the request carries one further airport and the ranked rows
    come back in the section (CHQ listed first by country_facts)."""
    from app.models.sections import AirportComparisonRow

    ctx, req, brief = env
    brief = _rethymno_brief(brief)
    cap: list = []
    res = research_result([option(1, 300)], observations=1)
    res.airport_comparison = [
        AirportComparisonRow(iata="HER", observation_count=0),
        AirportComparisonRow(iata="CHQ", low=usd(250), observation_count=2),
    ]
    patch_research(monkeypatch, res, cap)
    out = await FlightAgent(ctx).build_deterministic(req, brief)
    rr, _ = cap[0]
    assert rr.dest_iata != rr.alt_dest_iata and rr.alt_dest_iata in {"CHQ", "HER"}
    rows = {r.iata: r for r in out.section_model.airport_comparison}
    assert rows["CHQ"].rank_in_list == 1 and rows["HER"].rank_in_list == 2
    assert rows["HER"].low is None  # shown as "No price found", never invented


async def test_alt_airport_shares_budget_and_deadline(env, monkeypatch):
    """T9: one research call carries both airports (no second call), so the search budget and the deadline are shared."""
    ctx, req, brief = env
    cap: list = []
    patch_research(monkeypatch, research_result([]), cap)
    await FlightAgent(ctx).build_deterministic(req, _rethymno_brief(brief))
    assert len(cap) == 1


async def test_option_google_link_has_dates(env, monkeypatch):
    """T10: a route-strategy option's Google link is replaced by the dated section link."""
    from app.models.common import Link, LinkKind

    ctx, req, brief = env
    opt = option(1, 300, kind=OfferKind.ROUTE_STRATEGY)
    opt.booking_links = [Link(url="https://www.google.com/travel/flights?q=month-only", label="Google Flights", kind=LinkKind.SEARCH)]
    patch_research(monkeypatch, research_result([opt], observations=1))
    out = await FlightAgent(ctx).build_deterministic(req, brief)
    got = out.section_model.options[0].booking_links
    assert got and all("month-only" not in ln.url for ln in got)


async def test_scan_request_has_no_alt_airport_and_is_undated(env):
    ctx, req, brief = env
    rr = FlightAgent(ctx).scan_request(req, brief)
    assert rr is not None and rr.alt_dest_iata is None and rr.depart_date is None and rr.return_date is None
