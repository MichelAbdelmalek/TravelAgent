"""Task 8: the budget and the lean plan read the fare picks through one helper (ruling R4); no new basis."""

from decimal import Decimal

import pytest

from app.models.common import BudgetItem, Money
from app.models.sections import (
    FareLeg,
    FarePick,
    FarePickLabel,
    FareSource,
    FigureBasis,
    FlightOption,
    FlightSection,
    PriceBasis,
    PriceScope,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.budget import BudgetCalculator, flight_figure, pick_cheapest_option, pick_flight_option
from app.services.flight_figure import fare_pick_option
from app.services.link_policy import load_official_domains

from .conftest import load_example
from .test_budget import FakeFx, req_with


def usd(x, c="USD"):
    return Money(amount=Decimal(x), currency=c)


def web_option(figure=520, id_="w1"):
    return FlightOption(
        id=id_, price=usd(figure), price_figure=usd(figure), price_scope=PriceScope.PER_PERSON,
        price_basis=PriceBasis.OBSERVED_UNVERIFIED, figure_basis=FigureBasis.OBSERVED,
    )


def pick(label, amount, source=FareSource.AVIASALES_CACHED, i=1, ccy="USD", converted=None, stops=1):
    basis = PriceBasis.QUOTED if source == FareSource.DUFFEL_LIVE else PriceBasis.OBSERVED_UNVERIFIED
    return FarePick(
        id=f"fp_{i}", labels=[label], source=source, price_basis=basis,
        price_per_person=usd(amount, ccy), price_converted=converted,
        outbound=FareLeg(from_iata="BEY", to_iata="BER", stops=stops, carriers=["LH"]),
    )


def section_with(options, picks):
    return FlightSection(options=options, fare_picks=picks)


def test_best_balance_feeds_budget_as_observed():
    f = section_with([web_option(520)], [pick(FarePickLabel.BEST_BALANCE, 480)])
    o = pick_flight_option(f)
    assert flight_figure(o) == (Decimal("480"), "USD")
    assert o.figure_basis == FigureBasis.OBSERVED and o.price_basis == PriceBasis.OBSERVED_UNVERIFIED
    assert o.price_scope == PriceScope.PER_PERSON and o.id == "fp_1"


def test_duffel_live_best_balance_is_quoted():
    f = section_with([web_option(520)], [pick(FarePickLabel.BEST_BALANCE, 480, FareSource.DUFFEL_LIVE)])
    o = pick_flight_option(f)
    assert o.figure_basis == FigureBasis.QUOTED and o.price_basis == PriceBasis.QUOTED


def test_lean_uses_cheapest_pick():
    f = section_with(
        [web_option(520)],
        [pick(FarePickLabel.BEST_BALANCE, 480), pick(FarePickLabel.CHEAPEST, 380, i=2)],
    )
    assert flight_figure(pick_cheapest_option(f)) == (Decimal("380"), "USD")


def test_converted_figure_preferred():
    f = section_with([], [pick(FarePickLabel.BEST_BALANCE, 440, ccy="EUR", converted=usd(480))])
    assert flight_figure(fare_pick_option(f, FarePickLabel.BEST_BALANCE)) == (Decimal("480"), "USD")


def test_no_picks_budget_unchanged():
    ex = load_example("plan_result_1_16.json")
    assert "flights" in ex, "example must carry a flights section, else this test checks nothing"
    f = FlightSection.model_validate(ex["flights"])
    assert f.fare_picks == []
    assert fare_pick_option(f, FarePickLabel.BEST_BALANCE) is None
    ref = pick_flight_option(f)
    f2 = f.model_copy(update={"fare_picks": []})
    assert pick_flight_option(f2) == ref
    assert pick_cheapest_option(f2) == pick_cheapest_option(f)


def test_other_currency_pick_without_conversion_ignored():
    f = section_with([web_option(520)], [pick(FarePickLabel.BEST_BALANCE, 440, ccy="EUR")])
    o = pick_flight_option(f, currency="USD")
    assert o.id == "w1" and flight_figure(o) == (Decimal("520"), "USD")
    # without an explicit currency the plan currency is read from the web option
    assert pick_flight_option(f).id == "w1"
    assert pick_cheapest_option(f, currency="USD").id == "w1"


async def test_budget_lines_from_picks_end_to_end():
    req = req_with()
    brief = deterministic_brief(req, load_official_domains())
    f = section_with([web_option(520)], [pick(FarePickLabel.BEST_BALANCE, 480)])
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=f)
    ln = next(x for x in b.lines if x.category == BudgetItem.FLIGHTS)
    payers = len(req.travelers)
    assert payers >= 1
    assert ln.amount.amount == Decimal(480) * payers
    assert "unverified prices seen online" in ln.description


async def test_picks_only_section_reaches_the_budget():
    req = req_with()
    brief = deterministic_brief(req, load_official_domains())
    f = section_with([], [pick(FarePickLabel.BEST_BALANCE, 480)])
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=f)
    ln = next(x for x in b.lines if x.category == BudgetItem.FLIGHTS)
    assert ln.amount.amount == Decimal(480) * len(req.travelers)


async def test_lean_tradeoff_and_option_id_with_picks():
    from .test_budget_a9 import r1_brief, r1_req
    from .test_lean_plan import PARAMS

    req = r1_req(amount=500)
    brief = r1_brief(req, country="NL")
    f = section_with(
        [web_option(520)],
        [pick(FarePickLabel.BEST_BALANCE, 480), pick(FarePickLabel.CHEAPEST, 380, i=2, stops=2)],
    )
    b = await BudgetCalculator(FakeFx(1.0), lean=PARAMS).compute(req, brief, flights=f)
    lean = b.lean_plan
    assert lean is not None
    assert any(t.code.value == "CHEAPEST_FLIGHT" for t in lean.trade_offs)
    assert lean.flight_option_id is None  # a pick is not in options: no dangling reference


async def test_tier_and_budget_agree_on_the_pick():
    """M2 / ledger T8: plan in EUR, a USD web option and an unconverted EUR pick. The tier must read the same EUR pick
    as the budget line (before 5ac36f3 it read the plan currency from the USD web option and used the web figure)."""
    from app.services.budget_tier import flight_usd_for_tier

    req = req_with(currency="EUR")
    brief = deterministic_brief(req, load_official_domains())
    f = section_with([web_option(520)], [pick(FarePickLabel.BEST_BALANCE, 440, ccy="EUR")])
    n = len(req.travelers)
    per_eur = 1.1  # USD per EUR
    assert flight_usd_for_tier(req, brief, f, per_eur) == pytest.approx(440 * n * per_eur)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=f)
    ln = next(x for x in b.lines if x.category == BudgetItem.FLIGHTS)
    assert ln.amount.currency == "EUR" and ln.amount.amount == Decimal(440) * n
    assert flight_usd_for_tier(req, brief, f, per_eur) == pytest.approx(float(ln.amount.amount) * per_eur)
    # a plain USD plan with a USD pick is unchanged
    ok = section_with([], [pick(FarePickLabel.BEST_BALANCE, 480)])
    usd_req = req_with()
    assert flight_usd_for_tier(usd_req, brief, ok, 1.0) == 480 * len(usd_req.travelers)
