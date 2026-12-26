"""Real places from Google Places (Text Search) for the stay cities: hotels now, restaurants and attractions later.

Only the city, the country and a generic category or diet phrase leave the app (place_rank.query). Google text is
never given to the local LLM, and logs carry no city, place or review text.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from pydantic import ValidationError

from app.config import Settings
from app.models.brief import TripBrief
from app.models.common import Confidence, DataSource, LinkKind, Section, Severity, Warning_
from app.models.request import PlanRequest
from app.models.sections import (
    Attraction,
    CityPlaces,
    DiningSection,
    GooglePlaceFacts,
    GoogleReviewSummary,
    HotelRecommendation,
    HotelSection,
    PlaceSource,
    PlacesToVisitSection,
    PriceLevel,
    Restaurant,
    ReviewExcerpt,
    VerifyStatus,
    google_price_level,
)
from app.orchestration.fallbacks import country_name
from app.services import place_rank
from app.services.link_policy import OfficialDomains, make_link
from app.tools import deeplinks as dl
from app.tools.places import GPlace, PlaceKind, PlacesClient, PlacesSkip, PlacesUnavailable

logger = logging.getLogger("app.real_places")

CONCURRENCY = 3
OVERALL_TIMEOUT_S = 45.0
_PAGE = {PlaceKind.HOTEL: 10, PlaceKind.RESTAURANT: 10, PlaceKind.ATTRACTION: 20}

NOTICES: dict[str, str] = {
    "PLACES_CAP_REACHED": "Real places from Google were not added for every city: this month's free Google allowance used by this app is spent. The plan shows the usual suggestions and search links.",
    "PLACES_STORE_ERROR": "Real places from Google were not added: the app could not read its usage counter, so it made no Google request. The plan shows the usual suggestions and search links.",
    "PLACES_KEY_MISSING": "Real places from Google are switched on but no Google key is set, so none were added.",
    "PLACES_UNAVAILABLE": "Google places could not be fetched for some cities this time. The plan shows the usual suggestions and search links there.",
    "PLACES_NO_CITY": "Real places from Google need a city; this plan names only a country, so none were added.",
}


def _notice(code: str) -> Warning_:
    return Warning_(severity=Severity.INFO, code=code, message=NOTICES[code])


@dataclass
class CityResults:
    city: str
    hotels: list[GPlace] | None
    restaurants: list[GPlace] | None
    attractions: list[GPlace] | None


def _reason_code(reason: PlacesSkip) -> str:
    if reason is PlacesSkip.CAP_REACHED:
        return "PLACES_CAP_REACHED"
    if reason is PlacesSkip.STORE_ERROR:
        return "PLACES_STORE_ERROR"
    return "PLACES_UNAVAILABLE"


async def fetch_real_places(
    client: PlacesClient | None, settings: Settings, req: PlanRequest, brief: TripBrief,
    present: set[Section] | None = None,
) -> tuple[list[CityResults], list[Warning_]]:
    if not settings.places_flag:
        return [], []
    if settings.places_key_missing:
        return [], [_notice("PLACES_KEY_MISSING")]
    if not req.destination.cities:
        return [], [_notice("PLACES_NO_CITY")]
    if client is None:
        return [], [_notice("PLACES_UNAVAILABLE")]
    stops, seen = [], set()
    for stop in brief.city_plan:
        key = stop.city.casefold()
        if key not in seen:
            seen.add(key)
            stops.append(stop)
    stops = stops[: settings.places_max_cities_per_plan]
    if not stops:
        return [], [_notice("PLACES_NO_CITY")]
    diet = place_rank.diet_word(req.dietary.tags)
    lang = req.preferences.output_language
    arranged = req.preferences.accommodation.arranged
    sem = asyncio.Semaphore(CONCURRENCY)
    reasons: list[PlacesSkip] = []

    async def one(city: str, country: str, kind: PlaceKind) -> list[GPlace] | None:
        async with sem:
            try:
                q = place_rank.query(kind, city, country_name(country), diet if kind is PlaceKind.RESTAURANT else None)
                return await client.text_search(q, kind, language=lang, page_size=_PAGE[kind])
            except PlacesUnavailable as e:
                reasons.append(e.reason)
            except Exception:  # noqa: BLE001  (never fail the plan on this step)
                logger.info("real_places_call_failed kind=%s", kind.value)
                reasons.append(PlacesSkip.HTTP_ERROR)
            return None

    wanted = set(req.options.sections)

    def usable(sec: Section) -> bool:
        return sec in wanted and (present is None or sec in present)

    kinds = []
    if usable(Section.HOTELS) and not arranged:
        kinds.append(PlaceKind.HOTEL)
    if usable(Section.DINING):
        kinds.append(PlaceKind.RESTAURANT)
    if usable(Section.ITINERARY):
        kinds.append(PlaceKind.ATTRACTION)
    if not kinds:
        return [], []
    tasks = [asyncio.ensure_future(one(s.city, s.country, k)) for s in stops for k in kinds]
    _done, pending = await asyncio.wait(tasks, timeout=OVERALL_TIMEOUT_S)
    for t in pending:
        t.cancel()
    if pending:
        reasons.append(PlacesSkip.TIMEOUT)
    flat: list[list[GPlace] | None] = []
    for t in tasks:
        if t in pending or t.cancelled() or t.exception() is not None:
            flat.append(None)
        else:
            flat.append(t.result())
    out: list[CityResults] = []
    n = len(kinds)
    for i, s in enumerate(stops):
        got = dict(zip(kinds, flat[i * n : (i + 1) * n], strict=True))
        out.append(CityResults(s.city, got.get(PlaceKind.HOTEL), got.get(PlaceKind.RESTAURANT), got.get(PlaceKind.ATTRACTION)))
    warns: list[Warning_] = []
    codes: list[str] = []
    for r in reasons:
        c = _reason_code(r)
        if c not in codes:
            codes.append(c)
    warns.extend(_notice(c) for c in codes)
    logger.info("real_places_done cities=%d skipped=%d", len(out), len(reasons))
    return out, warns


def _link(url: str | None, label: str, kind: LinkKind, official: OfficialDomains, urls: list[str]):  # noqa: ANN202
    if not url:
        return None
    lk = make_link(url, label, kind, official)
    if lk is not None:
        urls.append(lk.url)
    return lk


def to_facts(p: GPlace, official: OfficialDomains, urls: list[str]) -> GooglePlaceFacts:
    excerpts = []
    for r in p.reviews[:2]:
        try:
            excerpts.append(
                ReviewExcerpt(
                    text=r.text,
                    author=r.author,
                    author_link=_link(r.author_uri, "Reviewer on Google Maps", LinkKind.INFO, official, urls),
                    rating=r.rating,
                    when=r.when,
                )
            )
        except ValidationError:
            continue
    summary = None
    if p.summary is not None:
        rl = _link(p.summary.reviews_uri, "Reviews on Google Maps", LinkKind.INFO, official, urls)
        fl = _link(p.summary.flag_uri, "Report this summary", LinkKind.INFO, official, urls)
        if rl is not None and fl is not None:
            try:
                summary = GoogleReviewSummary(text=p.summary.text, disclosure=p.summary.disclosure, reviews_link=rl, flag_link=fl)
            except ValidationError:
                summary = None
    return GooglePlaceFacts(
        place_id=p.place_id,
        rating=p.rating,
        review_count=p.count,
        price_level=google_price_level(p.price_level),
        excerpts=excerpts,
        review_summary=summary,
        maps_link=_link(p.maps_uri, "Open in Google Maps", LinkKind.MAP, official, urls),
    )


def apply_hotels(
    sec: HotelSection, results: list[CityResults], req: PlanRequest, brief: TripBrief, official: OfficialDomains, urls: list[str]
) -> int:
    by_city = {r.city.casefold(): r for r in results if r.hotels}
    pty, acc = brief.party, req.preferences.accommodation
    added = 0
    for stay in sec.city_stays:
        res = by_city.get(stay.city.casefold())
        if res is None or res.hotels is None:
            continue
        recs: list[HotelRecommendation] = []
        for p in place_rank.rank(res.hotels, place_rank.MAX_HOTELS):
            try:
                facts = to_facts(p, official, urls)
                url = dl.booking_search_url(
                    f"{p.name}, {stay.city}", stay.check_in, stay.check_out, pty.adults,
                    pty.children_ages + [1] * pty.infants, acc.rooms, None, None, req.budget.currency,
                )
                bk = make_link(url, f"Search {p.name} on Booking.com", LinkKind.BOOKING, official)
                if bk is not None:
                    urls.append(bk.url)
                recs.append(
                    HotelRecommendation(
                        id=f"gh{len(recs) + 1}", name=p.name, google=facts, ai_generated=False,
                        links=[bk] if bk is not None else [], map_link=facts.maps_link,
                    )
                )
            except ValidationError:
                continue
        if recs:
            stay.google_hotels = recs
            added += len(recs)
    if added:
        sec.data_source = DataSource.GOOGLE_PLACES
    return added


ATTRIBUTION = "Contains data from Google Maps"


def _next_r(taken: set[str]) -> int:
    n = 0
    for i in taken:
        if i.startswith("r") and i[1:].isdigit():
            n = max(n, int(i[1:]))
    return n + 1


def _removable_ai(r: Restaurant) -> bool:
    """An AI row that the place check did not verify. Verified rows are real and stay usable for meal placement."""
    if not (r.source is PlaceSource.AI_SUGGESTION or r.ai_generated):
        return False
    return r.verification is None or r.verification.status is not VerifyStatus.VERIFIED


def apply_dining(
    sec: DiningSection, results: list[CityResults], diet: str | None, official: OfficialDomains, urls: list[str]
) -> int:
    """Per city with usable Google restaurants: drop that city's AI rows, keep every other row, add the Google rows.
    A city without Google results keeps its rows unchanged. Returns the number of rows added."""
    added = 0
    nxt = _next_r({r.id for r in sec.restaurants})  # from the ORIGINAL ids: a removed id is never reused
    for res in results:
        if not res.restaurants:
            continue
        city = res.city.casefold()
        ranked = place_rank.rank(res.restaurants, place_rank.MAX_RESTAURANTS)
        if not ranked:
            continue
        new: list[Restaurant] = []
        for p in ranked:
            try:
                facts = to_facts(p, official, urls)
                new.append(
                    Restaurant(
                        id=f"r{nxt}", name=p.name, city=res.city, source=PlaceSource.GOOGLE_PLACES, google=facts,
                        price_level=facts.price_level or PriceLevel.UNKNOWN, diet_tags=[], diet_confidence=Confidence.LOW,
                        notes=f"Found by a Google search for {diet} restaurants; check the menu." if diet else None,
                        map_link=facts.maps_link,
                    )
                )
                nxt += 1
            except (ValidationError, ValueError):  # one invalid place is dropped, never fails the plan  # noqa: S112
                continue
        if not new:
            continue
        sec.restaurants = [
            r for r in sec.restaurants
            if not (r.city.casefold() == city and _removable_ai(r))
        ] + new
        added += len(new)
    if added:
        sec.attribution = ATTRIBUTION
    return added


def build_places_to_visit(results: list[CityResults], official: OfficialDomains, urls: list[str]) -> PlacesToVisitSection | None:
    """Top attractions (pa1..) and hidden gems (pg1..) per city. A place that fails model construction is skipped; a city
    with neither is omitted; None when no city has any."""
    cities: list[CityPlaces] = []
    for res in results:
        if not res.attractions:
            continue
        top_p, gem_p = place_rank.split_attractions(res.attractions)

        def build(places: list[GPlace], prefix: str) -> list[Attraction]:
            out: list[Attraction] = []
            for p in places:
                try:
                    out.append(Attraction(id=f"{prefix}{len(out) + 1}", name=p.name, google=to_facts(p, official, urls)))
                except (ValidationError, ValueError):  # noqa: S112
                    continue
            return out

        top, gems = build(top_p, "pa"), build(gem_p, "pg")
        if top or gems:
            try:
                cities.append(CityPlaces(city=res.city, top=top, gems=gems))
            except (ValidationError, ValueError):  # noqa: S112
                continue
    if not cities:
        return None
    return PlacesToVisitSection(cities=cities, attribution=ATTRIBUTION)
