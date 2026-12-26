"""AI-text metrics from `RunRecord.llm_calls` (one entry per enrich step).

`validator_pass`: steps with `ok` True / steps that ran with model output. Outage codes (AI_UNAVAILABLE, TIMEOUT, ERROR)
are excluded from numerator and denominator (an outage is not a validator result), as are NOT_RUN and NO_TIME
(`ai_steps`). MODEL_UNRELIABLE counts as a failed validation.

`correct_fallback`: of the steps whose fallback_code is FAILED_CHECKS, UNREADABLE or BUDGET_FIGURE, those whose text
ended up rule-based. `llm_calls` cannot tell that, so it is read from the plan: for ITINERARY (itinerary items),
DINING (restaurants) and HOTELS (hotel recommendations) the step is correct only when no item of its collection has
`ai_generated` True (a partial AI itinerary after a one-day retry therefore counts as incorrect, which is strict);
the other steps replace one text field wholesale and carry no per-step flag, so they are correct when the fallback
code was recorded (the pipeline logs `ai_fallback` only after it has swapped in the rule text). With no result
(hand-built records) nothing contradicts the fallback.

With no counted steps a Score is `Score(0, 0)` (n/a, never 100 percent).
"""

from __future__ import annotations

from eval.harness import RunRecord, ai_steps
from eval.metrics import Score

OUTAGE_CODES = frozenset({"AI_UNAVAILABLE", "TIMEOUT", "ERROR"})
VALIDATION_CODES = frozenset({"FAILED_CHECKS", "UNREADABLE", "BUDGET_FIGURE"})


def _ai_text_survived(rec: RunRecord, step: str) -> bool:
    r = rec.result
    if r is None:
        return False
    if step == "ITINERARY":
        return bool(r.itinerary) and any(i.ai_generated for d in r.itinerary.days for i in d.items)
    if step == "DINING":
        return bool(r.dining) and any(x.ai_generated for x in r.dining.restaurants)
    if step == "HOTELS":
        return bool(r.hotels) and any(h.ai_generated for c in r.hotels.city_stays for h in c.recommendations)
    return False


def score_ai_text(rec: RunRecord) -> dict[str, Score]:
    steps = [c for c in ai_steps(rec) if c["fallback_code"] not in OUTAGE_CODES]
    passed = sum(1 for c in steps if c["ok"])
    failed = [c for c in steps if c["fallback_code"] in VALIDATION_CODES]
    right = sum(1 for c in failed if not _ai_text_survived(rec, c["task"]))
    return {"validator_pass": Score(passed, len(steps)), "correct_fallback": Score(right, len(failed))}
