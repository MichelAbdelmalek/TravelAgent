"""A13 Part 2: gap detection for "ask only what is missing" (A13.P2.2). The detectors are pure.

`detect_gaps` and `apply_answer` do no I/O, import no settings and log nothing. `gap_facts` is the one impure adapter
(bundled visa data only, plus a cached FX rate bounded by `HITL_FX_TIMEOUT_S`). Question text is never produced here:
the agent sends codes, choice ids and ISO2 codes only (A13.P2.3). Every default choice equals today's behaviour.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from app.models.brief import TripBrief
from app.models.common import BudgetItem, BudgetScope, DatesMode, DietTag, ResidenceStatus, Section
from app.models.request import PlanRequest

if TYPE_CHECKING:  # the scan module imports this one
    from app.services.flight_date_scan import DateOption, ScanOutcome

HITL_FX_TIMEOUT_S = 5.0
MAX_CHOICES = 6


class GapCode(StrEnum):
    DATES_FLIGHT = "DATES_FLIGHT"  # contract 1.15: dated flight price options from the flexible-dates scan
    PASSPORT_CHOICE = "PASSPORT_CHOICE"
    RESIDENCE_STATUS = "RESIDENCE_STATUS"
    DATES_START = "DATES_START"
    BUDGET_SCOPE = "BUDGET_SCOPE"
    DIET_OTHER = "DIET_OTHER"


GAP_PRIORITY = (
    GapCode.DATES_FLIGHT,
    GapCode.PASSPORT_CHOICE,
    GapCode.RESIDENCE_STATUS,
    GapCode.DATES_START,
    GapCode.BUDGET_SCOPE,
    GapCode.DIET_OTHER,
)

_RESIDENCE_IDS = ("PERMANENT_RESIDENT", "RESIDENCE_PERMIT", "STUDENT_PERMIT", "WORK_PERMIT")
_DIET_IDS = ("VEGETARIAN", "VEGAN", "HALAL", "KOSHER", "GLUTEN_FREE")


@dataclass(frozen=True)
class Choice:
    id: str
    country: str | None = None
    date_option: DateOption | None = None  # DATES_FLIGHT only: the dated price option behind this choice


@dataclass(frozen=True)
class GapFacts:
    entry_by_nat: Mapping[str, Mapping[str, str]]  # traveller ref -> {ISO2 -> EntryType value}
    residence_may_change: bool
    mid_ground_usd_pppn: float | None
    usd_per_unit: float | None
    flight_usd_total: float | None
    nights: int


@dataclass(frozen=True)
class Gap:
    code: GapCode
    traveler_ref: str | None
    choices: tuple[Choice, ...]
    default_choice: str
    dates_checked: int | None = None  # DATES_FLIGHT only
    dates_priced: int | None = None


# Fixed short labels for the INFO notice. PASSPORT_CHOICE never names a country (A13.P2.3).
_LABELS: dict[GapCode, dict[str, str]] = {
    GapCode.DATES_START: {
        "start": "trip starts at the start of your window",
        "middle": "trip starts in the middle of your window",
        "end": "trip starts at the end of your window",
    },
    GapCode.BUDGET_SCOPE: {"TOTAL": "budget is for the whole group", "PER_PERSON": "budget is for each person"},
    GapCode.RESIDENCE_STATUS: {"visitor": "you hold no residence document there"},
    GapCode.DIET_OTHER: {"none": "no restriction for restaurants"},
}


def answer_label(gap: Gap, choice_id: str) -> str:
    """Fixed short label for HITL_ANSWER_APPLIED (no country, no value from the request)."""
    if gap.code == GapCode.PASSPORT_CHOICE:
        if choice_id == "best":
            return f"the easiest entry rules for traveller {gap.traveler_ref}"
        return f"the passport you chose for traveller {gap.traveler_ref}"
    if gap.code == GapCode.RESIDENCE_STATUS and choice_id != "visitor":
        return "the residence document you chose"
    if gap.code == GapCode.DIET_OTHER and choice_id != "none":
        return "the diet you chose"
    if gap.code == GapCode.DATES_FLIGHT:
        return "the trip dates you chose"
    return _LABELS.get(gap.code, {}).get(choice_id, "your answer")


def _sections(req: PlanRequest) -> set[Section]:
    return set(req.options.sections)


def slack_days(req: PlanRequest) -> int | None:
    d = req.dates
    if d.mode != DatesMode.FLEXIBLE or not (d.window_start and d.window_end and d.length_days):
        return None
    return (d.window_end - d.window_start).days + 1 + (d.flex_days or 0) - d.length_days


_slack = slack_days  # old name kept as an alias


def _passport_gap(req: PlanRequest, facts: GapFacts) -> Gap | None:
    if Section.VISA not in _sections(req):
        return None
    dest = req.destination.country
    for t in sorted(req.travelers, key=lambda x: x.ref):
        nats = list(dict.fromkeys(t.nationalities))
        if len(nats) < 2 or dest in nats:
            continue
        types = facts.entry_by_nat.get(t.ref) or {}
        if len({types.get(n, "UNKNOWN") for n in nats}) < 2:
            continue
        choices = tuple(Choice(f"nat_{i}", n) for i, n in enumerate(nats, 1)) + (Choice("best"),)
        return Gap(GapCode.PASSPORT_CHOICE, t.ref, choices, "best")
    return None


def _residence_gap(req: PlanRequest, facts: GapFacts) -> Gap | None:
    if Section.VISA not in _sections(req) or req.residence.status != ResidenceStatus.OTHER:
        return None
    if any(req.residence.country in t.nationalities for t in req.travelers) or not facts.residence_may_change:
        return None
    choices = tuple(Choice(i) for i in _RESIDENCE_IDS) + (Choice("visitor"),)
    return Gap(GapCode.RESIDENCE_STATUS, None, choices, "visitor")


def _dates_gap(req: PlanRequest, min_slack: int) -> Gap | None:
    slack = _slack(req)
    if slack is None or slack < min_slack:
        return None
    return Gap(GapCode.DATES_START, None, (Choice("start"), Choice("middle"), Choice("end")), "start")


def dates_flight_gap(outcome: ScanOutcome) -> Gap | None:
    """DATES_FLIGHT from a finished scan: one choice per option (`d_YYYYMMDD`), default the cheapest. None below two."""
    opts = list(outcome.options)[:MAX_CHOICES]
    if len(opts) < 2:
        return None
    choices = tuple(Choice(f"d_{o.price.start:%Y%m%d}", date_option=o) for o in opts)
    cheapest = min(opts, key=lambda o: (o.price.price.amount, o.price.start))
    return Gap(
        GapCode.DATES_FLIGHT, None, choices, f"d_{cheapest.price.start:%Y%m%d}",
        dates_checked=outcome.checked, dates_priced=len(outcome.priced),
    )


def _budget_gap(req: PlanRequest, facts: GapFacts, tier_ratio: float) -> Gap | None:
    n = len(req.travelers)
    if Section.BUDGET not in _sections(req) or n < 2 or req.budget.scope != BudgetScope.TOTAL:
        return None
    mid, fx, nights = facts.mid_ground_usd_pppn, facts.usd_per_unit, facts.nights
    if not mid or not fx or nights <= 0:
        return None
    a = float(req.budget.amount) * fx
    f = facts.flight_usd_total or 0.0
    r_total = (a - f) / (n * nights) / mid
    r_pp = (a * n - f) / (n * nights) / mid
    if not r_total < tier_ratio <= r_pp:
        return None
    return Gap(GapCode.BUDGET_SCOPE, None, (Choice("TOTAL"), Choice("PER_PERSON")), "TOTAL")


def _diet_gap(req: PlanRequest) -> Gap | None:
    d = req.dietary
    if Section.DINING not in _sections(req) or list(d.tags) != [DietTag.OTHER] or d.notes or d.allergies:
        return None
    return Gap(GapCode.DIET_OTHER, None, tuple(Choice(i) for i in _DIET_IDS) + (Choice("none"),), "none")


def detect_gaps(
    req: PlanRequest, facts: GapFacts, *, enabled: frozenset[GapCode], dates_min_slack_days: int, tier_ratio: float
) -> list[Gap]:
    """Gaps in GAP_PRIORITY order. The caller asks only the first one."""
    found: dict[GapCode, Gap | None] = {
        GapCode.PASSPORT_CHOICE: _passport_gap(req, facts) if GapCode.PASSPORT_CHOICE in enabled else None,
        GapCode.RESIDENCE_STATUS: _residence_gap(req, facts) if GapCode.RESIDENCE_STATUS in enabled else None,
        GapCode.DATES_START: _dates_gap(req, dates_min_slack_days) if GapCode.DATES_START in enabled else None,
        GapCode.BUDGET_SCOPE: _budget_gap(req, facts, tier_ratio) if GapCode.BUDGET_SCOPE in enabled else None,
        GapCode.DIET_OTHER: _diet_gap(req) if GapCode.DIET_OTHER in enabled else None,
    }
    return [g for c in GAP_PRIORITY if (g := found.get(c)) is not None]  # DATES_FLIGHT comes from the scan, not here


def apply_answer(req: PlanRequest, gap: Gap, choice_id: str) -> PlanRequest:
    """Pure: a re-validated copy of `req` with the answer applied. Unknown choice -> ValueError."""
    ids = [c.id for c in gap.choices]
    if choice_id not in ids:
        raise ValueError("choice not offered")
    data: dict[str, Any] = req.model_dump(mode="json")
    if gap.code == GapCode.PASSPORT_CHOICE:
        if choice_id == "best":
            return req
        country = next(c.country for c in gap.choices if c.id == choice_id)
        for t in data["travelers"]:
            if t["ref"] == gap.traveler_ref:
                t["nationalities"] = [country]
    elif gap.code == GapCode.RESIDENCE_STATUS:
        if choice_id == "visitor":
            return req
        data["residence"]["status"] = choice_id
    elif gap.code == GapCode.DATES_START:
        slack = _slack(req)
        d = req.dates
        if slack is None or d.window_start is None or d.window_end is None:
            return req
        offset = {"start": 0, "middle": slack // 2, "end": slack}[choice_id]
        s = d.window_start + timedelta(days=offset)
        data["dates"]["window_start"] = s.isoformat()
        data["dates"]["window_end"] = max(d.window_end, s).isoformat()
    elif gap.code == GapCode.DATES_FLIGHT:
        picked = next(c.date_option for c in gap.choices if c.id == choice_id)
        slack, d = _slack(req), req.dates
        if picked is None or slack is None or d.window_start is None or d.length_days is None:
            raise ValueError("no dated option for this answer")
        p = picked.price
        if not 0 <= (p.start - d.window_start).days <= slack or p.end != p.start + timedelta(days=d.length_days):
            raise ValueError("option outside the possible dates")
        data["dates"] = {"mode": "EXACT", "start_date": p.start.isoformat(), "end_date": p.end.isoformat()}
    elif gap.code == GapCode.BUDGET_SCOPE:
        data["budget"]["scope"] = choice_id
    elif gap.code == GapCode.DIET_OTHER:
        if choice_id == "none":
            return req
        data["dietary"]["tags"] = [choice_id]
    try:
        return PlanRequest.model_validate(data)
    except ValidationError:
        return req


async def gap_facts(req: PlanRequest, brief: TripBrief, fx: Any) -> GapFacts:
    """Impure adapter: bundled visa data only (no network) and one bounded cached FX lookup."""
    from app.services import budget_tier, passport_index, visa_requirements

    dest = req.destination.country
    entry: dict[str, dict[str, str]] = {}
    for t in req.travelers:
        per: dict[str, str] = {}
        for n in dict.fromkeys(t.nationalities):
            try:
                c = visa_requirements.classify_traveller([n], dest, fetched=None, researched=None)
                per[n] = str(c.entry_type.value)
            except Exception:  # noqa: BLE001 - a lookup failure means "unknown", never a crash
                per[n] = "UNKNOWN"
        entry[t.ref] = per
    try:
        may_change = bool(
            passport_index.residence_may_change_rule(req.residence.country, req.residence.status, [p for t in req.travelers for p in t.prior_visas])
        )
    except Exception:  # noqa: BLE001
        may_change = False
    usd: float | None = None
    try:
        if req.budget.currency.upper() == "USD":
            usd = 1.0
        else:
            r = await asyncio.wait_for(fx.rate(req.budget.currency, "USD"), HITL_FX_TIMEOUT_S)
            usd = float(r.rate) if r is not None else None
    except Exception:  # noqa: BLE001
        usd = None
    mid = budget_tier.mid_daily_ground_usd(req, brief)
    flights = budget_tier.flight_usd_for_tier(req, brief, None, usd) if BudgetItem.FLIGHTS in req.budget.covers else None
    nights = sum(max(0, s.nights) for s in brief.city_plan)
    return GapFacts(entry, may_change, mid, usd, flights, nights)
