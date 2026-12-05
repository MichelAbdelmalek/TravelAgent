"""PlanRequest and children (contracts/openapi.yaml). extra=forbid; no names, DOB or passport numbers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

import pycountry
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from app.models.common import (
    AccommodationType,
    AgeGroup,
    BudgetItem,
    BudgetScope,
    CabinClass,
    DatesMode,
    DietTag,
    MustHave,
    Pace,
    ResidenceStatus,
    SafeCity,
    SafeNotes,
    SafeText,
    Section,
    TravelStyle,
    TripPurpose,
)


def _iso2(v: str) -> str:
    v = v.strip().upper()
    if len(v) != 2 or pycountry.countries.get(alpha_2=v) is None:
        raise ValueError("must be an ISO-3166 alpha-2 country code")
    return v


def _iso4217(v: str) -> str:
    v = v.strip().upper()
    if len(v) != 3 or pycountry.currencies.get(alpha_3=v) is None:
        raise ValueError("must be an ISO-4217 currency code")
    return v


Iso2 = Annotated[str, AfterValidator(_iso2)]
Currency = Annotated[str, AfterValidator(_iso4217)]
Iata = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
AirlineCode = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2}$")]


class _Req(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Residence(_Req):
    country: Iso2
    status: ResidenceStatus
    permit_type: SafeText | None = None
    permit_expiry: date | None = None
    city: SafeCity | None = None  # contract 1.11, optional: city of residence (free text, <= 80, never logged)


class Origin(_Req):
    city: SafeCity | None = None
    airport_iata: Iata | None = None

    @model_validator(mode="after")
    def _one_present(self) -> Origin:
        if not self.city and not self.airport_iata:
            raise ValueError("city or airport_iata must be present")
        return self


class Destination(_Req):
    country: Iso2
    cities: list[SafeCity] = Field(default_factory=list, max_length=6)


class Dates(_Req):
    mode: DatesMode
    start_date: date | None = None
    end_date: date | None = None
    window_start: date | None = None
    window_end: date | None = None
    length_days: int | None = Field(default=None, ge=1, le=60)
    flex_days: int | None = Field(default=None, ge=0, le=7)
    skip_dates: list[date] = Field(default_factory=list, max_length=10)  # contract 1.9: days the traveller already planned

    @model_validator(mode="after")
    def _skip(self) -> Dates:
        if not self.skip_dates:
            return self
        if self.mode != DatesMode.EXACT:
            raise ValueError("skip_dates are allowed only with EXACT dates")
        if len(set(self.skip_dates)) != len(self.skip_dates):
            raise ValueError("skip_dates must be unique")
        if self.start_date and self.end_date and not all(self.start_date < d < self.end_date for d in self.skip_dates):
            raise ValueError("each skip date must fall after the first and before the last day of the trip")
        self.skip_dates = sorted(self.skip_dates)
        return self

    @model_validator(mode="after")
    def _rules(self) -> Dates:
        today = date.today()
        if self.mode == DatesMode.EXACT:
            if not self.start_date or not self.end_date:
                raise ValueError("start_date and end_date are required for EXACT mode")
            if self.start_date < today:
                raise ValueError("start_date must not be in the past")
            if self.end_date <= self.start_date:
                raise ValueError("end_date must be after start_date")
            if (self.end_date - self.start_date).days > 60:
                raise ValueError("trip length must be at most 60 days")
        else:
            if not self.window_start or not self.window_end or not self.length_days:
                raise ValueError("window_start, window_end and length_days are required for FLEXIBLE mode")
            flex = self.flex_days or 0
            if self.window_start < today:
                raise ValueError("window_start must not be in the past")
            if self.window_end < self.window_start:
                raise ValueError("window_end must not be before window_start")
            window_len = (self.window_end - self.window_start).days + 1
            if self.length_days > window_len + flex:
                raise ValueError("length_days must fit within the window plus flex_days")
        return self


class PriorVisa(_Req):
    country: Iso2
    visa_type: SafeText
    issued_year: int | None = Field(default=None, ge=1950)
    refused: bool = False

    @model_validator(mode="after")
    def _year(self) -> PriorVisa:
        if self.issued_year is not None and self.issued_year > date.today().year:
            raise ValueError("issued_year must not be in the future")
        return self


_AGE_RANGES: dict[AgeGroup, tuple[int, int]] = {
    AgeGroup.INFANT: (0, 1),
    AgeGroup.CHILD: (2, 11),
    AgeGroup.TEEN: (12, 17),
    AgeGroup.ADULT: (18, 64),
    AgeGroup.SENIOR: (65, 120),
}


class Traveler(_Req):
    ref: Annotated[str, StringConstraints(pattern=r"^t[1-9]$")]
    age_at_departure: int = Field(ge=0, le=120)
    age_group: AgeGroup
    nationalities: list[Iso2] = Field(min_length=1, max_length=3)
    passport_expiry: date
    prior_visas: list[PriorVisa] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _rules(self) -> Traveler:
        lo, hi = _AGE_RANGES[self.age_group]
        if not lo <= self.age_at_departure <= hi:
            raise ValueError("age_at_departure does not match age_group")
        if self.passport_expiry <= date.today():
            raise ValueError("passport_expiry must be in the future")
        return self


class Budget(_Req):
    amount: Decimal = Field(gt=0, le=10_000_000)
    currency: Currency
    scope: BudgetScope = BudgetScope.TOTAL
    covers: list[BudgetItem] = Field(default_factory=lambda: list(BudgetItem)[:7])  # type: ignore[arg-type]


class Dietary(_Req):
    tags: list[DietTag] = Field(default_factory=list, max_length=11)
    allergies: list[SafeText] = Field(default_factory=list, max_length=10)
    notes: SafeNotes | None = None


class AccommodationPrefs(_Req):
    min_stars: int | None = Field(default=None, ge=1, le=5)
    max_stars: int | None = Field(default=None, ge=1, le=5)
    types: list[AccommodationType] = Field(default_factory=list)
    rooms: int = Field(default=1, ge=1, le=5)
    must_have: list[MustHave] = Field(default_factory=list)
    arranged: StrictBool = False  # contract 1.9: the stay is already arranged (no hotel search, no accommodation cost)

    @model_validator(mode="after")
    def _stars(self) -> AccommodationPrefs:
        if self.min_stars and self.max_stars and self.min_stars > self.max_stars:
            raise ValueError("min_stars must not exceed max_stars")
        return self


class FlightPrefs(_Req):
    cabin_class: CabinClass = CabinClass.ECONOMY
    max_stops: int | None = Field(default=None, ge=0, le=3)
    preferred_airlines: list[AirlineCode] = Field(default_factory=list, max_length=5)
    avoid_overnight: bool = False
    checked_bags: int = Field(default=0, ge=0, le=3)


class Accessibility(_Req):
    wheelchair: bool = False
    limited_walking: bool = False
    step_free_required: bool = False
    notes: SafeNotes | None = None


class Preferences(_Req):
    pace: Pace = Pace.BALANCED
    travel_styles: list[TravelStyle] = Field(default_factory=list, max_length=12)
    interests: list[SafeText] = Field(default_factory=list, max_length=10)
    accommodation: AccommodationPrefs = Field(default_factory=AccommodationPrefs)
    flights: FlightPrefs = Field(default_factory=FlightPrefs)
    accessibility: Accessibility = Field(default_factory=Accessibility)
    output_language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-[A-Za-z]{2})?$")] = "en"
    notes: SafeNotes | None = None


class Options(_Req):
    sections: list[Section] = Field(default_factory=lambda: list(Section))  # type: ignore[arg-type]


class PlanRequest(_Req):
    contract_version: Literal["1.0"] = "1.0"
    locale: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(-[A-Za-z]{2})?$")] = "en"
    trip_purpose: TripPurpose = TripPurpose.TOURISM
    residence: Residence
    origin: Origin
    destination: Destination
    dates: Dates
    travelers: list[Traveler] = Field(min_length=1, max_length=9)
    budget: Budget
    dietary: Dietary = Field(default_factory=Dietary)
    preferences: Preferences = Field(default_factory=Preferences)
    options: Options = Field(default_factory=Options)

    @model_validator(mode="after")
    def _unique_refs(self) -> PlanRequest:
        refs = [t.ref for t in self.travelers]
        if len(set(refs)) != len(refs):
            raise ValueError("traveler refs must be unique")
        return self

    # ---- helpers (not part of the wire format)
    @property
    def travelers_count(self) -> int:
        return len(self.travelers)

    def trip_start_estimate(self) -> date:
        d = self.dates
        return d.start_date if d.mode == DatesMode.EXACT and d.start_date else d.window_start  # type: ignore[return-value]

    def trip_end_latest(self) -> date:
        """Latest plausible end date, used for conservative passport checks."""
        from datetime import timedelta

        d = self.dates
        if d.mode == DatesMode.EXACT and d.end_date:
            return d.end_date
        assert d.window_start is not None and d.window_end is not None
        return d.window_end + timedelta(days=(d.flex_days or 0))


class PlanAnswer(_Req):
    """Contract 1.10: the answer to the one question of an AWAITING_INPUT job. Closed ids only, no free text."""

    question_id: UUID
    choice_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,24}$")]
