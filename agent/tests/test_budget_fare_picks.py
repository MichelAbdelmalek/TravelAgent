"""Task 8: the budget and the lean plan read the fare picks through one helper (ruling R4); no new basis."""

from decimal import Decimal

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
    assert o.price_scope == PriceScope.PER_PERSON and o.id == "fp"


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
    f = FlightSection.model_validate(ex["flights"]) if "flights" in ex else FlightSection(options=[web_option()])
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
    payers = req.travelers.adults + req.travelers.children if hasattr(req.travelers, "adults") else 2
    assert ln.amount.amount == Decimal(480) * payers
    assert "unverified prices seen online" in ln.description
