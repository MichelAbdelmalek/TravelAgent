"""Shared types: enums, text sanitisers, Money, Link, Source, Warning."""

from __future__ import annotations

import unicodedata
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    field_validator,
)
from pydantic.json_schema import JsonDict

# ----------------------------------------------------------------------------- enums


class TripPurpose(StrEnum):
    TOURISM = "TOURISM"
    BUSINESS = "BUSINESS"
    FAMILY_VISIT = "FAMILY_VISIT"
    FRIENDS_VISIT = "FRIENDS_VISIT"
    TRANSIT = "TRANSIT"
    MEDICAL = "MEDICAL"
    OTHER = "OTHER"


class ResidenceStatus(StrEnum):
    CITIZEN = "CITIZEN"
    PERMANENT_RESIDENT = "PERMANENT_RESIDENT"
    RESIDENCE_PERMIT = "RESIDENCE_PERMIT"
    STUDENT_PERMIT = "STUDENT_PERMIT"
    WORK_PERMIT = "WORK_PERMIT"
    OTHER = "OTHER"


class DatesMode(StrEnum):
    EXACT = "EXACT"
    FLEXIBLE = "FLEXIBLE"


class AgeGroup(StrEnum):
    INFANT = "INFANT"
    CHILD = "CHILD"
    TEEN = "TEEN"
    ADULT = "ADULT"
    SENIOR = "SENIOR"


class BudgetScope(StrEnum):
    TOTAL = "TOTAL"
    PER_PERSON = "PER_PERSON"


class BudgetItem(StrEnum):
    FLIGHTS = "FLIGHTS"
    ACCOMMODATION = "ACCOMMODATION"
    FOOD = "FOOD"
    ACTIVITIES = "ACTIVITIES"
    LOCAL_TRANSPORT = "LOCAL_TRANSPORT"
    VISA_FEES = "VISA_FEES"
    INSURANCE = "INSURANCE"
    CONNECTIVITY = "CONNECTIVITY"
    SHOPPING_MISC = "SHOPPING_MISC"


class DietTag(StrEnum):
    VEGAN = "VEGAN"
    VEGETARIAN = "VEGETARIAN"
    PESCATARIAN = "PESCATARIAN"
    HALAL = "HALAL"
    KOSHER = "KOSHER"
    GLUTEN_FREE = "GLUTEN_FREE"
    LACTOSE_FREE = "LACTOSE_FREE"
    NUT_FREE = "NUT_FREE"
    LOW_SODIUM = "LOW_SODIUM"
    DIABETIC = "DIABETIC"
    OTHER = "OTHER"


class Pace(StrEnum):
    RELAXED = "RELAXED"
    BALANCED = "BALANCED"
    PACKED = "PACKED"


class TravelStyle(StrEnum):
    CULTURE = "CULTURE"
    NATURE = "NATURE"
    ADVENTURE = "ADVENTURE"
    FOOD = "FOOD"
    NIGHTLIFE = "NIGHTLIFE"
    SHOPPING = "SHOPPING"
    FAMILY = "FAMILY"
    ROMANTIC = "ROMANTIC"
    LUXURY = "LUXURY"
    BUDGET = "BUDGET"
    WELLNESS = "WELLNESS"
    BUSINESS = "BUSINESS"


class AccommodationType(StrEnum):
    HOTEL = "HOTEL"
    APARTMENT = "APARTMENT"
    RESORT = "RESORT"
    HOSTEL = "HOSTEL"
    GUESTHOUSE = "GUESTHOUSE"
    BNB = "BNB"
    VILLA = "VILLA"


class MustHave(StrEnum):
    WIFI = "WIFI"
    BREAKFAST = "BREAKFAST"
    POOL = "POOL"
    PARKING = "PARKING"
    KITCHEN = "KITCHEN"
    FAMILY_ROOM = "FAMILY_ROOM"
    ACCESSIBLE_ROOM = "ACCESSIBLE_ROOM"
    AIR_CONDITIONING = "AIR_CONDITIONING"
    GYM = "GYM"
    PET_FRIENDLY = "PET_FRIENDLY"


class CabinClass(StrEnum):
    ECONOMY = "ECONOMY"
    PREMIUM_ECONOMY = "PREMIUM_ECONOMY"
    BUSINESS = "BUSINESS"
    FIRST = "FIRST"


class Section(StrEnum):
    VISA = "VISA"
    FLIGHTS = "FLIGHTS"
    HOTELS = "HOTELS"
    ITINERARY = "ITINERARY"
    DINING = "DINING"
    BUDGET = "BUDGET"
    ESSENTIALS = "ESSENTIALS"
    CHECKLIST = "CHECKLIST"


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    AWAITING_INPUT = "AWAITING_INPUT"  # contract 1.10, only with HITL_ENABLED


class AgentName(StrEnum):
    PLANNER = "PLANNER"
    VISA = "VISA"
    FLIGHTS = "FLIGHTS"
    HOTELS = "HOTELS"
    ITINERARY = "ITINERARY"
    DINING = "DINING"
    ESSENTIALS = "ESSENTIALS"
    BUDGET = "BUDGET"
    SYNTHESIZER = "SYNTHESIZER"


class AgentStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    FALLBACK = "FALLBACK"


class AgentErrorCode(StrEnum):
    TIMEOUT = "TIMEOUT"
    ITERATION_LIMIT = "ITERATION_LIMIT"
    COST_LIMIT = "COST_LIMIT"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    CANCELLED = "CANCELLED"
    INTERNAL = "INTERNAL"


class SectionStatus(StrEnum):
    OK = "OK"
    PARTIAL = "PARTIAL"
    FALLBACK = "FALLBACK"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class LinkKind(StrEnum):
    OFFICIAL = "OFFICIAL"
    APPLICATION_FORM = "APPLICATION_FORM"
    APPOINTMENT = "APPOINTMENT"
    BOOKING = "BOOKING"
    SEARCH = "SEARCH"
    MAP = "MAP"
    DIRECTIONS = "DIRECTIONS"
    INFO = "INFO"
    RESTAURANT = "RESTAURANT"
    TICKETS = "TICKETS"


class Trust(StrEnum):
    GOVERNMENT = "GOVERNMENT"
    AUTHORIZED_PROVIDER = "AUTHORIZED_PROVIDER"
    COMMERCIAL = "COMMERCIAL"
    UNKNOWN = "UNKNOWN"


class Severity(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DocStatus(StrEnum):
    """Contract 1.3. How firmly a document or item is required. Server-set."""

    REQUIRED = "REQUIRED"
    LIKELY = "LIKELY"
    OPTIONAL = "OPTIONAL"
    VERIFY = "VERIFY"


class DocGroup(StrEnum):
    IDENTITY = "IDENTITY"
    APPLICATION = "APPLICATION"
    TRAVEL = "TRAVEL"
    ACCOMMODATION = "ACCOMMODATION"
    FINANCES = "FINANCES"
    INSURANCE = "INSURANCE"
    TIES = "TIES"
    PURPOSE = "PURPOSE"
    MINORS = "MINORS"
    PREVIOUS_TRAVEL = "PREVIOUS_TRAVEL"
    OTHER = "OTHER"


class FactOrigin(StrEnum):
    CURATED = "CURATED"
    FETCHED = "FETCHED"
    DATASET = "DATASET"
    RULE = "RULE"
    PLAN = "PLAN"
    SEARCH = "SEARCH"
    AI_EXPLANATION = "AI_EXPLANATION"
    RESEARCHED = "RESEARCHED"  # contract 1.4: found automatically this job on a page, not reviewed


class FactSourceKind(StrEnum):
    """Contract 1.4. For FactOrigin.RESEARCHED: kind of page the fact was found on."""

    OFFICIAL = "OFFICIAL"
    SECONDARY = "SECONDARY"


class FactMethod(StrEnum):
    """Contract 1.4. How a RESEARCHED fact was extracted."""

    TABLE = "TABLE"
    TEXT_RULE = "TEXT_RULE"
    LLM = "LLM"


class LinkCheck(StrEnum):
    """Contract 1.4. Result of the server's link check. NOT_CHECKED is neither good nor bad."""

    OK = "OK"
    FAILED = "FAILED"  # legacy (contract 1.4/1.5); the server no longer emits it from 1.6
    NOT_CHECKED = "NOT_CHECKED"
    BROKEN = "BROKEN"  # contract 1.6: 404/410 or another error status
    BLOCKED = "BLOCKED"  # contract 1.6: the site refuses automatic checks (401/403/429/451/503, challenge)
    UNREACHABLE = "UNREACHABLE"  # contract 1.6: no response (timeout, DNS, TLS)


class ChecklistKind(StrEnum):
    VISA_FREE_ENTRY = "VISA_FREE_ENTRY"
    ETA_EVISA_PORTAL = "ETA_EVISA_PORTAL"
    ARRIVAL_VISA = "ARRIVAL_VISA"
    CONSULAR_VISA = "CONSULAR_VISA"
    NO_ADMISSION = "NO_ADMISSION"
    CITIZEN = "CITIZEN"
    UNKNOWN = "UNKNOWN"


class VisaStepKind(StrEnum):
    CHECK = "CHECK"
    FORM = "FORM"
    APPOINTMENT = "APPOINTMENT"
    DOCUMENTS = "DOCUMENTS"
    BIOMETRICS = "BIOMETRICS"
    PAYMENT = "PAYMENT"
    TRACK = "TRACK"
    COLLECT = "COLLECT"
    OTHER = "OTHER"


class AmountKind(StrEnum):
    OFFICIAL = "OFFICIAL"
    PROVIDER_SEE_LINK = "PROVIDER_SEE_LINK"


class TimelineKind(StrEnum):
    EARLIEST = "EARLIEST"
    BOOK_APPOINTMENT = "BOOK_APPOINTMENT"
    LATEST = "LATEST"
    TRAVEL = "TRAVEL"


class FundsStatus(StrEnum):
    MEETS = "MEETS"
    BELOW = "BELOW"
    VERIFY = "VERIFY"


class Basis(StrEnum):
    QUOTED = "QUOTED"
    ESTIMATED = "ESTIMATED"


class DataSource(StrEnum):
    AMADEUS = "AMADEUS"
    GOOGLE_PLACES = "GOOGLE_PLACES"
    WEB_SEARCH = "WEB_SEARCH"
    DEEP_LINKS_ONLY = "DEEP_LINKS_ONLY"
    MIXED = "MIXED"


# ----------------------------------------------------------------------------- text


def clean_text(v: str) -> str:
    """NFC-normalise, drop control characters (except newline/tab), strip."""
    v = unicodedata.normalize("NFC", v)
    v = "".join(ch for ch in v if ch in "\n\t" or not unicodedata.category(ch).startswith("C"))
    return v.strip()


# Request-side text: strict length (validation error when too long).
SafeText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), AfterValidator(clean_text)]
SafeNotes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500), AfterValidator(clean_text)]
SafeCity = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80), AfterValidator(clean_text)]


def _truncating(limit: int):
    def _f(v: Any) -> Any:
        if v is None:
            return v
        if isinstance(v, int | float) and not isinstance(v, bool):
            v = str(v)
        if not isinstance(v, str):
            return v
        return clean_text(v)[:limit]

    return _f


# LLM-side text: lenient (truncate instead of failing so small models do not loop on repairs).
Txt = Annotated[str, BeforeValidator(_truncating(1500))]
Short = Annotated[str, BeforeValidator(_truncating(200))]

# ----------------------------------------------------------------------------- common models


class ContentOrigin(StrEnum):
    """Contract 1.2. Who wrote a tab's content. Server-set; never in LLM tool schemas."""

    RULES = "RULES"
    AI_DRAFT = "AI_DRAFT"
    AGENT = "AGENT"


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


Decimal2 = Annotated[Decimal, PlainSerializer(lambda v: float(v), return_type=float, when_used="json")]


class Money(_Lenient):
    amount: Decimal2
    currency: str = Field(min_length=3, max_length=3, description="ISO-4217 code, e.g. EUR")

    @field_validator("currency")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()


class Link(_Lenient):
    url: str = Field(max_length=2048)
    label: Short
    kind: LinkKind = LinkKind.INFO
    # Server-controlled fields. Hidden from the LLM tool schema and overwritten in post-processing.
    domain: str | None = None
    trust: Trust = Trust.UNKNOWN
    from_tool: bool = False
    verified: bool = False
    check_status: LinkCheck = LinkCheck.NOT_CHECKED  # contract 1.4


class Source(_Lenient):
    url: str = Field(max_length=2048)
    title: Short = ""
    # server-controlled
    domain: str | None = None
    trust: Trust = Trust.UNKNOWN
    accessed_at: datetime | None = None


# Fields the server computes. Hidden from every LLM tool schema (see app.llm.schema).
SERVER_ONLY: JsonDict = {"server_only": True}


class FactRef(_Lenient):
    """Contract 1.3. Provenance of one visa fact. Server-built only; hidden from LLM tool schemas."""

    origin: FactOrigin
    source_id: str | None = Field(default=None, pattern=r"^[a-z0-9_.-]{1,64}$")
    source: Source | None = None
    last_checked: date | None = None
    confidence: Confidence = Confidence.LOW
    stale: bool = False
    # contract 1.4 (server-set)
    source_kind: FactSourceKind | None = None
    method: FactMethod | None = None
    quote: str | None = Field(default=None, max_length=240)
    draft: bool = False
    # contract 1.14 (server-set): the fact was read from text a person pasted, not fetched; never shown as "found on the page"
    via_paste: bool = False


class Warning_(_Lenient):  # noqa: N801  (avoid clashing with builtin Warning)
    severity: Severity = Severity.INFO
    code: Short
    message: Txt
    traveler_refs: list[str] = Field(default_factory=list)


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    web_searches: int = 0
    web_fetches: int = 0
    estimated_cost_usd: float | None = None


# Fields that only the server may set; stripped from tool schemas (see app.llm.schema).
SERVER_ONLY_LINK_FIELDS = ("domain", "trust", "from_tool", "verified", "accessed_at", "check_status")
