"""A14.5.2: `preferences.accommodation.arranged` (agent side)."""

from __future__ import annotations

from decimal import Decimal

from app.models.common import BudgetItem
from app.models.sections import BudgetStatus, EstimateKind
from app.orchestration import fallbacks
from app.orchestration.fallbacks import ARRANGED_NOTE, deterministic_brief
from app.services import budget_tier as bt
from app.services import cost_levels as cl
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains
from app.services.visa_checklist import STAY_ARRANGED_TIP

from .crete_c8 import crete_request
from .test_budget import FakeFx
from .test_visa_checklist import build
from .visa_v8_helpers import make_req

ALL5 = ["FLIGHTS", "ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]


def _req(arranged=True, covers=None):
    return crete_request(covers=covers, extra_prefs={"arranged": arranged})


def test_hotels_fallback_has_no_recommendations_or_links():
    req = _req()
    brief = deterministic_brief(req, load_official_domains())
    sec = fallbacks.hotels_fallback(req, brief, load_official_domains())
    assert [s.city for s in sec.city_stays] == ["Rethymno"]
    for st in sec.city_stays:
        assert st.recommendations == [] and st.search_links == [] and st.coverage_note == ARRANGED_NOTE
    assert ARRANGED_NOTE == "You told us your stay is arranged. No stays were searched."
    plain = fallbacks.hotels_fallback(_req(arranged=False), brief, load_official_domains())
    assert plain.city_stays[0].search_links and plain.city_stays[0].coverage_note is None


async def test_accommodation_line_is_zero_and_not_incomplete():
    req = _req(covers=ALL5 + ["INSURANCE"])
    brief = deterministic_brief(req, load_official_domains())
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief)
    acc = [ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION]
    assert len(acc) == 1
    assert acc[0].amount.amount == 0 and acc[0].unit_note == "arranged" and acc[0].estimate_kind == EstimateKind.COST_TABLE
    assert acc[0].description == "Accommodation: arranged by you"
    assert BudgetItem.ACCOMMODATION not in b.not_estimated
    amt = {ln.category: ln.amount.amount for ln in b.lines}
    base = sum(amt[c] for c in (BudgetItem.FLIGHTS, BudgetItem.FOOD, BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT) if c in amt)
    assert amt[BudgetItem.INSURANCE] == (base * Decimal("0.05")).quantize(Decimal("0.01"))
    assert b.status is not BudgetStatus.INCOMPLETE or BudgetItem.FLIGHTS in b.not_estimated
    # lean variant: accommodation saving is zero
    if b.lean_plan is not None:
        assert b.lean_plan.total_in_scope.amount <= b.total_in_scope.amount


def test_tier_is_mid_for_the_crete_request_even_with_accommodation_in_covers():
    req = _req(covers=["ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"])
    brief = deterministic_brief(req, load_official_domains())
    assert bt.mid_daily_ground_usd(req, brief) == 75
    assert bt.resolve_tier(req, brief, 1.0)[0] is cl.Tier.MID
    not_arranged = _req(arranged=False, covers=["ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"])
    assert bt.resolve_tier(not_arranged, brief, 1.0)[0] is cl.Tier.BUDGET


def test_visa_accommodation_item_has_the_fixed_tip():
    req = make_req(nats=("LB",), dest="FR")
    arranged = req.model_copy(update={"preferences": req.preferences.model_copy(update={
        "accommodation": req.preferences.accommodation.model_copy(update={"arranged": True})})})
    s, _ = build(arranged)
    acc = [d for d in s.documents if d.id.endswith(".accommodation")]
    assert acc and all(STAY_ARRANGED_TIP in d.prepare_tips for d in acc)
    s0, _ = build(req)
    assert not any(STAY_ARRANGED_TIP in d.prepare_tips for d in s0.documents)
    assert "country" not in STAY_ARRANGED_TIP.lower() and "form" not in STAY_ARRANGED_TIP.lower()


# ---------------------------------------------------------------------------- full pipeline (classic and graph)
import pytest  # noqa: E402

from app.orchestration.tabs import _HOTELS_RULE_GENERIC  # noqa: E402

from .test_plan_snapshot_cycle4 import Router4, flights_a, osm4, run4  # noqa: E402, F401  (fixtures)
from .test_plan_snapshot_cycle5 import NOMINATIM_A5  # noqa: E402
from .test_plan_snapshot_cycle6 import LLM6, searx_6  # noqa: E402


class SpyLLM(LLM6):
    def __init__(self, variant):
        super().__init__(variant)
        self.prompts: list[str] = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        self.prompts.append("\n".join(str(m.get("content")) for m in messages))
        return await super().chat(model, messages, tools, response_format, temperature, max_tokens, tool_choice)


@pytest.mark.usefixtures("orchestrator_cls")
async def test_arranged_pipeline_makes_no_hotel_call_and_no_hotel_rows(settings, osm4, flights_a):  # noqa: F811
    req = _req()
    r, llm, _ = await run4(settings, osm4, req, Router4(NOMINATIM_A5), "A", searx=searx_6, llm_cls=SpyLLM)
    assert llm.prompts, "other AI steps still run"
    assert not any(_HOTELS_RULE_GENERIC in p for p in llm.prompts)
    (stay,) = r.hotels.city_stays
    assert stay.recommendations == [] and stay.search_links == [] and stay.coverage_note == ARRANGED_NOTE
    codes = {w.code for w in r.overview.warnings}
    assert not ({"HOTELS_CITY_UNCOVERED", "HOTELS_RULE_BASED", "HOTELS_AI_WRITTEN", "MODEL_UNRELIABLE"} & codes)
    assert r.budget.cost_tier.value == "MID"
    assert r.flights.search_params.destination_iata == "CHQ"
