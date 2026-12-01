from __future__ import annotations

from typing import Any

from app.agents.base import BaseSpecialist
from app.models.brief import TripBrief
from app.models.common import AgentName, Section
from app.models.request import PlanRequest
from app.models.sections import EssentialsSection
from app.tools.registry import ToolSpec
from app.tools.web import FetchPolicy


class EssentialsAgent(BaseSpecialist):
    section = Section.ESSENTIALS
    agent_name = AgentName.ESSENTIALS
    prompt_file = "essentials.md"
    submit_tool_name = "submit_essentials"
    output_model = EssentialsSection
    role = "the Travel Essentials Specialist"
    max_searches = 6
    max_fetches = 3

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        return self.web_tools(FetchPolicy(mode="official"))

    def prompt_values(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        return {
            "residence_country": req.residence.country,
            "destination_country": req.destination.country,
            "travel_month": brief.resolved_dates.start_date.strftime("%B"),
        }

    def cache_inputs(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any] | None:
        return {
            "destination": req.destination.country,
            "cities": [c.city for c in brief.city_plan],
            "month": brief.resolved_dates.start_date.strftime("%Y-%m"),
            "residence": req.residence.country,
        }
