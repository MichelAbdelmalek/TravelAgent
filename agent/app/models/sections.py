"""Section models. The same classes are used as the LLM's `submit_*` tool schema and as the
final result. Server-controlled Link/Source fields are hidden from the tool schema
(app.llm.schema) and overwritten by app.services.link_policy during post-processing.
"""

from __future__ import annotations

import datetime as dt
import re
from enum import StrEnum
from typing import Annotated

from pydantic import BeforeValidator, Field, field_validator

from app.models.common import (
    SERVER_ONLY,
    AccommodationType,
    AmountKind,
    Basis,
    BudgetItem,
    BudgetScope,
    CabinClass,
    ChecklistKind,
    Confidence,
    ContentOrigin,
    DataSource,
    DocGroup,
    DocStatus,
    FactRef,
    FundsStatus,
    Link,
    Money,
    Short,
    Source,
    TimelineKind,
    Txt,
    VisaStepKind,
    _Lenient,
    _truncating,
)

_IATA2 = re.compile(r"[A-Z0-9]{2}")


def _cap(limit: int):
    """Truncate a list to `limit` items (server-built lists; keeps results valid instead of failing)."""

    def _f(v: object) -> object:
        return v[:limit] if isinstance(v, list) else v

    return _f


# ----------------------------------------------------------------------------- enums local to sections


class Requirement(StrEnum):
    VISA_REQUIRED = "VISA_REQUIRED"
    VISA_FREE = "VISA_FREE"
    VISA_ON_ARRIVAL = "VISA_ON_ARRIVAL"
    EVISA = "EVISA"
    ETA_REQUIRED = "ETA_REQUIRED"
    NOT_REQUIRED_RESIDENT = "NOT_REQUIRED_RESIDENT"
    NO_ADMISSION = "NO_ADMISSION"  # contract 1.3
    UNKNOWN = "UNKNOWN"


class Channel(StrEnum):
    VFS_GLOBAL = "VFS_GLOBAL"
    TLSCONTACT = "TLSCONTACT"
    BLS_INTERNATIONAL = "BLS_INTERNATIONAL"
    OTHER_PROVIDER = "OTHER_PROVIDER"
    EMBASSY = "EMBASSY"
    CONSULATE = "CONSULATE"
    EVISA_PORTAL = "EVISA_PORTAL"
    ETA_PORTAL = "ETA_PORTAL"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNKNOWN = "UNKNOWN"


class FeeUnit(StrEnum):
    PERSON = "PERSON"
    GROUP = "GROUP"


class FlightLabel(StrEnum):
    CHEAPEST = "CHEAPEST"
    FASTEST = "FASTEST"
    BEST_VALUE = "BEST_VALUE"
    PREFERRED_AIRLINE = "PREFERRED_AIRLINE"
    ALTERNATIVE_DATES = "ALTERNATIVE_DATES"
    MOST_COMFORTABLE = "MOST_COMFORTABLE"
    OTHER = "OTHER"  # contract 1.6: default for an option without a computed label


class FareSource(StrEnum):
    """Contract 1.17. Which fare source answered. Server-set."""

    DUFFEL_LIVE = "DUFFEL_LIVE"
    AVIASALES_CACHED = "AVIASALES_CACHED"


class FarePickLabel(StrEnum):
    """Contract 1.17. Why a fare pick is shown. Server-set."""

    BEST_BALANCE = "BEST_BALANCE"
    CHEAPEST = "CHEAPEST"
    NON_STOP = "NON_STOP"


class FareSkipReason(StrEnum):
    """Contract 1.17. Why a fare source was not used. Server-set."""

    NOT_CONFIGURED = "NOT_CONFIGURED"
    NOT_LIVE = "NOT_LIVE"
    NOT_EXACT_DATES = "NOT_EXACT_DATES"
    OPEN_JAW = "OPEN_JAW"
    NO_AIRPORT = "NO_AIRPORT"
    PARTY_HAS_MINORS = "PARTY_HAS_MINORS"
    BUDGET_SPENT = "BUDGET_SPENT"
    BREAKER_OPEN = "BREAKER_OPEN"
    TIMEOUT = "TIMEOUT"
    ERROR = "ERROR"
    NO_RESULT = "NO_RESULT"
    NOT_CONVERTIBLE = "NOT_CONVERTIBLE"
    CABIN_NOT_SUPPORTED = "CABIN_NOT_SUPPORTED"  # the source only has economy prices (Aviasales cached fares)


class FigureBasis(StrEnum):
    """Contract 1.6. Where a flight option's single price figure comes from. Server-set."""

    QUOTED = "QUOTED"
    OBSERVED = "OBSERVED"
    FLOOR = "FLOOR"


class ItemKind(StrEnum):
    """Contract 1.6. Kind of itinerary item. Server-set."""

    SIGHT = "SIGHT"
    TRANSFER = "TRANSFER"
    LOGISTICS = "LOGISTICS"
    MEAL = "MEAL"
    FREE_TIME = "FREE_TIME"
    EVENT = "EVENT"  # contract 1.8: a dated event or anchor from the curated seasonal file


class BudgetLineKind(StrEnum):
    """Contract 1.6. STANDARD lines come from the section/table; INTERCITY is travel between stay cities."""

    STANDARD = "STANDARD"
    INTERCITY = "INTERCITY"


class OfferKind(StrEnum):
    ITINERARY = "ITINERARY"
    ROUTE_STRATEGY = "ROUTE_STRATEGY"


class PriceBasis(StrEnum):
    QUOTED = "QUOTED"
    OBSERVED_UNVERIFIED = "OBSERVED_UNVERIFIED"
    ESTIMATED_RANGE = "ESTIMATED_RANGE"


class ExtractionMethod(StrEnum):
    JSON_LD = "JSON_LD"
    MICRODATA = "MICRODATA"
    SNIPPET_REGEX = "SNIPPET_REGEX"
    PAGE_REGEX = "PAGE_REGEX"


class ObservedTripKind(StrEnum):
    ROUND_TRIP = "ROUND_TRIP"
    ONE_WAY = "ONE_WAY"
    UNKNOWN = "UNKNOWN"


class PriceScope(StrEnum):
    TOTAL_ALL_TRAVELERS = "TOTAL_ALL_TRAVELERS"
    PER_PERSON = "PER_PERSON"


class TripType(StrEnum):
    ROUND_TRIP = "ROUND_TRIP"
    ONE_WAY = "ONE_WAY"
    OPEN_JAW = "OPEN_JAW"


class TransportMode(StrEnum):
    WALK = "WALK"
    METRO = "METRO"
    BUS = "BUS"
    TRAM = "TRAM"
    TRAIN = "TRAIN"
    TAXI = "TAXI"
    RIDESHARE = "RIDESHARE"
    FERRY = "FERRY"
    CAR = "CAR"
    FLIGHT = "FLIGHT"


class TimeOfDay(StrEnum):
    MORNING = "MORNING"
    MIDDAY = "MIDDAY"
    AFTERNOON = "AFTERNOON"
    EVENING = "EVENING"
    NIGHT = "NIGHT"


class PriceLevel(StrEnum):
    BUDGET = "BUDGET"
    MODERATE = "MODERATE"
    EXPENSIVE = "EXPENSIVE"
    VERY_EXPENSIVE = "VERY_EXPENSIVE"
    UNKNOWN = "UNKNOWN"


class PlaceSource(StrEnum):
    GOOGLE_PLACES = "GOOGLE_PLACES"
    WEB_SEARCH = "WEB_SEARCH"
    AI_SUGGESTION = "AI_SUGGESTION"  # contract 1.2: named or generic place written by the LLM; may not exist


class BudgetStatus(StrEnum):
    UNDER = "UNDER"
    WITHIN = "WITHIN"
    OVER = "OVER"
    INCOMPLETE = "INCOMPLETE"  # contract 1.2: a required category has no estimate


class EstimateKind(StrEnum):
    SECTION = "SECTION"  # taken from a section (priced option, itinerary cost, ...)
    COST_TABLE = "COST_TABLE"  # rough, from the server cost table
    DISTANCE = "DISTANCE"  # rough, distance-based flight estimate


class CostTier(StrEnum):
    """Contract 1.5. The cost-table tier a budget was computed at."""

    BUDGET = "BUDGET"
    MID = "MID"
    HIGH = "HIGH"


class TierReason(StrEnum):
    STARS = "STARS"  # the traveller gave a star preference
    HOSTEL_ONLY = "HOSTEL_ONLY"  # only hostels were selected
    BUDGET_LEVEL = "BUDGET_LEVEL"  # derived from the ground budget per person-night after flights (LOW/MID)
    DEFAULT = "DEFAULT"  # nothing to derive from; MID


class DateEvidence(StrEnum):
    """Contract 1.5. Whether a price observation is tied to the trip dates."""

    DATED = "DATED"
    ROUTE_MINIMUM = "ROUTE_MINIMUM"  # any-date teaser ("from $X"); never the sole budget figure


class BagsStated(StrEnum):
    """1.12, server-only. Only what the source text states."""

    CHECKED_INCLUDED = "CHECKED_INCLUDED"
    CABIN_ONLY = "CABIN_ONLY"
    NOT_INCLUDED = "NOT_INCLUDED"


class StopsBasis(StrEnum):
    """1.12, server-only. Where an option's stop count comes from."""

    STATED = "STATED"
    ASSUMED_HUB = "ASSUMED_HUB"
    UNKNOWN = "UNKNOWN"


class RouteInfoKind(StrEnum):
    NONSTOP_STATED = "NONSTOP_STATED"
    SERVES_AIRPORT = "SERVES_AIRPORT"
    CONNECTION_STATED = "CONNECTION_STATED"


class RouteInfoOrigin(StrEnum):
    OFFICIAL_PAGE = "OFFICIAL_PAGE"
    SEARCH_SNIPPET = "SEARCH_SNIPPET"


class SkipReason(StrEnum):
    ROBOTS_DISALLOW = "ROBOTS_DISALLOW"
    CRAWL_DELAY_TOO_LONG = "CRAWL_DELAY_TOO_LONG"
    BREAKER_OPEN = "BREAKER_OPEN"
    CHALLENGE = "CHALLENGE"
    HTTP_ERROR = "HTTP_ERROR"
    TIMEOUT = "TIMEOUT"
    DEADLINE = "DEADLINE"
    SEARCH_UNAVAILABLE = "SEARCH_UNAVAILABLE"
    NO_RESULTS = "NO_RESULTS"
    NOT_ALLOWLISTED = "NOT_ALLOWLISTED"


class ChannelOrigin(StrEnum):
    CURATED = "CURATED"
    OFFICIAL_PAGE = "OFFICIAL_PAGE"  # named on a fetched official government page; not a confirmation
    SEARCH = "SEARCH"


class LeanTradeOffCode(StrEnum):
    HOSTEL_BED = "HOSTEL_BED"
    CHEAPEST_FLIGHT = "CHEAPEST_FLIGHT"
    ACTIVITIES_DROPPED = "ACTIVITIES_DROPPED"
    CHEAP_FOOD = "CHEAP_FOOD"
    DAY_TRIPS_LIMITED = "DAY_TRIPS_LIMITED"
    NO_CHANGE_DATES = "NO_CHANGE_DATES"
    TRANSPORT_EXCLUDED = "TRANSPORT_EXCLUDED"


class ConnectivityType(StrEnum):
    ESIM = "ESIM"
    LOCAL_SIM = "LOCAL_SIM"
    ROAMING = "ROAMING"
    PORTABLE_WIFI = "PORTABLE_WIFI"
    OTHER = "OTHER"


class TimelineCategory(StrEnum):
    VISA = "VISA"
    BOOKING = "BOOKING"
    HEALTH = "HEALTH"
    MONEY = "MONEY"
    DOCUMENTS = "DOCUMENTS"
    PACKING = "PACKING"
    OTHER = "OTHER"


# ----------------------------------------------------------------------------- research (contract 1.4)


class EntryResearchOutcome(StrEnum):
    FOUND_OFFICIAL = "FOUND_OFFICIAL"
    FOUND_SECONDARY = "FOUND_SECONDARY"  # reserved, not produced (A6.D: no secondary entry-type source)
    NOT_FOUND = "NOT_FOUND"
    SKIPPED = "SKIPPED"
    TIMEOUT = "TIMEOUT"


class EntryResearchReason(StrEnum):
    """Contract 1.8. Why a pair's automatic check ended as it did (enum only, never free text)."""

    NO_RESULTS = "NO_RESULTS"
    FETCH_FAILED = "FETCH_FAILED"
    NO_MATCH = "NO_MATCH"
    LLM_FAILED = "LLM_FAILED"
    CACHED = "CACHED"
    # contract 1.11 (A15)
    ROBOTS_DISALLOWED = "ROBOTS_DISALLOWED"
    SOURCE_PAUSED = "SOURCE_PAUSED"
    BLOCKED = "BLOCKED"
    TIMEOUT = "TIMEOUT"
    NO_OFFICIAL_SITE = "NO_OFFICIAL_SITE"
    CONFIRMED_CURATED = "CONFIRMED_CURATED"


class EntryResearchInfo(_Lenient):
    """Contract 1.4. Outcome of the entry-type research for one pair. ISO2 codes only."""

    nationality: str = Field(pattern=r"^[A-Z]{2}$")
    destination: str = Field(pattern=r"^[A-Z]{2}$")
    outcome: EntryResearchOutcome
    reason: EntryResearchReason | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.8
    # contract 1.11 (A15, server-set)
    checked_on: dt.date | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    source: Source | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    start_link: Link | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class ProvenanceSummary(_Lenient):
    """Contract 1.4. Counts of checklist items per provenance level (server-built)."""

    official_today: int = 0
    curated: int = 0
    researched_official: int = 0
    researched_secondary: int = 0
    draft: int = 0


class VerifyStatus(StrEnum):
    VERIFIED = "VERIFIED"
    NOT_FOUND = "NOT_FOUND"
    UNCHECKED = "UNCHECKED"
    DISTRICT = "DISTRICT"  # contract 1.7: a generic district name ("Old Town"); not checked, not "may not exist"


class PlaceVerification(_Lenient):
    """Contract 1.4. Result of the server's place check (OpenStreetMap / own website). Never set by the LLM."""

    status: VerifyStatus = VerifyStatus.UNCHECKED
    checked_on: dt.date | None = None
    sources: Annotated[list[Source], BeforeValidator(_cap(3))] = Field(default_factory=list)
    osm_link: Link | None = None
    matched_name: Short | None = None
    diet_evidence: Annotated[list[Short], BeforeValidator(_cap(4))] = Field(default_factory=list)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    # contract 1.6 (server-only): first of leisure|historic|tourism|amenity|place|highway as key=value
    osm_class: Annotated[str, BeforeValidator(_truncating(40))] | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class MenuMethod(StrEnum):
    RULE = "RULE"
    LLM = "LLM"


class MenuDish(_Lenient):
    name: Short
    fits: list[str] = Field(default_factory=list)
    quote: str = Field(max_length=160)


class RestaurantMenu(_Lenient):
    """Contract 1.4. Read from the restaurant's own menu page (server-built, quotes verified)."""

    source: Source
    dishes: Annotated[list[MenuDish], BeforeValidator(_cap(4))] = Field(default_factory=list)
    mentions: Annotated[list[Short], BeforeValidator(_cap(4))] = Field(default_factory=list)
    price_min: Money | None = None
    price_max: Money | None = None
    method: MenuMethod = MenuMethod.RULE


class ReviewPoint(_Lenient):
    text: str = Field(max_length=120)
    quote: str = Field(max_length=160)
    source: Source


class MealSlot(StrEnum):
    LUNCH = "LUNCH"
    DINNER = "DINNER"


class DayMeal(_Lenient):
    slot: MealSlot
    restaurant_id: str
    walk_minutes: int | None = None
    near_item_id: str | None = None


# ----------------------------------------------------------------------------- VISA


class NationalityEntry(_Lenient):
    """Contract 1.3. Entry requirement for one of a traveller's nationalities. Server-built."""

    nationality: str = Field(pattern=r"^[A-Z]{2}$")
    requirement: Requirement = Requirement.UNKNOWN
    max_stay_days: int | None = None
    fact: FactRef | None = None


class TravelerVisa(_Lenient):
    traveler_ref: str = Field(description="Traveler ref such as t1")
    requirement: Requirement = Field(description="Entry requirement; UNKNOWN if not determined")
    visa_type: Short | None = Field(default=None, description="Visa/permit name, null if none needed")
    max_stay: Short | None = None
    basis: Txt | None = Field(default=None, description="Which nationality/residence status the answer is based on")
    passport_validity_rule: Txt | None = None
    passport_validity_ok: bool | None = None
    notes: Txt | None = None
    confidence: Confidence = Confidence.LOW
    # contract 1.3 (server-set)
    fact: FactRef | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    by_nationality: Annotated[list[NationalityEntry], BeforeValidator(_cap(3))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    best_nationality: str | None = Field(default=None, pattern=r"^[A-Z]{2}$", json_schema_extra=SERVER_ONLY)
    max_stay_days: int | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    checklist_kind: ChecklistKind = Field(default=ChecklistKind.UNKNOWN, json_schema_extra=SERVER_ONLY)
    checker_link: Link | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class VisaCenter(_Lenient):
    city: Short
    address: Txt | None = None
    link: Link | None = None


class ApplicationFactKind(StrEnum):
    """Contract 1.11. What an application fact says (server-set, quoted from an official page or a curated row)."""

    CENTRE = "CENTRE"
    BOOKING = "BOOKING"
    LEAD_TIME = "LEAD_TIME"
    VISA_FEE = "VISA_FEE"
    SERVICE_FEE = "SERVICE_FEE"
    BIOMETRICS = "BIOMETRICS"
    WALK_IN = "WALK_IN"


class ApplicationFact(_Lenient):
    """Contract 1.11. One sourced fact about where and how to apply. Text only, never parsed to money."""

    kind: ApplicationFactKind
    text: str = Field(max_length=240)
    link: Link | None = None
    source: Source
    checked_on: dt.date
    origin: ChannelOrigin


class VisaApplication(_Lenient):
    channel: Channel = Channel.UNKNOWN
    provider_name: Short | None = None
    jurisdiction_note: Txt | None = None
    official_info_link: Link | None = None
    application_form_link: Link | None = None
    appointment_link: Link | None = None
    centers: list[VisaCenter] = Field(default_factory=list)
    # contract 1.3 (server-set)
    candidates: Annotated[list[Link], BeforeValidator(_cap(4))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    channel_confirmed: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    # contract 1.5 (server-set)
    channel_origin: ChannelOrigin | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    channel_quote: str | None = Field(default=None, max_length=240, json_schema_extra=SERVER_ONLY)
    channel_checked_on: dt.date | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # contract 1.11 (server-set)
    facts: Annotated[list[ApplicationFact], BeforeValidator(_cap(8))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    unknown_facts: Annotated[list[ApplicationFactKind], BeforeValidator(_cap(7))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )


class VisaStep(_Lenient):
    order: int
    title: Short
    detail: Txt | None = None
    link: Link | None = None
    # contract 1.3 (server-set)
    kind: VisaStepKind = Field(default=VisaStepKind.OTHER, json_schema_extra=SERVER_ONLY)
    fact: FactRef | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class ProcessingTime(_Lenient):
    typical_days_min: int | None = None
    typical_days_max: int | None = None
    apply_earliest_days_before: int | None = None
    apply_latest_days_before: int | None = None
    note: Txt | None = None
    fact: FactRef | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # contract 1.3


class VisaFee(_Lenient):
    label: Short
    fee: Money | None = None
    per: FeeUnit = FeeUnit.PERSON
    applies_to: list[str] = Field(default_factory=list, description='Traveler refs or ["ALL"]')
    note: Txt | None = None
    source: Source | None = None
    # contract 1.3 (server-set)
    fact: FactRef | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    amount_kind: AmountKind = Field(default=AmountKind.OFFICIAL, json_schema_extra=SERVER_ONLY)


class RequiredDocument(_Lenient):
    name: Short
    required: bool = True
    applies_to: list[str] = Field(default_factory=list, description='Traveler refs or ["ALL"]')
    detail: Txt | None = None
    tips: Txt | None = None
    # contract 1.3 (server-set). `required` stays and is derived: status == REQUIRED.
    id: str | None = Field(default=None, pattern=r"^[a-z0-9_.-]{1,64}$", json_schema_extra=SERVER_ONLY)
    group: DocGroup = Field(default=DocGroup.OTHER, json_schema_extra=SERVER_ONLY)
    status: DocStatus | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    prepare_tips: Annotated[list[Short], BeforeValidator(_cap(3))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    fact: FactRef | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class VisaTimelineItem(_Lenient):
    """Contract 1.3. Server-computed dated step (earliest, book, latest, travel)."""

    id: str = Field(pattern=r"^[a-z0-9_.-]{1,64}$")
    date: dt.date
    label: Short
    kind: TimelineKind
    overdue: bool = False
    fact: FactRef | None = None


class VisaTip(_Lenient):
    """Contract 1.3. Curated 'complete and consistent file' tip: text plus links, never a requirement."""

    id: str = Field(pattern=r"^[a-z0-9_.-]{1,64}$")
    title: Short
    text: Txt
    traveler_refs: list[str] = Field(default_factory=list)
    links: list[Link] = Field(default_factory=list)
    fact: FactRef | None = None


class FundsDailyRule(_Lenient):
    """Contract 1.5. A sourced per-person daily funds rule for the destination (curated, never from the model)."""

    amount: Money
    per: str = "PERSON_DAY"
    source: Source | None = None
    last_checked: dt.date | None = None


class FundsCheck(_Lenient):
    """Contract 1.3. Plan budget against the plan's own estimate; VERIFY unless a sourced figure exists."""

    plan_budget: Money | None = None
    per_person_per_day: Money | None = None
    plan_estimate: Money | None = None
    reference: Money | None = None
    status: FundsStatus = FundsStatus.VERIFY
    fact: FactRef | None = None
    daily_rule: FundsDailyRule | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.5


class OfficialItem(_Lenient):
    """Contract 1.3. A line read from the official page that matched no catalogue document."""

    text: Txt
    fact: FactRef | None = None


class EntryDataInfo(_Lenient):
    """Contract 1.3. Attribution and freshness of the indicative entry-type dataset."""

    source_label: Short
    licence: Short | None = None
    data_date: dt.date | None = None
    stale: bool = False
    upstream_terms_verified: bool = False
    attribution_link: Link | None = None


class VisaSection(_Lenient):
    destination_country: str = Field(description="ISO2 of the destination")
    residence_country: str = Field(description="ISO2 of the residence country")
    summary: Txt
    per_traveler: list[TravelerVisa] = Field(default_factory=list, description="One entry per traveler ref")
    application: VisaApplication | None = None
    steps: list[VisaStep] = Field(default_factory=list)
    processing_time: ProcessingTime | None = None
    fees: list[VisaFee] = Field(default_factory=list)
    documents: Annotated[list[RequiredDocument], BeforeValidator(_cap(40))] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list, description="Official pages used (url and title only)")
    confidence: Confidence = Confidence.LOW
    disclaimer: Txt = ""
    # contract 1.3 (server-set; hidden from LLM tool schemas)
    entry_data: EntryDataInfo | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    timeline: Annotated[list[VisaTimelineItem], BeforeValidator(_cap(6))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    tips: Annotated[list[VisaTip], BeforeValidator(_cap(12))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    funds_check: FundsCheck | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    extra_official_items: Annotated[list[OfficialItem], BeforeValidator(_cap(40))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    explanation: Txt | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    content_origin: ContentOrigin = Field(default=ContentOrigin.RULES, json_schema_extra=SERVER_ONLY)
    kb_version: Short | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # contract 1.4 (server-set)
    provenance_summary: ProvenanceSummary | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    entry_research: Annotated[list[EntryResearchInfo], BeforeValidator(_cap(6))] | None = Field(
        default=None, json_schema_extra=SERVER_ONLY
    )


class FxRate(_Lenient):
    from_: str = Field(alias="from")
    to: str
    rate: float
    as_of: dt.date | None = None
    source: str


# ----------------------------------------------------------------------------- FLIGHTS


class FlightSearchParams(_Lenient):
    origin_iata: str | None = None
    destination_iata: str | None = None
    return_origin_iata: str | None = None
    depart_date: dt.date
    return_date: dt.date | None = None
    adults: int = 1
    children: int = 0
    infants: int = 0
    cabin_class: CabinClass = CabinClass.ECONOMY
    trip_type: TripType = TripType.ROUND_TRIP


class FlightSegment(_Lenient):
    carrier_code: str
    carrier_name: Short | None = None
    flight_number: str
    from_iata: str
    to_iata: str
    depart_at_local: str = Field(description="Local time without offset, e.g. 2027-05-12T08:35")
    arrive_at_local: str
    duration_minutes: int | None = None


Score = Annotated[int, Field(ge=0, le=100)]
_Ctx = Annotated[str, BeforeValidator(_truncating(160))]


class PriceObservation(_Lenient):
    """One price seen on a page or snippet. Built by the server only; never by the LLM."""

    amount: Money
    amount_converted: Money | None = None
    trip_kind: ObservedTripKind = ObservedTripKind.UNKNOWN
    scope: PriceScope = PriceScope.PER_PERSON
    source: Source
    extraction: ExtractionMethod = ExtractionMethod.SNIPPET_REGEX
    context: _Ctx = ""
    outlier: bool = False
    date_evidence: DateEvidence = Field(default=DateEvidence.DATED, json_schema_extra=SERVER_ONLY)  # 1.5
    # ---- 1.12 additive, server-only: facts only when the source text states them (null = not stated)
    carriers: list[Short] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    stops: int | None = Field(default=None, ge=0, le=5, json_schema_extra=SERVER_ONLY)
    via_iata: list[str] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    duration_minutes: int | None = Field(default=None, ge=20, le=2880, json_schema_extra=SERVER_ONLY)
    depart_time: Annotated[str, BeforeValidator(_truncating(5))] | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    arrive_time: Annotated[str, BeforeValidator(_truncating(5))] | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    arrive_next_day: bool | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    bags: BagsStated | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    scope_stated: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    travel_dates_text: Annotated[str, BeforeValidator(_truncating(40))] | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # True when the text next to the price names a month other than the scanned month (month hint only; never shown)
    names_other_month: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    fx: FxRate | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class FlightPicks(_Lenient):
    cheapest_id: str | None = None
    best_value_id: str | None = None
    most_comfortable_id: str | None = None


class ResearchSkip(_Lenient):
    domain: Short
    reason: SkipReason


class RouteInfoItem(_Lenient):
    """1.12, server-only. Route information from an airline's own page or snippet; never a fare or a schedule."""

    kind: RouteInfoKind
    carrier: Short | None = None
    airport_iata: str | None = None
    via_iata: str | None = None
    source: Source
    accessed_at: dt.datetime | None = None
    origin_kind: RouteInfoOrigin


class AirportComparisonRow(_Lenient):
    iata: str
    name: Short | None = None
    rank_in_list: int | None = None
    low: Money | None = None
    median: Money | None = None
    observation_count: int = 0
    nonstop_stated: bool = False
    source_domains: Annotated[list[Short], BeforeValidator(_cap(6))] = Field(default_factory=list)


class FlightResearch(_Lenient):
    searches_run: int = 0
    pages_checked: int = 0
    observations: int = 0
    generated_at: dt.datetime | None = None
    note: Txt = ""
    # ---- 1.12 additive, server-only
    skipped: Annotated[list[ResearchSkip], BeforeValidator(_cap(8))] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    cached: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    degraded: bool = Field(default=False, json_schema_extra=SERVER_ONLY)


class FlightScoring(_Lenient):
    version: str = ""
    w_price: float = 0.0
    w_comfort: float = 0.0
    w_duration: float = 0.0


class RouteFacts(_Lenient):
    distance_km: int | None = None
    nonstop_estimate_minutes: int | None = None
    nonstop_carriers: list[str] = Field(default_factory=list)
    attribution: Short | None = None


class FlightOption(_Lenient):
    id: str = ""
    label: FlightLabel = FlightLabel.OTHER
    price: Money | None = None
    price_scope: PriceScope = PriceScope.TOTAL_ALL_TRAVELERS
    total_duration_minutes: int | None = None
    stops: int | None = None
    outbound: list[FlightSegment] = Field(default_factory=list)
    inbound: list[FlightSegment] = Field(default_factory=list)
    booking_links: list[Link] = Field(default_factory=list)
    notes: Txt | None = None
    price_is_indicative: bool = True
    # --- contract 1.1: additive. Facts the model may report (all optional, null = unknown).
    kind: OfferKind = OfferKind.ROUTE_STRATEGY
    carriers: list[str] = Field(default_factory=list, description="IATA 2-char airline codes")
    via_iata: list[str] = Field(default_factory=list, description="Connection airports")
    duration_is_estimated: bool = True
    longest_layover_minutes: int | None = None
    overnight_layover: bool | None = None
    red_eye: bool | None = None
    self_transfer: bool | None = None
    airport_change: bool | None = None
    checked_bags_included: int | None = Field(default=None, description="Per person per direction")
    cabin_bag_included: bool | None = None
    # --- contract 1.1: server-computed. Hidden from the LLM tool schema.
    labels: list[FlightLabel] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    price_basis: PriceBasis = Field(default=PriceBasis.OBSERVED_UNVERIFIED, json_schema_extra=SERVER_ONLY)
    price_low: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    price_high: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    price_max_seen: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.5: largest non-outlier DATED amount
    price_figure: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.5: the one figure every surface shows
    price_observations: list[PriceObservation] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    price_score: Score | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    duration_score: Score | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    comfort_score: Score | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    value_score: Score | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    comfort_confidence: Confidence = Field(default=Confidence.LOW, json_schema_extra=SERVER_ONLY)
    reasons: list[Txt] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    missing: list[Short] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    violates_prefs: list[Short] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    # ---- 1.6 additive, server-only
    figure_basis: FigureBasis | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    return_stops: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)  # null = not checked
    # ---- 1.8 additive, server-only: lowest round-trip teaser x season factor (only beside a FLOOR figure)
    figure_low: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.12 additive, server-only
    stops_basis: StopsBasis = Field(default=StopsBasis.UNKNOWN, json_schema_extra=SERVER_ONLY)
    price_median: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    observation_count: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)
    arrival_iata: str | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    departure_iata: str | None = Field(default=None, json_schema_extra=SERVER_ONLY)

    @field_validator("carriers", mode="before")
    @classmethod
    def _clean_carriers(cls, v: object) -> object:
        if not isinstance(v, list):
            return v
        out: list[str] = []
        for c in v:
            code = str(c).strip().upper()
            if _IATA2.fullmatch(code) and code not in out:
                out.append(code)
        return out

    @field_validator("price_observations", mode="after")
    @classmethod
    def _cap_observations(cls, v: list[PriceObservation]) -> list[PriceObservation]:
        return v[:10]

    @field_validator("reasons", mode="after")
    @classmethod
    def _cap_reasons(cls, v: list[str]) -> list[str]:
        return v[:5]


class FareLeg(_Lenient):
    """Contract 1.17, server-only. One direction of a fare pick; every field the source does not state is None/empty."""

    from_iata: str
    to_iata: str
    depart_at_local: str | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    arrive_at_local: str | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    stops: int | None = Field(default=None, ge=0, le=5, json_schema_extra=SERVER_ONLY)
    via_iata: Annotated[list[str], BeforeValidator(_cap(4))] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    carriers: Annotated[list[str], BeforeValidator(_cap(4))] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    carrier_names: Annotated[list[Short], BeforeValidator(_cap(4))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    flight_numbers: Annotated[list[Short], BeforeValidator(_cap(6))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    duration_minutes: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)

    @field_validator("carriers", mode="before")
    @classmethod
    def _clean_carriers(cls, v: object) -> object:
        if not isinstance(v, list):
            return v
        out: list[str] = []
        for c in v:
            code = str(c).strip().upper()
            if _IATA2.fullmatch(code) and code not in out:
                out.append(code)
        return out[:4]


class FarePick(_Lenient):
    """Contract 1.17, server-only. One fare pick (up to three per plan) with a Book link."""

    id: str = Field(pattern=r"^fp_[0-9]{1,2}$", json_schema_extra=SERVER_ONLY)
    labels: list[FarePickLabel] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    source: FareSource = Field(json_schema_extra=SERVER_ONLY)
    price_basis: PriceBasis = Field(json_schema_extra=SERVER_ONLY)
    price_per_person: Money = Field(json_schema_extra=SERVER_ONLY)
    price_total: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    price_converted: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    outbound: FareLeg = Field(json_schema_extra=SERVER_ONLY)
    inbound: FareLeg | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    checked_bags_included: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)
    cabin_bag_included: bool | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    seen_at: dt.datetime | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    expires_at: dt.datetime | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    book_link: Link | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    book_via_agent: bool = Field(default=False, json_schema_extra=SERVER_ONLY)


class FareSkip(_Lenient):
    """Contract 1.17, server-only. A fare source that was not used, and why."""

    source: FareSource
    reason: FareSkipReason


class FareSearch(_Lenient):
    """Contract 1.17, server-only. Which fare sources were asked and which answered."""

    asked: list[FareSource] = Field(default_factory=list)
    answered: list[FareSource] = Field(default_factory=list)
    skipped: Annotated[list[FareSkip], BeforeValidator(_cap(4))] = Field(default_factory=list)
    generated_at: dt.datetime | None = None


class FlightNoticeCode(StrEnum):
    """Contract 1.19. Why the multi-airport fare search shows less than expected. Server-set."""

    NO_ORIGIN_AIRPORT = "NO_ORIGIN_AIRPORT"
    NO_DEST_AIRPORT = "NO_DEST_AIRPORT"
    NO_FARES = "NO_FARES"
    BUDGET_CUT_SHORT = "BUDGET_CUT_SHORT"


class FlightNotice(_Lenient):
    """Contract 1.19, server-only. One notice about the airport search."""

    code: FlightNoticeCode
    text: Txt


class FlightChoice(_Lenient):
    """Contract 1.19, server-only. One fare pick tied to the airport it departs from."""

    airport_iata: str
    airport_city: Short | None = None
    pick: FarePick
    rank_reasons: Annotated[list[Short], BeforeValidator(_cap(3))] = Field(default_factory=list)  # CHEAPEST, FEWEST_STOPS, BEST_PER_HOUR
    # ---- 1.20 additive, server-only
    dates_differ: bool = Field(default=False, json_schema_extra=SERVER_ONLY)


class FlightSection(_Lenient):
    data_source: DataSource = DataSource.WEB_SEARCH
    search_params: FlightSearchParams | None = None
    options: list[FlightOption] = Field(default_factory=list, description="At most 8 options")
    search_links: list[Link] = Field(default_factory=list)
    tips: list[Txt] = Field(default_factory=list)
    # --- contract 1.1: server-computed. Hidden from the LLM tool schema.
    picks: FlightPicks | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    picks_summary: Annotated[str, BeforeValidator(_truncating(600))] | None = Field(
        default=None, json_schema_extra=SERVER_ONLY
    )
    airline_links: list[Link] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    research: FlightResearch | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    scoring: FlightScoring | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    route_facts: RouteFacts | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    open_jaw_suggestion: Txt | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.6
    # ---- 1.12 additive, server-only
    route_info: Annotated[list[RouteInfoItem], BeforeValidator(_cap(12))] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    airport_comparison: Annotated[list[AirportComparisonRow], BeforeValidator(_cap(4))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    # ---- 1.17 additive, server-only
    fare_picks: Annotated[list[FarePick], BeforeValidator(_cap(3))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    fare_search: FareSearch | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.19 additive, server-only
    flight_choices: Annotated[list[FlightChoice], BeforeValidator(_cap(6))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    flight_notice: FlightNotice | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.21 additive, server-only
    chosen_flight_id: str | None = Field(default=None, pattern=r"^fp_[1-9][0-9]?$", json_schema_extra=SERVER_ONLY)


# ----------------------------------------------------------------------------- GOOGLE PLACES (1.23)

_GOOGLE_PRICE = {
    "PRICE_LEVEL_INEXPENSIVE": PriceLevel.BUDGET,
    "PRICE_LEVEL_MODERATE": PriceLevel.MODERATE,
    "PRICE_LEVEL_EXPENSIVE": PriceLevel.EXPENSIVE,
    "PRICE_LEVEL_VERY_EXPENSIVE": PriceLevel.VERY_EXPENSIVE,
}


def google_price_level(value: str | None) -> PriceLevel | None:
    """Map a Google priceLevel string to our enum; anything else is None."""
    return _GOOGLE_PRICE.get(value) if value else None


class ReviewExcerpt(_Lenient):
    text: str = Field(max_length=600)
    author: Short
    author_link: Link | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    when: Short | None = None


class GoogleReviewSummary(_Lenient):
    text: str = Field(max_length=1000)
    disclosure: Short
    reviews_link: Link
    flag_link: Link


class GooglePlaceFacts(_Lenient):
    place_id: str = Field(max_length=300)
    rating: float | None = Field(default=None, ge=1, le=5)
    review_count: int | None = Field(default=None, ge=0)
    price_level: PriceLevel | None = None
    excerpts: Annotated[list[ReviewExcerpt], BeforeValidator(_cap(2))] = Field(default_factory=list)
    review_summary: GoogleReviewSummary | None = None
    maps_link: Link | None = None


# ----------------------------------------------------------------------------- HOTELS


class HotelRecommendation(_Lenient):
    id: str = ""
    name: Short
    stars: int | None = None
    type: AccommodationType | None = None
    neighborhood: Short | None = None
    price_per_night: Money | None = None
    total_price: Money | None = None
    price_is_indicative: bool = True
    rating: float | None = None
    why: Txt | None = Field(default=None, description="One sentence")
    amenities: list[Short] = Field(default_factory=list)
    within_budget: bool | None = None
    links: list[Link] = Field(default_factory=list)
    map_link: Link | None = None
    # ---- 1.2 additive, server-only
    ai_generated: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    verify_links: list[Link] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    # ---- 1.4 additive, server-only
    verification: PlaceVerification | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.23 additive, server-only
    google: GooglePlaceFacts | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class CityStay(_Lenient):
    city: Short
    check_in: dt.date
    check_out: dt.date
    nights: int
    recommendations: list[HotelRecommendation] = Field(default_factory=list, description="At most 4")
    search_links: list[Link] = Field(default_factory=list)
    coverage_note: Short | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.6
    google_hotels: Annotated[list[HotelRecommendation], BeforeValidator(_cap(5))] = Field(  # 1.23
        default_factory=list, json_schema_extra=SERVER_ONLY
    )


class HotelSection(_Lenient):
    data_source: DataSource = DataSource.WEB_SEARCH
    city_stays: list[CityStay] = Field(default_factory=list)
    content_origin: ContentOrigin = Field(default=ContentOrigin.RULES, json_schema_extra=SERVER_ONLY)


# ----------------------------------------------------------------------------- ITINERARY


class PlaceRef(_Lenient):
    name: Short
    address: Txt | None = None
    place_id: str | None = None
    map_link: Link | None = None


class TransportLeg(_Lenient):
    mode: TransportMode = TransportMode.WALK
    duration_minutes: int | None = None
    note: Txt | None = None
    directions_link: Link | None = None


class ItineraryItem(_Lenient):
    id: str = ""
    time_of_day: TimeOfDay = TimeOfDay.MORNING
    start_time: str | None = Field(default=None, description="HH:MM")
    title: Short
    description: Txt | None = None
    place: PlaceRef | None = None
    opening_hours_hint: Short | None = None
    duration_minutes: int | None = None
    estimated_cost: Money | None = Field(default=None, description="PER PERSON; amount 0 if free")
    booking_link: Link | None = None
    accessibility_note: Txt | None = None
    transport_to_next: TransportLeg | None = None
    # ---- 1.2 additive, server-only
    ai_generated: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    verify_links: list[Link] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    # ---- 1.4 additive, server-only
    verification: PlaceVerification | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.5 additive, server-only
    day_trip: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    distance_km: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)
    # ---- 1.6 additive, server-only
    item_kind: ItemKind | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.8 additive, server-only: the organiser's page for a seasonal EVENT / ANCHOR item
    event_source: Source | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class ItineraryDay(_Lenient):
    day_number: int
    date: dt.date
    city: Short
    theme: Short | None = None
    items: list[ItineraryItem] = Field(default_factory=list)
    restaurant_ids: list[str] = Field(default_factory=list)
    meals: Annotated[list[DayMeal], BeforeValidator(_cap(2))] = Field(  # contract 1.4, server-set
        default_factory=list, json_schema_extra=SERVER_ONLY
    )


class ItinerarySection(_Lenient):
    days: list[ItineraryDay] = Field(default_factory=list)
    local_transport_daily_estimate: Money | None = Field(default=None, description="Per person per day")
    local_transport_tips: list[Txt] = Field(default_factory=list)
    attribution: str | None = None
    content_origin: ContentOrigin = Field(default=ContentOrigin.RULES, json_schema_extra=SERVER_ONLY)
    interest_tags: Annotated[list[str], BeforeValidator(_cap(8))] = Field(  # 1.5, closed vocabulary only
        default_factory=list, json_schema_extra=SERVER_ONLY
    )


# ----------------------------------------------------------------------------- PLACES TO VISIT (1.23)


class Attraction(_Lenient):
    id: str
    name: Short
    google: GooglePlaceFacts


class CityPlaces(_Lenient):
    city: Short
    top: Annotated[list[Attraction], BeforeValidator(_cap(6))] = Field(default_factory=list)
    gems: Annotated[list[Attraction], BeforeValidator(_cap(4))] = Field(default_factory=list)


class PlacesToVisitSection(_Lenient):
    cities: list[CityPlaces] = Field(default_factory=list)
    attribution: str = "Google Maps"


# ----------------------------------------------------------------------------- DINING


class Restaurant(_Lenient):
    id: str = ""
    name: Short
    city: Short
    neighborhood: Short | None = None
    cuisine: Short | None = None
    diet_tags: list[Short] = Field(default_factory=list)
    diet_confidence: Confidence = Confidence.LOW
    price_level: PriceLevel = PriceLevel.UNKNOWN
    rating: float | None = None
    address: Txt | None = None
    map_link: Link | None = None
    website: Link | None = None
    source: PlaceSource = PlaceSource.WEB_SEARCH
    notes: Txt | None = None
    # ---- 1.2 additive, server-only
    ai_generated: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    verify_links: list[Link] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)
    # ---- 1.4 additive, server-only
    verification: PlaceVerification | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    menu: RestaurantMenu | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    review_points: Annotated[list[ReviewPoint], BeforeValidator(_cap(3))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    review_links: Annotated[list[Link], BeforeValidator(_cap(3))] = Field(
        default_factory=list, json_schema_extra=SERVER_ONLY
    )
    # ---- 1.23 additive, server-only
    google: GooglePlaceFacts | None = Field(default=None, json_schema_extra=SERVER_ONLY)


class Phrase(_Lenient):
    language: Short
    phrase: Short
    translation: Short


class DiningSection(_Lenient):
    diet_summary: Txt | None = None
    restaurants: list[Restaurant] = Field(default_factory=list)
    daily_food_cost_per_person: Money | None = None
    phrases: list[Phrase] = Field(default_factory=list)
    tips: list[Txt] = Field(default_factory=list)
    attribution: str | None = None
    content_origin: ContentOrigin = Field(default=ContentOrigin.RULES, json_schema_extra=SERVER_ONLY)


# ----------------------------------------------------------------------------- BUDGET (server-computed)


class BudgetLine(_Lenient):
    category: BudgetItem
    description: str
    amount: Money
    basis: Basis
    in_scope: bool
    estimate_kind: EstimateKind = Field(default=EstimateKind.SECTION, json_schema_extra=SERVER_ONLY)  # 1.2
    tier: CostTier | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.5
    unit_note: Short | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.5
    line_kind: BudgetLineKind | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.6


class UserBudget(_Lenient):
    amount: float
    currency: str
    scope: BudgetScope
    covers: list[BudgetItem] = Field(default_factory=list)


class LeanTradeOff(_Lenient):
    code: LeanTradeOffCode
    text: Annotated[str, BeforeValidator(_truncating(200))]
    saving: Money | None = None


class LeanItem(_Lenient):
    source_item_id: str | None = None  # id of the itinerary item this was kept from; None for generic free time
    title: Short
    time_of_day: TimeOfDay = TimeOfDay.MORNING
    place_name: Short | None = None
    estimated_cost: Money | None = None
    day_trip: bool = False
    distance_km: int | None = None
    rule_based: bool = False
    cost_unknown: bool = False  # 1.6
    # ---- 1.7 additive, server-only
    neutral: bool = Field(default=False, json_schema_extra=SERVER_ONLY)
    not_priced: bool = Field(default=False, json_schema_extra=SERVER_ONLY)


class LeanDay(_Lenient):
    day_number: int
    date: dt.date
    city: Short
    kind: str = "FULL"  # ARRIVAL | FULL | TRANSFER | DEPARTURE
    items: Annotated[list[LeanItem], BeforeValidator(_cap(5))] = Field(default_factory=list)
    dropped_item_ids: list[str] = Field(default_factory=list)


class ShorterTrip(_Lenient):
    nights_cut: int
    new_nights: int
    suggested_end_date: dt.date
    total_in_scope: Money
    fits: bool
    note: Short = ""


class LeanPlan(_Lenient):
    """Contract 1.5, server-built. A rebuilt, deterministic low-cost variant of the whole trip. Dates never change."""

    status: BudgetStatus | None = None
    fits: bool = False
    lines: list[BudgetLine] = Field(default_factory=list)
    total_estimated: Money
    total_in_scope: Money
    difference: Money  # signed: budget - total
    share_of_budget_pct: int | None = Field(default=None, ge=0)
    flight_option_id: str | None = None
    trade_offs: Annotated[list[LeanTradeOff], BeforeValidator(_cap(8))] = Field(default_factory=list)
    days: Annotated[list[LeanDay], BeforeValidator(_cap(30))] = Field(default_factory=list)
    shorter_trip: ShorterTrip | None = None
    true_minimum_statement: Txt | None = None
    intro_text: Txt | None = None
    intro_ai_generated: bool = False
    notes: Annotated[list[Short], BeforeValidator(_cap(4))] = Field(default_factory=list)


class BudgetSection(_Lenient):
    currency: str
    user_budget: UserBudget
    travelers_count: int
    lines: list[BudgetLine] = Field(default_factory=list)
    total_estimated: Money
    total_in_scope: Money
    budget_total: Money
    difference: Money
    status: BudgetStatus | None = None
    fx_rates_used: list[FxRate] = Field(default_factory=list)
    savings_tips: list[str] = Field(default_factory=list)
    not_estimated: list[BudgetItem] = Field(default_factory=list, json_schema_extra=SERVER_ONLY)  # 1.2
    # ---- 1.5 additive, server-only
    cost_tier: CostTier | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    tier_reason: TierReason | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    share_of_budget_pct: int | None = Field(default=None, ge=0, json_schema_extra=SERVER_ONLY)  # uncapped
    fit_explanation: Txt | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    minimum_estimate: Money | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    minimum_note: Short | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    lean_plan: LeanPlan | None = Field(default=None, json_schema_extra=SERVER_ONLY)
    # ---- 1.7 additive, server-only
    intercity_at_risk: bool = Field(default=False, json_schema_extra=SERVER_ONLY)


# ----------------------------------------------------------------------------- ESSENTIALS


class Insurance(_Lenient):
    required_for_visa: bool | None = None
    min_coverage: Short | None = None
    notes: Txt | None = None
    links: list[Link] = Field(default_factory=list)


class ConnectivityOption(_Lenient):
    type: ConnectivityType = ConnectivityType.ESIM
    provider_hint: Short | None = None
    approx_cost: Money | None = None
    notes: Txt | None = None


class Connectivity(_Lenient):
    options: list[ConnectivityOption] = Field(default_factory=list)


class MoneyInfo(_Lenient):
    local_currency: Short | None = None
    cash_vs_card: Txt | None = None
    atm_tips: Txt | None = None
    tipping: Txt | None = None


class Health(_Lenient):
    vaccinations: list[Short] = Field(default_factory=list)
    notes: Txt | None = None
    links: list[Link] = Field(default_factory=list)


class Safety(_Lenient):
    advisory_summary: Txt | None = None
    common_scams: list[Txt] = Field(default_factory=list)
    links: list[Link] = Field(default_factory=list)


class Weather(_Lenient):
    summary: Txt | None = None
    avg_high_c: float | None = None
    avg_low_c: float | None = None
    rain_note: Txt | None = None


class Power(_Lenient):
    plug_types: list[Short] = Field(default_factory=list)
    voltage: Short | None = None
    frequency_hz: int | None = None
    adapter_needed_from_residence: bool | None = None


class EmergencyNumber(_Lenient):
    service: Short
    number: Short


class TransitPass(_Lenient):
    """Contract 1.7. Server-built from a curated, sourced row; never set by the LLM."""

    name: Short
    price: Money
    period: Short = "CALENDAR_MONTH"
    coverage: Txt
    source: Source
    last_checked: dt.date


class EssentialsSection(_Lenient):
    insurance: Insurance | None = None
    connectivity: Connectivity | None = None
    money: MoneyInfo | None = None
    health: Health | None = None
    safety: Safety | None = None
    weather: Weather | None = None
    power: Power | None = None
    customs_etiquette: list[Txt] = Field(default_factory=list)
    emergency_numbers: list[EmergencyNumber] = Field(default_factory=list)
    language_tips: list[Txt] = Field(default_factory=list)
    other_entry_requirements: list[Txt] = Field(default_factory=list)
    sources: list[Source] = Field(default_factory=list)
    transit_pass: TransitPass | None = Field(default=None, json_schema_extra=SERVER_ONLY)  # 1.7


# ----------------------------------------------------------------------------- CHECKLIST


class TimelineItem(_Lenient):
    due_date: dt.date | None = None
    relative: Short | None = Field(default=None, description="e.g. T-45d")
    task: Short
    category: TimelineCategory = TimelineCategory.OTHER
    traveler_refs: list[str] = Field(default_factory=list)
    link: Link | None = None


class PackingCategory(_Lenient):
    category: Short
    items: list[Short] = Field(default_factory=list)


class ChecklistSection(_Lenient):
    timeline: list[TimelineItem] = Field(default_factory=list)
    packing_list: list[PackingCategory] = Field(default_factory=list)
    documents_to_carry: list[Short] = Field(default_factory=list)
