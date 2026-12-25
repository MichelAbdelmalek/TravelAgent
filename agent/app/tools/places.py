"""Google Places API (New) Text Search client, behind a persisted free-tier counter.

Enabled only when PLACES_ENABLED is true AND GOOGLE_PLACES_API_KEY is set. The key travels in the
X-Goog-Api-Key header, never in the URL, and is never logged. Results are not stored beyond one job.

Billing (SKU) note. The field mask below asks for rating, userRatingCount, priceLevel, reviews and
reviewSummary. These are Enterprise / Enterprise + Atmosphere class fields, so a call is billed at the
Text Search Enterprise + Atmosphere tier, whose free allowance is 1,000 calls per month (Text Search Pro
has 5,000, Enterprise 1,000). The exact field-to-tier mapping is NOT verified on Google's pricing page
(it lists tiers but does not map each field), so the strictest tier is assumed: every call counts against
the smallest free cap of 1,000 per month. The default PLACES_MONTHLY_CAP of 800 stays under it.

Order in text_search: flag/key check, breaker check, budget.reserve() (the count is taken BEFORE the
call, and a failed call still counts), then the POST. Redirects are never followed.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

import httpx

from app.config import Settings
from app.services import netguard
from app.services.places_budget import PlacesBudget, Reserve
from app.services.politeness import CircuitBreaker

log = logging.getLogger("app.places")

PLACES_HOST = "places.googleapis.com"
SEARCH_PATH = "/v1/places:searchText"
FIELD_MASK = (
    "places.id,places.displayName,places.rating,places.userRatingCount,places.priceLevel,"
    "places.googleMapsUri,places.reviews,places.reviewSummary"
)
_ALLOWED_URL_HOSTS = frozenset({"maps.google.com", "www.google.com", "google.com"})
MAX_NAME = 120
MAX_ID = 300  # GooglePlaceFacts.place_id cap
MAX_URL = 2048  # Link.url cap
MAX_REVIEW = 600
MAX_SUMMARY = 1000
MAX_REVIEWS = 5


class PlaceKind(StrEnum):
    HOTEL = "lodging"
    RESTAURANT = "restaurant"
    ATTRACTION = "tourist_attraction"


class PlacesSkip(StrEnum):
    DISABLED = "DISABLED"
    KEY_MISSING = "KEY_MISSING"
    CAP_REACHED = "CAP_REACHED"
    STORE_ERROR = "STORE_ERROR"
    BREAKER_OPEN = "BREAKER_OPEN"
    HTTP_ERROR = "HTTP_ERROR"
    TIMEOUT = "TIMEOUT"
    BAD_RESPONSE = "BAD_RESPONSE"


class PlacesUnavailable(Exception):
    def __init__(self, reason: PlacesSkip) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class GReview:
    text: str
    author: str
    author_uri: str | None
    rating: int | None
    when: str | None


@dataclass(frozen=True)
class GSummary:
    text: str
    disclosure: str
    reviews_uri: str
    flag_uri: str


@dataclass(frozen=True)
class GPlace:
    place_id: str
    name: str
    rating: float | None
    count: int | None
    price_level: str | None
    maps_uri: str | None
    reviews: tuple[GReview, ...]
    summary: GSummary | None


def _str(v: object) -> str | None:
    return v if isinstance(v, str) and v.strip() else None


def _text(v: object) -> str | None:
    return _str(v.get("text")) if isinstance(v, dict) else None


def _url(v: object) -> str | None:
    s = _str(v)
    if s is None or len(s) > MAX_URL:
        return None
    try:
        parts = urlsplit(s)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or port is not None:
        return None
    return s if (parts.hostname or "").lower() in _ALLOWED_URL_HOSTS else None


def _review(raw: object) -> GReview | None:
    if not isinstance(raw, dict):
        return None
    text = _text(raw.get("text")) or _text(raw.get("originalText"))
    attr = raw.get("authorAttribution")
    author = _str(attr.get("displayName")) if isinstance(attr, dict) else None
    if text is None or len(text) > MAX_REVIEW or author is None:
        return None
    rating = raw.get("rating")
    ok = isinstance(rating, int) and not isinstance(rating, bool) and 1 <= rating <= 5
    return GReview(
        text=text,
        author=author,
        author_uri=_url(attr.get("uri")) if isinstance(attr, dict) else None,
        rating=rating if ok else None,
        when=_str(raw.get("relativePublishTimeDescription")),
    )


def _summary(raw: object) -> GSummary | None:
    if not isinstance(raw, dict):
        return None
    text, disc = _text(raw.get("text")), _text(raw.get("disclosureText"))
    reviews_uri, flag_uri = _url(raw.get("reviewsUri")), _url(raw.get("flagContentUri"))
    if text is None or disc is None or reviews_uri is None or flag_uri is None or len(text) > MAX_SUMMARY:
        return None
    return GSummary(text=text, disclosure=disc, reviews_uri=reviews_uri, flag_uri=flag_uri)


def _place(raw: object) -> GPlace | None:
    if not isinstance(raw, dict):
        return None
    pid, name = _str(raw.get("id")), _text(raw.get("displayName"))
    if pid is None or name is None or len(name) > MAX_NAME or len(pid) > MAX_ID:
        return None
    rating = raw.get("rating")
    ok_rating = isinstance(rating, int | float) and not isinstance(rating, bool) and 1 <= rating <= 5
    count = raw.get("userRatingCount")
    ok_count = isinstance(count, int) and not isinstance(count, bool) and count >= 0
    raw_reviews = raw.get("reviews")
    reviews: list[GReview] = []
    for item in (raw_reviews if isinstance(raw_reviews, list) else [])[:MAX_REVIEWS]:
        r = _review(item)
        if r is not None:
            reviews.append(r)
    return GPlace(
        place_id=pid,
        name=name,
        rating=float(rating) if ok_rating else None,  # type: ignore[arg-type]
        count=count if ok_count else None,  # type: ignore[arg-type]
        price_level=_str(raw.get("priceLevel")),
        maps_uri=_url(raw.get("googleMapsUri")),
        reviews=tuple(reviews),
        summary=_summary(raw.get("reviewSummary")),
    )


def parse_places(body: dict) -> list[GPlace]:
    """Validate a Text Search body. Raises ValueError when the shape is not a places list."""
    items = body.get("places", [])
    if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
        raise ValueError("places is not a list of objects")
    return [p for p in (_place(i) for i in items) if p is not None]


_BUDGET_SKIP = {Reserve.CAP_REACHED: PlacesSkip.CAP_REACHED, Reserve.STORE_ERROR: PlacesSkip.STORE_ERROR}


class PlacesClient:
    def __init__(self, http: httpx.AsyncClient, settings: Settings, budget: PlacesBudget, breaker: CircuitBreaker) -> None:
        self._http = http
        self._settings = settings
        self._budget = budget
        self._breaker = breaker

    def _skip(self, kind: PlaceKind, reason: PlacesSkip, started: float) -> PlacesUnavailable:
        log.info("places_call kind=%s status=%s kept=0 s=%.2f", kind.value, reason.value, time.monotonic() - started)
        return PlacesUnavailable(reason)

    async def text_search(self, query: str, kind: PlaceKind, *, language: str, page_size: int) -> list[GPlace]:
        s = self._settings
        t0 = time.monotonic()
        if not s.places_flag:
            raise self._skip(kind, PlacesSkip.DISABLED, t0)
        if s.google_places_api_key is None:
            raise self._skip(kind, PlacesSkip.KEY_MISSING, t0)
        if self._breaker.is_open(PLACES_HOST):
            raise self._skip(kind, PlacesSkip.BREAKER_OPEN, t0)
        reserved = await self._budget.reserve()
        if reserved is not Reserve.OK:
            raise self._skip(kind, _BUDGET_SKIP[reserved], t0)
        body = {"textQuery": query, "includedType": kind.value, "pageSize": page_size, "languageCode": language}
        headers = {
            "X-Goog-Api-Key": s.google_places_api_key.get_secret_value(),
            "X-Goog-FieldMask": FIELD_MASK,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        try:
            resp = await netguard.safe_request(
                self._http,
                "POST",
                s.places_base_url.rstrip("/") + SEARCH_PATH,
                headers=headers,
                timeout=s.places_timeout_s,
                max_bytes=2_000_000,
                max_redirects=0,
                content=json.dumps(body).encode(),
            )
        except netguard.BlockedURL as exc:
            cause = exc.__cause__
            timed_out = isinstance(cause, httpx.TimeoutException | TimeoutError)
            reason = PlacesSkip.TIMEOUT if timed_out else PlacesSkip.HTTP_ERROR
            self._breaker.trip(PLACES_HOST, reason.value, s.places_breaker_ttl_s)
            raise self._skip(kind, reason, t0) from None
        if resp.status != 200:
            self._breaker.trip(PLACES_HOST, f"http_{resp.status}", s.places_breaker_ttl_s)
            log.info("places_call kind=%s status=%s kept=0 s=%.2f", kind.value, resp.status, time.monotonic() - t0)
            raise PlacesUnavailable(PlacesSkip.HTTP_ERROR)
        try:
            data = json.loads(resp.body)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            places = parse_places(data)
        except ValueError:
            raise self._skip(kind, PlacesSkip.BAD_RESPONSE, t0) from None
        log.info("places_call kind=%s status=200 kept=%d s=%.2f", kind.value, len(places), time.monotonic() - t0)
        return places
