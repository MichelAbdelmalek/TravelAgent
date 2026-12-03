"""The optional LEAN_TEXT step (A7.2): one short paragraph that introduces the lean plan.

The payload holds the formatted totals, the shares, the trade-off codes and city and country names only (no
traveller names, no free text, no URLs). The model's paragraph is accepted only when it has no URL, domain, markup or
emoji, is at most 400 characters, and every number in it appears in the payload. Any failure drops the text: the
deterministic statements always render, the paragraph is additional and labelled AI-generated.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.agents.base import _load_prompt
from app.agents.runtime import extract_json
from app.models.sections import BudgetSection
from app.orchestration.synthesizer import clean_llm_text
from app.services import lean_plan as lp

MAX_CHARS = 400
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿]")


def _digits(token: str) -> str:
    return token.replace(",", "").split(".")[0].lstrip("0") or "0"


def payload(b: BudgetSection, language: str, cities: list[str], country: str) -> tuple[dict[str, Any], set[str]]:
    """(facts, allowed numbers). Only formatted figures the page also shows, codes and place names."""
    plan = b.lean_plan
    assert plan is not None
    ccy = b.currency
    facts: dict[str, Any] = {
        "currency": ccy,
        "budget": lp.money_text(b.budget_total.amount, ccy),
        "plan_total": lp.money_text(b.total_in_scope.amount, ccy),
        "plan_budget_pct": lp.pct(b.total_in_scope.amount, b.budget_total.amount),
        "lean_total": lp.money_text(plan.total_in_scope.amount, ccy),
        "lean_budget_pct": lp.pct(plan.total_in_scope.amount, b.budget_total.amount),
        "lean_fits": bool(plan.fits),
        "shorter_trip_nights": plan.shorter_trip.new_nights if plan.shorter_trip is not None else None,
        "trade_off_codes": [t.code.value for t in plan.trade_offs],
        "destination": country[:60],
        "cities": [c[:40] for c in cities],
        "output_language": language,
    }
    allowed: set[str] = set()
    for key in ("budget", "plan_total", "lean_total", "plan_budget_pct", "lean_budget_pct", "shorter_trip_nights"):
        for tok in _NUM.findall(str(facts[key])):
            allowed.add(_digits(tok))
    return facts, allowed


def build_prompt(facts: dict[str, Any], today: str, language: str) -> tuple[str, str]:
    system = _load_prompt("lean_text.md").replace("{today}", today).replace("{output_language}", language)
    return system, f"<lean_facts>\n{json.dumps(facts, ensure_ascii=False)}\n</lean_facts>\nWrite the paragraph now."


def schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"paragraph": {"type": "string"}},
        "required": ["paragraph"],
        "additionalProperties": False,
    }


_SHORTER = re.compile(r"(?i)\b(shorter|fewer (?:days|nights)|cut .{0,20}nights?|reduce .{0,20}(?:days|nights|trip)|change .{0,20}dates)\b")
_PCT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*%")
_PLAN_PCT = re.compile(r"(?i)(planned total|of the plan)")


def _semantic_ok(para: str, facts: dict[str, Any]) -> bool:
    """A8.9b (only used when LEAN_TEXT is re-enabled): not just 'is the number grounded' but 'what does it refer to'."""
    if facts.get("shorter_trip_nights") is None and _SHORTER.search(para):
        return False  # the dates are unchanged: no talk of a shorter trip unless a shorter-trip figure is in the payload
    toks = para.split()
    for m in _PCT.finditer(para):
        if _digits(m.group(1)) != _digits(str(facts.get("lean_budget_pct", ""))):
            return False  # a percentage must be the lean share of the budget
        tail = para[m.end(): m.end() + 80].split()[:6]
        if not any("budget" in t.lower() for t in tail):
            return False  # and it must say it is of the budget
        around = para[max(0, m.start() - 30): m.end() + 30]
        if _PLAN_PCT.search(around):
            return False  # never next to "planned total" / "of the plan"
    return bool(toks)


def validate(text: str, allowed: set[str], facts: dict[str, Any] | None = None) -> str | None:
    """The paragraph, or None. No URL, domain, markup or emoji; at most 400 characters; every number grounded; with
    `facts` also what the numbers refer to (see `_semantic_ok`)."""
    data = extract_json(text)
    raw = data.get("paragraph") if isinstance(data, dict) else None
    if not isinstance(raw, str):
        return None
    para = " ".join(raw.split())
    if not para or len(para) > MAX_CHARS or _EMOJI.search(para):
        return None
    if clean_llm_text(para, MAX_CHARS * 4) != para.strip("\"'"):
        return None  # a URL, a domain, HTML or markdown was removed: reject rather than repair
    if any(_digits(tok) not in allowed for tok in _NUM.findall(para)):
        return None
    if facts is not None and not _semantic_ok(para, facts):
        return None
    return para
