"""Shared builders for the T26 tab tests (itinerary, dining, hotels). Not a test module."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

from app.models.request import PlanRequest
from app.orchestration import fallbacks
from app.services.link_policy import load_official_domains

from .conftest import load_example

OFFICIAL = load_official_domains()

# Free text and identifiers that must never reach the model.
SENTINELS = {
    "allergy": "ZZALLERGENXQ",
    "diet_notes": "ZZDIETNOTEXQ",
    "interest": "ZZINTERESTXQ",
    "a11y_notes": "ZZACCESSNOTEXQ",
    "prefs_notes": "ZZPREFNOTEXQ",
    "permit": "ZZPERMITXQ",
}


def make_req(
    *,
    cities: tuple[str, ...] = ("Paris",),
    nights: int = 7,
    tags: tuple[str, ...] = ("VEGETARIAN",),
    pace: str = "BALANCED",
    allergies: bool = True,
    language: str = "en",
    sections: list[str] | None = None,
    budget: int = 9000,
    types: tuple[str, ...] = ("HOTEL",),
) -> PlanRequest:
    d = load_example("plan-request.json")
    start = dt.date(2027, 5, 1)
    d["dates"] = {"mode": "EXACT", "start_date": start.isoformat(), "end_date": (start + dt.timedelta(days=nights)).isoformat()}
    d["destination"]["cities"] = list(cities)
    d["dietary"] = {
        "tags": list(tags),
        "allergies": [SENTINELS["allergy"]] if allergies else [],
        "notes": SENTINELS["diet_notes"],
    }
    p = d["preferences"]
    p["pace"] = pace
    p["interests"] = [SENTINELS["interest"]]
    p["accessibility"] = {"wheelchair": True, "limited_walking": True, "step_free_required": True, "notes": SENTINELS["a11y_notes"]}
    p["notes"] = SENTINELS["prefs_notes"]
    p["output_language"] = language
    p["accommodation"]["types"] = list(types)
    d["residence"]["permit_type"] = SENTINELS["permit"]
    d["budget"]["amount"] = budget
    if sections is not None:
        d["options"]["sections"] = sections
    return PlanRequest.model_validate(d)


def make_brief(req: PlanRequest):
    return fallbacks.deterministic_brief(req, OFFICIAL)


def itin_day(day: int, items: int = 3, **over: Any) -> dict[str, Any]:
    times = ["MORNING", "MIDDAY", "AFTERNOON", "EVENING"]
    out = {
        "day": day,
        "theme": f"Theme {day}",
        "items": [
            {"time": times[i % 4], "title": f"Walk number {i + 1} on day {day}", "place": f"Place {day}-{i + 1}", "note": "A relaxed visit."}
            for i in range(items)
        ],
    }
    out.update(over)
    return out


def itin_json(days: list[int], items: int = 3, tips: list[str] | None = None) -> str:
    return json.dumps({"days": [itin_day(d, items) for d in days], "transport_tips": tips if tips is not None else ["Use the metro."]})


def idea(city: str = "Paris", title: str = "Vegetarian bistros", **over: Any) -> dict[str, Any]:
    out = {"city": city, "title": title, "cuisine": "French", "area": "Marais", "dishes": ["ratatouille", "salade"], "note": "Popular with locals."}
    out.update(over)
    return out


def dining_json(ideas: list[dict[str, Any]], **over: Any) -> str:
    out = {
        "diet_summary": "Plenty of vegetarian choices.",
        "ideas": ideas,
        "phrases": [{"language": "French", "phrase": "Je suis vegetarien", "translation": "I am vegetarian"}],
        "tips": ["Ask for the vegetarian menu."],
    }
    out.update(over)
    return json.dumps(out)


def hotels_json(cities: list[dict[str, Any]]) -> str:
    return json.dumps({"cities": cities})


def areas(city: str, *names: str) -> dict[str, Any]:
    return {"city": city, "areas": [{"name": n, "why": f"Quiet and central around {n}.", "good_for": "families"} for n in names]}


def named_hotels(city: str, *names: str) -> dict[str, Any]:
    return {"city": city, "hotels": [{"name": n, "area": "Marais", "why": "Comfortable family rooms."} for n in names]}
