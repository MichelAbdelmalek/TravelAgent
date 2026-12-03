"""Lunch/dinner placement (A6.5b step 3). Pure and deterministic: no I/O, no LLM, no randomness.

Per day the lunch anchor is the centroid of the MORNING and MIDDAY stops (else the first stop with coordinates) and
the dinner anchor the centroid of the AFTERNOON and EVENING stops (else the last). A day without any coordinates uses
its city centre. Walking minutes are a straight-line estimate: haversine km x detour factor / walking speed.
Greedy assignment by smallest walking time, a restaurant used at most once per trip, same city only, capped; a diet
match beats distance when both are within the cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.place_match import haversine_km

LUNCH_TIMES = frozenset({"MORNING", "MIDDAY"})
DINNER_TIMES = frozenset({"AFTERNOON", "EVENING", "NIGHT"})


@dataclass(frozen=True)
class Stop:
    item_id: str
    time_of_day: str
    lat: float
    lon: float


@dataclass(frozen=True)
class DayPlan:
    day_number: int
    city: str
    stops: tuple[Stop, ...] = ()
    city_center: tuple[float, float] | None = None


@dataclass(frozen=True)
class Candidate:
    restaurant_id: str
    city: str
    lat: float
    lon: float
    diet_match: bool = False


@dataclass(frozen=True)
class Meal:
    slot: str  # LUNCH | DINNER
    restaurant_id: str  # "" = no researched restaurant within the walk cap
    walk_minutes: int | None = None
    near_item_id: str | None = None


@dataclass
class Placement:
    meals: dict[int, list[Meal]] = field(default_factory=dict)  # day number -> meals (lunch first)

    def restaurant_ids(self, day: int) -> list[str]:
        return [m.restaurant_id for m in self.meals.get(day, []) if m.restaurant_id]


def walk_minutes(km: float, detour: float, kmh: float) -> int:
    return max(1, round(km * detour / kmh * 60))


def _centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def anchors(day: DayPlan) -> dict[str, tuple[tuple[float, float], list[Stop]] | None]:
    """slot -> (anchor point, stops it was derived from). None when the day has neither stops nor a city centre."""
    out: dict[str, tuple[tuple[float, float], list[Stop]] | None] = {}
    stops = list(day.stops)
    for slot, times, pick in (("LUNCH", LUNCH_TIMES, 0), ("DINNER", DINNER_TIMES, -1)):
        group = [s for s in stops if s.time_of_day in times]
        if not group and stops:
            group = [stops[pick]]
        if group:
            out[slot] = (_centroid([(s.lat, s.lon) for s in group]), group)
        elif day.city_center is not None:
            out[slot] = (day.city_center, [])
        else:
            out[slot] = None
    return out


def assign(
    days: list[DayPlan],
    restaurants: list[Candidate],
    *,
    max_walk_min: int = 20,
    walk_kmh: float = 4.8,
    detour: float = 1.3,
) -> Placement:
    """See the module docstring. Returns, per day, up to two meals; a slot with no restaurant inside the cap is
    emitted with an empty restaurant id when the day's city has at least one restaurant with coordinates."""
    edges: list[tuple[int, int, int, int, str, str, int, str | None]] = []
    cities_with = {r.city.casefold() for r in restaurants}
    ordered_days = sorted(days, key=lambda d: d.day_number)
    for d in ordered_days:
        for slot_i, (slot, anc) in enumerate(anchors(d).items()):
            if anc is None:
                continue
            point, group = anc
            for r in restaurants:
                if r.city.casefold() != d.city.casefold():
                    continue
                km = haversine_km(point[0], point[1], r.lat, r.lon)
                mins = walk_minutes(km, detour, walk_kmh)
                if mins > max_walk_min:
                    continue
                near: str | None = None
                if group:
                    near = min(group, key=lambda s: (haversine_km(s.lat, s.lon, r.lat, r.lon), s.item_id)).item_id
                edges.append((0 if r.diet_match else 1, mins, d.day_number, slot_i, slot, r.restaurant_id, mins, near))
    edges.sort(key=lambda e: (e[0], e[1], e[2], e[3], e[5]))
    used_r: set[str] = set()
    used_slot: set[tuple[int, str]] = set()
    chosen: dict[tuple[int, str], Meal] = {}
    for _diet, _m, day_no, _si, slot, rid, mins, near in edges:
        if rid in used_r or (day_no, slot) in used_slot:
            continue
        used_r.add(rid)
        used_slot.add((day_no, slot))
        chosen[(day_no, slot)] = Meal(slot, rid, mins, near)
    out = Placement()
    for d in ordered_days:
        meals: list[Meal] = []
        for slot in ("LUNCH", "DINNER"):
            m = chosen.get((d.day_number, slot))
            if m is not None:
                meals.append(m)
            elif d.city.casefold() in cities_with and anchors(d)[slot] is not None:
                meals.append(Meal(slot, ""))
        if meals:
            out.meals[d.day_number] = meals
    return out
