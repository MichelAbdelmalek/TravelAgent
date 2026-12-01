from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.agents.base import BaseSpecialist, assign_ids, base_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, LinkKind, Section
from app.models.request import PlanRequest
from app.models.sections import DiningSection, PlaceSource
from app.services.link_policy import make_link
from app.tools import deeplinks as dl
from app.tools.registry import ToolSpec


class DiningAgent(BaseSpecialist):
    section = Section.DINING
    agent_name = AgentName.DINING
    prompt_file = "dining.md"
    submit_tool_name = "submit_dining"
    output_model = DiningSection
    role = "the Dining and Dietary Specialist"
    max_searches = 5

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        return self.places_tools() + self.link_tools(["build_map_link"]) + self.web_tools()

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        p = base_payload(req, brief)
        p["dietary_tags"] = [t.value for t in req.dietary.tags]
        p["styles"] = [s.value for s in req.preferences.travel_styles]
        return p

    def notes(self, req: PlanRequest) -> list[str]:
        d = req.dietary
        return [*(f"allergy: {a}" for a in d.allergies), *([f"diet notes: {d.notes}"] if d.notes else [])]

    def prompt_values(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        return {
            "diet_tags": ", ".join(t.value for t in req.dietary.tags) or "none specified",
            "allergies_present_flag": "yes" if req.dietary.allergies else "no",
        }

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        assert isinstance(draft, DiningSection)
        official = self.ctx.official
        draft.restaurants = draft.restaurants[:30]
        assign_ids(draft.restaurants, "r")
        used_places = bool(trace.tool_counts.get("places_text_search"))
        for r in draft.restaurants:
            if r.map_link is None:
                mk = make_link(dl.google_maps_search_url(f"{r.name} {r.city}"), "Map", LinkKind.MAP, official)
                if mk:
                    trace.add_url(mk.url)
                    r.map_link = mk
            if not used_places:
                r.source = PlaceSource.WEB_SEARCH
        draft.phrases = draft.phrases[:8]
        draft.tips = draft.tips[:8]
        if used_places:
            draft.attribution = "Contains data from Google Maps"
        return draft
