from datetime import date
from decimal import Decimal

import pytest

from app.models.common import BudgetScope, DataSource, Money
from app.models.request import PlanRequest
from app.models.sections import (
    BudgetStatus,
    CityStay,
    DiningSection,
    FlightLabel,
    FlightOption,
    FlightSection,
    FxRate,
    HotelRecommendation,
    HotelSection,
    Requirement,
    TravelerVisa,
    VisaFee,
    VisaSection,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains

from .conftest import load_example


class FakeFx:
    def __init__(self, rate: float | None = 1.10):
        self.r = rate

    async def rate(self, f, t):
        if self.r is None:
            return None
        return FxRate(**{"from": f}, to=t, rate=self.r, as_of=date(2026, 11, 29), source="test")


def req_with(**budget_updates) -> PlanRequest:
    req = PlanRequest.model_validate(load_example("plan-request.json"))
    if budget_updates:
        req = req.model_copy(update={"budget": req.budget.model_copy(update=budget_updates)})
    return req


def sections():
    flights = FlightSection(
        data_source=DataSource.AMADEUS,
        options=[FlightOption(id="f1", label=FlightLabel.BEST_VALUE, price=Money(amount=Decimal(1000), currency="USD"))],
    )
    hotels = HotelSection(
        data_source=DataSource.AMADEUS,
        city_stays=[
            CityStay(
                city="Paris", check_in=date(2027, 5, 1), check_out=date(2027, 5, 7), nights=6,
                recommendations=[HotelRecommendation(name="H", total_price=Money(amount=Decimal(600), currency="EUR"), within_budget=True)],
            )
        ],
    )
    dining = DiningSection(daily_food_cost_per_person=Money(amount=Decimal(50), currency="EUR"))
    return flights, hotels, dining


async def compute(req, fx=None, **extra):
    brief = deterministic_brief(req, load_official_domains())
    flights, hotels, dining = sections()
    return await BudgetCalculator(fx or FakeFx()).compute(req, brief, flights=flights, hotels=hotels, dining=dining, **extra)


def line(b, cat):
    return next(ln for ln in b.lines if ln.category.value == cat)


async def test_totals_fx_and_child_food_weighting():
    b = await compute(req_with())
    assert line(b, "FLIGHTS").amount.amount == Decimal("1000.00")
    assert line(b, "ACCOMMODATION").amount.amount == Decimal("660.00")  # 600 EUR * 1.10
    # adult 1.0 + child 0.6, 11 days (10 nights + 1), 50 EUR/day -> 880 EUR -> 968 USD
    assert line(b, "FOOD").amount.amount == Decimal("968.00")
    # T24: Nice stay, activities and local transport now come from the cost table (rule changed).
    # insurance = 5% of flights+accommodation(660+1650)+food+activities(990)+transport(440) = 5708
    assert line(b, "INSURANCE").amount.amount == Decimal("285.40")
    assert b.total_in_scope.amount == Decimal("5993.40")
    assert b.budget_total.amount == Decimal("9000.00") and b.difference.amount == Decimal("3006.60")
    assert b.status == BudgetStatus.UNDER
    assert b.fx_rates_used and b.fx_rates_used[0].to == "USD"


async def test_per_person_scope_multiplies_budget():
    b = await compute(req_with(scope=BudgetScope.PER_PERSON))
    assert b.budget_total.amount == Decimal("18000.00")


@pytest.mark.parametrize("amount,status", [(2000, BudgetStatus.OVER), (6200, BudgetStatus.WITHIN), (9000, BudgetStatus.UNDER)])
async def test_status_thresholds(amount, status):
    b = await compute(req_with(amount=Decimal(amount)))
    assert b.status == status  # in-scope total is 5993.40 (T24: table lines included)


async def test_out_of_scope_categories_are_excluded_from_in_scope_total():
    from app.models.common import BudgetItem

    b = await compute(req_with(covers=[BudgetItem.FLIGHTS]))
    assert b.total_in_scope.amount == Decimal("1000.00")
    assert b.total_estimated.amount > b.total_in_scope.amount
    assert line(b, "FOOD").in_scope is False


async def test_visa_fees_count_travelers_who_need_visas():
    visa = VisaSection(
        destination_country="FR", residence_country="AE", summary="s",
        per_traveler=[
            TravelerVisa(traveler_ref="t1", requirement=Requirement.VISA_REQUIRED),
            TravelerVisa(traveler_ref="t2", requirement=Requirement.VISA_FREE),
        ],
        fees=[VisaFee(label="fee", fee=Money(amount=Decimal(90), currency="EUR"), applies_to=["ALL"])],
    )
    b = await compute(req_with(), visa=visa)
    assert line(b, "VISA_FEES").amount.amount == Decimal("99.00")  # 1 traveler * 90 EUR * 1.10


async def test_fx_unavailable_keeps_original_currency_and_nulls_status():
    b = await compute(req_with(), fx=FakeFx(None))
    acc = line(b, "ACCOMMODATION")
    assert acc.amount.currency == "EUR" and acc.basis.value == "ESTIMATED"
    assert b.status is None
    assert b.total_in_scope.currency == "USD"  # only lines already in the budget currency are summed
