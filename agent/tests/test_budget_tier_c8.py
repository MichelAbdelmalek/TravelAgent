"""A14.2: the hotel share of the MID ground cost counts only when the stay is paid from the budget."""

from __future__ import annotations

from decimal import Decimal

from app.models.common import BudgetItem
from app.models.sections import CostTier, TierReason
from app.orchestration.fallbacks import deterministic_brief
from app.services import budget_tier as bt
from app.services import cost_levels as cl
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains

from .crete_c8 import crete_request
from .test_budget import FakeFx


def _brief(req):
    return deterministic_brief(req, load_official_domains())


def test_tier_ignores_hotel_when_not_covered():
    req = crete_request()
    brief = _brief(req)
    assert [s.city for s in brief.city_plan] == ["Rethymno"]
    assert bt.mid_daily_ground_usd(req, brief) == 75
    assert bt.resolve_tier(req, brief, 1.0) == (cl.Tier.MID, TierReason.BUDGET_LEVEL)


def test_tier_keeps_hotel_when_covered():
    req = crete_request(covers=["ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"])
    brief = _brief(req)
    assert bt.mid_daily_ground_usd(req, brief) == 130
    assert bt.resolve_tier(req, brief, 1.0) == (cl.Tier.BUDGET, TierReason.BUDGET_LEVEL)


async def test_budget_section_of_the_crete_case():
    req = crete_request()
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, _brief(req))
    assert b.cost_tier is CostTier.MID
    amt = {ln.category: ln.amount.amount for ln in b.lines}
    assert amt[BudgetItem.FOOD] == Decimal("1530.00")
    assert amt[BudgetItem.ACTIVITIES] == Decimal("748.00")
    assert amt[BudgetItem.LOCAL_TRANSPORT] == Decimal("272.00")
