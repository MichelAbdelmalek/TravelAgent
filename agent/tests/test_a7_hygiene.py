"""A7.8 (label hygiene, R7 phrases) and A7.4 (budget bugs): small, offline checks."""

from __future__ import annotations

import json
import re
from decimal import Decimal

from app.agents.flights import _deterministic_summary
from app.models.common import Money
from app.models.sections import (
    BudgetStatus,
    FlightLabel,
    FlightOption,
    FlightPicks,
    FlightSection,
    PriceBasis,
    PriceScope,
)
from app.orchestration import fallbacks, tabs, visa_explain
from app.services.budget import BudgetCalculator

from .tabs_fixtures import OFFICIAL, dining_json, idea
from .test_budget import FakeFx
from .test_budget_tier import r1_brief, r1_req
from .test_tabs_dining import setup
from .test_visa_explain import facts_for, good_text, visa_section


def usd(a) -> Money:
    return Money(amount=Decimal(str(a)), currency="USD")


# ------------------------------------------------------------------ R7: phrases


def phrases(settings, raw_phrases, tags):
    _, _, plan, base = setup(settings, tags=tags)
    sec = tabs.validate_dining(dining_json([idea(title="Bistros 1"), idea(title="Bistros 2")], phrases=raw_phrases), plan, OFFICIAL, base).section
    return sec.phrases


VEG = {"language": "French", "phrase": "Je suis vegetarien", "translation": "I am vegetarian"}


def test_no_diet_means_no_diet_phrases(settings):
    assert phrases(settings, [VEG], ()) == []


def test_phrase_ok_still_guards_copies_and_unchosen_diets():
    """`phrase_ok` is kept as a helper (A8.6: the model no longer writes phrases, the table does)."""
    assert not tabs.phrase_ok("I am vegetarian", "I am  Vegetarian.", ["VEGETARIAN"])
    assert tabs.phrase_ok("Je suis vegetarien", "I am vegetarian", ["VEGETARIAN"])
    assert not tabs.phrase_ok("Ana halal", "I only eat halal food", ["VEGETARIAN"])
    assert tabs.phrase_ok("Ana halal", "I only eat halal food", ["VEGETARIAN", "HALAL"])


def test_model_phrases_are_ignored_and_the_table_is_used(settings):
    got = phrases(settings, [{"language": "Klingon", "phrase": "qapla", "translation": "success"}], ("VEGETARIAN",))
    assert got and all(p.language == "French" and "qapla" not in p.phrase for p in got)  # the fixture destination is FR


def test_the_prompt_no_longer_carries_the_copied_vegetarian_example():
    assert "I am vegetarian" not in tabs._load_prompt("dining_ai.md")


# ------------------------------------------------------------------ R8: ids and wording


def test_a_doc_id_in_the_ai_text_becomes_the_document_name_or_the_text_is_rejected():
    section, req = visa_section()
    facts = facts_for(section, req)
    doc_id, name = next(iter(facts.id_names.items()))
    text = good_text(facts, summary=f"Prepare {doc_id} first and keep the rest for later. Items to verify need a check on the official source.")
    res = visa_explain.validate(text, facts)
    assert res.ok and doc_id not in res.summary and name in res.summary
    unknown = good_text(facts, summary="Prepare schengen.mystery first and keep the rest for later, verify everything on the official source.")
    assert visa_explain.validate(unknown, facts).reason == "DOC_ID"
    assert not re.search(r"\b[a-z]{3,}\.[a-z_]{3,}\b", res.summary)


def test_flight_wording_says_carrier_not_stated_never_route_strategy():
    opt = FlightOption(id="f1", label=FlightLabel.CHEAPEST, price=usd(300), price_scope=PriceScope.PER_PERSON)
    sec = FlightSection(options=[opt], picks=FlightPicks(cheapest_id="f1"))
    assert "carrier not stated" in _deterministic_summary(sec) and "route strategy" not in _deterministic_summary(sec)
    req = r1_req()
    lines = fallbacks.deterministic_highlights(req, r1_brief(req), flights=sec)
    assert any("carrier not stated" in h for h in lines) and not any("route strategy" in h for h in lines)


def test_one_figure_for_the_summary_the_card_and_the_budget():
    opt = FlightOption(id="f1", label=FlightLabel.CHEAPEST, price=usd(206.09), price_high=usd(240.14), price_figure=usd(240.14),
                       price_basis=PriceBasis.ESTIMATED_RANGE, price_scope=PriceScope.PER_PERSON)
    sec = FlightSection(options=[opt], picks=FlightPicks(cheapest_id="f1"))
    assert "240.14" in _deterministic_summary(sec) and "206.09" not in _deterministic_summary(sec)


# ------------------------------------------------------------------ R3: budget bugs


async def test_best_value_not_cheapest_and_over_keeps_the_signed_difference_and_the_uncapped_share():
    req = r1_req(amount=500)
    best = FlightOption(id="f1", price=usd(900), price_high=usd(900), price_figure=usd(900), price_scope=PriceScope.PER_PERSON,
                        price_basis=PriceBasis.ESTIMATED_RANGE, labels=[FlightLabel.BEST_VALUE])
    cheap = FlightOption(id="f2", price=usd(300), price_high=usd(300), price_figure=usd(300), price_scope=PriceScope.PER_PERSON,
                         price_basis=PriceBasis.ESTIMATED_RANGE)
    flights = FlightSection(options=[best, cheap], picks=FlightPicks(best_value_id="f1", cheapest_id="f2"))
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req), flights=flights)
    assert b.status is BudgetStatus.OVER
    assert b.difference.amount == b.budget_total.amount - b.total_in_scope.amount < 0  # not the flight delta (600)
    assert b.share_of_budget_pct == int((b.total_in_scope.amount / b.budget_total.amount * 100).quantize(Decimal(1), rounding="ROUND_HALF_UP"))
    assert b.share_of_budget_pct > 100  # uncapped
    assert json.loads(b.model_dump_json())["share_of_budget_pct"] == b.share_of_budget_pct
