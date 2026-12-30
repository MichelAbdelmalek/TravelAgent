"""Task 7: the labeled eval briefs in agent/eval/briefs/ (hand-written expectations, see each brief's `notes`)."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import yaml

from app.models.result import PlanResult
from eval.harness import NoNetwork, RuleOnlyLLM, run_brief
from eval.schema import CONFIRMED_ROWS, load_briefs

AGENT_DIR = Path(__file__).resolve().parents[1]
BRIEFS_DIR = AGENT_DIR / "eval" / "briefs"
DATA_DIR = AGENT_DIR / "app" / "data"

REQUIRED_AXES = frozenset({
    "confirmed_lb", "confirmed_eg", "confirmed_us", "free_movement", "mixed_party", "under_budget", "over_budget_lean",
    "budget_cutoff", "diet_vegetarian", "diet_vegan", "diet_other", "dates_fixed", "dates_flexible", "arranged_stay",
    "passport_expiring", "no_origin_airport", "unknown_route", "unsupported_route", "sparse_optional",
    "two_nationalities", "unconfirmed_pair",
})
_FILE = re.compile(r"^(b\d{2})_[a-z0-9_]+\.yaml$")


def test_briefs_load_and_cover_axes():
    briefs = load_briefs(BRIEFS_DIR)
    assert 20 <= len(briefs) <= 30
    assert [b.id for b in briefs] == [f"b{i:02d}" for i in range(1, len(briefs) + 1)]

    files = sorted(p.name for p in BRIEFS_DIR.iterdir() if p.is_file())
    assert len(files) == len(briefs)
    for name in files:
        m = _FILE.match(name)
        assert m, f"bad brief file name {name}"
        raw = yaml.safe_load((BRIEFS_DIR / name).read_text(encoding="utf-8"))
        assert raw["id"] == m.group(1), name
        for ref, t in (raw["expected"].get("per_traveler") or {}).items():
            # a literal ISO date in the YAML (parsed to a date), never a string or an expression
            assert t.get("apply_by") is None or type(t["apply_by"]) is date, f"{name} {ref}: apply_by must be a literal date"

    axes = {a for b in briefs for a in b.axes}
    assert REQUIRED_AXES <= axes, f"axes without a brief: {sorted(REQUIRED_AXES - axes)}"
    assert axes <= REQUIRED_AXES, f"unknown axis tags: {sorted(axes - REQUIRED_AXES)}"

    used = {r for b in briefs for r in b.confirmed_rows}
    assert CONFIRMED_ROWS <= used, f"confirmed rows in no brief: {sorted(CONFIRMED_ROWS - used)}"

    for b in briefs:
        if b.expected.basis == "confirmed":
            assert b.confirmed_rows, f"{b.id}: a confirmed brief must name the confirmed rows it rests on"
        else:
            assert not b.confirmed_rows, f"{b.id}: confirmed_rows is only for confirmed briefs"
        assert b.notes.strip(), f"{b.id}: notes must say which rule or row each expectation rests on"
        refs = {t["ref"] for t in b.request["travelers"]}
        assert set(b.expected.per_traveler) == refs, f"{b.id}: per_traveler must list every traveller ref"


def _checked_by(path: Path, key: str) -> dict[str, str | None]:
    rows = yaml.safe_load(path.read_text(encoding="utf-8"))[key]
    return {r["id"]: r.get("checked_by") for r in rows}


def test_confirmed_basis_rows_are_person_checked():
    rows = _checked_by(DATA_DIR / "visa_requirements.yaml", "requirements") | _checked_by(DATA_DIR / "visa_centres.yaml", "centres")
    for rid in sorted(CONFIRMED_ROWS):
        assert rid in rows, f"{rid} is not in the curated data"
        assert rows[rid] == "person", f"{rid} is not person-confirmed (checked_by={rows[rid]!r})"


async def test_every_brief_runs_offline():
    """Every brief runs through the real pipeline offline (one event loop, rule-only model, no socket)."""
    for b in load_briefs(BRIEFS_DIR):
        with NoNetwork() as guard:
            rec = await run_brief(b, llm=RuleOnlyLLM())
        assert isinstance(rec.result, PlanResult), b.id
        assert guard.attempts == [], f"{b.id}: network attempts {guard.attempts}"
