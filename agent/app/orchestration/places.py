"""Glue between the AI tabs and the place/dining research (A6.5, A6.5b). Pure functions: build the lookup queries from a
validated tab, apply the results to the models, and place meals in the day plan.

Nothing here does I/O. A NOT_FOUND place is KEPT and flagged by its `verification` (A6.D); nothing is removed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date

from app.models.brief import TripBrief
from app.models.common import Confidence, Link, LinkKind
from app.models.sections import (
    DayMeal,
    DiningSection,
    HotelRecommendation,
    HotelSection,
    ItinerarySection,
    MealSlot,
    PlaceVerification,
    Restaurant,
    VerifyStatus,
)
from app.services import meal_placement as mpl
from app.services import place_match as pm
from app.services.link_policy import make_link
from app.tools import deeplinks as dl
from app.tools.place_verify import PlaceQuery, PlaceResult

DIET_OSM = {"VEGAN": "vegan", "VEGETARIAN": "vegetarian", "HALAL": "halal", "KOSHER": "kosher", "GLUTEN_FREE": "gluten_free"}


def country_of(brief: TripBrief, city: str, default: str) -> str:
    for st in brief.city_plan:
        if st.city.casefold() == city.casefold():
            return st.country
    return default


def _is_district(v: PlaceVerification | None) -> bool:
    return v is not None and v.status is VerifyStatus.DISTRICT


def mark_districts(sec: ItinerarySection | HotelSection, today: date | None = None) -> int:
    """A9.2g. An AI item whose place name (itinerary) or area name (hotels) is a generic district such as "Old Town"
    gets status DISTRICT and is not sent to the place check. Returns a count only."""
    today = today or date.today()
    n = 0
    if isinstance(sec, ItinerarySection):
        for d in sec.days:
            for it in d.items:
                if it.ai_generated and it.place is not None and pm.fold(it.place.name or "") in pm.GENERIC_AREA_NAMES:
                    it.verification = PlaceVerification(status=VerifyStatus.DISTRICT, checked_on=today)
                    n += 1
    else:
        for stay in sec.city_stays:
            for r in stay.recommendations:
                if r.ai_generated and pm.fold(r.neighborhood or "") in pm.GENERIC_AREA_NAMES:
                    r.verification = PlaceVerification(status=VerifyStatus.DISTRICT, checked_on=today)
                    n += 1
    return n


def itinerary_queries(sec: ItinerarySection, brief: TripBrief, default_country: str) -> list[PlaceQuery]:
    """A10.4b: round-robin order. Every day gets its first place checked before any day gets its second, so a time or
    place cap cannot starve the later days and the second stay city. Keys are unchanged."""
    ranked: list[tuple[int, int, PlaceQuery]] = []
    for d in sec.days:
        rank = 0
        for i, it in enumerate(d.items):
            if it.ai_generated and it.place is not None and it.place.name and not _is_district(it.verification):
                q = PlaceQuery(f"i:{d.day_number}:{i}", it.place.name, d.city, country_of(brief, d.city, default_country), "any")
                ranked.append((rank, d.day_number, q))
                rank += 1
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [q for _, _, q in ranked]


def dining_queries(sec: DiningSection, brief: TripBrief, default_country: str, named: bool) -> list[PlaceQuery]:
    if not named:
        return []
    return [
        PlaceQuery(f"r:{r.id}", r.name, r.city, country_of(brief, r.city, default_country), "restaurant")
        for r in sec.restaurants if r.ai_generated
    ]


def hotel_queries(sec: HotelSection, brief: TripBrief, default_country: str, named: bool) -> list[PlaceQuery]:
    out: list[PlaceQuery] = []
    for stay in sec.city_stays:
        for r in stay.recommendations:
            if not r.ai_generated or _is_district(r.verification):
                continue
            name = r.name if named else (r.neighborhood or "")
            out.append(PlaceQuery(f"h:{r.id}", name, stay.city, country_of(brief, stay.city, default_country), "hotel" if named else "area"))
    return out


def _diet_covered(diets: Iterable[str], hits: Mapping[str, str], via: str) -> bool:
    wanted = [DIET_OSM[d] for d in diets if d in DIET_OSM]
    return bool(wanted) and all(hits.get(w) == via for w in wanted)


def apply_itinerary(sec: ItinerarySection, results: Mapping[str, PlaceResult]) -> int:
    n = 0
    for d in sec.days:
        for i, it in enumerate(d.items):
            r = results.get(f"i:{d.day_number}:{i}")
            if r is None:
                continue
            it.verification = r.verification
            if r.opening_hours_hint and not it.opening_hours_hint:
                it.opening_hours_hint = r.opening_hours_hint[:200]
            n += 1
    return n


def apply_dining(sec: DiningSection, results: Mapping[str, PlaceResult], diets: list[str], urls: list[str]) -> int:
    n = 0
    for rest in sec.restaurants:
        r = results.get(f"r:{rest.id}")
        if r is None:
            continue
        rest.verification = r.verification
        if r.verification.status is VerifyStatus.VERIFIED and rest.notes:  # A11.1c: found, so "may not exist" is stale
            from app.orchestration.tabs import AI_LABEL  # local: tabs imports places helpers

            rest.notes = " ".join(rest.notes.replace(AI_LABEL, "").split()) or None
        if rest.website is None and r.website:
            ln = make_link(r.website, "Website", LinkKind.RESTAURANT)
            if ln is not None:
                rest.website = ln
                urls.append(ln.url)
        # diet evidence from OpenStreetMap tags is MEDIUM at best, from website text LOW; never a compliance claim
        if r.verification.status is VerifyStatus.VERIFIED and r.diet_hits and diets and _diet_covered(diets, r.diet_hits, "osm"):
            rest.diet_confidence = Confidence.MEDIUM
        n += 1
    return n


def apply_hotels(sec: HotelSection, results: Mapping[str, PlaceResult], urls: list[str]) -> int:
    n = 0
    for stay in sec.city_stays:
        for rec in stay.recommendations:
            r = results.get(f"h:{rec.id}")
            if r is None:
                continue
            rec.verification = r.verification
            if r.website:
                ln = make_link(r.website, "Website", LinkKind.INFO)
                if ln is not None and not any(x.url == ln.url for x in rec.links):
                    rec.links.append(ln)
                    urls.append(ln.url)
            n += 1
    return n


def _relink(name: str, city: str, urls: list[str] | None) -> tuple[Link | None, list[Link]]:
    """Map and verification links for `name` in `city` (used when an item moves to another stay city)."""
    q = f"{name} {city}".strip()
    out: list[Link] = []
    for url, label, kind in (
        (dl.google_maps_search_url(q), f"Google Maps: {name}", LinkKind.MAP),
        (dl.web_search_url(q), f"Web search: {name}", LinkKind.SEARCH),
    ):
        ln = make_link(url, label, kind)
        if ln is not None:
            out.append(ln)
            if urls is not None:
                urls.append(ln.url)
    return (out[0] if out else None), out


def relocate_hotels(sec: HotelSection, results: Mapping[str, PlaceResult], urls: list[str] | None = None) -> tuple[int, int]:
    """A8.5 / A9.3. An AI hotel whose name exists only OUTSIDE its stay city is dropped; when it exists in ANOTHER stay
    city of the trip it moves there (that stay has fewer than 4 entries and no entry of the same name). An area entry
    ("Stay around ...") is never moved: its Booking link carries the dates of its own stay. Returns (moved, dropped):
    counts only, never names."""
    moves: list[tuple[HotelRecommendation, str]] = []
    dropped = 0
    for stay in sec.city_stays:
        keep = []
        for rec in stay.recommendations:
            r = results.get(f"h:{rec.id}")
            if r is None or not r.elsewhere:
                keep.append(rec)
            elif r.other_city and not (rec.name or "").startswith("Stay around"):
                moves.append((rec, r.other_city))
            else:
                dropped += 1
        stay.recommendations = keep
    moved = 0
    for rec, other in moves:
        target = next((s for s in sec.city_stays if s.city.casefold() == other.casefold()), None)
        if target is None or len(target.recommendations) >= 4 or any(
            pm.fold(x.name) == pm.fold(rec.name) for x in target.recommendations
        ):
            dropped += 1
            continue
        rec.links = []  # the Booking search link holds the dates and city of the old stay
        rec.map_link, rec.verify_links = _relink(rec.name, target.city, urls)
        target.recommendations.append(rec)
        moved += 1
    return moved, dropped


def drop_elsewhere_hotels(sec: HotelSection, results: Mapping[str, PlaceResult]) -> int:
    """Kept name: the number of hotels removed (moved ones are not counted)."""
    return relocate_hotels(sec, results)[1]


def relocate_restaurants(sec: DiningSection, results: Mapping[str, PlaceResult], urls: list[str] | None = None) -> tuple[int, int]:
    """A8.5 / A9.3. A restaurant found only outside the trip is dropped; one found in another stay city of the trip is
    kept with `city` set to that stay. Returns (moved, dropped)."""
    keep: list[Restaurant] = []
    moved = dropped = 0
    for rest in sec.restaurants:
        r = results.get(f"r:{rest.id}")
        if r is None or not r.elsewhere:
            keep.append(rest)
        elif r.other_city:
            rest.city = r.other_city
            rest.map_link, rest.verify_links = _relink(rest.name, r.other_city, urls)
            keep.append(rest)
            moved += 1
        else:
            dropped += 1
    sec.restaurants = keep
    return moved, dropped


def drop_elsewhere_restaurants(sec: DiningSection, results: Mapping[str, PlaceResult]) -> int:
    """Kept name: the number of restaurants removed (moved ones are not counted)."""
    return relocate_restaurants(sec, results)[1]


_STARS_RE = re.compile(r"^\s*([1-7])")


def drop_overtier_hotels(
    sec: HotelSection, results: Mapping[str, PlaceResult], level: str, min_stars: int | None, max_stars: int | None
) -> int:
    """A9.5. Drop a VERIFIED named hotel whose OSM `stars` tag is above the price level: more than `max_stars` when set;
    else no tier drop when `min_stars` is set; else MID drops 5 stars and more, LOW drops 4 and more, HIGH keeps all. A
    missing or unparsable tag keeps the hotel. Returns the number dropped (a count only)."""
    n = 0
    for stay in sec.city_stays:
        keep = []
        for rec in stay.recommendations:
            r = results.get(f"h:{rec.id}")
            m = _STARS_RE.match(r.tags.get("stars", "")) if r is not None and r.verification.status is VerifyStatus.VERIFIED else None
            stars = int(m.group(1)) if m else None
            over = False
            if stars is not None:
                if max_stars is not None:
                    over = stars > max_stars
                elif min_stars is None:
                    over = (level == "MID" and stars >= 5) or (level == "LOW" and stars >= 4)
            if over:
                n += 1
            else:
                keep.append(rec)
        stay.recommendations = keep
    return n


def has_diet_evidence(rest: Restaurant, diets: list[str]) -> bool:
    v = rest.verification
    return bool(v and v.status is VerifyStatus.VERIFIED and v.diet_evidence and diets and rest.diet_confidence is not Confidence.LOW)


# ----------------------------------------------------------------------------- meals


def day_plans(itin: ItinerarySection, centers: Mapping[str, tuple[float, float]]) -> list[mpl.DayPlan]:
    out: list[mpl.DayPlan] = []
    for d in itin.days:
        stops: list[mpl.Stop] = []
        for i, it in enumerate(d.items):
            v: PlaceVerification | None = it.verification
            if v is not None and v.status is VerifyStatus.VERIFIED and v.lat is not None and v.lon is not None:
                stops.append(mpl.Stop(it.id or f"{d.day_number}.{i}", it.time_of_day.value, v.lat, v.lon))
        out.append(mpl.DayPlan(d.day_number, d.city, tuple(stops), centers.get(d.city.casefold())))
    return out


def candidates(dining: DiningSection, diets: list[str]) -> list[mpl.Candidate]:
    out: list[mpl.Candidate] = []
    for r in dining.restaurants:
        v = r.verification
        if v is not None and v.status is VerifyStatus.VERIFIED and v.lat is not None and v.lon is not None:
            out.append(mpl.Candidate(r.id, r.city, v.lat, v.lon, has_diet_evidence(r, diets)))
    return out


def place_meals(
    itin: ItinerarySection, dining: DiningSection, diets: list[str], centers: Mapping[str, tuple[float, float]],
    *, max_walk_min: int, walk_kmh: float, detour: float,
) -> int:
    """Fill `ItineraryDay.meals` and `restaurant_ids` in place. Returns the number of assigned restaurants."""
    cands = candidates(dining, diets)
    if not cands:
        return 0
    plan = mpl.assign(day_plans(itin, centers), cands, max_walk_min=max_walk_min, walk_kmh=walk_kmh, detour=detour)
    assigned = 0
    for d in itin.days:
        meals = plan.meals.get(d.day_number, [])
        d.meals = [DayMeal(slot=MealSlot(m.slot), restaurant_id=m.restaurant_id, walk_minutes=m.walk_minutes, near_item_id=m.near_item_id) for m in meals]
        ids = plan.restaurant_ids(d.day_number)
        if ids:
            d.restaurant_ids = ids
        assigned += len(ids)
    return assigned
