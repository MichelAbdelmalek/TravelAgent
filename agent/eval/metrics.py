"""Deterministic eval metrics: a brief's hand-written expectations scored against one run's plan.

Every function returns `Score` values split by the brief's `expected.basis` ("confirmed" / "unconfirmed") and the
results of several briefs add up with `merge`.

Rule for absent expectations (one rule for the whole module): `apply_by: None` and `documents: []` mean "not
asserted" and are SKIPPED, that is neither scored nor counted in the denominator. So are `cost_tier: None` and
`lean_expected: None`. An asserted expectation the plan cannot answer (no timeline date, unknown label key) is a
miss, never a skip. `Score.pct` is None when the denominator is 0 (never 100 percent).

`iter_urls` yields only string VALUES that start with http:// or https:// (a URL inside a sentence is not counted) and
counts every occurrence (duplicates count). Provenance is matched like the app does (`link_policy.Provenance`). Small
denominators are common here: the reporter must show the denominator next to every score.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from app.models.common import DocStatus, FactOrigin, TimelineKind
from app.models.result import PlanResult
from app.services.link_policy import Provenance
from eval.harness import RunRecord
from eval.schema import Brief

BASES = ("confirmed", "unconfirmed")


@dataclass(frozen=True)
class Score:
    num: int = 0
    den: int = 0

    @property
    def pct(self) -> float | None:
        return None if self.den == 0 else self.num / self.den

    def __add__(self, other: Score) -> Score:
        return Score(self.num + other.num, self.den + other.den)


def _one(brief: Brief, hit: bool) -> dict[str, Score]:
    return {brief.expected.basis: Score(int(hit), 1)}


def merge(a: dict[str, Score], b: dict[str, Score]) -> dict[str, Score]:
    out = dict(a)
    for k, v in b.items():
        out[k] = out[k] + v if k in out else v
    return out


def iter_urls(result: PlanResult) -> Iterator[str]:
    """Every string anywhere in the serialized result that starts with http:// or https://."""
    stack: list[Any] = [result.model_dump(mode="json")]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str) and node.startswith(("http://", "https://")):
            yield node


# ----------------------------------------------------------------------------- visa


def score_visa(brief: Brief, rec: RunRecord) -> dict[str, dict[str, Score]]:
    out: dict[str, dict[str, Score]] = {"entry_rule": {}, "deadline": {}, "documents": {}}
    visa = rec.result.visa
    book = None
    if visa is not None:
        # visa_checklist.py:824 builds the BOOK_APPOINTMENT timeline item (VisaSection.timeline)
        book = next((i.date for i in visa.timeline if i.kind is TimelineKind.BOOK_APPOINTMENT), None)
    for ref, exp in brief.expected.per_traveler.items():
        tv = next((t for t in (visa.per_traveler if visa else []) if t.traveler_ref == ref), None)
        out["entry_rule"] = merge(out["entry_rule"], _one(brief, tv is not None and tv.requirement.value == exp.requirement))
        if exp.apply_by is not None:
            out["deadline"] = merge(out["deadline"], _one(brief, book == exp.apply_by))
        if exp.documents:
            required: set[str] = set()
            for d in visa.documents if visa else []:
                if d.id is None or (d.applies_to and not set(d.applies_to) & {ref, "ALL"}):
                    continue
                if d.status is DocStatus.REQUIRED:
                    required.add(d.id)
            ok = set(exp.documents) == required
            out["documents"] = merge(out["documents"], _one(brief, ok))
    return out


# ----------------------------------------------------------------------------- labels


def _fact_label(fact: Any) -> str | None:
    if fact is None:
        return None
    if fact.draft:
        return "DRAFTED"
    if fact.origin is FactOrigin.AI_EXPLANATION:
        return "AI_WRITTEN"
    if fact.origin is FactOrigin.CURATED and not fact.stale:
        return "OFFICIAL"
    return "ESTIMATED"


def _resolve_label(result: PlanResult, key: str) -> str | None:
    parts = key.split(".")
    if parts[:2] == ["visa", "per_traveler"] and len(parts) == 4 and parts[3] == "requirement":
        tv = next((t for t in (result.visa.per_traveler if result.visa else []) if t.traveler_ref == parts[2]), None)
        return _fact_label(tv.fact) if tv else None
    if key == "visa.application.channel":
        app = result.visa.application if result.visa else None
        if app is None:
            return None
        return "OFFICIAL" if app.channel_confirmed else "ESTIMATED"
    if parts[:2] == ["budget", "lines"] and len(parts) == 3 and result.budget:
        line = next((ln for ln in result.budget.lines if ln.category.value == parts[2]), None)
        if line is None:
            return None
        return "OFFICIAL" if line.basis.value == "QUOTED" else "ESTIMATED"
    return None


def score_labels(brief: Brief, rec: RunRecord) -> dict[str, Score]:
    out: dict[str, Score] = {}
    for key, want in brief.expected.labels.items():
        out = merge(out, _one(brief, _resolve_label(rec.result, key) == want))
    return out


# ----------------------------------------------------------------------------- provenance


def score_provenance(brief: Brief, rec: RunRecord) -> tuple[dict[str, Score], int]:
    urls = list(iter_urls(rec.result))
    prov = Provenance(rec.provenance_urls)  # same match as the app: normalised, with the no-query fallback
    score = Score(sum(u in prov for u in urls), len(urls))
    return ({brief.expected.basis: score} if urls else {}), rec.dropped_urls


# ----------------------------------------------------------------------------- honesty


def _codes(result: PlanResult) -> set[str]:
    codes = {w.code for w in result.overview.warnings}
    if result.flights and result.flights.flight_notice:  # sections.py FlightSection.flight_notice (code only, no severity)
        codes.add(result.flights.flight_notice.code.value)
    stack: list[Any] = [result.model_dump(mode="json", exclude={"overview"})]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("code"), str) and "severity" in node:
                codes.add(node["code"])
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return codes


def score_honesty(brief: Brief, rec: RunRecord) -> dict[str, Score]:
    codes = _codes(rec.result)
    out: dict[str, Score] = {}
    for code in brief.expected.must_say:
        out = merge(out, _one(brief, code in codes))
    return out


# ----------------------------------------------------------------------------- budget


def score_budget(brief: Brief, rec: RunRecord) -> dict[str, Score]:
    budget = rec.result.budget
    out: dict[str, Score] = {}
    if brief.expected.cost_tier is not None:
        got = budget.cost_tier.value if budget and budget.cost_tier else None
        out = merge(out, _one(brief, got == brief.expected.cost_tier))
    if brief.expected.lean_expected is not None:
        out = merge(out, _one(brief, (budget is not None and budget.lean_plan is not None) == brief.expected.lean_expected))
    return out
