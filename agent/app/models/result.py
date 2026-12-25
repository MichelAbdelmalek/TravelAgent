"""Final PlanResult and the synthesizer's output model."""

from __future__ import annotations

import datetime as dt
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.brief import CityStop, ResolvedDates
from app.models.common import (
    DataSource,
    JobStatus,
    Section,
    SectionStatus,
    Short,
    Source,
    Txt,
    Usage,
    Warning_,
    _Lenient,
)
from app.models.sections import (
    BudgetSection,
    ChecklistSection,
    DiningSection,
    EssentialsSection,
    FlightSection,
    HotelSection,
    ItinerarySection,
    PlacesToVisitSection,
    VisaSection,
)

DISCLAIMER = (
    "This plan is informational only and is not legal or immigration advice. Visa rules, fees, prices and "
    "availability change frequently; always verify on the official sites linked. Prices are indicative."
)
VISA_DISCLAIMER = (
    "Not legal or immigration advice. Requirements change; verify on the official sites linked before applying."
)


class CityPlan(_Lenient):
    city: str
    country: str
    check_in: dt.date
    check_out: dt.date
    nights: int

    @classmethod
    def from_stop(cls, s: CityStop) -> CityPlan:
        return cls(city=s.city, country=s.country, check_in=s.check_in, check_out=s.check_out, nights=s.nights)


class Overview(_Lenient):
    title: str
    summary: str
    resolved_dates: ResolvedDates | None = None
    city_plan: list[CityPlan] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)
    warnings: list[Warning_] = Field(default_factory=list)


class DataSources(BaseModel):
    flights: DataSource = DataSource.DEEP_LINKS_ONLY
    hotels: DataSource = DataSource.DEEP_LINKS_ONLY
    places: DataSource = DataSource.WEB_SEARCH


class PlanResult(BaseModel):
    contract_version: str = "1.12"
    job_id: UUID
    generated_at: dt.datetime
    status: JobStatus
    section_status: dict[Section, SectionStatus]
    data_sources: DataSources = Field(default_factory=DataSources)
    disclaimer: str = DISCLAIMER
    usage: Usage = Field(default_factory=Usage)
    overview: Overview
    visa: VisaSection | None = None
    flights: FlightSection | None = None
    hotels: HotelSection | None = None
    itinerary: ItinerarySection | None = None
    dining: DiningSection | None = None
    budget: BudgetSection | None = None
    essentials: EssentialsSection | None = None
    checklist: ChecklistSection | None = None
    sources: list[Source] = Field(default_factory=list)
    based_on_job_id: UUID | None = None  # 1.21, server-set: the plan this one was made from
    places_to_visit: PlacesToVisitSection | None = None  # 1.23, server-only


# ----------------------------------------------------------------------------- synthesizer output


class SynthOverview(_Lenient):
    title: Short = Field(description="Catchy but factual trip title")
    summary: Txt = Field(description="4-6 sentence summary")
    highlights: list[Short] = Field(default_factory=list, description="3-6 highlights")
    extra_warnings: list[Warning_] = Field(default_factory=list, description="Cross-section conflicts")


class RestaurantAssignment(_Lenient):
    day_number: int
    restaurant_ids: list[str] = Field(default_factory=list)


class SynthesisDraft(_Lenient):
    overview: SynthOverview
    checklist: ChecklistSection = Field(default_factory=ChecklistSection)
    restaurant_assignments: list[RestaurantAssignment] = Field(default_factory=list)
    savings_tips: list[Short] = Field(default_factory=list)
