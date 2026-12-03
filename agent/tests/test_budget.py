from datetime import date
from decimal import Decimal

import pytest

from app.models.common import BudgetItem, BudgetScope, DataSource, Money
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


# ----------------------------------------------------------------------------- A6.4 U12: OVER budget tips


async def _budget(amount, fx=None):
    return await compute(req_with(amount=Decimal(amount)), fx)


async def test_over_budget_has_at_most_four_deterministic_tips_with_table_numbers():
    b = await _budget(500)
    assert b.status == BudgetStatus.OVER
    assert 1 <= len(b.savings_tips) <= 4
    first = b.savings_tips[0]
    assert first.startswith("The biggest cost is") and "%" in first
    assert any("rough planning figures" in t for t in b.savings_tips[1:]) or len(b.savings_tips) == 2
    assert b.savings_tips == (await _budget(500)).savings_tips  # deterministic


async def test_within_or_under_budget_has_no_deterministic_tips():
    assert (await _budget(6200)).savings_tips == []
    assert (await _budget(9000)).savings_tips == []


async def test_no_numeric_table_tips_when_table_or_rate_missing(monkeypatch):
    from app.services import cost_levels

    monkeypatch.setattr(cost_levels, "lookup", lambda *a, **k: None)
    b = await _budget(500, fx=FakeFx(None))
    assert b.status in (BudgetStatus.OVER, BudgetStatus.INCOMPLETE) or b.status is None
    assert not any("rough planning figures" in t for t in b.savings_tips)


def test_savings_tips_for_pure_function_caps_at_four_and_skips_unknown_inputs():
    from app.models.common import Basis, BudgetItem
    from app.models.sections import BudgetLine, BudgetSection, UserBudget
    from app.services.budget import savings_tips_for

    def line(cat, amt):
        return BudgetLine(category=cat, description="d", amount=Money(amount=Decimal(amt), currency="EUR"), basis=Basis.ESTIMATED, in_scope=True)

    sec = BudgetSection(
        currency="EUR", user_budget=UserBudget(amount=100, currency="EUR", scope=BudgetScope.TOTAL, covers=[BudgetItem.FLIGHTS]),
        travelers_count=1, lines=[line(BudgetItem.FLIGHTS, 300), line(BudgetItem.FOOD, 100)],
        total_estimated=Money(amount=Decimal(400), currency="EUR"), total_in_scope=Money(amount=Decimal(400), currency="EUR"),
        budget_total=Money(amount=Decimal(100), currency="EUR"), difference=Money(amount=Decimal(-300), currency="EUR"),
    )
    tips = savings_tips_for(sec, cheaper_flight_saving=Decimal(80))
    assert tips[0].startswith("The biggest cost is flights: about 75%")
    assert "80 EUR" in tips[1] and len(tips) <= 4


async def test_flight_line_floor_wording():
    from app.models.sections import FigureBasis, FlightOption, FlightSection, PriceScope
    from tests.test_budget_incomplete import make_brief, make_req

    req = make_req(amount=Decimal(8000))
    opt = FlightOption(id="R1", price_figure=Money(amount=Decimal("560"), currency="USD"), price_scope=PriceScope.PER_PERSON,
                       figure_basis=FigureBasis.FLOOR)
    b = await BudgetCalculator(FakeFx()).compute(req, make_brief(req), flights=FlightSection(options=[opt]))
    ln = next(x for x in b.lines if x.category == BudgetItem.FLIGHTS)
    assert "distance estimate; no dated fare found" in ln.description and "floor" not in ln.description and "R1" not in ln.description
    opt2 = opt.model_copy(update={"figure_basis": FigureBasis.OBSERVED})
    b2 = await BudgetCalculator(FakeFx()).compute(req, make_brief(req), flights=FlightSection(options=[opt2]))
    assert "unverified prices seen online" in next(x for x in b2.lines if x.category == BudgetItem.FLIGHTS).description
