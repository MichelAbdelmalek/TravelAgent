from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.agents.base import BaseSpecialist, base_payload, traveler_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, Confidence, LinkKind, Section, Source, Trust
from app.models.request import PlanRequest
from app.models.result import VISA_DISCLAIMER
from app.models.sections import Requirement, TravelerVisa, VisaApplication, VisaSection
from app.services.link_policy import classify, make_link
from app.services.visa_scope import OTHER_COUNTRY, filter_by_scope, scope_of
from app.tools.registry import ToolSpec
from app.tools.web import FetchPolicy


class VisaAgent(BaseSpecialist):
    section = Section.VISA
    agent_name = AgentName.VISA
    prompt_file = "visa.md"
    submit_tool_name = "submit_visa"
    output_model = VisaSection
    role = "the Visa and Entry Requirements Specialist"
    max_searches = 6
    max_fetches = 6
    visa_context = True

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        # Code-enforced allowlist: official government / authorized provider / discovered embassy domains only.
        return self.web_tools(FetchPolicy(mode="official")) + self.link_tools(["build_visa_center_candidates"])

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        p = base_payload(req, brief)
        p["travelers"] = traveler_payload(req, visa=True)
        p["residence_status"] = req.residence.status.value
        p["permit_expiry"] = req.residence.permit_expiry.isoformat() if req.residence.permit_expiry else None
        p["schengen_main_destination"] = brief.schengen_main_destination
        return p

    def notes(self, req: PlanRequest) -> list[str]:
        return [n for n in [req.residence.permit_type, req.preferences.notes] if n]

    def prompt_values(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        dest, res = req.destination.country, req.residence.country
        return {
            "residence_country": res,
            "destination_country": dest,
            "schengen_main_destination": brief.schengen_main_destination or "not applicable",
            "trip_purpose": req.trip_purpose.value,
            "official_domain_hints": ", ".join(self.ctx.official.hints_for(dest, res)),
        }

    def cache_inputs(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any] | None:
        # refs are pseudonymous (t1..t9) and included because the cached section references them.
        return {
            "travelers": [
                {"ref": t.ref, "nat": sorted(t.nationalities), "grp": t.age_group.value, "pv": sorted(pv.country for pv in t.prior_visas)}
                for t in req.travelers
            ],
            "residence": [req.residence.country, req.residence.status.value],
            "destination": req.destination.country,
            "purpose": req.trip_purpose.value,
            "length_bucket": min(brief.resolved_dates.nights // 15, 4),
            "schengen_main": brief.schengen_main_destination,
        }

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        assert isinstance(draft, VisaSection)
        official = self.ctx.official
        draft.destination_country = req.destination.country
        draft.residence_country = req.residence.country
        draft.disclaimer = VISA_DISCLAIMER
        # every traveler must have exactly one entry
        known = {t.traveler_ref: t for t in draft.per_traveler}
        draft.per_traveler = [
            known.get(t.ref)
            or TravelerVisa(traveler_ref=t.ref, requirement=Requirement.UNKNOWN, notes="Not determined - verify on official sites.", confidence=Confidence.LOW)
            for t in req.travelers
        ]
        # wrong-country official pages are dropped (scope filter never adds trust)
        dest, res = req.destination.country, req.residence.country
        draft.sources = filter_by_scope(draft.sources, dest, res, url=lambda x: x.url, title=lambda x: x.title, official=official)
        draft.steps = [
            st for st in draft.steps if st.link is None or scope_of(st.link.url, st.link.label, dest, res, official=official) is not OTHER_COUNTRY
        ]
        draft.steps = sorted(draft.steps, key=lambda s: s.order)[:15]
        draft.fees = draft.fees[:15]
        draft.documents = draft.documents[:40]
        # curated official portal as a safe default
        portal = official.portals.get(req.destination.country)
        if portal:
            link = make_link(portal, "Official visa information", LinkKind.OFFICIAL, official)
            if link:
                trace.add_url(link.url)
                if draft.application is None:
                    draft.application = VisaApplication()
                if draft.application.official_info_link is None:
                    draft.application.official_info_link = link
        # sources: only official/provider pages actually seen in this run
        if not draft.sources:
            for url, title in list(trace.sources.items()):
                if classify(url, official) in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER) and scope_of(url, title, dest, res, official=official) is not OTHER_COUNTRY:
                    draft.sources.append(Source(url=url, title=title))
                if len(draft.sources) >= 8:
                    break
        return draft
