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


# ---- review minors (2026-12-10)


def test_minimum_estimate_and_note_go_with_the_lean_plan():
    s = section().model_copy(update={"minimum_estimate": Money(amount=Decimal("800"), currency="EUR"), "minimum_note": "lean total"})
    out = bud.without_visa_fee(s, visa(Requirement.VISA_FREE))
    assert out.lean_plan is None and out.minimum_estimate is None and out.minimum_note is None


def fee_visa(*reqs, applies_to=("ALL",)):
    from app.models.sections import VisaFee

    return VisaSection(
        destination_country="FR", residence_country="EG", summary="s",
        per_traveler=[TravelerVisa(traveler_ref=f"t{i}", requirement=r) for i, r in enumerate(reqs, start=1)],
        fees=[VisaFee(label="Visa", fee=Money(amount=Decimal("100"), currency="EUR"), applies_to=list(applies_to))],
    )


def test_fee_line_stays_while_another_traveller_is_unknown_and_the_fee_covers_them():
    s = section()
    assert bud.without_visa_fee(s, fee_visa(Requirement.VISA_FREE, Requirement.UNKNOWN)) is s


def test_fee_line_goes_when_the_unknown_traveller_is_not_covered_by_the_fee():
    out = bud.without_visa_fee(section(), fee_visa(Requirement.VISA_FREE, Requirement.UNKNOWN, applies_to=("t1",)))
    assert BudgetItem.VISA_FEES not in {ln.category for ln in out.lines}


def test_a_fee_line_in_a_foreign_currency_that_was_never_converted_is_dropped_without_touching_the_totals():
    s = section()
    usd_line = BudgetLine(
        category=BudgetItem.VISA_FEES, description="Visa fees (currency conversion unavailable)",
        amount=Money(amount=Decimal("120"), currency="USD"), basis=Basis.ESTIMATED, in_scope=True,
    )
    s = s.model_copy(update={"lines": [ln for ln in s.lines if ln.category is not BudgetItem.VISA_FEES] + [usd_line], "status": None})
    out = bud.without_visa_fee(s, visa(Requirement.VISA_FREE))
    assert [ln.category for ln in out.lines].count(BudgetItem.VISA_FEES) == 0
    assert out.total_in_scope.amount == Decimal("900") and out.status is not None  # no unconverted line is left: a status exists again


def test_intercity_risk_is_checked_again_on_the_reduced_budget(monkeypatch):
    from app.models.sections import CostTier

    seen = {}

    def fake(sec, brief, tier, riders, usd_unit):
        seen["difference"] = sec.difference.amount
        return True

    monkeypatch.setattr(bud.BudgetCalculator, "_intercity_at_risk", staticmethod(fake))
    s = section(budget="1100").model_copy(update={"status": BudgetStatus.OVER, "cost_tier": CostTier.MID})
    s.user_budget.covers = [BudgetItem.FLIGHTS, BudgetItem.LOCAL_TRANSPORT]
    from .visa_v8_helpers import brief_for, make_req

    req = make_req(residence="EG", nats=("EG",), dest="FR")
    out = bud.without_visa_fee(s, visa(Requirement.VISA_FREE), req=req, brief=brief_for(req))
    assert out.status in (BudgetStatus.WITHIN, BudgetStatus.UNDER)
    assert seen["difference"] == out.difference.amount and out.intercity_at_risk is True


def test_intercity_risk_is_cleared_when_the_reduced_plan_is_still_over():
    from app.models.sections import CostTier

    s = section(flights="2000").model_copy(update={"intercity_at_risk": True, "cost_tier": CostTier.MID})
    out = bud.without_visa_fee(s, visa(Requirement.VISA_FREE))
    assert out.status is BudgetStatus.OVER and out.intercity_at_risk is False
