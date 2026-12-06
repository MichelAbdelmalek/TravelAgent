# ruff: noqa: F811, F401
"""A8.2: flight evidence (endpoints in other languages, open-jaw legs, nonstop needs both endpoints, figure basis)."""

from __future__ import annotations

from decimal import Decimal

import respx

from app.models.sections import FigureBasis, FlightLabel, FlightOption
from app.tools import flight_research as fr

from .test_flight_research import (  # noqa: F401  (fixtures)
    World,
    cfg,
    fake_dns,
    host_state,
    result,
    web,
)

MONTH = "2027-06"


def _bey_ber(**kw) -> fr.ResearchRequest:
    return fr.ResearchRequest(origin_iata="BEY", dest_iata="BER", month=MONTH, **kw)


async def _run(web, cfg, results, req, key="Beirut to Berlin flights"):
    w = World(results_for={key: results})
    w.install()
    return await fr.research_flights(req, web=web, settings=cfg, host_state=host_state())


def _eps():
    from app.services import flight_data as fd

    o = fr._endpoint_re("Beirut", "BEY", fd.airport_short_name("BEY"))
    d = fr._endpoint_re("Berlin", "BER", fd.airport_short_name("BER"))
    return o, d


def test_airport_short_names():
    from app.services import flight_data as fd

    assert fd.airport_short_name("BER") == "Berlin Brandenburg"
    assert fd.airport_short_name("BEY") == "Beirut-Rafic Hariri"
    assert fd.airport_short_name("ZZZ") is None


def test_german_von_nach_reverse_and_forward():
    o, d = _eps()
    assert fr._leg("Flüge von Berlin Brandenburg nach Beirut ab 104,99 €", d, o)
    assert not fr._leg("Flüge von Berlin Brandenburg nach Beirut ab 104,99 €", o, d)
    assert fr._leg("Flüge von Beirut nach Berlin ab 300 €", o, d)  # test_accept_forward_german
    assert fr._leg("Vuelos de Beirut a Berlin", o, d)
    assert fr._leg("Vluchten van Beirut naar Berlijn".replace("Berlijn", "Berlin"), o, d)
    assert fr._leg("Vols de Beirut à Berlin", o, d)


def test_bare_a_not_separator():
    o, d = _eps()
    assert not fr._leg("Berlin a Beirut", d, o)
    assert fr._leg("de Berlin a Beirut", d, o)


@respx.mock
async def test_reject_airport_name_reverse(web, cfg):
    out = await _run(web, cfg, [result("https://ota.example.org/a", "Flights from Berlin Brandenburg to Beirut From as little as €104.99", "")], _bey_ber())
    assert out.observations == [] and out.stats.get("reverse_direction_skipped") == 1


@respx.mock
async def test_open_jaw_accepts_return_leg_and_rejects_d_to_o(web, cfg):
    w = World(results_for={
        "Munich to Beirut flights": [result("https://ota.example.org/m", "Munich to Beirut", "Flights from Munich to Beirut in June 2027 from $200")],
        "Beirut to Berlin flights": [result("https://ota.example.org/b", "Berlin to Beirut", "Berlin to Beirut round trip in June 2027 from $150")],
    })
    w.install()
    out = await fr.research_flights(_bey_ber(return_origin_iata="MUC"), web=web, settings=cfg, host_state=host_state())
    assert [o.amount.amount for o in out.observations] == [Decimal("200")]
    assert out.stats.get("wrong_leg_skipped") == 1


@respx.mock
async def test_nonstop_needs_both_endpoints_and_return_stops(web, cfg):
    out = await _run(web, cfg, [result("https://blog.example.org/x", "Middle East Airlines nonstop flights from Beirut", "Middle East Airlines nonstop")], _bey_ber())
    assert not any(o.stops == 0 for o in out.options)
    both = await _run(web, cfg, [result("https://www.mea.com.lb/y", "Middle East Airlines nonstop Beirut to Berlin", "Middle East Airlines nonstop flights from Beirut to Berlin")], _bey_ber())
    nonstop = [o for o in both.options if o.stops == 0]
    assert nonstop and all(o.return_stops == 0 for o in nonstop)  # round trip: same as stops


@respx.mock
async def test_return_stops_open_jaw_unknown(web, cfg):
    out = await _run(web, cfg, [result("https://www.mea.com.lb/y", "Middle East Airlines nonstop Beirut to Berlin", "Middle East Airlines nonstop flights from Beirut to Berlin")], _bey_ber(return_origin_iata="MUC"))
    nonstop = [o for o in out.options if o.stops == 0]
    assert nonstop and all(o.return_stops is None for o in nonstop)


@respx.mock
async def test_figure_basis_floor_and_label_default(web, cfg):
    out = await _run(web, cfg, [result("https://www.skyscanner.net/x", "Beirut to Berlin", "Beirut to Berlin flights from $400 | Skyscanner")], _bey_ber())
    (opt, *_) = [o for o in out.options if o.price_figure is not None]
    assert opt.figure_basis == FigureBasis.FLOOR
    assert all(o.label == FlightLabel.OTHER for o in out.options)
    assert FlightOption().label == FlightLabel.OTHER



# ---- A9.10d: nonstop evidence needs a carrier credited by the page itself
def _nonstop_carriers(out):
    return {c for o in out.options if o.stops == 0 for c in o.carriers}


@respx.mock
async def test_aggregator_two_carriers_no_nonstop(web, cfg):
    out = await _run(web, cfg, [result("https://www.expedia.com/x", "Nonstop flights Beirut to Berlin: Eurowings, Middle East Airlines", "Nonstop flights Beirut to Berlin: Eurowings, Middle East Airlines")], _bey_ber())
    assert "ME" not in _nonstop_carriers(out) and "EW" not in _nonstop_carriers(out)


@respx.mock
async def test_carrier_domain_nonstop_credited(web, cfg):
    out = await _run(web, cfg, [result("https://www.eurowings.com/x", "Nonstop flights Beirut to Berlin", "Nonstop flights from Beirut to Berlin")], _bey_ber())
    assert "EW" in _nonstop_carriers(out)


@respx.mock
async def test_single_carrier_snippet_credited(web, cfg):
    out = await _run(web, cfg, [result("https://blog.example.org/z", "Middle East Airlines nonstop Beirut to Berlin", "Middle East Airlines flies nonstop from Beirut to Berlin")], _bey_ber())
    # A16: a third-party snippet is "mentioned in search results", not a stated fact of an option
    assert "ME" not in _nonstop_carriers(out)
    assert [o.stops for o in out.options if o.carriers == ["ME"]] == [None]


@respx.mock
async def test_negation_no_credit(web, cfg):
    out = await _run(web, cfg, [result("https://blog.example.org/n", "Middle East Airlines Beirut to Berlin", "There are no nonstop flights from Beirut to Berlin with Middle East Airlines")], _bey_ber())
    assert not _nonstop_carriers(out)


# ---- A10.8b: low end beside a FLOOR figure
def _cai_ams(**kw) -> fr.ResearchRequest:
    return fr.ResearchRequest(origin_iata="CAI", dest_iata="AMS", month="2027-04", **kw)


async def _cai(web, cfg, text, **kw):
    return await _run(web, cfg, [result("https://www.skyscanner.net/x", "Cairo to Amsterdam", text)], _cai_ams(**kw), key="Cairo to Amsterdam flights")


@respx.mock
async def test_floor_low_end_b1(web, cfg):
    out = await _cai(web, cfg, "Cairo to Amsterdam round trip flights from $297 | Skyscanner")
    (opt, *_) = [o for o in out.options if o.price_figure is not None]
    assert opt.figure_basis == FigureBasis.FLOOR
    assert opt.price_figure.amount == Decimal("680.41")
    assert opt.figure_low is not None and opt.figure_low.amount == Decimal("341.55") and opt.figure_low.currency == "USD"


@respx.mock
async def test_no_round_trip_teaser_no_low_end(web, cfg):
    out = await _cai(web, cfg, "Cairo to Amsterdam one-way flights from $149 | Skyscanner")
    opts = [o for o in out.options if o.price_figure is not None]
    assert opts and all(o.figure_low is None for o in opts)


@respx.mock
async def test_observed_basis_no_low_end(web, cfg):
    out = await _cai(web, cfg, "Cairo to Amsterdam round trip flights from $2500 | Skyscanner")
    opts = [o for o in out.options if o.price_figure is not None]
    assert opts and all(o.figure_basis == FigureBasis.OBSERVED and o.figure_low is None for o in opts)


# ---- A11.5a: the low end needs a teaser that starts at the traveller's origin
@respx.mock
async def test_open_jaw_wrong_origin_teaser_no_low_end(web, cfg):
    req = _bey_ber(return_origin_iata="MUC")
    out = await _run(web, cfg, [result("https://www.skyscanner.net/x", "Munich to Beirut", "Munich to Beirut round trip flights from $263 | Skyscanner")], req)
    assert out.options and all(o.figure_low is None for o in out.options)


@respx.mock
async def test_open_jaw_origin_round_trip_low_end(web, cfg):
    req = _bey_ber(return_origin_iata="MUC")
    out = await _run(web, cfg, [result("https://www.skyscanner.net/x", "Beirut to Berlin", "Beirut to Berlin round trip flights from $300 | Skyscanner")], req)
    assert any(o.figure_low is not None for o in out.options)


@respx.mock
async def test_reverse_round_trip_no_low_end(web, cfg):
    out = await _run(web, cfg, [result("https://www.skyscanner.net/x", "Amsterdam to Cairo", "Amsterdam to Cairo round trip from $281 | Skyscanner")], _cai_ams(), key="Cairo to Amsterdam flights")
    assert all(o.figure_low is None for o in out.options)


@respx.mock
async def test_low_end_below_ratio_dropped(web, cfg):
    out = await _cai(web, cfg, "Cairo to Amsterdam round trip flights from $99 | Skyscanner")
    assert all(o.figure_low is None for o in out.options)


# ---- A12.5: the observation behind the low end is listed (first), or the low end is dropped
@respx.mock
async def test_low_end_observation_listed_first(web, cfg):
    results = [
        result(f"https://site{k}.example/x", "Cairo to Amsterdam", f"Cairo to Amsterdam one-way flights from ${140 + k} | Site{k}")
        for k in range(7)  # the research reads at most 8 results per search, so the round trip is the 8th and last
    ]
    results.append(result("https://www.skyscanner.net/x", "Cairo to Amsterdam", "Cairo to Amsterdam round trip flights from $297 | Skyscanner"))
    out = await _run(web, cfg, results, _cai_ams(), key="Cairo to Amsterdam flights")
    (opt, *_) = [o for o in out.options if o.figure_low is not None]
    assert opt.figure_low.amount == Decimal("341.55")
    first = opt.price_observations[0]
    assert first.trip_kind.value == "ROUND_TRIP" and first.date_evidence.value == "ROUTE_MINIMUM"
    assert first.context.startswith("Used for the low end: 297.00 USD × season factor 1.15 = 341.55 USD")


def test_low_end_dropped_when_not_listed():
    from app.models.common import Money
    from app.models.sections import ObservedTripKind, PriceObservation

    usd = lambda a: Money(amount=Decimal(a), currency="USD")  # noqa: E731

    def obs(ctx):
        from app.models.common import Source
        from app.models.sections import DateEvidence

        return PriceObservation(amount=usd("297"), trip_kind=ObservedTripKind.ROUND_TRIP, date_evidence=DateEvidence.ROUTE_MINIMUM,
                                source=Source(url="https://www.skyscanner.net/x", title="t"), context=ctx)

    base = {"id": "R1", "figure_basis": FigureBasis.FLOOR, "figure_low": usd("300")}
    assert fr.guard_low_end(FlightOption(**base, price_observations=[obs("")])).figure_low is None
    kept = FlightOption(**base, price_observations=[obs(fr.LOW_END_CTX + ": x")])
    assert fr.guard_low_end(kept).figure_low is not None

