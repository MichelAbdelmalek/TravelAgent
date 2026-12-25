"""Pure, deterministic ranking rules for Google Places results (no network, no LLM)."""

from __future__ import annotations

from app.models.common import DietTag
from app.tools.places import GPlace, PlaceKind

MIN_REVIEWS = 20
MIN_RATING = 3.5
PRIOR_REVIEWS = 50
PRIOR_RATING = 4.0
GEM_MIN_RATING = 4.5
GEM_MIN_REVIEWS = 50
GEM_MAX_REVIEWS = 500
MAX_HOTELS = 5
MAX_RESTAURANTS = 5
MAX_TOP = 6
MAX_GEMS = 4

_DIET_WORDS: tuple[tuple[DietTag, str], ...] = (
    (DietTag.VEGAN, "vegan"),
    (DietTag.VEGETARIAN, "vegetarian"),
    (DietTag.HALAL, "halal"),
    (DietTag.KOSHER, "kosher"),
    (DietTag.GLUTEN_FREE, "gluten-free"),
)


def score(p: GPlace) -> float:
    """Bayesian average: pulls places with few reviews toward the prior rating."""
    if p.rating is None or p.count is None:
        return 0.0
    n = p.count
    return (n / (n + PRIOR_REVIEWS)) * p.rating + (PRIOR_REVIEWS / (n + PRIOR_REVIEWS)) * PRIOR_RATING


def _eligible(p: GPlace) -> bool:
    return p.rating is not None and p.count is not None and p.count >= MIN_REVIEWS and p.rating >= MIN_RATING


def rank(places: list[GPlace], limit: int) -> list[GPlace]:
    ok = [p for p in places if _eligible(p)]
    ok.sort(key=lambda p: (-score(p), -(p.count or 0), p.place_id))
    return ok[: max(limit, 0)]


def split_attractions(places: list[GPlace]) -> tuple[list[GPlace], list[GPlace]]:
    ok = [p for p in places if _eligible(p)]
    ok.sort(key=lambda p: (-(p.count or 0), p.place_id))
    top = ok[:MAX_TOP]
    taken = {p.place_id for p in top}
    gems = [
        p
        for p in places
        if p.place_id not in taken
        and p.rating is not None
        and p.count is not None
        and p.rating >= GEM_MIN_RATING
        and GEM_MIN_REVIEWS <= p.count <= GEM_MAX_REVIEWS
    ]
    gems.sort(key=lambda p: (-(p.rating or 0.0), -(p.count or 0), p.place_id))
    out: list[GPlace] = []
    for p in gems:
        if p.place_id in taken:
            continue
        taken.add(p.place_id)
        out.append(p)
        if len(out) == MAX_GEMS:
            break
    return top, out


def diet_word(tags: list[DietTag]) -> str | None:
    for tag, word in _DIET_WORDS:
        if tag in tags:
            return word
    return None


def query(kind: PlaceKind, city: str, country: str, diet: str | None) -> str:
    where = f"{city}, {country}"
    if kind is PlaceKind.HOTEL:
        return f"hotels in {where}"
    if kind is PlaceKind.RESTAURANT:
        return f"{diet} restaurants in {where}" if diet else f"restaurants in {where}"
    return f"top tourist attractions in {where}"
