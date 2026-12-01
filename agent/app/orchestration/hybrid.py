"""Deterministic section builders for hybrid mode (A2.2.7, PLAN_AMENDMENT_VISA A3.3 to A3.6).

`build_visa_hybrid` classifies every traveller, resolves the application centre, LIVE-checks the exact official pages
(every request, no cross-job cache), runs the checklist engine (`services.visa_checklist`) and assembles the visa
section: "Entry at a glance" data, per-traveller documents, fees, timeline, tips, steps, candidates, the latest
official notices, the live-check status of every source and the warnings. No LLM, no invented facts. When the KB or
the network is unavailable the section degrades to links plus honest "verify" wording.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import date
from typing import Any

from pydantic import BaseModel

from app.agents.trace import RunTrace
from app.config import Settings, get_settings
from app.models.brief import TripBrief
from app.models.common import Confidence, ContentOrigin, Link, LinkKind, Severity, Source, Trust, Warning_
from app.models.request import PlanRequest
from app.models.sections import (
    Channel,
    EntryDataInfo,
    VisaApplication,
    VisaSection,
)
from app.orchestration import fallbacks
from app.services import visa_checklist as vc
from app.services.link_policy import OfficialDomains, classify, host_of, make_link, make_source, normalize_url
from app.services.passport_index import PassportIndex, get_passport_index
from app.services.visa_centres import CentreResolution, resolve_centre
from app.services.visa_kb import VisaKb, get_kb
from app.services.visa_requirements import TravellerClassification, TravellerInput, classify_party
from app.services.visa_scope import filter_by_scope
from app.services.visa_titles import clean_source_title, provider_name
from app.tools.deeplinks import passport_index_checker_link
from app.tools.visa_research import LiveStatus, VisaResearchResult, research_visa_sources
from app.tools.web import WebToolkit

logger = logging.getLogger(__name__)

MAX_VISA_SEARCHES = 3
MAX_VISA_SOURCES = 6
MAX_SECTION_SOURCES = 14
_PROVIDER_SITES = ("vfsglobal.com", "tlscontact.com", "blsinternational.com")
_AUTO: Any = object()
_CHANNEL = {
    "VFS_GLOBAL": Channel.VFS_GLOBAL, "TLSCONTACT": Channel.TLSCONTACT, "BLS_INTERNATIONAL": Channel.BLS_INTERNATIONAL,
    "EMBASSY": Channel.EMBASSY, "EVISA_PORTAL": Channel.EVISA_PORTAL,
}
_DATASET_LABEL = "Passport Index dataset (MIT)"


def visa_search_sites(req: PlanRequest, official: OfficialDomains) -> list[str]:
    """Up to 3 domains from the official hints: destination government first, then authorized providers."""
    dest, res = req.destination.country, req.residence.country
    hints = set(official.hints_for(dest, res))
    sites: list[str] = []
    for d in sorted(official.by_country.get(dest.upper(), ())):
        if d in hints:
            sites.append(d)
            break
    for d in _PROVIDER_SITES:
        if d in hints and d not in sites:
            sites.append(d)
    return sites[:MAX_VISA_SEARCHES]


async def _official_search(
    web: WebToolkit, req: PlanRequest, brief: TripBrief, official: OfficialDomains
) -> list[tuple[str, str]]:
    """At most 3 SearXNG queries restricted to official domains. Results are kept only if the server classifies them as
    government or authorized provider and the visa-scope filter keeps them. They become sources and centre candidates
    only, never requirements."""
    dname = fallbacks.country_name(req.destination.country)
    rname = fallbacks.country_name(req.residence.country)
    query = f"{dname} visa application {rname}"
    sites = visa_search_sites(req, official)
    batches = await asyncio.gather(
        *(web.search_results(query, site=site, max_results=4) for site in sites), return_exceptions=True
    )
    seen: set[str] = set()
    found: list[tuple[str, str]] = []
    for batch in batches:
        if not isinstance(batch, list):
            continue
        for item in batch:
            norm = normalize_url(item.get("url"))
            if norm is None or norm in seen:
                continue
            if classify(norm, official) not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
                continue
            seen.add(norm)
            found.append((norm, str(item.get("title") or "")[:150]))
    return filter_by_scope(
        found, req.destination.country, req.residence.country, url=lambda f: f[0], title=lambda f: f[1], official=official
    )


async def _live_research(
    web: WebToolkit, req: PlanRequest, kb: VisaKb | None, settings: Settings, trace: RunTrace
) -> VisaResearchResult | None:
    """LIVE check of the official pages (every request). Never raises: a failure means 'not checked live'."""
    try:
        return await asyncio.wait_for(
            research_visa_sources(
                req.destination.country, req.residence.country, kb=kb, web=web, settings=settings, trace=trace
            ),
            settings.visa_research_deadline_s + 5,
        )
    except Exception as exc:  # noqa: BLE001 - research is best effort; the curated checklist still renders
        logger.info("visa research unavailable reason=%s", type(exc).__name__)
        return None


def _link(url: str | None, label: str, kind: LinkKind, official: OfficialDomains) -> Link | None:
    return make_link(url, label, kind, official) if url else None


def _centre_view(
    centre: CentreResolution, req: PlanRequest, official: OfficialDomains, curated_urls: Iterable[str] = ()
) -> tuple[VisaApplication, dict[str, Link | None]]:
    dest = req.destination.country
    dname = fallbacks.country_name(dest)
    portal = official.portals.get(dest)
    info = _link(portal, f"{dname} official visa information", LinkKind.OFFICIAL, official)
    form = _link(centre.form_url, "Official application portal", LinkKind.APPLICATION_FORM, official)
    confirmed_link: Link | None = None
    if centre.channel != "UNKNOWN" and centre.provider_urls:
        name = provider_name(host_of(centre.provider_urls[0])) if centre.channel != "EMBASSY" else "Embassy or consulate"
        confirmed_link = make_link(centre.provider_urls[0], f"{name} page for your application", LinkKind.APPOINTMENT, official)
    cand: list[Link] = []
    seen: set[str] = set()

    def add(url: str, title: str) -> None:
        if url in seen or len(cand) >= 4:
            return
        label = f"{provider_name(host_of(url))}: {clean_source_title(title, host_of(url), None)}" if title else provider_name(host_of(url))
        ln = make_link(url, f"{label} (not confirmed)"[:200], LinkKind.INFO, official)
        if ln is not None:
            seen.add(url)
            cand.append(ln)

    if not centre.channel_confirmed:
        # nothing confirms the channel: every provider page found (search or curated) is only a candidate
        for c in centre.candidates:
            add(c.url, c.title)
        for u in (*centre.provider_urls, *curated_urls):
            add(u, "")
        if centre.pattern_candidate_url and not cand:
            ln = make_link(centre.pattern_candidate_url, "VFS Global country page (usual address, not confirmed)", LinkKind.SEARCH, official)
            if ln is not None:
                cand.append(ln)
    app = VisaApplication(
        channel=_CHANNEL.get(centre.channel, Channel.UNKNOWN),
        provider_name=provider_name(host_of(centre.provider_urls[0])) if centre.channel in ("VFS_GLOBAL", "TLSCONTACT", "BLS_INTERNATIONAL") and centre.provider_urls else None,
        jurisdiction_note=centre.note,
        official_info_link=info,
        application_form_link=form,
        appointment_link=confirmed_link if centre.channel_confirmed else None,
        candidates=cand,
        channel_confirmed=centre.channel_confirmed,
    )
    links: dict[str, Link | None] = {
        "portal": info, "check": info or form, "form": form or info,
        # an unconfirmed channel: the official portal names the centre, so that is where the step leads
        "centre": confirmed_link if centre.channel_confirmed else (form or info),
    }
    return app, links


def _entry_data(classes: dict[str, TravellerClassification], index: PassportIndex | None, official: OfficialDomains) -> EntryDataInfo | None:
    """Dataset attribution, only when at least one entry type came from the indicative dataset."""
    if index is None or not any(c.indicative for c in classes.values()):
        return None
    meta = index.meta
    link = passport_index_checker_link(official)
    return EntryDataInfo(
        source_label=_DATASET_LABEL, licence=meta.licence, data_date=meta.data_date,
        stale=any(c.stale for c in classes.values() if c.indicative), upstream_terms_verified=meta.upstream_terms_verified,
        attribution_link=link,
    )


def _sources(
    found: Iterable[tuple[str, str]], research: VisaResearchResult | None, out: vc.ChecklistOutput, dname: str,
    official: OfficialDomains, titles: dict[str, str],
) -> list[Source]:
    """Official pages shown: live-read pages with their live-check status, search-found pages (clean titles), then the
    curated pages behind the shown facts. De-duplicated, capped."""
    srcs: list[Source] = []
    seen: set[str] = set()

    def add(src: Source | None) -> None:
        if src is not None and src.url not in seen and len(srcs) < MAX_SECTION_SOURCES:
            seen.add(src.url)
            srcs.append(src)

    if research is not None:
        for r in research.sources:
            title = vc.live_source_title(r, titles.get(r.source_id) or "Official page")
            s = make_source(r.final_url or r.url, title, official)
            if s is not None and r.fetched_at is not None and r.status in (LiveStatus.OK_UNCHANGED, LiveStatus.OK_CHANGED):
                s = s.model_copy(update={"accessed_at": r.fetched_at})
            add(s)
    for url, title in list(found)[:MAX_VISA_SOURCES]:
        add(make_source(url, clean_source_title(title, host_of(url), dname) if title else "Official source", official))
    for s in out.sources:
        add(s)
    return srcs


def _register(model: Any, trace: RunTrace) -> None:
    """Every URL the section shows enters the provenance trace (links, sources, fact sources)."""
    if isinstance(model, Link | Source):
        trace.add_url(model.url, getattr(model, "title", None) or getattr(model, "label", None))
    elif isinstance(model, BaseModel):
        for name in type(model).model_fields:
            _register(getattr(model, name), trace)
    elif isinstance(model, list):
        for item in model:
            _register(item, trace)


def build_kb_section(
    req: PlanRequest,
    brief: TripBrief,
    official: OfficialDomains,
    trace: RunTrace,
    *,
    found: Iterable[tuple[str, str]] = (),
    research: VisaResearchResult | None = None,
    kb: VisaKb | None | Any = _AUTO,
    index: PassportIndex | None | Any = _AUTO,
    settings: Settings | None = None,
    today: date | None = None,
) -> tuple[VisaSection, list[Warning_]]:
    """Synchronous core: classify, resolve the centre, run the checklist engine, assemble the section. Pure given its
    inputs (the caller supplies search results and the live-research result). Used by hybrid and agentic modes."""
    settings = settings or get_settings()
    kb_ = get_kb() if kb is _AUTO else kb
    idx = get_passport_index() if index is _AUTO else index
    day = today or date.today()
    found = list(found)
    dest, res = req.destination.country, req.residence.country
    dname = fallbacks.country_name(dest)
    stale_days = int(settings.visa_kb_stale_days)

    titles: dict[str, str] = {}
    if research is not None and kb_ is not None:
        for r in research.sources:
            if (e := kb_.get(r.source_id)) is not None:
                titles[r.source_id] = str(e.data.get("title") or "Official page")[:120]

    travellers = [
        TravellerInput(t.ref, tuple(t.nationalities), res, req.residence.status, tuple(t.prior_visas)) for t in req.travelers
    ]
    classes = classify_party(
        travellers, dest, kb=kb_, index=idx, today=day, stale_days=stale_days,
        stale_months=int(settings.passport_index_stale_months), changed=research.changed_refs() if research else None,
    )
    centre = resolve_centre(
        res, dest, entry=kb_.centre(res, dest) if kb_ is not None else None, results=found, official=official, today=day,
        stale_days=stale_days,
    )
    centre_entry = kb_.centre(res, dest) if kb_ is not None else None
    app, step_links = _centre_view(centre, req, official, [str(u) for u in (centre_entry.data.get("provider_urls") or [])] if centre_entry else [])
    trip = vc.trip_facts(req, brief, day)
    out = vc.build_checklist(
        trip, classes, kb=kb_, research=research, step_links=step_links, checker_link=passport_index_checker_link(official),
        official=official, stale_days=stale_days,
    )

    base = fallbacks.visa_fallback(req, brief, official, summary=out.summary)
    has_template_steps = bool(out.steps)
    steps = list(out.steps)
    if not has_template_steps:  # no curated step template: keep the plain, labelled link steps of the fallback
        steps = list(base.steps)
    for i, st in enumerate(steps, start=1):
        st.order = i
    tips = list(out.tips)
    nt = vc.notices_tip(research)
    if nt is not None:
        tips = [*tips[: vc.MAX_TIPS - 1], nt]
    warnings = list(out.warnings)
    section = VisaSection(
        destination_country=dest,
        residence_country=res,
        summary=out.summary,
        per_traveler=out.per_traveler,
        application=app,
        steps=steps[:15],
        processing_time=out.processing_time,
        fees=out.fees,
        documents=out.documents,
        sources=_sources(found, research, out, dname, official, titles),
        confidence=out.confidence if (out.documents or has_template_steps) else Confidence.LOW,
        disclaimer=base.disclaimer,
        entry_data=_entry_data(classes, idx, official),
        timeline=out.timeline,
        tips=tips,
        funds_check=out.funds_check,
        extra_official_items=out.extra_official_items,
        explanation=out.explanation,
        content_origin=ContentOrigin.RULES,
        kb_version=out.kb_version,
    )
    _register(section, trace)
    return section, warnings


async def build_visa_hybrid_with_warnings(
    web: WebToolkit,
    req: PlanRequest,
    brief: TripBrief,
    official: OfficialDomains,
    trace: RunTrace,
    *,
    kb: VisaKb | None | Any = _AUTO,
    index: PassportIndex | None | Any = _AUTO,
    settings: Settings | None = None,
    today: date | None = None,
) -> tuple[VisaSection, list[Warning_]]:
    settings = settings or getattr(web, "settings", None) or get_settings()
    kb_ = get_kb() if kb is _AUTO else kb
    found, research = await asyncio.gather(
        _official_search(web, req, brief, official), _live_research(web, req, kb_, settings, trace)
    )
    warnings: list[Warning_] = []
    if research is None and kb_ is not None:
        warnings.append(
            Warning_(
                severity=Severity.INFO, code="VISA_SOURCE_UNAVAILABLE",
                message="The official pages could not be checked live this time. The checklist uses our curated list; "
                "open the official pages to confirm.",
            )
        )
    section, w = build_kb_section(
        req, brief, official, trace, found=found, research=research, kb=kb_, index=index, settings=settings, today=today
    )
    if kb_ is None:
        # no KB: the plain links stay, with honest wording (the engine already added VISA_KB_UNAVAILABLE)
        section.summary = fallbacks.HYBRID_VISA_SUMMARY
    return section, [*w, *warnings]


async def build_visa_hybrid(
    web: WebToolkit, req: PlanRequest, brief: TripBrief, official: OfficialDomains, trace: RunTrace, **kw: Any
) -> VisaSection:
    """The visa section only (see `build_visa_hybrid_with_warnings` for the warnings the orchestrator stores)."""
    section, _ = await build_visa_hybrid_with_warnings(web, req, brief, official, trace, **kw)
    return section


__all__ = [
    "build_kb_section",
    "build_visa_hybrid",
    "build_visa_hybrid_with_warnings",
    "visa_search_sites",
]
