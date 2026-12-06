# ruff: noqa: F811
"""A16: more specific flight evidence (observation count, merge, honest figure, FX, home carriers, route info,
failure reasons). Network mocked; no real host is contacted."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import httpx
import respx

from app.models.common import Money, Source
from app.models.sections import (
    ObservedTripKind,
    PriceObservation,
    RouteInfoKind,
    RouteInfoOrigin,
    SkipReason,
    StopsBasis,
)
from app.services.cache import ResultCache
from app.tools import flight_research as fr

from .test_flight_research import (  # noqa: F401  (fixtures and helpers)
    World,
    cfg,
    fake_dns,
    host_state,
    req,
    result,
    web,
)


def creq(**kw) -> fr.ResearchRequest:
    return fr.ResearchRequest(origin_iata="CAI", dest_iata="CHQ", month="2027-10", **kw)


def _obs(amount, kind, scope_url="https://www.expedia.com/x") -> PriceObservation:
    return PriceObservation(
        amount=Money(amount=Decimal(str(amount)), currency="USD"), trip_kind=kind,
        source=Source(url=scope_url, title="t", domain="www.expedia.com", trust="COMMERCIAL"),
    )


def _seen(amount, kind, dated=False):
    from app.models.sections import DateEvidence

    o = _obs(amount, kind).model_copy(update={"date_evidence": DateEvidence.DATED if dated else DateEvidence.ROUTE_MINIMUM})
    return fr._Seen(o, None)


# ----------------------------------------------------------------------------- T2 / T3


@respx.mock
async def test_observation_count_before_cap(web, cfg):
    items = [result(f"https://ota{i}.example.org/p", "Flights Beirut Paris", f"Beirut to Paris round trip in March 2027 from ${400 + 10 * i}") for i in range(12)]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    opt = out.options[0]
    assert opt.observation_count == 12 and len(opt.price_observations) == 10


@respx.mock
async def test_title_and_snippet_same_amount_merge(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result("https://www.expedia.com/a", "Beirut to Paris flights $132", "Beirut to Paris one way $132 | Expedia")]})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert len(out.observations) == 1 and out.observations[0].trip_kind is ObservedTripKind.ONE_WAY


def test_unknown_kind_excluded_when_known_exists():
    r = fr.ResearchRequest(origin_iata="CAI", dest_iata="CHQ", month="2027-10")
    st = fr._price_stats([_seen(99, ObservedTripKind.UNKNOWN), _seen(132, ObservedTripKind.ONE_WAY), _seen(251, ObservedTripKind.ROUND_TRIP)], r)
    assert st.route_min_only and st.route_p75 is not None and st.route_p75.amount == Decimal("260.75")
    assert len(st.used) == 2 and not st.unknown_kind
    only_unknown = fr._price_stats([_seen(99, ObservedTripKind.UNKNOWN), _seen(120, ObservedTripKind.UNKNOWN)], r)
    assert only_unknown.unknown_kind and len(only_unknown.used) == 2


@respx.mock
async def test_cai_chq_fixture_no_254_25(web, cfg):
    items = [
        result("https://www.expedia.com/a", "Cairo to Chania flights from $132", "Cairo to Chania one way from $132 | Expedia"),
        result("https://www.expedia.com/b", "Cairo Chania", "Cairo to Chania round trip from $251"),
        result("https://www.skyscanner.com/c", "Cairo to Chania", "Cairo to Chania flights $99"),
    ]
    w = World(results_for={"Cairo to Chania flights": items})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    figs = [o.price_figure.amount for o in out.options if o.price_figure]
    assert figs == [Decimal("260.75")] and Decimal("254.25") not in figs
    assert out.options[0].observation_count == 3


# ----------------------------------------------------------------------------- T5


class _Fx:
    async def rate(self, a, b):
        return SimpleNamespace(rate=1.1, as_of=dt.date(2026, 12, 5), source="ECB via Frankfurter")


@respx.mock
async def test_fx_source_kept(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result("https://www.expedia.com/a", "Flights", "Beirut to Paris round trip in March 2027 from €200")]})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state(), fx=_Fx())
    o = out.observations[0]
    assert o.amount_converted.amount == Decimal("220.00") and o.fx.source == "ECB via Frankfurter" and o.fx.as_of == dt.date(2026, 12, 5)
    assert o.fx.rate == 1.1


@respx.mock
async def test_details_attached_per_price(web, cfg):
    w = World(results_for={"Beirut to Paris flights": [result("https://www.expedia.com/a", "Flights", "EgyptAir Beirut to Paris nonstop 3h 15m round trip in March 2027 from $251 per person")]})
    w.install()
    out = await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    o = out.observations[0]
    assert o.stops == 0 and o.duration_minutes == 195 and o.scope_stated and o.carriers == ["EgyptAir"]
    # the stated facts reach the option, with their basis
    opt = next(x for x in out.options if x.price_observations)
    assert opt.stops == 0 and opt.stops_basis is StopsBasis.STATED


# ----------------------------------------------------------------------------- T6


@respx.mock
async def test_home_carriers_when_none_named(web, cfg):
    w = World()
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert any("site:egyptair.com" in q for q in w.queries) and any("site:aegeanair.com" in q for q in w.queries)
    assert len(w.queries) == out.research.searches_run == 5
    assert not any("cheap flights" in q for q in w.queries)


@respx.mock
async def test_home_carrier_creates_no_assumed_option(web, cfg):
    w = World(results_for={"Cairo to Chania flights": [result("https://blog.example.org/x", "Cairo to Chania", "Aegean Airlines flights from Cairo to Chania")]})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert not [o for o in out.options if o.stops_basis is StopsBasis.ASSUMED_HUB and o.carriers == ["A3"]]
    assert "A3" not in fr.HUBS and fr.SEARCH_ONLY_HOME == {"A3": "ATH"}


@respx.mock
async def test_teasers_do_not_stop_search(web, cfg):
    items = [result(f"https://ota{i}.example.org/p", "Flights Beirut Paris", f"Beirut to Paris round trip from ${400 + 50 * i}") for i in range(8)]
    w = World(results_for={"Beirut to Paris flights": items})
    w.install()
    await fr.research_flights(req(), web=web, settings=cfg, host_state=host_state())
    assert len(w.queries) >= 3


# ----------------------------------------------------------------------------- T7


@respx.mock
async def test_route_info_only_from_airline_hosts(web, cfg):
    w = World(results_for={"Cairo to Chania flights": [result("https://www.egyptair.com/en/x", "EgyptAir", "EgyptAir nonstop flights from Cairo to Chania")]})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert [(i.kind, i.carrier, i.origin_kind) for i in out.route_info] == [
        (RouteInfoKind.NONSTOP_STATED, "EgyptAir", RouteInfoOrigin.SEARCH_SNIPPET)
    ]
    assert out.route_info[0].airport_iata == "CHQ"


@respx.mock
async def test_ota_snippet_never_route_info(web, cfg):
    w = World(results_for={"Cairo to Chania flights": [result("https://www.expedia.com/x", "Cairo to Chania", "EgyptAir nonstop flights from Cairo to Chania")]})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert out.route_info == [] and out.route_facts.nonstop_carriers == []


@respx.mock
async def test_nonstop_carriers_filled(web, cfg):
    page = "<html><body><p>EgyptAir flies nonstop from Cairo (CAI) to Chania (CHQ) in October 2027.</p></body></html>"
    from .test_flight_research import page as mk

    w = World(results_for={"Cairo to Chania flights": [result("https://www.egyptair.com/en/chq", "EgyptAir CHQ")]},
              pages={("www.egyptair.com", "/en/chq"): mk(page)})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert out.route_facts.nonstop_carriers == ["MS"]
    assert any(i.origin_kind is RouteInfoOrigin.OFFICIAL_PAGE and i.kind is RouteInfoKind.NONSTOP_STATED for i in out.route_info)


# ----------------------------------------------------------------------------- T10


@respx.mock
async def test_search_unavailable_note(web, cfg):
    respx.get("http://searx.test/search").mock(return_value=httpx.Response(503))
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert "Flight search service unavailable" in out.research.note
    assert out.research.degraded and any(x.reason is SkipReason.SEARCH_UNAVAILABLE for x in out.research.skipped)


@respx.mock
async def test_skipped_reasons_listed(web, cfg):
    w = World(results_for={"Cairo to Chania flights": [result("https://www.egyptair.com/en/x", "EgyptAir")]},
              robots={"www.egyptair.com": "User-agent: *\nDisallow: /\n"})
    w.install()
    out = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    assert any(x.domain == "www.egyptair.com" and x.reason is SkipReason.ROBOTS_DISALLOW for x in out.research.skipped)
    assert "www.egyptair.com: robots.txt does not allow automated reading." in out.research.note


@respx.mock
async def test_cached_flag(web, cfg):
    w = World(results_for={"Cairo to Chania flights": [result("https://www.expedia.com/a", "Flights", "Cairo to Chania round trip in October 2027 from $300")]})
    w.install()
    cache = ResultCache({})
    first = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state(), cache=cache)
    second = await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state(), cache=cache)
    assert not first.cached and not first.research.cached
    assert second.cached and second.research.cached


@respx.mock
async def test_log_line_no_pii(web, cfg, caplog):
    import logging

    caplog.set_level(logging.INFO)
    w = World(results_for={"Cairo to Chania flights": [result("https://www.egyptair.com/en/x", "EgyptAir", "from $300")]},
              robots={"www.egyptair.com": "User-agent: *\nDisallow: /\n"})
    w.install()
    await fr.research_flights(creq(), web=web, settings=cfg, host_state=host_state())
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("flight research done"))
    assert "skipped={'ROBOTS_DISALLOW': 1}" in line and "cached=False" in line
    assert "egyptair" not in line and "Cairo" not in line and "$300" not in line
