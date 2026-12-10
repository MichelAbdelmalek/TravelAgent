"""Applies one pasted entry rule to one finished plan (visa paste, option B).

The paste may change the answer for THIS plan only: it is labelled "from the page you pasted", its confidence is capped
at MEDIUM, a person-confirmed row still wins (with the existing MEDIUM "may have changed" warning), and nothing is saved to
the KB, the result cache or the logs. Never raises for bad input; the text and the URL are never logged.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from app.config import Settings
from app.jobs.store import Job
from app.models.common import Confidence, FactOrigin, FactRef, FactSourceKind, Severity, Warning_
from app.models.paste import PasteEntryResult
from app.models.sections import BudgetStatus, Requirement, VisaSection
from app.orchestration import hybrid
from app.orchestration.postprocess import refresh_visa_dates
from app.services import paste_entry
from app.services.budget import intercity_warning, without_visa_fee
from app.services.free_movement import free_movement
from app.services.link_policy import OfficialDomains
from app.services.paste_extract import official_host_for
from app.services.visa_checklist import W_FUNDS, apply_budget
from app.tools.entry_research import ResearchedEntry, pair_key

logger = logging.getLogger(__name__)

MAX_PASTES = 6
_INTERCITY_CODES = ("BUDGET_INTERCITY_MAY_NOT_FIT", "BUDGET_INTERCITY_MISSING")
_SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2, Severity.INFO: 3}
NOTICE_CODE = "VISA_PASTE_APPLIED"
NOTICE_TEXT = (
    "A page you pasted changed the entry answer for this plan only. The overview above was written before your paste and "
    "may not reflect it. The visa checklist dates and visa warnings were recomputed. The visa fee line in the budget is "
    "removed only when nobody needs a visa fee any more; otherwise it keeps its earlier figure."
)
NEEDS_TEXT = {
    paste_entry.PasteMissing.NATIONALITY_NOT_NAMED: "The pasted text does not name this nationality. Paste the part of the page that does.",
    paste_entry.PasteMissing.RULE_NOT_CLEAR: "The pasted text names this nationality but does not say clearly whether a visa is needed. Paste the sentence or table row that does.",
    paste_entry.PasteMissing.CONFLICTING_SENTENCES: "The pasted text says two different things for this nationality. Paste only the part for ordinary passports.",
}
REJECT = {
    "NO_PLAN": "This plan is not ready or its data has expired.",
    "NO_INPUTS": "The visa section of this plan was not built from live data (a fallback was used), so a pasted page cannot be applied. Run the plan again, then paste.",
    "NOT_IN_PARTY": "No traveller in this plan holds that nationality.",
    "RULE_PAIR": "This entry is answered by a rule (own country or EU/EEA/Swiss free movement); a pasted page cannot change it.",
    "TOO_MANY": "Too many pasted pages for this plan.",
    "NOT_OFFICIAL": "The link is not an official government page for this destination.",
}


def _rejected(why: str) -> PasteEntryResult:
    return PasteEntryResult(status="REJECTED", reason=REJECT[why])


def _comparison(before: VisaSection, after: VisaSection, holders: set[str]) -> str:
    final = [t for t in after.per_traveler if t.traveler_ref in holders]
    if any(t.fact is None or not t.fact.via_paste for t in final):
        return "CONFIRMED_ROW_KEPT"
    prior = [t for t in before.per_traveler if t.traveler_ref in holders]
    if any(t.fact is None or t.requirement is Requirement.UNKNOWN for t in prior):
        return "NO_ROW"
    if any(t.fact is not None and (t.fact.draft or t.fact.stale) for t in prior):
        return "REPLACED_DRAFT"
    return "NO_CONFLICT"


def apply_entry_paste(
    job: Job, nationality: str, source_url: str, text: str, *, official: OfficialDomains, settings: Settings,
    today: date | None = None, kb: Any = hybrid._AUTO, index: Any = hybrid._AUTO,  # noqa: SLF001 - kb/index: test seam
) -> PasteEntryResult:
    with job.paste_lock:  # two pastes on one plan never interleave
        return _apply(job, nationality, source_url, text, official=official, settings=settings, today=today, kb=kb, index=index)


def _apply(
    job: Job, nationality: str, source_url: str, text: str, *, official: OfficialDomains, settings: Settings,
    today: date | None, kb: Any, index: Any,
) -> PasteEntryResult:
    day = today or date.today()
    result, inputs, ctx = job.result, job.visa_inputs, job.visa_context
    if result is None or result.visa is None:
        return _rejected("NO_PLAN")
    if inputs is None or ctx is None:
        return _rejected("NO_INPUTS")
    req, brief = ctx
    nat, dest = nationality.strip().upper(), req.destination.country
    def rule(n: str) -> bool:
        return n == dest.upper() or free_movement(n, dest)

    held = [{n.upper() for n in t.nationalities} for t in req.travelers]
    if not any(nat in ns for ns in held):
        return _rejected("NOT_IN_PARTY")
    # a traveller who also holds a rule passport is already answered; only the others can be helped by a paste
    holders = {t.ref for t, ns in zip(req.travelers, held, strict=True) if nat in ns and not any(rule(n) for n in ns)}
    if not holders or rule(nat):
        return _rejected("RULE_PAIR")
    key = pair_key(nat, dest)
    if key not in job.pasted and len(job.pasted) >= MAX_PASTES:
        return _rejected("TOO_MANY")
    host = official_host_for(source_url, dest, official)
    if host is None:
        return _rejected("NOT_OFFICIAL")
    read = paste_entry.read_entry(text, nat)
    if not read.found or read.entry_type is None:
        why = read.missing[0] if read.missing else paste_entry.PasteMissing.RULE_NOT_CLEAR
        return PasteEntryResult(
            status="NEEDS_MORE", reason=NEEDS_TEXT[why], missing=[m.value for m in read.missing], source_host=host
        )
    entry = ResearchedEntry(
        nationality=nat, destination=dest, entry_type=read.entry_type, max_stay_days=read.max_stay_days,
        fact=FactRef(
            origin=FactOrigin.RESEARCHED, source_kind=FactSourceKind.OFFICIAL, source=None, last_checked=day,
            confidence=Confidence.MEDIUM, via_paste=True, quote=read.quote,
        ),
    )
    pasted = {**job.pasted, key: entry}
    section, warns = hybrid.rebuild_visa_section(req, brief, official, inputs, pasted, settings=settings, today=day, kb=kb, index=index)
    # every paste starts from the budget as it was before the first paste (kept in memory only), so a later paste can
    # bring a dropped fee line back
    original = job.budget_original or result.budget
    budget = original
    if budget is not None:
        budget = without_visa_fee(budget, section, req=req, brief=brief)  # nobody needs a fee any more: the line and its share of the totals go
    if budget is not None:
        try:
            section, bw = apply_budget(section, budget)
            warns = [*warns, *bw]
        except Exception as exc:  # noqa: BLE001 - informational only, like the first build
            logger.info("visa_budget_info_failed", extra={"event": "visa_budget_info_failed", "reason": type(exc).__name__})
    still_over = budget is None or budget.status is BudgetStatus.OVER
    notice = Warning_(severity=Severity.INFO, code=NOTICE_CODE, message=NOTICE_TEXT)
    old = job.visa_warnings or list(inputs.warnings)
    comparison = _comparison(result.visa, section, holders)
    current_timeline = result.checklist.timeline if result.checklist else []
    refresh = comparison != "CONFIRMED_ROW_KEPT"  # the confirmed answer stands: its dates and lead-time warning stay as they were
    lead_w, timeline = refresh_visa_dates(current_timeline, req, brief, section, day) if refresh else ([], current_timeline)
    budget_changed = budget is not result.budget  # also true when a later paste restores the original
    ic_w = intercity_warning(brief, budget) if budget_changed and budget is not None else None

    # nothing changed when a confirmed row won: keep an earlier notice, add none
    had_notice = any(w.code == NOTICE_CODE for w in result.overview.warnings)
    want_notice = comparison != "CONFIRMED_ROW_KEPT" or had_notice

    gone = (W_FUNDS, NOTICE_CODE, *(("VISA_LEAD_TIME",) if refresh else ()), *(_INTERCITY_CODES if budget_changed else ()))

    def swap(current: list[Warning_], *, overview: bool = False) -> list[Warning_]:
        kept = [w for w in current if w not in old and w.code not in gone and not (w.code == "BUDGET_OVER" and not still_over)]
        # the rebuilt section has the rule-based explanation, and an answered row is no longer "unavailable"
        drop = {"VISA_EXPLAIN_AI_WRITTEN"} | (set() if any(t.requirement is Requirement.UNKNOWN for t in section.per_traveler) else {"ENTRY_DATA_UNAVAILABLE"})
        merged = [w for w in [*kept, *warns, *lead_w, *([notice] if want_notice else [])] if w.code not in drop]
        if overview and ic_w is not None:
            merged.append(ic_w)
        if overview and budget is not None and budget.status is BudgetStatus.OVER and not any(w.code == "BUDGET_OVER" for w in merged):
            # a later paste put the fee line back and the plan is over budget again
            merged.append(Warning_(severity=Severity.MEDIUM, code="BUDGET_OVER", message="The estimated in-scope cost exceeds the budget."))
        return sorted(merged, key=lambda w: _SEVERITY_ORDER[w.severity])  # stable: the order the plan uses

    job.pasted = pasted
    job.visa_warnings = [*warns]
    result.visa = section
    result.budget = budget
    job.budget_original = original
    if result.checklist is not None:
        result.checklist.timeline = timeline
    result.overview.warnings = swap(result.overview.warnings, overview=True)
    job.warnings = swap(job.warnings)
    logger.info("visa_paste_applied", extra={"event": "visa_paste_applied", "status": comparison})
    return PasteEntryResult(
        status="APPLIED", entry=read.entry_type.value, max_stay_days=read.max_stay_days, quote=read.quote,
        source_host=host, comparison=comparison,
    )
