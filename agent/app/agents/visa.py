from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from app.agents.base import BaseSpecialist, SpecialistResult, base_payload, traveler_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import (
    AgentName,
    ChecklistKind,
    Confidence,
    DocGroup,
    DocStatus,
    LinkKind,
    Section,
    Source,
    Trust,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.result import VISA_DISCLAIMER
from app.models.sections import RequiredDocument, Requirement, TravelerVisa, VisaApplication, VisaSection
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

    async def run(self, req: PlanRequest, brief: TripBrief, progress: Callable[[str], None] | None = None) -> SpecialistResult:
        self._kb_warnings: list[Warning_] = []
        from app.orchestration.hybrid import (
            research_entry_types,  # local import: hybrid imports the agents package
        )
        from app.services.passport_index import get_passport_index
        from app.services.visa_kb import get_kb

        # A6: the same official-page entry-type research as hybrid mode (no LLM fallback in agentic mode)
        self._researched = await research_entry_types(
            self.ctx.web, req, self.ctx.official, get_kb(), get_passport_index(), self.ctx.settings, RunTrace()
        )
        res = await super().run(req, brief, progress=progress)
        res.warnings.extend(self._kb_warnings)
        return res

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
            or TravelerVisa(traveler_ref=t.ref, requirement=Requirement.UNKNOWN, notes="Entry rule not confirmed: see the official portal.", confidence=Confidence.LOW)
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
        citizen_only = self._merge_kb(draft, trace, req, brief)
        # curated official portal as a safe default (a citizen-only plan has no application to point at)
        portal = None if citizen_only else official.portals.get(req.destination.country)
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

    def _merge_kb(self, draft: VisaSection, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> bool:
        """Agentic mode: the curated KB output (classification, checklist, fees, timeline, tips) wins; whatever the model
        wrote without a KB or fetched fact is kept but capped: documents are VERIFY, requirements are LOW confidence.
        Returns True for a citizen-only plan (every traveller is answered by the own-country or free-movement rule):
        then nothing the model wrote about an application survives: no steps, fees, extra documents or application card."""
        from app.orchestration.hybrid import (
            build_kb_section,  # local import: hybrid imports the agents package
        )

        official = self.ctx.official
        found = [(u, t) for u, t in trace.sources.items() if classify(u, official) in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER)]
        kb, kb_warnings = build_kb_section(
            req, brief, official, trace, found=found, settings=self.ctx.settings, researched=getattr(self, "_researched", None)
        )
        self._kb_warnings = kb_warnings
        by_ref = {t.traveler_ref: t for t in kb.per_traveler}
        merged: list[TravelerVisa] = []
        for t in draft.per_traveler:
            k = by_ref.get(t.traveler_ref)
            if k is None:
                merged.append(t)
            elif k.requirement is not Requirement.UNKNOWN or k.fact is not None:
                merged.append(k)  # a curated or live fact wins over the model
            else:
                merged.append(
                    k.model_copy(update={
                        "requirement": t.requirement, "visa_type": t.visa_type, "max_stay": t.max_stay, "basis": t.basis,
                        "confidence": Confidence.LOW,
                        "notes": "Reported by the AI assistant without an official source on file: verify. " + (k.notes or ""),
                    })
                )
        draft.per_traveler = merged
        citizen_only = bool(kb.per_traveler) and all(t.checklist_kind is ChecklistKind.CITIZEN for t in kb.per_traveler)
        known = {d.name.strip().lower() for d in kb.documents}
        extra = [
            RequiredDocument(name=d.name, required=False, applies_to=d.applies_to, detail=d.detail, group=DocGroup.OTHER, status=DocStatus.VERIFY)
            for d in draft.documents
            if d.name.strip().lower() not in known
        ]
        draft.documents = [*kb.documents, *extra][:40]
        if kb.fees:
            draft.fees = kb.fees
        else:  # model-written fees have no source on file: keep them, labelled
            for f in draft.fees:
                f.note = ("AI-reported, verify on the official page. " + (f.note or "")).strip()
        if kb.processing_time is not None:
            draft.processing_time = kb.processing_time
        if kb.steps and any(st.fact is not None for st in kb.steps):
            draft.steps = kb.steps
        draft.timeline, draft.tips, draft.funds_check = kb.timeline, kb.tips, kb.funds_check
        draft.extra_official_items, draft.entry_data, draft.kb_version = kb.extra_official_items, kb.entry_data, kb.kb_version
        draft.explanation, draft.content_origin = kb.explanation, kb.content_origin
        app = draft.application or VisaApplication()
        if kb.application is not None:
            app.candidates, app.channel_confirmed = kb.application.candidates, kb.application.channel_confirmed
            if kb.application.channel_confirmed:
                app.channel, app.provider_name, app.appointment_link = kb.application.channel, kb.application.provider_name, kb.application.appointment_link
            app.application_form_link = app.application_form_link or kb.application.application_form_link
            app.official_info_link = app.official_info_link or kb.application.official_info_link
            app.jurisdiction_note = app.jurisdiction_note or kb.application.jurisdiction_note
        draft.application = app
        if citizen_only:
            draft.steps, draft.fees, draft.documents, draft.processing_time, draft.application = [], [], list(kb.documents), None, None
        if kb.documents or any(t.requirement is not Requirement.UNKNOWN for t in kb.per_traveler):
            draft.summary = kb.summary
            draft.confidence = kb.confidence
        else:
            draft.confidence = Confidence.LOW
        return citizen_only
