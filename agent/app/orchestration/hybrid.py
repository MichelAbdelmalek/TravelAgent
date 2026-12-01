"""Deterministic section builders for hybrid mode that need more than the plain link fallbacks (A2.2.7)."""

from __future__ import annotations

import asyncio

from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import LinkKind, Trust
from app.models.request import PlanRequest
from app.models.sections import VisaSection, VisaStep
from app.orchestration import fallbacks
from app.services.link_policy import OfficialDomains, classify, host_of, make_link, make_source, normalize_url
from app.services.visa_scope import filter_by_scope
from app.services.visa_titles import clean_source_title  # V6: search titles -> sources only
from app.tools.web import WebToolkit

MAX_VISA_SEARCHES = 3
MAX_VISA_SOURCES = 6
_PROVIDER_SITES = ("vfsglobal.com", "tlscontact.com", "blsinternational.com")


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


async def build_visa_hybrid(
    web: WebToolkit, req: PlanRequest, brief: TripBrief, official: OfficialDomains, trace: RunTrace
) -> VisaSection:
    """`visa_fallback` plus at most 3 SearXNG queries restricted to official domains.

    The requirement stays UNKNOWN (no visa rule interpretation without a model; none is invented). Results are
    kept only if the server classifies them as government or authorized provider, and become sources and steps.
    """
    section = fallbacks.visa_fallback(req, brief, official, summary=fallbacks.HYBRID_VISA_SUMMARY)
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
    # wrong-country pages (other missions, other country pairs) are dropped; this never adds trust
    found = filter_by_scope(
        found, req.destination.country, req.residence.country, url=lambda f: f[0], title=lambda f: f[1], official=official
    )
    steps: list[VisaStep] = []
    for url, title in found[:MAX_VISA_SOURCES]:
        label = clean_source_title(title, host_of(url), dname) if title else "Official source"  # V6
        link = make_link(url, label, LinkKind.OFFICIAL, official)
        src = make_source(url, label, official)
        if link is None or src is None:
            continue
        trace.add_url(url, label)
        section.sources.append(src)
        steps.append(
            VisaStep(
                order=0,
                title=f"Official source: {label}"[:200],
                detail="Found by an official-domain search. Open it and verify the requirement for your passport and residence.",
                link=link,
            )
        )
    allsteps = steps + list(section.steps)
    for i, step in enumerate(allsteps, start=1):
        step.order = i
    section.steps = allsteps[:15]
    return section
