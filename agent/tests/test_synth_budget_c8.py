"""A14.4: the SYNTH payload carries no budget amounts, and an AI overview quoting one is rejected."""

from __future__ import annotations

import json

from app.orchestration import fallbacks
from app.orchestration import synthesizer as syn
from app.orchestration.enrich import Enricher, EnrichResult, Overview
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains

from .crete_c8 import crete_request
from .test_budget import FakeFx

_AMOUNT_KEYS = {"total_in_scope", "budget_total", "difference"}


async def _setup():
    req = crete_request()
    brief = fallbacks.deterministic_brief(req, load_official_domains())
    budget = await BudgetCalculator(FakeFx(1.0)).compute(req, brief)
    return req, brief, budget


async def test_overview_budget_has_no_amounts():
    req, brief, budget = await _setup()
    kw = dict(visa=None, flights=None, hotels=None, itinerary=None, dining=None, budget=budget, warnings=[])
    compact = syn.synth_payload_compact(req, brief, max_tokens=5000, **kw)
    full = syn.synth_payload(req, brief, **kw)
    for p in (compact, full):
        assert "status" in p["budget"] and not (_AMOUNT_KEYS & set(p["budget"]))
        assert "3400" not in json.dumps(p["budget"])


async def test_invented_budget_figure_rejected():
    req, brief, budget = await _setup()
    payload = syn.synth_payload_compact(req, brief, visa=None, flights=None, hotels=None, itinerary=None, dining=None,
                                        budget=budget, warnings=[], max_tokens=5000)
    facts = json.dumps(payload)
    reply = json.dumps({"title": "Crete in autumn", "highlights": ["Walks and food", "Quiet season", "Local buses"],
                        "summary": "A relaxed trip to Rethymno with total estimated costs at $3400 for the whole party."})
    ov, reason = syn.overview_check(reply, facts)
    assert ov is None and reason == "UNGROUNDED_NUMBER"
    # a figure that happens to occur in the facts still cannot reach the page: the strict budget check rejects it
    e = object.__new__(Enricher)
    e._budget = budget
    e._synth_seen = None
    amount = int(budget.total_in_scope.amount)
    res = EnrichResult(overview=Overview("Crete", f"Estimated costs are about ${amount} in total.", ["x"]), ai_overview=True)
    e._finalize_overview(req, brief, {}, res)
    assert res.ai_overview is False
    assert res.overview.highlights == fallbacks.deterministic_highlights(req, brief, flights=None, budget=budget)
    assert "Estimated costs are about" not in res.overview.summary


async def test_clean_ai_overview_kept():
    req, brief, budget = await _setup()
    e = object.__new__(Enricher)
    e._budget = budget
    e._synth_seen = None
    res = EnrichResult(overview=Overview("Crete", "A calm trip, within budget, with walks and local food.", ["x"]), ai_overview=True)
    e._finalize_overview(req, brief, {}, res)
    assert res.ai_overview is True


async def test_deterministic_highlight_keeps_figures():
    req, brief, budget = await _setup()
    text = " ".join(fallbacks.deterministic_overview(req, brief, flights=None, budget=budget))
    assert "Estimated in-scope cost:" in text and "against a budget of" in text
