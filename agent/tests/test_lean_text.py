"""A8.9b: the optional LEAN_TEXT validator (hardened) and its removal from the default steps."""

import json

from app.orchestration import lean_text

# ----------------------------------------------------------------------------- A8.9b (the step is off by default)


def test_lean_text_not_default():
    from app.config import Settings

    assert "LEAN_TEXT" not in Settings(agent_hmac_secret="x" * 40).enrich_steps


FACTS = {"lean_budget_pct": 80, "shorter_trip_nights": None}
ALLOWED = {"80", "800", "1000"}


def _ok(text, facts=FACTS):
    return lean_text.validate(json.dumps({"paragraph": text}), ALLOWED, facts)


def test_lean_text_rejects_shorter_when_dates_unchanged():
    assert _ok("The lean plan costs USD 800 and keeps your dates.") is not None
    assert _ok("Consider a shorter trip to save money.") is None
    assert _ok("Cut two nights from the stay.") is None
    assert _ok("Consider a shorter trip.", {**FACTS, "shorter_trip_nights": 5}) is not None


def test_lean_text_percentages_must_be_the_lean_budget_share():
    assert _ok("It uses 80% of your budget.") is not None
    assert _ok("It uses 80% of the plan.") is None  # not of the budget
    assert _ok("It uses 80% of your planned total.") is None


def test_lean_text_rejects_planned_total_pct():
    assert _ok("About 80% of the planned total, within budget.") is None
