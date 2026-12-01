from decimal import Decimal

import pytest

from app.models.common import BudgetItem, DataSource, Money
from app.models.sections import (
    FlightLabel,
    FlightOption,
    FlightPicks,
    FlightSection,
    PriceBasis,
    PriceScope,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.budget import BudgetCalculator, flight_figure, pick_flight_option
from app.services.link_policy import load_official_domains

from .test_budget import FakeFx, req_with


def usd(x):
    return Money(amount=Decimal(x), currency="USD")


def opt(id_, price, basis=PriceBasis.OBSERVED_UNVERIFIED, low=None, high=None, **kw):
    return FlightOption(
        id=id_, price=usd(price) if price is not None else None, price_basis=basis,
        price_low=usd(low) if low is not None else None,
        price_high=usd(high) if high is not None else None, **kw,
    )


async def flight_line(flights, fx=None, **budget):
    req = req_with(**budget)
    brief = deterministic_brief(req, load_official_domains())
    b = await BudgetCalculator(fx or FakeFx(1.0)).compute(req, brief, flights=flights)
    return b, next((ln for ln in b.lines if ln.category == BudgetItem.FLIGHTS), None), req


def test_best_value_pick_beats_cheapest():
    fs = FlightSection(options=[opt("a", 300), opt("b", 500), opt("c", 400)],
                       picks=FlightPicks(cheapest_id="a", best_value_id="b"))
    assert pick_flight_option(fs).id == "b"


def test_falls_back_to_cheapest_pick_then_min():
    fs = FlightSection(options=[opt("a", 300), opt("b", 200)], picks=FlightPicks(cheapest_id="a"))
    assert pick_flight_option(fs).id == "a"
    assert pick_flight_option(FlightSection(options=[opt("a", 300), opt("b", 200)])).id == "b"


def test_pick_id_without_figure_is_skipped():
    fs = FlightSection(options=[opt("a", None), opt("b", 200)], picks=FlightPicks(best_value_id="a"))
    assert pick_flight_option(fs).id == "b"


def test_range_uses_upper_end():
    o = opt("a", 500, PriceBasis.ESTIMATED_RANGE, low=400, high=700)
    assert flight_figure(o) == (Decimal(700), "USD")
    assert flight_figure(opt("a", None, PriceBasis.ESTIMATED_RANGE, low=400, high=700))[0] == Decimal(700)
    assert flight_figure(opt("a", 500, PriceBasis.QUOTED, low=400, high=700))[0] == Decimal(500)


def test_no_priced_options_returns_none():
    assert pick_flight_option(FlightSection(options=[opt("a", None)])) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("basis", [PriceBasis.ESTIMATED_RANGE, PriceBasis.OBSERVED_UNVERIFIED])
async def test_unverified_basis_never_quoted(basis):
    fs = FlightSection(data_source=DataSource.WEB_SEARCH, options=[opt("a", 500, basis, low=400, high=600)],
                       picks=FlightPicks(best_value_id="a"))
    _, ln, _ = await flight_line(fs)
    assert ln.basis.value == "ESTIMATED"


@pytest.mark.asyncio
async def test_quoted_basis_is_quoted():
    fs = FlightSection(options=[opt("a", 500, PriceBasis.QUOTED, price_scope=PriceScope.TOTAL_ALL_TRAVELERS)])
    _, ln, _ = await flight_line(fs)
    assert ln.basis.value == "QUOTED"
    assert ln.amount.amount == Decimal("500.00")


@pytest.mark.asyncio
async def test_per_person_and_fx_and_label_fallback():
    o = opt("a", 100, PriceBasis.ESTIMATED_RANGE, low=80, high=120, price_scope=PriceScope.PER_PERSON,
            label=FlightLabel.BEST_VALUE)
    fs = FlightSection(options=[o])
    b, ln, req = await flight_line(fs, fx=FakeFx(2.0), **{})
    n = len(req.travelers)
    if req.budget.currency == "USD":
        assert ln.amount.amount == Decimal(120 * n).quantize(Decimal("0.01"))
    else:
        assert ln.amount.amount == Decimal(240 * n).quantize(Decimal("0.01"))
        assert b.fx_rates_used


@pytest.mark.asyncio
async def test_deterministic():
    fs = FlightSection(options=[opt("a", 300), opt("b", 300)])
    r1 = (await flight_line(fs))[1].amount
    r2 = (await flight_line(fs))[1].amount
    assert r1 == r2
