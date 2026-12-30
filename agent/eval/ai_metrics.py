"""AI-text metrics from `RunRecord.llm_calls` (one entry per enrich step).

`validator_pass`: steps with `ok` True / steps that ran with model output. Outage codes (AI_UNAVAILABLE, TIMEOUT, ERROR)
are excluded from numerator and denominator (an outage is not a validator result), as are NOT_RUN and NO_TIME
(`ai_steps`). MODEL_UNRELIABLE counts as a failed validation.

`correct_fallback`: of the steps whose fallback_code is FAILED_CHECKS, UNREADABLE or BUDGET_FIGURE, those whose text
ended up rule-based, read from real plan fields: ITINERARY (itinerary.content_origin != RULES or any item
`ai_generated`), DINING (dining.content_origin or any restaurant `ai_generated`), HOTELS (hotels.content_origin or any
recommendation `ai_generated`), VISA_EXPLAIN (visa.content_origin != RULES), LEAN_TEXT (budget.lean_plan `intro_ai_generated`).
A partial AI itinerary after a one-day retry counts as incorrect (strict). Steps with no checkable field (SYNTH,
FLIGHTS_SUMMARY, MENU_READ, REVIEW_SUMMARY, anything else) and every step when the record has no result are EXCLUDED from
the correct_fallback denominator (never counted correct).

With no counted steps a Score is `Score(0, 0)` (n/a, never 100 percent).
"""

from __future__ import annotations

from app.models.common import ContentOrigin
from eval.harness import RunRecord, ai_steps
from eval.metrics import Score

OUTAGE_CODES = frozenset({"AI_UNAVAILABLE", "TIMEOUT", "ERROR"})
VALIDATION_CODES = frozenset({"FAILED_CHECKS", "UNREADABLE", "BUDGET_FIGURE"})


def _ai_text_survived(rec: RunRecord, step: str) -> bool | None:
    """True/False when the plan can tell whether AI text of this step survived, None when it cannot."""
    r = rec.result
    if r is None:
        return None
    ro = ContentOrigin.RULES
    if step == "ITINERARY":
        return r.itinerary is not None and (r.itinerary.content_origin != ro or any(i.ai_generated for d in r.itinerary.days for i in d.items))
    if step == "DINING":
        return r.dining is not None and (r.dining.content_origin != ro or any(x.ai_generated for x in r.dining.restaurants))
    if step == "HOTELS":
        return r.hotels is not None and (r.hotels.content_origin != ro or any(h.ai_generated for c in r.hotels.city_stays for h in c.recommendations))
    if step == "VISA_EXPLAIN":
        return r.visa is not None and r.visa.content_origin != ro
    if step == "LEAN_TEXT":
        lean = getattr(r.budget, "lean_plan", None)
        return lean is not None and bool(lean.intro_ai_generated)
    return None


def score_ai_text(rec: RunRecord) -> dict[str, Score]:
    steps = [c for c in ai_steps(rec) if c["fallback_code"] not in OUTAGE_CODES]
    passed = sum(1 for c in steps if c["ok"])
    failed = [c for c in steps if c["fallback_code"] in VALIDATION_CODES]
    verdicts = [_ai_text_survived(rec, c["task"]) for c in failed]
    checkable = [v for v in verdicts if v is not None]
    return {"validator_pass": Score(passed, len(steps)), "correct_fallback": Score(sum(1 for v in checkable if not v), len(checkable))}
