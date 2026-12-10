"""Recompute after paste, budget part (option a): the visa-fee line leaves when nobody needs a fee any more."""

from __future__ import annotations

from decimal import Decimal

from app.models.common import Basis, BudgetItem, Money
from app.models.sections import (
    BudgetLine,
    BudgetSection,
    BudgetStatus,
    LeanPlan,
    Requirement,
    TravelerVisa,
    UserBudget,
    VisaSection,
)
from app.services import budget as bud


def line(cat, amount, desc="x"):
    return BudgetLine(category=cat, description=desc, amount=Money(amount=Decimal(amount), currency="EUR"), basis=Basis.ESTIMATED, in_scope=True)


def section(visa_fee="100", flights="900", status=BudgetStatus.OVER, budget="950"):
    lines = [line(BudgetItem.FLIGHTS, flights), line(BudgetItem.ACCOMMODATION, "0"), line(BudgetItem.VISA_FEES, visa_fee, "Visa fees")]
    total = sum(Decimal(ln.amount.amount) for ln in lines)
    m = lambda v: Money(amount=Decimal(v), currency="EUR")  # noqa: E731
    return BudgetSection(
        currency="EUR", user_budget=UserBudget(amount=float(budget), currency="EUR", scope="TOTAL", covers=list(BudgetItem)),
        travelers_count=1, lines=lines, total_estimated=m(total), total_in_scope=m(total), budget_total=m(budget),
        difference=m(Decimal(budget) - total), status=status, savings_tips=["Cheaper flight"], fit_explanation="Over by 50",
        share_of_budget_pct=105,
        lean_plan=LeanPlan(total_estimated=m(1), total_in_scope=m(1), difference=m(1)),
    )


def visa(req):
    return VisaSection(destination_country="FR", residence_country="EG", summary="s", per_traveler=[TravelerVisa(traveler_ref="t1", requirement=req)])


def test_fee_line_removed_and_totals_recomputed():
    out = bud.without_visa_fee(section(), visa(Requirement.VISA_FREE))
    assert BudgetItem.VISA_FEES not in {ln.category for ln in out.lines}
    assert out.total_in_scope.amount == Decimal("900") and out.total_estimated.amount == Decimal("900")
    assert out.difference.amount == Decimal("50")
    assert out.share_of_budget_pct == 95  # 900 / 950


def test_status_leaving_over_clears_over_budget_content():
    out = bud.without_visa_fee(section(), visa(Requirement.VISA_FREE))
    assert out.status is not BudgetStatus.OVER
    assert out.savings_tips == [] and out.fit_explanation is None and out.lean_plan is None


def test_status_still_over_keeps_tips_but_clears_stale_numbers():
    out = bud.without_visa_fee(section(flights="2000", budget="950"), visa(Requirement.VISA_FREE))
    assert out.status is BudgetStatus.OVER
    assert out.savings_tips == ["Cheaper flight"] and out.fit_explanation is None and out.lean_plan is None


def test_unchanged_when_a_traveller_still_needs_a_fee():
    s = section()
    assert bud.without_visa_fee(s, visa(Requirement.VISA_REQUIRED)) is s


def test_unchanged_when_there_is_no_fee_line():
    s = section().model_copy(update={"lines": [ln for ln in section().lines if ln.category is not BudgetItem.VISA_FEES]})
    assert bud.without_visa_fee(s, visa(Requirement.VISA_FREE)) is s


def test_status_rule_is_the_one_compute_uses():
    d = Decimal
    assert bud.status_for(d(80), d(100), [], False) is BudgetStatus.UNDER
    assert bud.status_for(d(100), d(100), [], False) is BudgetStatus.WITHIN
    assert bud.status_for(d(101), d(100), [], False) is BudgetStatus.OVER
    assert bud.status_for(d(50), d(100), [BudgetItem.FOOD], False) is BudgetStatus.INCOMPLETE
    assert bud.status_for(d(150), d(100), [BudgetItem.FOOD], False) is BudgetStatus.OVER
    assert bud.status_for(d(50), d(100), [], True) is None
