"""Deterministic parts of the orchestration: brief fallback/validation, warnings, assembly."""

import datetime as dt
from datetime import timedelta

import pytest

from app.jobs.store import JobStore
from app.models.common import JobStatus, Section, SectionStatus
from app.models.request import PlanRequest
from app.models.result import PlanResult
from app.models.sections import Requirement
from app.orchestration import fallbacks
from app.orchestration.planner import validate_brief
from app.orchestration.postprocess import assemble, passport_warnings, visa_lead
from app.services.link_policy import load_official_domains

from .conftest import load_example

OFFICIAL = load_official_domains()


def req() -> PlanRequest:
    return PlanRequest.model_validate(load_example("plan-request.json"))


def test_deterministic_brief_is_consistent_and_valid():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    validate_brief(brief, r)
    assert sum(c.nights for c in brief.city_plan) == brief.resolved_dates.nights == 10
    assert [c.city for c in brief.city_plan] == ["Paris", "Nice"]
    assert brief.city_plan[0].check_out == brief.city_plan[1].check_in
    assert brief.schengen_main_destination == "FR"
    assert brief.party.adults == 1 and brief.party.children == 1 and brief.party.children_ages == [7]


def test_validate_brief_rejects_gaps_and_wrong_totals():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    brief.city_plan[1].check_in += timedelta(days=1)
    with pytest.raises(ValueError):
        validate_brief(brief, r)
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    brief.resolved_dates.start_date -= timedelta(days=60)
    brief.resolved_dates.nights += 60
    with pytest.raises(ValueError):
        validate_brief(brief, r)


def test_passport_validity_warnings():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)  # trip ends 2027-05-11
    ws = passport_warnings(r, brief)
    # t2 expires 2027-09-15: more than 3 but less than 6 months after the trip -> MEDIUM
    assert [(w.traveler_refs, w.severity.value) for w in ws] == [(["t2"], "MEDIUM")]


def test_visa_lead_time_warning_and_timeline():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    visa = PlanResult.model_validate(load_example("plan-result.json")).visa
    today = dt.date(2027, 3, 20)  # departure 2027-05-01; max 45 days processing + 14 -> due 2027-03-18 < today
    warnings, items, due = visa_lead(r, brief, visa, today)
    assert [w.code for w in warnings] == ["VISA_LEAD_TIME"] and warnings[0].severity.value == "HIGH"
    assert items and items[0].due_date == today and due == today
    # plenty of time -> no warning, but still a timeline item
    w2, i2, _ = visa_lead(r, brief, visa, dt.date(2026, 11, 30))
    assert w2 == [] and i2


def test_every_section_has_a_fallback_with_links():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    flights = fallbacks.section_fallback(Section.FLIGHTS, r, brief, OFFICIAL)
    assert flights.data_source.value == "DEEP_LINKS_ONLY" and flights.search_links
    hotels = fallbacks.section_fallback(Section.HOTELS, r, brief, OFFICIAL)
    assert len(hotels.city_stays) == 2 and all(s.search_links for s in hotels.city_stays)
    visa = fallbacks.section_fallback(Section.VISA, r, brief, OFFICIAL)
    assert [t.requirement for t in visa.per_traveler] == [Requirement.UNKNOWN] * 2
    assert visa.application.official_info_link.trust.value == "GOVERNMENT"
    for sec in (Section.ITINERARY, Section.DINING, Section.ESSENTIALS):
        assert fallbacks.section_fallback(sec, r, brief, OFFICIAL) is not None


def test_assemble_without_synthesizer_is_partial_with_deterministic_content():
    r = req()
    brief = fallbacks.deterministic_brief(r, OFFICIAL)
    store = JobStore(3600, 10_000)
    job = store.create(r)
    sections = {s: fallbacks.section_fallback(s, r, brief, OFFICIAL)
                for s in (Section.VISA, Section.FLIGHTS, Section.HOTELS, Section.ITINERARY, Section.DINING, Section.ESSENTIALS)}
    for s in sections:
        job.section_status[s] = SectionStatus.FALLBACK
    result = assemble(job=job, req=r, brief=brief, sections=sections, budget=None, synth=None, official=OFFICIAL,
                      today=dt.date(2026, 11, 30))
    assert result.status == JobStatus.PARTIAL
    assert result.section_status[Section.CHECKLIST] == SectionStatus.FALLBACK
    assert result.overview.title.startswith("Trip to ")
    assert result.checklist.timeline  # deterministic timeline items exist
    assert result.overview.warnings and result.disclaimer
    # the whole thing serialises to the wire format
    PlanResult.model_validate(result.model_dump(mode="json", by_alias=True))
