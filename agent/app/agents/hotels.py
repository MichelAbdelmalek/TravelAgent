from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.agents.base import BaseSpecialist, assign_ids, base_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, DataSource, LinkKind, Section
from app.models.request import PlanRequest
from app.models.sections import CityStay, HotelSection
from app.orchestration.fallbacks import arranged_hotel_section, country_name, hotel_links
from app.services.link_policy import make_link
from app.tools import deeplinks as dl
from app.tools.registry import ToolSpec


class HotelAgent(BaseSpecialist):
    section = Section.HOTELS
    agent_name = AgentName.HOTELS
    prompt_file = "hotels.md"
    submit_tool_name = "submit_hotels"
    output_model = HotelSection
    role = "the Accommodation Specialist"
    max_searches = 4

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        return (
            self.provider_tools(["amadeus_hotels_by_city", "amadeus_hotel_offers"])
            + self.link_tools(["build_hotel_search_links", "build_map_link"])
            + self.web_tools()
        )

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        p = base_payload(req, brief)
        p["accommodation"] = req.preferences.accommodation.model_dump(mode="json")
        p["accessibility"] = req.preferences.accessibility.model_dump(mode="json", exclude={"notes"})
        p["styles"] = [s.value for s in req.preferences.travel_styles]
        return p

    def notes(self, req: PlanRequest) -> list[str]:
        return [n for n in [req.preferences.notes, req.preferences.accessibility.notes] if n]

    def cache_inputs(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any] | None:
        return {
            "stays": [(c.city, c.check_in.isoformat(), c.check_out.isoformat()) for c in brief.city_plan],
            "party": brief.party.model_dump(mode="json"),
            "acc": req.preferences.accommodation.model_dump(mode="json"),
            "cur": req.budget.currency,
            "guidance": brief.budget_guidance.model_dump(mode="json"),
        }

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        assert isinstance(draft, HotelSection)
        if req.preferences.accommodation.arranged:  # A14.5.2: nothing is searched, whatever the model returned
            return arranged_hotel_section(brief)
        official = self.ctx.official
        p, acc = brief.party, req.preferences.accommodation
        draft.data_source = (
            DataSource.AMADEUS
            if trace.tool_counts.get("amadeus_hotel_offers")
            else DataSource.WEB_SEARCH
            if trace.web_searches
            else DataSource.DEEP_LINKS_ONLY
        )
        by_city = {s.city.lower(): s for s in draft.city_stays}
        stays: list[CityStay] = []
        for stop in brief.city_plan:  # brief is authoritative for cities and dates
            stay = by_city.get(stop.city.lower()) or CityStay(
                city=stop.city, check_in=stop.check_in, check_out=stop.check_out, nights=stop.nights
            )
            stay.city, stay.check_in, stay.check_out, stay.nights = stop.city, stop.check_in, stop.check_out, stop.nights
            stay.recommendations = stay.recommendations[:4]
            links = hotel_links(req, brief, stop, official)
            for link in links:
                trace.add_url(link.url)
            if not stay.search_links:
                stay.search_links = list(links)
            for rec in stay.recommendations:
                rec.price_is_indicative = True
                q = f"{rec.name}, {stop.city}"
                if not rec.links:
                    url = dl.booking_search_url(q, stop.check_in, stop.check_out, p.adults, p.children_ages + [1] * p.infants, acc.rooms, None, None, req.budget.currency)
                    lk = make_link(url, f"Search {rec.name} on Booking.com", LinkKind.BOOKING, official)
                    if lk:
                        trace.add_url(lk.url)
                        rec.links = [lk]
                if rec.map_link is None:
                    mk = make_link(dl.google_maps_search_url(f"{rec.name} {stop.city} {country_name(stop.country)}"), "Map", LinkKind.MAP, official)
                    if mk:
                        trace.add_url(mk.url)
                        rec.map_link = mk
            stays.append(stay)
        draft.city_stays = stays
        assign_ids([r for s in stays for r in s.recommendations], "h")
        return draft
