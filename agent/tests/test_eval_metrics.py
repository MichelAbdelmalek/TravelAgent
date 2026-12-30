"""Task 8: deterministic eval metrics (agent/eval/metrics.py)."""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

from app.models.result import PlanResult
from eval.harness import RuleOnlyLLM, RunRecord, run_brief
from eval.metrics import (
    Score,
    iter_urls,
    merge,
    score_budget,
    score_honesty,
    score_labels,
    score_provenance,
    score_visa,
)
from eval.schema import Brief, load_briefs

from .conftest import load_example

BRIEFS = Path(__file__).resolve().parents[1] / "eval" / "briefs"


def _request() -> dict:
    d = load_example("plan-request.json")
    d["residence"] = {"country": "LB", "status": "CITIZEN", "permit_type": None, "permit_expiry": None}
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["destination"] = {"country": "FR", "cities": ["Paris"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-05-10", "end_date": "2027-05-17"}
    d["travelers"] = [d["travelers"][0] | {"ref": "t1", "age_at_departure": 35, "prior_visas": []}]
    return d


def make_brief(basis: str = "unconfirmed", **expected) -> Brief:
    return Brief.model_validate({"id": "bx", "title": "x", "request": _request(), "expected": {"basis": basis, **expected}})


def make_rec(mutate=None, provenance: set[str] | None = None, dropped: int = 0) -> RunRecord:
    d = load_example("plan-result.json")
    if mutate:
        mutate(d)
    result = PlanResult.model_validate(d)
    urls = provenance if provenance is not None else set(iter_urls(result))
    return RunRecord(result=result, provenance_urls=urls, dropped_urls=dropped, seconds=0.0)


def _req_of(rec: RunRecord) -> str:
    return rec.result.visa.per_traveler[0].requirement.value


def test_visa_entry_rule_match():
    rec = make_rec()
    brief = make_brief(per_traveler={"t1": {"requirement": _req_of(rec)}})
    assert score_visa(brief, rec)["entry_rule"] == {"unconfirmed": Score(1, 1)}


def test_visa_entry_rule_mismatch_scores_zero():
    rec = make_rec()
    wrong = "VISA_FREE" if _req_of(rec) != "VISA_FREE" else "VISA_REQUIRED"
    brief = make_brief(per_traveler={"t1": {"requirement": wrong}})
    assert score_visa(brief, rec)["entry_rule"] == {"unconfirmed": Score(0, 1)}


def test_visa_deadline_skipped_when_not_asserted():
    rec = make_rec()
    brief = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED"}})
    res = score_visa(brief, rec)
    assert res["deadline"] == {} and res["documents"] == {}
    asserted = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED", "apply_by": date(2027, 3, 13)}})
    assert score_visa(asserted, rec)["deadline"] == {"unconfirmed": Score(1, 1)}
    miss = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED", "apply_by": date(2027, 1, 1)}})
    assert score_visa(miss, rec)["deadline"] == {"unconfirmed": Score(0, 1)}


def test_visa_documents_missing_is_miss():
    rec = make_rec()
    brief = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED", "documents": ["no.such.doc"]}})
    assert score_visa(brief, rec)["documents"] == {"unconfirmed": Score(0, 1)}


def test_provenance_flags_unknown_url():
    rec = make_rec()
    all_urls = list(iter_urls(rec.result))
    urls = set(all_urls)
    assert urls
    dropped_url = sorted(urls)[0]
    rec2 = make_rec(provenance=set(sorted(urls)[1:]))
    score, _ = score_provenance(make_brief(), rec2)
    assert score["unconfirmed"] == Score(len(all_urls) - all_urls.count(dropped_url), len(all_urls))


def test_provenance_counts_dropped():
    _, dropped = score_provenance(make_brief(), make_rec(dropped=3))
    assert dropped == 3


def test_empty_denominator_is_none_not_100():
    assert Score(0, 0).pct is None
    assert Score(1, 2).pct == 0.5
    assert score_labels(make_brief(), make_rec()) == {}


def test_two_nationality_traveller_scored_per_traveler():
    rec = make_rec()
    brief = make_brief(per_traveler={"t1": {"requirement": _req_of(rec)}})
    assert score_visa(brief, rec)["entry_rule"]["unconfirmed"].den == 1


def test_label_unresolvable_key_is_miss():
    brief = make_brief(labels={"no.such.key": "OFFICIAL", "visa.per_traveler.t9.requirement": "OFFICIAL"})
    assert score_labels(brief, make_rec()) == {"unconfirmed": Score(0, 2)}


def test_label_resolves_budget_basis():
    rec = make_rec()
    cat = rec.result.budget.lines[0].category.value
    want = "OFFICIAL" if rec.result.budget.lines[0].basis.value == "QUOTED" else "ESTIMATED"
    brief = make_brief(labels={f"budget.lines.{cat}": want})
    assert score_labels(brief, rec) == {"unconfirmed": Score(1, 1)}


def test_honesty_must_say_present_and_missing():
    rec = make_rec()
    code = rec.result.overview.warnings[0].code
    brief = make_brief(must_say=[code, "NOT_A_REAL_CODE"])
    assert score_honesty(brief, rec) == {"unconfirmed": Score(1, 2)}


def test_budget_tier_and_lean():
    rec = make_rec(lambda d: d["budget"].update(cost_tier="MID"))
    tier = rec.result.budget.cost_tier.value
    lean = rec.result.budget.lean_plan is not None
    assert score_budget(make_brief(cost_tier=tier, lean_expected=lean), rec) == {"unconfirmed": Score(2, 2)}
    other = "HIGH" if tier != "HIGH" else "MID"
    assert score_budget(make_brief(cost_tier=other, lean_expected=not lean), rec) == {"unconfirmed": Score(0, 2)}
    assert score_budget(make_brief(), rec) == {}


def test_split_by_basis():
    rec = make_rec()
    c = score_honesty(make_brief("confirmed", must_say=["NOPE"]), rec)
    u = score_honesty(make_brief("unconfirmed", must_say=["NOPE2"]), rec)
    assert set(c) == {"confirmed"} and set(u) == {"unconfirmed"}
    assert merge(c, u) == {"confirmed": Score(0, 1), "unconfirmed": Score(0, 1)}


def test_merge_sums_scores():
    a = {"confirmed": Score(1, 2)}
    b = {"confirmed": Score(2, 3), "unconfirmed": Score(1, 1)}
    assert merge(a, b) == {"confirmed": Score(3, 5), "unconfirmed": Score(1, 1)}


def test_all_briefs_score_without_crash():
    briefs = load_briefs(BRIEFS)
    assert len(briefs) == 25

    async def go() -> list[tuple[Brief, RunRecord]]:
        return [(b, await run_brief(b, llm=RuleOnlyLLM())) for b in briefs]

    runs = asyncio.run(go())
    entry = Score(0, 0)
    for brief, rec in runs:
        v = score_visa(brief, rec)
        entry = entry + sum(v["entry_rule"].values(), Score(0, 0))
        score_labels(brief, rec)
        score_provenance(brief, rec)
        score_honesty(brief, rec)
        score_budget(brief, rec)
        assert sum(v["entry_rule"].values(), Score(0, 0)).den > 0, brief.id
    assert entry.den > 0


def test_provenance_matches_like_the_app():
    def mut(d):
        d["sources"] = [{"url": "https://Example.org", "title": "t", "domain": "example.org", "trust": "GOVERNMENT",
                         "accessed_at": "2026-11-30T10:16:00Z"},
                        {"url": "https://example.org/p#frag", "title": "t", "domain": "example.org", "trust": "GOVERNMENT",
                         "accessed_at": "2026-11-30T10:16:00Z"},
                        {"url": "https://unknown.example.net/x", "title": "t", "domain": "unknown.example.net",
                         "trust": "GOVERNMENT", "accessed_at": "2026-11-30T10:16:00Z"}]

    rec = make_rec(mut)
    known = {u for u in iter_urls(rec.result) if "unknown.example.net" not in u}
    independent = {"https://example.org/", "https://example.org/p"} | {u for u in known if "example.org" not in u}
    rec = RunRecord(result=rec.result, provenance_urls=independent, dropped_urls=0, seconds=0.0)
    urls = list(iter_urls(rec.result))
    score, _ = score_provenance(make_brief(), rec)
    assert score["unconfirmed"] == Score(len(urls) - 1, len(urls))


def test_documents_exact_downgrade_to_verify_scores_zero():
    rec = make_rec()
    doc = next(d for d in rec.result.visa.documents if d.id and d.status is not None and d.status.value == "REQUIRED")
    brief = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED", "documents": [doc.id]}})
    only = [d for d in rec.result.visa.documents if d.id and d.status and d.status.value == "REQUIRED"]
    exact = make_brief(per_traveler={"t1": {"requirement": "VISA_REQUIRED", "documents": [d.id for d in only]}})
    assert score_visa(exact, rec)["documents"] == {"unconfirmed": Score(1, 1)}

    def downgrade(d):
        for x in d["visa"]["documents"]:
            if x.get("id") == doc.id:
                x["status"] = "VERIFY"

    rec2 = make_rec(downgrade)
    assert score_visa(exact, rec2)["documents"] == {"unconfirmed": Score(0, 1)}
    assert brief is not None
