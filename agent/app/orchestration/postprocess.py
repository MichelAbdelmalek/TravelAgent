"""Assemble the final PlanResult: deterministic warnings/timeline, synthesis merge, provenance, status."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel

from app.jobs.store import Job
from app.models.brief import TripBrief
from app.models.common import (
    DataSource,
    JobStatus,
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
    EssentialsSection,
    FlightSection,
    HotelSection,
    ItinerarySection,
    Requirement,
    TimelineCategory,
    TimelineItem,
    VisaSection,
)
from app.orchestration.fallbacks import deterministic_overview, minors_warning
from app.services.link_policy import OfficialDomains, process_links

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


def visa_lead(req: PlanRequest, brief: TripBrief, visa: VisaSection | None, today: date) -> tuple[list[Warning_], list[TimelineItem], date | None]:
    warnings: list[Warning_] = []
    items: list[TimelineItem] = []
    if visa is None or visa.processing_time is None or visa.processing_time.typical_days_max is None:
        return warnings, items, None
    needers = [t.traveler_ref for t in visa.per_traveler if t.requirement in _VISA_LEAD_REQ]
    if not needers:
        return warnings, items, None
    start = brief.resolved_dates.start_date
    due = start - timedelta(days=visa.processing_time.typical_days_max + 14)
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
    ins_due = max(today, (visa_due - timedelta(days=3)) if visa_due else start - timedelta(days=30))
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


def _dedupe_warnings(ws: list[Warning_]) -> list[Warning_]:
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    out = []
    for w in ws:
        k = (w.code, w.message, tuple(w.traveler_refs))
        if k not in seen:
            seen.add(k)
            out.append(w)
    return sorted(out, key=lambda w: _SEVERITY_ORDER[w.severity])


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
) -> PlanResult:
    today = today or date.today()
    visa = sections.get(Section.VISA)
    assert visa is None or isinstance(visa, VisaSection)

    pass_w = passport_warnings(req, brief)
    lead_w, det_items = deterministic_timeline(req, brief, visa, bool(pass_w), today)  # type: ignore[arg-type]

    warnings = [*job.warnings, *(extra_warnings or []), *pass_w, *lead_w]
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
        highlights = synth.overview.highlights[:6]
    else:
        title, summary = deterministic_overview(req, brief)
        highlights = []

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
    if budget is not None and synth is not None and budget.status in (BudgetStatus.OVER, BudgetStatus.WITHIN):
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
    used_places = any(getattr(sections.get(s), "attribution", None) for s in (Section.ITINERARY, Section.DINING))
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
    )


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)
