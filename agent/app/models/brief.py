"""TripBrief: the planner's output, shared by all specialists."""

from __future__ import annotations

from datetime import date

from pydantic import Field

from app.models.common import SERVER_ONLY, Money, Short, Txt, _Lenient


class DateAlternative(_Lenient):
    start_date: date
    end_date: date
    note: Short | None = None


class ResolvedDates(_Lenient):
    start_date: date = Field(description="First day of the trip (YYYY-MM-DD)")
    end_date: date = Field(description="Last day of the trip (YYYY-MM-DD)")
    nights: int = Field(description="Number of nights = end_date - start_date")
    rationale: Txt | None = Field(default=None, description="One sentence on why these dates")
    alternatives: list[DateAlternative] = Field(default_factory=list, description="At most 2 alternatives")


class CityStop(_Lenient):
    city: Short
    country: str = Field(description="ISO-3166 alpha-2")
    check_in: date
    check_out: date
    nights: int
    iata_city_code: str | None = Field(default=None, description="IATA city code or null")
    airport_iata: str | None = Field(default=None, description="Main airport IATA or null")
    reason: Short | None = None


class Party(_Lenient):
    adults: int = 1
    children: int = 0
    infants: int = 0
    children_ages: list[int] = Field(default_factory=list)
    travelers_count: int = 1


class BudgetGuidance(_Lenient):
    per_night_hotel_target: Money | None = None
    flight_target: Money | None = None
    daily_spend_target: Money | None = None


class TripBrief(_Lenient):
    resolved_dates: ResolvedDates
    city_plan: list[CityStop] = Field(min_length=1)
    origin_iata: str | None = None
    arrival_airport_iata: str | None = None
    departure_airport_iata: str | None = None
    schengen_main_destination: str | None = Field(
        default=None, description="ISO2 of the main Schengen destination, else null"
    )
    party: Party = Field(default_factory=Party)
    skip_dates: list[date] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)  # 1.9: set server-side from the request
    budget_guidance: BudgetGuidance = Field(default_factory=BudgetGuidance)
    assumptions: list[Short] = Field(default_factory=list)
