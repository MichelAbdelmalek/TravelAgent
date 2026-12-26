"""Assemble the final PlanResult: deterministic warnings/timeline, synthesis merge, provenance, status."""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from app.config import get_settings
from app.jobs.store import Job
from app.models.brief import TripBrief
from app.models.common import (
    DataSource,
    JobStatus,
    Money,
    Section,
    SectionStatus,
    Severity,
    Source,
    TimelineKind,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.result import (
    DISCLAIMER,
    CityPlan,
    DataSources,
    Overview,
    PlanResult,
    SynthesisDraft,
)
from app.models.sections import (
    BudgetSection,
    BudgetStatus,
    ChecklistSection,
    DiningSection,
    EmergencyNumber,
    EssentialsSection,
    FlightSection,
    HotelSection,
    ItinerarySection,
    PlacesToVisitSection,
    Requirement,
    TimelineCategory,
    TimelineItem,
    TransitPass,
    VisaSection,
)
from app.orchestration import tabs
from app.orchestration.fallbacks import (
    deterministic_overview,
    minors_warning,
    open_jaw_suggestion,
    trip_title,
)
from app.services import country_facts, visa_deadlines
from app.services.day_plan import skipped_transfer_dates
from app.services.link_policy import OfficialDomains, make_source, process_links

logger = logging.getLogger(__name__)

_SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2, Severity.INFO: 3}
_VISA_LEAD_REQ = {Requirement.VISA_REQUIRED, Requirement.EVISA, Requirement.ETA_REQUIRED}


def passport_warnings(req: PlanRequest, brief: TripBrief) -> list[Warning_]:
    end = brief.resolved_dates.end_date
    out: list[Warning_] = []
    for t in req.travelers:
        if t.passport_expiry < end + timedelta(days=91):
            out.append(
                Warning_(
                    severity=Severity.HIGH,
                    code="PASSPORT_VALIDITY",
                    message="Passport expires less than 3 months after the trip ends. Many destinations (including Schengen) require more validity.",
                    traveler_refs=[t.ref],
                )
            )
        elif t.passport_expiry < end + timedelta(days=183):
            out.append(
                Warning_(
                    severity=Severity.MEDIUM,
                    code="PASSPORT_VALIDITY",
                    message="Passport expires within 6 months after the trip ends. Some countries and airlines require 6 months of validity.",
                    traveler_refs=[t.ref],
                )
            )
    return out


def visa_lead(req: PlanRequest, brief: TripBrief, visa: VisaSection | None, today: date, settings: Any | None = None) -> tuple[list[Warning_], list[TimelineItem], date | None]:
    warnings: list[Warning_] = []
    items: list[TimelineItem] = []
    if visa is None or visa.processing_time is None or visa.processing_time.typical_days_max is None:
        return warnings, items, None
    needers = [t.traveler_ref for t in visa.per_traveler if t.requirement in _VISA_LEAD_REQ]
    if not needers:
        return warnings, items, None
    start = brief.resolved_dates.start_date
    pt = visa.processing_time
    dl = visa_deadlines.compute(start, pt.typical_days_min, pt.typical_days_max, today, settings or get_settings())
    due = dl.book_by  # A7.7d: the same function the checklist timeline reads
    link = visa.application.appointment_link if visa.application else None
    if due < today + timedelta(days=7):
        warnings.append(
            Warning_(
                severity=Severity.HIGH,
                code="VISA_LEAD_TIME",
                message=(
                    "Visa processing may not finish before departure. Apply as soon as possible"
                    if due < today
                    else f"Book the visa appointment by {due.isoformat()}"
                ),
                traveler_refs=needers,
            )
        )
    items.append(
        TimelineItem(
            due_date=max(due, today),
            relative=f"T-{(start - max(due, today)).days}d",
            task="Book visa appointment and prepare documents",
            category=TimelineCategory.VISA,
            traveler_refs=needers,
            link=link,
        )
    )
    return warnings, items, max(due, today)


def visa_timeline_items(visa: VisaSection | None, start: date, today: date, existing: list[TimelineItem]) -> list[TimelineItem]:
    """Dated visa steps (A3.4.3) merged into the checklist timeline with category VISA, de-duplicated by task and date."""
    if visa is None or not visa.timeline:
        return []
    needers = [t.traveler_ref for t in visa.per_traveler if t.requirement in _VISA_LEAD_REQ or t.requirement == Requirement.UNKNOWN]
    link = visa.application.appointment_link or visa.application.application_form_link if visa.application else None
    seen = {(i.category, i.due_date) for i in existing} | {i.task for i in existing}
    out: list[TimelineItem] = []
    for it in visa.timeline:
        if it.kind == TimelineKind.TRAVEL or (it.kind == TimelineKind.EARLIEST and it.date <= today):
            continue  # the window already opened; the travel day is not a visa task
        due = max(it.date, today)
        task = f"Visa: {it.label}"[:200]
        if task in seen or (TimelineCategory.VISA, due) in seen:
            continue
        seen.add(task)
        out.append(
            TimelineItem(
                due_date=due, relative=f"T-{max(0, (start - due).days)}d", task=task, category=TimelineCategory.VISA,
                traveler_refs=needers, link=link if it.kind != TimelineKind.EARLIEST else None,
            )
        )
    return out


def deterministic_timeline(
    req: PlanRequest, brief: TripBrief, visa: VisaSection | None, passport_warn: bool, today: date
) -> tuple[list[Warning_], list[TimelineItem]]:
    start = brief.resolved_dates.start_date

    def rel(d: date) -> str:
        return f"T-{max(0, (start - d).days)}d"

    warnings, items, visa_due = visa_lead(req, brief, visa, today)
    items.extend(visa_timeline_items(visa, start, today, items))
    if passport_warn:
        items.append(
            TimelineItem(due_date=today, relative=rel(today), task="Check passport validity now", category=TimelineCategory.DOCUMENTS)
        )
    ins_due = max(today, visa_due if visa_due else start - timedelta(days=30))  # not after the appointment date
    items.append(
        TimelineItem(
            due_date=ins_due,
            relative=rel(ins_due),
            task="Buy travel insurance" + (" before the visa appointment" if visa_due else ""),
            category=TimelineCategory.BOOKING,
        )
    )
    return warnings, items


def _merge_timeline(synth: list[TimelineItem], det: list[TimelineItem]) -> list[TimelineItem]:
    keys = {(i.category, i.due_date) for i in synth}
    merged = list(synth) + [i for i in det if (i.category, i.due_date) not in keys]
    return sorted(merged, key=lambda i: (i.due_date is None, i.due_date or date.max))[:40]


_DATED_TASK_PREFIXES = ("Check passport validity now", "Buy travel insurance")


def refresh_visa_dates(
    timeline: list[TimelineItem], req: PlanRequest, brief: TripBrief, visa: VisaSection | None, today: date
) -> tuple[list[Warning_], list[TimelineItem]]:
    """After a pasted entry rule: the dated items that depend on the visa answer (every VISA item, the passport check and the
    insurance item, whose date follows the appointment) are rebuilt from the new section by the same functions the first build
    uses. Returns the new `VISA_LEAD_TIME` warnings and the merged timeline. Pure; nothing is fetched."""
    pass_w = passport_warnings(req, brief)
    lead_w, det = deterministic_timeline(req, brief, visa, bool(pass_w), today)
    kept = [i for i in timeline if i.category != TimelineCategory.VISA and not i.task.startswith(_DATED_TASK_PREFIXES)]
    # a rebuilt item is dropped only when the same task is already there on the same day (not when another item shares its day)
    have = {(i.task, i.due_date) for i in kept}
    merged = kept + [i for i in det if (i.task, i.due_date) not in have]
    return lead_w, sorted(merged, key=lambda i: (i.due_date is None, i.due_date or date.max))[:40]


_RULE_BASED_CODES = ("ITINERARY_RULE_BASED", "DINING_RULE_BASED", "HOTELS_RULE_BASED", "OVERVIEW_RULE_BASED")


def _dedupe_warnings(ws: list[Warning_]) -> list[Warning_]:
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    out = []
    for w in ws:
        k = (w.code, w.message, tuple(w.traveler_refs))
        if k not in seen:
            seen.add(k)
            out.append(w)
    # A12.6: a rule-based notice may exist twice (with and without the fallback reason): keep the longest message
    for code in _RULE_BASED_CODES:
        same = [w for w in out if w.code == code]
        if len(same) > 1:
            best = max(same, key=lambda w: len(w.message))
            out = [w for w in out if w.code != code or w is best]
    return sorted(out, key=lambda w: _SEVERITY_ORDER[w.severity])


def _apply_plug_facts(ess: EssentialsSection, req: PlanRequest) -> None:
    home, dest = country_facts.get(req.residence.country), country_facts.get(req.destination.country)
    if home is None or dest is None or not home.plug_types or not dest.plug_types or ess.power is None:
        return
    ess.power.plug_types = list(dest.plug_types)
    ess.power.adapter_needed_from_residence = country_facts.adapter_needed(req.residence.country, req.destination.country)


def _apply_country_rows(ess: EssentialsSection, req: PlanRequest, brief: TripBrief, job: Job, official: OfficialDomains) -> None:
    """A9.9 / A9.11. Server-built rows from the sourced country-facts table; the AI can never set them. The transit pass
    price is the higher of the prices valid on the first and the last trip day (the same figure the budget uses). The
    emergency and border rows are optional human data (H3, H4): nothing is added when there is no row."""
    dest = req.destination.country
    start, end = brief.resolved_dates.start_date, brief.resolved_dates.end_date
    row = country_facts.transit_pass(dest, start)
    if row is not None:
        price = max(country_facts.pass_price_on(row, start), country_facts.pass_price_on(row, end), key=lambda p: p.amount)
        src = make_source(row.source, f"{row.name} (operator page)", official)
        if src is not None:
            ess.transit_pass = TransitPass(
                name=row.name, price=Money(amount=price.amount, currency=price.currency), period=row.period,
                coverage=row.coverage, source=src, last_checked=row.last_checked,
            )
            job.provenance.add(src.url)
    em = country_facts.emergency_numbers(dest)
    if em and not ess.emergency_numbers:
        ess.emergency_numbers = [EmergencyNumber(service=e.service, number=e.number) for e in em]
        for e in em:
            job.provenance.add(e.source)
            if (esrc := make_source(e.source, "Emergency numbers (official page)", official)) is not None and all(x.url != esrc.url for x in ess.sources):
                ess.sources.append(esrc)
    bn = country_facts.border_note(dest)
    if bn is not None:
        ess.other_entry_requirements.append(f"{bn.text} (checked {bn.last_checked.isoformat()})"[:400])
        job.provenance.add(bn.source)
        bsrc = make_source(bn.source, "Border rules (official page)", official)
        if bsrc is not None and all(x.url != bsrc.url for x in ess.sources):
            ess.sources.append(bsrc)


def assemble(
    *,
    job: Job,
    req: PlanRequest,
    brief: TripBrief,
    sections: dict[Section, BaseModel],
    budget: BudgetSection | None,
    synth: SynthesisDraft | None,
    official: OfficialDomains,
    extra_warnings: list[Warning_] | None = None,
    today: date | None = None,
    places_to_visit: PlacesToVisitSection | None = None,
) -> PlanResult:
    today = today or date.today()
    visa = sections.get(Section.VISA)
    assert visa is None or isinstance(visa, VisaSection)

    ess0 = sections.get(Section.ESSENTIALS)
    if isinstance(ess0, EssentialsSection) and ess0.power is not None:
        _apply_plug_facts(ess0, req)  # A8.10: plug types and the adapter flag come from the table, never the model
    if isinstance(ess0, EssentialsSection):
        _apply_country_rows(ess0, req, brief, job, official)

    fl0 = sections.get(Section.FLIGHTS)
    if isinstance(fl0, FlightSection) and fl0.open_jaw_suggestion is None:
        fl0.open_jaw_suggestion = open_jaw_suggestion(brief, fl0)

    ho0 = sections.get(Section.HOTELS)
    cov_warnings: list[Warning_] = []
    if isinstance(ho0, HotelSection):  # A8.5: no stay is ever silently empty
        cov_urls, cov_warnings = tabs.ensure_hotel_coverage(ho0, official)
        for u in cov_urls:
            job.provenance.add(u)

    pass_w = passport_warnings(req, brief)
    lead_w, det_items = deterministic_timeline(req, brief, visa, bool(pass_w), today)  # type: ignore[arg-type]

    skip_w = [
        Warning_(severity=Severity.INFO, code="SKIP_DATE_TRAVEL_DAY",
                 message=f"{d.isoformat()} is a travel day between cities; the transfer was kept.")
        for d in skipped_transfer_dates(brief)
    ]
    if brief.skip_dates:
        logger.info("skip_dates count=%d", len(brief.skip_dates))  # a count only, never the dates
    warnings = [*job.warnings, *(extra_warnings or []), *pass_w, *lead_w, *cov_warnings, *skip_w]
    mw = minors_warning(req)
    if mw:
        warnings.append(mw)
    if budget is not None and budget.status == BudgetStatus.OVER:
        warnings.append(Warning_(severity=Severity.MEDIUM, code="BUDGET_OVER", message="The estimated in-scope cost exceeds the budget."))

    # synthesis (links validated against everything any agent saw)
    checklist = ChecklistSection()
    if synth is not None:
        process_links(synth.checklist, job.provenance, official)
        checklist = synth.checklist
        warnings.extend(synth.overview.extra_warnings)
    checklist.timeline = _merge_timeline(checklist.timeline, det_items)

    if synth is not None:
        title, summary = synth.overview.title, synth.overview.summary
        highlights = synth.overview.highlights[:7]
    else:
        title, summary = deterministic_overview(req, brief)
        highlights = []
    title = trip_title(req, brief)  # server-built, always (A8.10): the AI title is ignored

    # restaurant assignments
    itinerary = sections.get(Section.ITINERARY)
    dining = sections.get(Section.DINING)
    if synth is not None and isinstance(itinerary, ItinerarySection) and isinstance(dining, DiningSection):
        valid_ids = {r.id for r in dining.restaurants}
        days = {d.day_number: d for d in itinerary.days}
        for a in synth.restaurant_assignments:
            day = days.get(a.day_number)
            if day is not None:
                day.restaurant_ids = [i for i in a.restaurant_ids if i in valid_ids][:3]
    # A6.4 U12: an OVER budget keeps the deterministic tips (cost-table numbers); the model's tips fill in only
    # when there are none, and for WITHIN.
    if (
        budget is not None and synth is not None and budget.status in (BudgetStatus.OVER, BudgetStatus.WITHIN)
        and not (budget.status == BudgetStatus.OVER and budget.savings_tips)
    ):
        budget.savings_tips = synth.savings_tips[:6]

    # sources
    sources: list[Source] = []
    seen_urls: set[str] = set()
    for sec in (sections.get(Section.VISA), sections.get(Section.ESSENTIALS)):
        for s in getattr(sec, "sources", []) or []:
            if s.url not in seen_urls:
                seen_urls.add(s.url)
                sources.append(s)

    # statuses
    status_map: dict[Section, SectionStatus] = {}
    for section in Section:
        if section == Section.BUDGET:
            status_map[section] = job.section_status.get(section, SectionStatus.OK if budget else SectionStatus.SKIPPED)
        elif section == Section.CHECKLIST:
            status_map[section] = (
                SectionStatus.SKIPPED if section not in req.options.sections
                else SectionStatus.OK if synth is not None else SectionStatus.FALLBACK
            )
        else:
            status_map[section] = job.section_status.get(section, SectionStatus.SKIPPED)
    active = [s for s in status_map.values() if s != SectionStatus.SKIPPED]
    overall = JobStatus.SUCCEEDED if all(s == SectionStatus.OK for s in active) else JobStatus.PARTIAL

    fl = sections.get(Section.FLIGHTS)
    ho = sections.get(Section.HOTELS)
    used_places = any(getattr(sections.get(s), "attribution", None) for s in (Section.ITINERARY, Section.DINING)) or (
        isinstance(ho, HotelSection) and ho.data_source is DataSource.GOOGLE_PLACES
    ) or places_to_visit is not None
    return PlanResult(
        job_id=job.job_id,
        generated_at=_now(),
        status=overall,
        section_status=status_map,
        data_sources=DataSources(
            flights=fl.data_source if isinstance(fl, FlightSection) else DataSource.DEEP_LINKS_ONLY,
            hotels=ho.data_source if isinstance(ho, HotelSection) else DataSource.DEEP_LINKS_ONLY,
            places=DataSource.GOOGLE_PLACES if used_places else DataSource.WEB_SEARCH,
        ),
        disclaimer=DISCLAIMER,
        usage=job.usage.snapshot(),
        overview=Overview(
            title=title,
            summary=summary,
            resolved_dates=brief.resolved_dates,
            city_plan=[CityPlan.from_stop(c) for c in brief.city_plan],
            highlights=highlights,
            warnings=_dedupe_warnings(warnings),
        ),
        visa=visa,
        flights=fl if isinstance(fl, FlightSection) else None,
        hotels=ho if isinstance(ho, HotelSection) else None,
        itinerary=itinerary if isinstance(itinerary, ItinerarySection) else None,
        dining=dining if isinstance(dining, DiningSection) else None,
        budget=budget,
        essentials=sections.get(Section.ESSENTIALS) if isinstance(sections.get(Section.ESSENTIALS), EssentialsSection) else None,  # type: ignore[arg-type]
        checklist=checklist if Section.CHECKLIST in req.options.sections else None,
        sources=sources,
        based_on_job_id=job.based_on_job_id,
        places_to_visit=places_to_visit,
    )


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)
