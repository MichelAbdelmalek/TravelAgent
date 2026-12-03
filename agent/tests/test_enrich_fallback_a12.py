"""A12.6: a closed reason when an AI step falls back to rules (user sentence, one log line, de-duplication)."""

from __future__ import annotations

import json
import logging
from decimal import Decimal

from app.models.common import Money, Severity, Warning_
from app.models.sections import FigureBasis, FlightOption, FlightPicks, FlightSection
from app.orchestration import postprocess

from .tabs_fixtures import dining_json, idea
from .test_enrich_tabs import GARBAGE, FakeRuntime, good_scripts, run_enrich


def _msg(res, code):
    return next(w.message for w in res.warnings if w.code == code)


def _fallback_lines(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("ai_fallback ")]


async def test_itinerary_timeout_reason(settings, caplog):
    caplog.set_level(logging.INFO)
    rt = FakeRuntime({**good_scripts(), "ITINERARY": TimeoutError()})
    res, *_ = await run_enrich(settings, rt)
    assert _msg(res, "ITINERARY_RULE_BASED").endswith("Reason: the AI model took too long.")
    assert "ai_fallback step=ITINERARY code=TIMEOUT detail=TIMEOUT" in _fallback_lines(caplog)


async def test_itinerary_unreadable_reason(settings, caplog):
    caplog.set_level(logging.INFO)
    rt = FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE})
    res, *_ = await run_enrich(settings, rt)
    assert _msg(res, "ITINERARY_RULE_BASED").endswith("Reason: the AI reply could not be read.")
    assert "ai_fallback step=ITINERARY code=UNREADABLE detail=INVALID_JSON" in _fallback_lines(caplog)


async def test_dining_failed_checks_reason(settings, caplog):
    caplog.set_level(logging.INFO)
    bad = dining_json([idea(title="Duck restaurants"), idea(title="Beef places")])
    rt = FakeRuntime({**good_scripts(), "DINING": bad})
    res, *_ = await run_enrich(settings, rt)
    assert _msg(res, "DINING_RULE_BASED").endswith("Reason: the AI text failed our checks.")
    assert "ai_fallback step=DINING code=FAILED_CHECKS detail=DIET_VIOLATION" in _fallback_lines(caplog)


def _floor_flights():
    usd = lambda a: Money(amount=Decimal(a), currency="USD")  # noqa: E731
    o = FlightOption(id="R1", stops=1, carriers=["ME"], price_figure=usd("680"), figure_basis=FigureBasis.FLOOR, figure_low=usd("341.55"))
    return FlightSection(options=[o], picks=FlightPicks(cheapest_id="R1"), picks_summary="Rule based text.")


async def test_overview_low_end_alone_reason(settings, caplog, monkeypatch):
    from . import test_enrich_tabs as t

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(t, "FlightSection", lambda **kw: _floor_flights())
    synth = json.dumps({
        "title": "Paris family trip",
        "summary": "A relaxed trip with a few cultural stops. Verify visa rules at the official source.",
        "highlights": ["Flights have an estimated price of USD 341.55 per person", "Relaxed pace", "Prices are unverified"],
    })
    rt = FakeRuntime({**good_scripts(), "SYNTH": synth})
    res, *_ = await run_enrich(settings, rt, flights=True)
    assert _msg(res, "OVERVIEW_RULE_BASED").endswith("Reason: the AI text failed our checks.")
    assert "ai_fallback step=SYNTH code=FAILED_CHECKS detail=LOW_END_ALONE" in _fallback_lines(caplog)


async def test_error_reason_logs_class_only(settings, caplog):
    caplog.set_level(logging.DEBUG)
    rt = FakeRuntime({**good_scripts(), "DINING": RuntimeError("SECRET_X")})
    res, *_ = await run_enrich(settings, rt)
    assert _msg(res, "DINING_RULE_BASED").endswith("Reason: an internal error in the AI step.")
    assert "ai_fallback step=DINING code=ERROR detail=RuntimeError" in _fallback_lines(caplog)
    assert "SECRET_X" not in caplog.text


async def test_no_fallback_log_when_all_valid(settings, caplog):
    caplog.set_level(logging.INFO)
    res, *_ = await run_enrich(settings, FakeRuntime(good_scripts()))
    assert res.fallback == {}
    lines = _fallback_lines(caplog)
    assert not any(s in ln for ln in lines for s in ("step=ITINERARY", "step=DINING", "step=HOTELS"))


async def test_rules_mode_records_not_run_without_suffix(settings):
    res, *_ = await run_enrich(settings, FakeRuntime({}), mode=False)
    assert res.fallback["ITINERARY"] == ("NOT_RUN", "RULES_MODE")
    assert _msg(res, "ITINERARY_RULE_BASED") == "The itinerary tab shows search links only (no AI text)."


def test_dedupe_keeps_reasoned_warning():
    plain = Warning_(severity=Severity.INFO, code="ITINERARY_RULE_BASED", message="The itinerary tab shows search links only (no AI text).")
    reasoned = plain.model_copy(update={"message": plain.message + " Reason: the AI model took too long."})
    other = Warning_(severity=Severity.INFO, code="OTHER", message="x")
    out = postprocess._dedupe_warnings([plain, other, reasoned])
    assert [w.message for w in out if w.code == "ITINERARY_RULE_BASED"] == [reasoned.message]
    assert any(w.code == "OTHER" for w in out)
