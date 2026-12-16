"""PlannerAgent: request -> TripBrief, with deterministic validation and fallback."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta

from app.agents.base import AgentContext, base_payload, build_user_content, render_prompt
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, DatesMode, Severity, Warning_
from app.models.request import PlanRequest
from app.orchestration.fallbacks import deterministic_brief, is_iata, origin_iata_for, party_from_request
from app.tools.amadeus import amadeus_tools
from app.tools.registry import ToolSpec

logger = logging.getLogger(__name__)


def validate_brief(brief: TripBrief, req: PlanRequest) -> None:
    """Raise ValueError if the brief is inconsistent with the request."""
    rd = brief.resolved_dates
    d = req.dates
    nights = (rd.end_date - rd.start_date).days
    if nights < 1 or rd.nights != nights:
        raise ValueError("nights mismatch")
    if d.mode == DatesMode.EXACT:
        if rd.start_date != d.start_date or rd.end_date != d.end_date:
            raise ValueError("exact dates changed")
    else:
        flex = timedelta(days=d.flex_days or 0)
        assert d.window_start and d.window_end
        if rd.start_date < d.window_start - flex or rd.end_date > d.window_end + flex:
            raise ValueError("dates outside window")
    if not brief.city_plan:
        raise ValueError("no cities")
    cursor = rd.start_date
    total = 0
    for stop in brief.city_plan:
        if stop.check_in != cursor or stop.nights != (stop.check_out - stop.check_in).days or stop.nights < 0:
            raise ValueError("city plan does not chain")
        cursor = stop.check_out
        total += stop.nights
    if cursor != rd.end_date or total != nights:
        raise ValueError("city nights do not add up")


class PlannerAgent:
    agent_name = AgentName.PLANNER
    submit_tool_name = "submit_trip_brief"
    role = "the Trip Planner"
    max_searches = 2

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx

    def _tools(self) -> list[ToolSpec]:
        tools: list[ToolSpec] = []
        if self.ctx.amadeus is not None:
            tools.append(amadeus_tools(self.ctx.amadeus)["amadeus_location_search"])
        tools += self.ctx.web.tools(max_searches=min(self.max_searches, self.ctx.settings.max_web_searches_per_agent))
        return tools

    async def run(
        self, req: PlanRequest, progress: Callable[[str], None] | None = None
    ) -> tuple[TripBrief, list[Warning_], RunTrace]:
        s = self.ctx.settings
        official = self.ctx.official
        warnings: list[Warning_] = []
        values = {
            "role": self.role,
            "today": date.today().isoformat(),
            "output_language": req.preferences.output_language,
            "max_searches": self.max_searches,
            "max_fetches": 0,
            "max_iterations": s.max_tool_iterations,
            "submit_tool": self.submit_tool_name,
        }
        system = render_prompt("planner.md", values)
        payload = {
            "residence_country": req.residence.country,
            "origin": req.origin.model_dump(mode="json"),
            "destination": req.destination.model_dump(mode="json"),
            "trip_purpose": req.trip_purpose.value,
            "dates": req.dates.model_dump(mode="json"),
            "budget": req.budget.model_dump(mode="json"),
            "party": party_from_request(req).model_dump(mode="json"),
            "travelers": base_payload(req, deterministic_brief(req, official))["travelers"],
            "pace": req.preferences.pace.value,
            "styles": [x.value for x in req.preferences.travel_styles],
            "schengen_members": sorted(official.schengen_members),
        }
        notes = [*req.preferences.interests, *([req.preferences.notes] if req.preferences.notes else [])]
        user = build_user_content(payload, {"amadeus": self.ctx.amadeus is not None, "places": False}, notes)
        trace = RunTrace()
        tools = self._tools()

        async def attempt(model: str):
            return await self.ctx.runtime.run(
                agent=self.agent_name,
                model=model,
                system=system,
                user_content=user,
                tools=tools,
                output_model=TripBrief,
                submit_tool_name=self.submit_tool_name,
                max_iterations=s.max_tool_iterations,
                max_tokens=s.llm_max_output_tokens,
                progress=progress,
                trace=trace,
            )

        draft, trace = await self.ctx.router.call("PLANNER", attempt)
        assert isinstance(draft, TripBrief)
        brief = draft
        try:
            validate_brief(brief, req)
        except ValueError:
            logger.info("planner_brief_invalid", extra={"event": "planner_brief_invalid"})
            repaired = deterministic_brief(req, official)
            for attr in ("origin_iata", "arrival_airport_iata", "departure_airport_iata"):
                val = getattr(brief, attr)
                if is_iata(val):
                    setattr(repaired, attr, val)
            warnings.append(
                Warning_(
                    severity=Severity.INFO,
                    code="PLANNER_FALLBACK",
                    message="Dates and cities were computed by a deterministic rule because the planner output was inconsistent.",
                )
            )
            brief = repaired
        # deterministic, authoritative fields
        brief.party = party_from_request(req)
        brief.skip_dates = list(req.dates.skip_dates)
        if brief.schengen_main_destination is None and req.destination.country in official.schengen_members:
            brief.schengen_main_destination = req.destination.country
        if brief.origin_iata is None:
            brief.origin_iata = origin_iata_for(req)
        return brief, warnings, trace
