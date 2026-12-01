from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.agents.base import BaseSpecialist, base_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, LinkKind, Section
from app.models.request import PlanRequest
from app.models.sections import ItinerarySection
from app.services.link_policy import make_link
from app.tools import deeplinks as dl
from app.tools.registry import ToolSpec
from app.tools.web import FetchPolicy


class ItineraryAgent(BaseSpecialist):
    section = Section.ITINERARY
    agent_name = AgentName.ITINERARY
    prompt_file = "itinerary.md"
    submit_tool_name = "submit_itinerary"
    output_model = ItinerarySection
    role = "the Itinerary Designer"
    max_searches = 6
    max_fetches = 4

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        return (
            self.places_tools()
            + self.link_tools(["build_map_link", "build_directions_link"])
            + self.web_tools(FetchPolicy(mode="open"))
        )

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        p = base_payload(req, brief)
        pr = req.preferences
        p["pace"] = pr.pace.value
        p["styles"] = [s.value for s in pr.travel_styles]
        p["accessibility"] = pr.accessibility.model_dump(mode="json", exclude={"notes"})
        p["flights"] = {"arrival_airport_iata": brief.arrival_airport_iata, "departure_airport_iata": brief.departure_airport_iata}
        return p

    def notes(self, req: PlanRequest) -> list[str]:
        pr = req.preferences
        return [*pr.interests, *(n for n in [pr.notes, pr.accessibility.notes] if n)]

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        assert isinstance(draft, ItinerarySection)
        official = self.ctx.official
        draft.days = sorted(draft.days, key=lambda d: d.day_number)[: max(1, brief.resolved_dates.nights + 2)]
        for day in draft.days:
            day.items = day.items[:8]
            for n, item in enumerate(day.items, start=1):
                item.id = f"d{day.day_number}i{n}"
                if item.place is not None and item.place.map_link is None:
                    mk = make_link(dl.google_maps_search_url(f"{item.place.name} {day.city}"), "Map", LinkKind.MAP, official)
                    if mk:
                        trace.add_url(mk.url)
                        item.place.map_link = mk
        draft.local_transport_tips = draft.local_transport_tips[:8]
        if trace.tool_counts.get("places_text_search"):
            draft.attribution = "Contains data from Google Maps"
        return draft
