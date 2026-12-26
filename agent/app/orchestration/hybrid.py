"""Deterministic section builders for hybrid mode (A2.2.7, docs/process/PLAN_AMENDMENT_VISA.md A3.3 to A3.6).

`build_visa_hybrid` classifies every traveller, resolves the application centre, LIVE-checks the exact official pages
(every request, no cross-job cache), runs the checklist engine (`services.visa_checklist`) and assembles the visa
section: "Entry at a glance" data, per-traveller documents, fees, timeline, tips, steps, candidates, the latest
official notices, the live-check status of every source and the warnings. No LLM, no invented facts. When the KB or
the network is unavailable the section degrades to links plus honest "verify" wording.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from app.agents.trace import RunTrace
from app.config import Settings, get_settings
from app.models.brief import TripBrief
from app.models.common import (
    ChecklistKind,
    Confidence,
    ContentOrigin,
    FactOrigin,
    Link,
    LinkKind,
    Severity,
    Source,
    Trust,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.sections import (
    ApplicationFact,
    ApplicationFactKind,
    Channel,
    ChannelOrigin,
    EntryDataInfo,
    EntryResearchInfo,
    VisaApplication,
    VisaSection,
)
from app.orchestration import fallbacks
from app.services import channel_extract
from app.services import visa_checklist as vc
from app.services import visa_requirements as vr
from app.services.cache import ResultCache
from app.services.free_movement import free_movement
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_matches,
    host_of,
    make_link,
    make_source,
    normalize_url,
    official_sites_by_role,
)
from app.services.passport_index import EntryType, PassportIndex, get_passport_index
from app.services.visa_centres import (
    PROVIDER_NAMES,
    CentreResolution,
    centre_steps,
    filter_family,
    provider_family,
    resolve_centre,
    scoped_to_pair,
)
from app.services.visa_kb import PERSON, VisaKb, effective_state, get_kb
from app.services.visa_requirements import (
    TravellerClassification,
    TravellerInput,
    classify_party,
    curated_entries,
)
from app.services.visa_scope import Scope, filter_by_scope, scope_of
from app.services.visa_titles import clean_source_title, provider_name
from app.tools import entry_research as er_mod
from app.tools.deeplinks import passport_index_checker_link
from app.tools.entry_research import EntryLlm, EntryResearchResult, ResearchedEntry, research_entries
from app.tools.visa_extract import DocAliases
from app.tools.visa_research import (
    LiveStatus,
    VisaFetcher,
    VisaResearchResult,
    _decode,
    confirm_drafts,
    research_visa_sources,
)
from app.tools.web import FetchPolicy, WebToolkit, extract_text

logger = logging.getLogger(__name__)

MAX_VISA_SEARCHES = 3
MAX_VISA_SOURCES = 6
MAX_SECTION_SOURCES = 14
_PROVIDER_SITES = ("vfsglobal.com", "tlscontact.com", "blsinternational.com")
_AUTO: Any = object()
_CHANNEL = {
    "VFS_GLOBAL": Channel.VFS_GLOBAL, "TLSCONTACT": Channel.TLSCONTACT, "BLS_INTERNATIONAL": Channel.BLS_INTERNATIONAL,
    "EMBASSY": Channel.EMBASSY, "EVISA_PORTAL": Channel.EVISA_PORTAL, "ETA_PORTAL": Channel.ETA_PORTAL,
}
_DATASET_LABEL = "Passport Index dataset (MIT)"


def visa_search_sites(req: PlanRequest, official: OfficialDomains) -> list[str]:
    """Up to 3 domains from the official hints: destination government first, then authorized providers."""
    dest, res = req.destination.country, req.residence.country
    hints = set(official.hints_for(dest, res))
    sites: list[str] = []
    for d in official_sites_by_role(dest, official):  # A10.1: the application portal first, not the alphabetical first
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
    pending: list[tuple[str, str]] = []

    def add(url: str, title: str) -> None:
        if url not in seen:
            seen.add(url)
            pending.append((url, title))

    def flush() -> None:
        """A6.4 U6: at most one candidate per provider family (or per host), keeping the shortest URL."""
        best: dict[str, tuple[str, str]] = {}
        order: list[str] = []
        for url, title in pending:
            key = provider_family(url) or host_of(url)
            if key not in best:
                order.append(key)
                best[key] = (url, title)
            elif len(url) < len(best[key][0]):
                best[key] = (url, title)
        for key in order[:4]:
            url, title = best[key]
            label = f"{provider_name(host_of(url))}: {clean_source_title(title, host_of(url), None)}" if title else provider_name(host_of(url))
            ln = make_link(url, f"{label} (not confirmed)"[:200], LinkKind.INFO, official)
            if ln is not None:
                cand.append(ln)

    if not centre.channel_confirmed:
        # nothing confirms the channel: every provider page found (search or curated) is only a candidate
        for c in centre.candidates:
            add(c.url, c.title)
        for u in (*centre.provider_urls, *curated_urls):
            add(u, "")
        flush()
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


def channel_hit_from_research(
    researched: EntryResearchResult | None, req: PlanRequest, official: OfficialDomains
) -> channel_extract.ChannelHit | None:
    """Provider named next to the residence country on an official page the entry research already fetched (A7.6).
    Government, in-scope pages only; no new fetch. Two providers on different pages also give UNKNOWN."""
    if researched is None or not researched.pages:
        return None
    dest, res = req.destination.country, req.residence.country
    hits: list[channel_extract.ChannelHit] = []
    for page in researched.pages:
        if classify(page.url, official) is not Trust.GOVERNMENT:
            continue
        if scope_of(page.url, "", dest, res, official=official) is Scope.OTHER_COUNTRY:
            continue
        hit = channel_extract.extract(page.text, page.url, res, links=page.links, dest_iso2=dest, official=official)
        if hit is not None:
            hits.append(hit)
    if not hits:
        return None
    fams = {f for h in hits for f in h.providers}
    if len(fams) == 1:
        best = next((h for h in hits if h.form_url), hits[0])
        return best
    first = hits[0]
    return channel_extract.ChannelHit(
        channel="UNKNOWN", providers=tuple(sorted(fams)), quote=first.quote, form_url=next((h.form_url for h in hits if h.form_url), None),
        source_url=first.source_url, candidates=tuple(sorted(fams)),
    )


CHANNEL_NS = "VISA_CHANNEL"
CHANNEL_VERSION = "cv-2"


class CachedChannel(BaseModel):
    """A10.2: a provider channel named on an official page, kept per RESIDENCE>DESTINATION (the channel depends on where
    the traveller lives, not on the passport). Keeps the day the page was read."""

    channel: str
    providers: list[str] = []
    quote: str = Field(max_length=240)
    form_url: str | None = None
    source_url: str
    checked_on: date
    facts: list[ApplicationFact] = []
    unknown_facts: list[ApplicationFactKind] = []

    def to_hit(self) -> channel_extract.ChannelHit:
        return channel_extract.ChannelHit(
            channel=self.channel, providers=tuple(self.providers), quote=self.quote, form_url=self.form_url,
            source_url=self.source_url, checked_on=self.checked_on, facts=tuple(self.facts),
            unknown_facts=tuple(self.unknown_facts),
        )

    @classmethod
    def from_hit(cls, hit: channel_extract.ChannelHit, day: date) -> CachedChannel:
        return cls(
            channel=hit.channel, providers=list(hit.providers), quote=hit.quote[:240], form_url=hit.form_url,
            source_url=hit.source_url, checked_on=hit.checked_on or day, facts=list(hit.facts),
            unknown_facts=list(hit.unknown_facts),
        )


def _log_channel(source: str, fetched: int, outcome: str, hit: channel_extract.ChannelHit | None) -> None:
    logger.info(  # enums and counts only (A10.10)
        "visa_channel source=%s fetched=%d outcome=%s channel=%s", source, fetched, outcome,
        hit.channel if hit is not None else "none",
    )


async def official_channel_lookup(
    web: WebToolkit, req: PlanRequest, official: OfficialDomains, kb: VisaKb | None,
    found: list[tuple[str, str]], researched: EntryResearchResult | None, settings: Settings, cache: ResultCache | None,
    today: date,
) -> channel_extract.ChannelHit | None:
    """A10.2. The application channel an official page of the destination names for the traveller's residence country.
    Order: a curated centre wins (no fetch); the cache; pages the entry research already fetched; then AT MOST ONE fetch
    of the best government result of `_official_search`. Never raises; a 403, challenge or robots refusal is final."""
    try:
        return await _channel_lookup(web, req, official, kb, found, researched, settings, cache, today)
    except Exception as exc:  # noqa: BLE001 - optional enrichment of the visa tab
        logger.info("visa channel lookup unavailable reason=%s", type(exc).__name__)
        return None


async def _channel_lookup(
    web: WebToolkit, req: PlanRequest, official: OfficialDomains, kb: VisaKb | None,
    found: list[tuple[str, str]], researched: EntryResearchResult | None, settings: Settings, cache: ResultCache | None,
    today: date,
) -> channel_extract.ChannelHit | None:
    dest, res = req.destination.country.upper(), req.residence.country.upper()
    entry = kb.centre(res, dest) if kb is not None else None
    if entry is not None and str(entry.data.get("channel", "UNKNOWN")).upper() != "UNKNOWN":
        return None  # a curated row wins; nothing is fetched
    ttl = settings.visa_channel_cache_ttl
    use_cache = cache is not None and ttl > 0
    if use_cache and cache is not None:
        cache.register(CHANNEL_NS, ttl)
    key = f"chan|{CHANNEL_VERSION}|{res}>{dest}"
    if use_cache and cache is not None:
        cached = cache.get(CHANNEL_NS, key)
        if isinstance(cached, CachedChannel):
            hit = cached.to_hit()
            _log_channel("CACHE", 0, "none", hit)
            return hit

    def remember(h: channel_extract.ChannelHit) -> channel_extract.ChannelHit:
        h = dataclasses.replace(h, checked_on=h.checked_on or today)
        if use_cache and cache is not None and h.channel in PROVIDER_NAMES:
            cache.put(CHANNEL_NS, key, CachedChannel.from_hit(h, today))
        return h

    from_pages = channel_hit_from_research(researched, req, official)
    if from_pages is not None:
        hit = remember(from_pages)
        _log_channel("RESEARCH", 0, "none", hit)
        return hit
    if not settings.visa_channel_fetch_enabled:
        _log_channel("NONE", 0, "none", None)
        return None
    seen = {p.url for p in researched.pages} if researched is not None else set()
    gov_domains = official.by_country.get(dest, frozenset())
    cands: list[tuple[int, str, str]] = []
    for url, title in found:
        host = host_of(url)
        if url in seen or classify(url, official) is not Trust.GOVERNMENT or provider_family(url) is not None:
            continue
        if not any(host_matches(host, d) for d in gov_domains):
            continue
        sc = scope_of(url, title, dest, res, official=official)
        if sc is Scope.OTHER_COUNTRY:
            continue
        cands.append((0 if sc is Scope.MATCH else 1, url, title))
    if not cands:
        # A15.T5: one targeted search for the embassy page of the destination that covers this residence country
        for url, title in await _embassy_search(web, req, official, seen):
            sc = scope_of(url, title, dest, res, official=official)
            if sc is not Scope.OTHER_COUNTRY and provider_family(url) is None:
                cands.append((0 if sc is Scope.MATCH else 1, url, title))
    if not cands:
        _log_channel("NONE", 0, "none", None)
        return None
    cands.sort(key=lambda c: c[0])  # stable: MATCH first, then GENERIC, original order inside each group
    tried_hosts: set[str] = set()
    fetched_count = 0
    for _, url, _title in cands:
        host = host_of(url)
        if host in tried_hosts:  # no second try on the same host
            continue
        if fetched_count >= 2:
            break
        tried_hosts.add(host)
        fetched_count += 1
        fetcher = VisaFetcher(
            web, FetchPolicy(mode="allowlist", extra_domains=frozenset({host})), er_mod.shared_visa_state(),
            timeout_s=settings.visa_channel_fetch_timeout_s,
        )
        out = await fetcher.fetch(url, settings.visa_channel_fetch_timeout_s, max_bytes=er_mod.MAX_PAGE_BYTES)
        if out.kind != "ok" or out.resp is None:
            logger.info("visa_channel_fetch outcome=%s", out.kind)
            _log_channel("FETCH", fetched_count, out.kind, None)
            if out.kind in ("robots_disallow", "breaker_open", "challenge"):
                continue  # A15.T5: one more candidate, on a different host only
            return None
        final = normalize_url(out.resp.url) or url
        if classify(final, official) is not Trust.GOVERNMENT:
            logger.info("visa_channel_fetch outcome=redirect_off_government")
            _log_channel("FETCH", fetched_count, "redirect", None)
            return None
        raw = _decode(out.resp)
        text = raw if out.resp.content_type == "text/plain" else await asyncio.to_thread(extract_text, raw, final)
        links = [] if out.resp.content_type == "text/plain" else channel_extract.extract_links(raw, final)
        page_hit = channel_extract.extract(text, final, res, links=links, dest_iso2=dest, official=official) if text else None
        if page_hit is None:
            _log_channel("FETCH", fetched_count, "ok", None)
            return None
        fetched = remember(page_hit)
        _log_channel("FETCH", fetched_count, "ok", fetched)
        return fetched
    return None


async def _embassy_search(
    web: WebToolkit, req: PlanRequest, official: OfficialDomains, seen: set[str]
) -> list[tuple[str, str]]:
    """A15.T5. One search `"{dest} embassy {res} visa"` on the destination's government sites. Country names only."""
    dest = req.destination.country.upper()
    dname = fallbacks.country_name(dest)
    rname = fallbacks.country_name(req.residence.country)
    sites = official_sites_by_role(dest, official)[:1]
    if not dname or not rname or not sites:
        return []
    try:
        results = await web.search_results(f"{dname} embassy {rname} visa", site=sites[0], max_results=5)
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[str, str]] = []
    for item in results or []:
        norm = normalize_url(item.get("url"))
        if norm is None or norm in seen or not norm.startswith("https://") or classify(norm, official) is not Trust.GOVERNMENT:
            continue
        if any(host_matches(host_of(norm), d) for d in official.by_country.get(dest, frozenset())):
            out.append((norm, str(item.get("title") or "")[:150]))
    return out


def known_channel(
    centre: CentreResolution, hit: channel_extract.ChannelHit | None, residence: str | None = None, destination: str | None = None,
) -> str | None:
    """The provider family that is known for this pair (A8.3a): a curated entry's channel, else the one an official
    page named. None when unknown (then every family stays)."""
    if centre.origin == "CURATED" and centre.channel in PROVIDER_NAMES:
        return centre.channel
    if centre.origin == "OFFICIAL_PAGE" and hit is not None and hit.channel in PROVIDER_NAMES:
        return hit.channel
    if (
        residence is not None and destination is not None
        and centre.origin == "SEARCH" and centre.channel in PROVIDER_NAMES and centre.provider_urls
        and all(scoped_to_pair(u, residence, destination) for u in centre.provider_urls)
    ):
        return centre.channel  # A10.2: a likely channel (not confirmed) whose URLs name both countries filters the steps
    return None


def _drop_other_families(found: list[tuple[str, str]], channel: str | None) -> list[tuple[str, str]]:
    """When one provider is known, search results of the other provider families are dropped."""
    if channel not in PROVIDER_NAMES:
        return found
    return [f for f in found if provider_family(f[0]) in (None, channel)]


def _family_sources(sources: list[Source], channel: str | None) -> list[Source]:
    if channel not in PROVIDER_NAMES:
        return sources
    return [s for s in sources if provider_family(s.url) in (None, channel)]


def _apply_official_page(
    app: VisaApplication, links: dict[str, Link | None], hit: channel_extract.ChannelHit, centre: CentreResolution,
    official: OfficialDomains, day: date,
) -> None:
    """Record what the official page named: channel, verbatim quote, date, and the application form on an official
    domain. The channel stays unconfirmed (`channel_confirmed` False); a curated entry never reaches this function."""
    form = make_link(hit.form_url, "Official application form", LinkKind.APPLICATION_FORM, official) if hit.form_url else None
    if form is not None:
        app.application_form_link = form
        links["form"] = form
        links["centre"] = form
        links["check"] = links.get("check") or form
    if centre.origin == "OFFICIAL_PAGE" and (hit.channel in PROVIDER_NAMES or hit.channel == "EMBASSY"):
        app.channel = _CHANNEL.get(hit.channel, Channel.UNKNOWN)
        app.provider_name = PROVIDER_NAMES[hit.channel][0] if hit.channel in PROVIDER_NAMES else None
        app.channel_origin = ChannelOrigin.OFFICIAL_PAGE
        app.channel_quote = hit.quote[:240]
        app.channel_checked_on = hit.checked_on or day


def _fill_facts(app: VisaApplication, centre: CentreResolution, hit: channel_extract.ChannelHit | None, official: OfficialDomains) -> None:
    """A15.T6. Application facts from the curated row (own source and date each) or from the official page that named
    the channel (same page, verbatim). Kinds with nothing found go to `unknown_facts`, only when some official source
    was read at all. Every Link and Source here is registered in the trace by `_register`."""
    facts: list[ApplicationFact] = []
    if centre.origin == "CURATED" and centre.curated_facts:
        for kind, text, url in centre.curated_facts:
            src = make_source(url, "Official page", official)
            if src is None or centre.checked_on is None:
                continue
            facts.append(ApplicationFact(
                kind=ApplicationFactKind(kind), text=text, source=src, checked_on=centre.checked_on, origin=ChannelOrigin.CURATED,
            ))
    elif centre.origin == "OFFICIAL_PAGE" and hit is not None and hit.facts:
        facts = list(hit.facts)
    if facts:
        have = {f.kind for f in facts}
        app.facts = facts[:8]
        app.unknown_facts = [k for k in channel_extract.ALL_KINDS if k not in have][:7]
    elif centre.origin == "OFFICIAL_PAGE" and hit is not None:
        app.unknown_facts = list(channel_extract.ALL_KINDS)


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
    researched: EntryResearchResult | None = None,
    channel_hit: channel_extract.ChannelHit | None | Any = _AUTO,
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
        researched=researched.mapping() if researched is not None else None,
    )
    hit = channel_hit_from_research(researched, req, official) if channel_hit is _AUTO else channel_hit
    found = _drop_other_families(found, hit.channel if hit is not None else None)
    centre = resolve_centre(
        res, dest, entry=kb_.centre(res, dest) if kb_ is not None else None, results=found, official=official, today=day,
        stale_days=stale_days, official_page_channel=hit.channel if hit is not None else None,
    )
    channel = known_channel(centre, hit, res, dest)
    if channel is not None:  # second pass (A8.3a): a curated channel also drops the other families
        found = _drop_other_families(found, channel)
        centre = dataclasses.replace(
            centre,
            candidates=tuple(c for c in centre.candidates if provider_family(c.url) in (None, channel)),
            official_pages=tuple(p for p in centre.official_pages if provider_family(p[0]) in (None, channel)),
            provider_urls=tuple(filter_family(centre.provider_urls, channel)),
        )
    centre_entry = kb_.centre(res, dest) if kb_ is not None else None
    app, step_links = _centre_view(centre, req, official, [str(u) for u in (centre_entry.data.get("provider_urls") or [])] if centre_entry else [])
    if hit is not None and centre.origin != "CURATED" and not centre.channel_confirmed:
        _apply_official_page(app, step_links, hit, centre, official, day)
    _fill_facts(app, centre, hit, official)
    if app.channel is Channel.UNKNOWN and centre.origin != "CURATED" and classes:
        types = {c.entry_type.value for c in classes.values()}
        ph = channel_extract.portal_hit(next(iter(types)), dest, official, day) if len(types) == 1 else None
        if ph is not None:  # A15.T5: the entry type needs an online authorisation; the portal comes from reviewed data
            app.channel = _CHANNEL[ph.channel]
            app.channel_origin = ChannelOrigin.CURATED
            app.official_info_link = app.official_info_link or make_link(ph.form_url or "", "Official portal", LinkKind.OFFICIAL, official)
    trip = vc.trip_facts(req, brief, day)
    out = vc.build_checklist(
        trip, classes, kb=kb_, research=research, step_links=step_links, checker_link=passport_index_checker_link(official),
        official=official, stale_days=stale_days, appointment_lead_days=int(settings.visa_appointment_lead_days),
    )

    base = fallbacks.visa_fallback(req, brief, official, summary=out.summary, channel=channel)
    has_template_steps = bool(out.steps)
    steps = list(out.steps)
    if not has_template_steps:  # no curated step template: the steps come from the known centre, else the fallback links
        steps = centre_steps(centre, official) if channel is not None and centre.origin == "CURATED" else list(base.steps)
    if channel is not None:  # steps never link to another provider family
        steps = [st for st in steps if st.link is None or provider_family(st.link.url) in (None, channel)]
    citizen_only = bool(classes) and all(c.checklist_kind is ChecklistKind.CITIZEN for c in classes.values())
    if citizen_only:
        steps = []  # nobody applies for anything: no application form, appointment or fee steps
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
        application=None if citizen_only else app,  # nobody applies: no provider, centre or application link
        steps=steps[:15],
        processing_time=out.processing_time,
        fees=out.fees,
        documents=out.documents,
        sources=_family_sources(_sources(found, research, out, dname, official, titles), channel),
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
        provenance_summary=vc.provenance_summary(out.documents),
        entry_research=list(researched.outcomes) or None if researched is not None else None,
    )
    if (
        researched is not None
        and any(not e.fact.via_paste for e in researched.entries.values())  # a pasted rule is not "found automatically"
        and any(c.origin is FactOrigin.RESEARCHED for c in classes.values())
    ):
        warnings.append(
            Warning_(
                severity=Severity.INFO, code="ENTRY_RESEARCHED",
                message="For at least one passport the entry rule was found automatically on an official government page "
                "(not on our reviewed list). It is labelled with its source and date: please confirm it on the official site.",
            )
        )
    _register(section, trace)
    return section, warnings


def unknown_pairs(req: PlanRequest, kb: VisaKb | None, idx: PassportIndex | None, settings: Settings, day: date) -> list[tuple[str, str]]:
    """(nationality, destination) pairs for which the curated list and the dataset give UNKNOWN (A6.2 trigger)."""
    dest = req.destination.country
    travellers = [
        TravellerInput(t.ref, tuple(t.nationalities), req.residence.country, req.residence.status, tuple(t.prior_visas))
        for t in req.travelers
    ]
    classes = classify_party(
        travellers, dest, kb=kb, index=idx, today=day, stale_days=int(settings.visa_kb_stale_days),
        stale_months=int(settings.passport_index_stale_months),
    )
    pairs: list[tuple[str, str]] = []
    ruled = {t.ref for t in req.travelers if _has_rule_nationality(t.nationalities, dest)}
    for ref, c in classes.items():
        if ref in ruled:  # a rule answers for this traveller: their other passports need no research
            continue
        for r in c.by_nationality:
            pair = (r.nationality, dest.upper())
            if r.entry_type is EntryType.UNKNOWN and r.nationality != dest.upper() and pair not in pairs:
                pairs.append(pair)
    return pairs


def _has_rule_nationality(nationalities: Iterable[str], dest: str) -> bool:
    """True when one passport is answered by a rule (own country or free movement), so the traveller needs no visa."""
    d = dest.upper()
    return any(n.upper() == d or free_movement(n, d) for n in nationalities)


def pairs_to_check(
    req: PlanRequest, kb: VisaKb | None, idx: PassportIndex | None, settings: Settings, day: date
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """A15.2.1. (to_research, confirmed). Every distinct (nationality, destination) pair of every traveller is
    researched except the own country and free movement. A fresh curated row confirmed by a person
    (`checked_by: person`) is also researched, last, as a check of that row (the budget caps decide whether it runs);
    those pairs are also returned in `confirmed`. Order: UNKNOWN pairs first, then draft or stale curated pairs, then
    the rest, then the confirmed ones."""
    dest = req.destination.country.upper()
    unknown = unknown_pairs(req, kb, idx, settings, day)
    curated = curated_entries(kb, dest)
    stale_days = int(settings.visa_kb_stale_days)
    draft: list[tuple[str, str]] = []
    rest: list[tuple[str, str]] = []
    confirmed: list[tuple[str, str]] = []
    seen = set(unknown)
    for t in req.travelers:
        if _has_rule_nationality(t.nationalities, dest):  # their other passports are not researched either
            continue
        for nat in t.nationalities:
            pair = (nat.upper(), dest)
            if pair[0] == dest or free_movement(pair[0], dest) or pair in seen:
                continue
            seen.add(pair)
            entries = curated.get(pair[0], [])
            best = vr._best_curated(entries, day, stale_days) if entries else None
            if best is None:
                rest.append(pair)
                continue
            eff = effective_state(best, today=day, stale_days=stale_days)
            if eff.draft or eff.stale:
                draft.append(pair)
            elif best.checked_by == PERSON:
                confirmed.append(pair)
            else:
                rest.append(pair)
    return [*unknown, *draft, *rest, *confirmed], confirmed


async def research_entry_types(
    web: WebToolkit, req: PlanRequest, official: OfficialDomains, kb: VisaKb | None, idx: PassportIndex | None,
    settings: Settings, trace: RunTrace, *, llm: EntryLlm | None = None, today: date | None = None,
    cache: ResultCache | None = None,
) -> EntryResearchResult | None:
    """Entry-type research for every checked pair (A15). Never raises; None when disabled or nothing to research."""
    if not settings.entry_research_enabled or settings.entry_research_max_pairs <= 0:
        return None
    try:
        day = today or date.today()
        pairs, confirmed = pairs_to_check(req, kb, idx, settings, day)
        if not pairs and not confirmed:
            return None
        return await research_entries(
            pairs, web=web, settings=settings, official=official, residence=req.residence.country, llm=llm, trace=trace,
            cache=cache, today=day, confirmed=confirmed,
        )
    except Exception as exc:  # noqa: BLE001 - research is best effort
        logger.info("entry research unavailable reason=%s", type(exc).__name__)
        return None


def _draft_aliases(kb: VisaKb | None, req: PlanRequest, official: OfficialDomains, research: VisaResearchResult | None,
                   settings: Settings, day: date) -> list[DocAliases]:
    """Draft catalogue documents of the destination rule set not matched by a live DOC_LIST page (A6.3b). Empty when a
    DOC_LIST source exists for the pair (the live check already answers) or the KB is missing."""
    if kb is None or not settings.visa_draft_confirm_enabled:
        return []
    if research is not None and any(s.kind == "DOC_LIST" and s.facts is not None and s.facts.items for s in research.sources):
        return []
    rules = vc.resolve_rules(kb, req.destination.country, official.schengen_members)
    if rules is None:
        return []
    out: list[DocAliases] = []
    for did in rules.doc_ids:
        e = kb.get(did)
        if e is None or e.collection != "documents":
            continue
        if effective_state(e, today=day, stale_days=int(settings.visa_kb_stale_days)).draft:
            out.append(DocAliases(e.id, tuple(str(a) for a in vc._ids(e.data.get("aliases"))) + (str(e.data.get("name", "")),)))
    return out


async def _centre_search(web: WebToolkit, req: PlanRequest, official: OfficialDomains) -> list[tuple[str, str]]:
    """One extra query (A6.4 U5) for the application centre. Provider pages are links only, never fetched."""
    dname = fallbacks.country_name(req.destination.country)
    rname = fallbacks.country_name(req.residence.country)
    try:
        results = await web.search_results(f"{dname} visa application centre {rname}", max_results=8)
    except Exception:  # noqa: BLE001
        return []
    found: list[tuple[str, str]] = []
    for item in results or []:
        norm = normalize_url(item.get("url"))
        if norm is not None and classify(norm, official) is Trust.AUTHORIZED_PROVIDER:
            found.append((norm, str(item.get("title") or "")[:150]))
    return filter_by_scope(
        found, req.destination.country, req.residence.country, url=lambda f: f[0], title=lambda f: f[1], official=official
    )


@dataclasses.dataclass
class VisaBuildInputs:
    """Exactly what the final `build_kb_section` call of a visa build received, kept in memory so the section can be
    rebuilt offline after a pasted entry rule (no search, fetch or LLM). `warnings` is what the first build returned;
    `prebuild_warnings` are the ones added outside `build_kb_section` (they are carried over to a rebuild)."""

    found: list[tuple[str, str]]
    research: VisaResearchResult | None
    researched: EntryResearchResult | None
    hit: channel_extract.ChannelHit | None
    warnings: list[Warning_] = dataclasses.field(default_factory=list)
    prebuild_warnings: list[Warning_] = dataclasses.field(default_factory=list)


def rebuild_visa_section(
    req: PlanRequest,
    brief: TripBrief,
    official: OfficialDomains,
    inputs: VisaBuildInputs,
    pasted: Mapping[str, ResearchedEntry],
    *,
    settings: Settings | None = None,
    today: date | None = None,
    kb: VisaKb | None | Any = _AUTO,
    index: PassportIndex | None | Any = _AUTO,
) -> tuple[VisaSection, list[Warning_]]:
    """Build the section again from the stored inputs plus the entries the person pasted (a paste wins over an
    automatic reading of the same pair). Pure: nothing is searched, fetched or asked of the model."""
    base = inputs.researched if inputs.researched is not None else EntryResearchResult()
    researched = base.model_copy(update={"entries": {**base.entries, **pasted}})
    section, w = build_kb_section(
        req, brief, official, RunTrace(), found=inputs.found, research=inputs.research, kb=kb, index=index,
        settings=settings, today=today, researched=researched, channel_hit=inputs.hit,
    )
    kb_ = get_kb() if kb is _AUTO else kb
    if kb_ is None:
        section.summary = fallbacks.HYBRID_VISA_SUMMARY
    return section, [*w, *inputs.prebuild_warnings]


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
    entry_llm: EntryLlm | None = None,
    cache: ResultCache | None = None,
    on_inputs: Callable[[VisaBuildInputs], None] | None = None,
) -> tuple[VisaSection, list[Warning_]]:
    settings = settings or getattr(web, "settings", None) or get_settings()
    kb_ = get_kb() if kb is _AUTO else kb
    idx = get_passport_index() if index is _AUTO else index
    day = today or date.today()
    found, research, researched = await asyncio.gather(
        _official_search(web, req, brief, official),
        _live_research(web, req, kb_, settings, trace),
        research_entry_types(web, req, official, kb_, idx, settings, trace, llm=entry_llm, today=day, cache=cache),
    )
    hit = await official_channel_lookup(web, req, official, kb_, found, researched, settings, cache, day)
    found = _drop_other_families(found, hit.channel if hit is not None else None)
    warnings: list[Warning_] = []
    if research is None and kb_ is not None:
        warnings.append(
            Warning_(
                severity=Severity.INFO, code="VISA_SOURCE_UNAVAILABLE",
                message="The official pages could not be checked live this time. The checklist uses our curated list; "
                "open the official pages to confirm.",
            )
        )
    # channel still unknown: one more search-only query (never fetched) feeds the existing resolver
    try:
        c0 = resolve_centre(
            req.residence.country, req.destination.country, entry=kb_.centre(req.residence.country, req.destination.country) if kb_ is not None else None,
            results=found, official=official, today=day, stale_days=int(settings.visa_kb_stale_days),
            official_page_channel=hit.channel if hit is not None else None,
        )
        if not c0.channel_confirmed and c0.channel == "UNKNOWN":
            seen = {u for u, _ in found}
            found = [*found, *[f for f in await _centre_search(web, req, official) if f[0] not in seen]]
    except Exception as exc:  # noqa: BLE001
        logger.info("visa centre search unavailable reason=%s", type(exc).__name__)
    # draft documents: try to confirm them on official pages found by search (still drafts, labelled as researched)
    try:
        drafts = _draft_aliases(kb_, req, official, research, settings, day)
        if drafts:
            matched, extras = await confirm_drafts(
                req.destination.country, req.residence.country, drafts, web=web, settings=settings, official=official, trace=trace,
                today=day, time_left_s=float(settings.visa_research_deadline_s),
            )
            if matched or extras:
                research = (research or VisaResearchResult()).model_copy(update={"confirmed_docs": matched, "confirmed_extras": extras})
    except Exception as exc:  # noqa: BLE001
        logger.info("visa draft confirmation unavailable reason=%s", type(exc).__name__)
    section, w = build_kb_section(
        req, brief, official, trace, found=found, research=research, kb=kb_, index=idx, settings=settings, today=day,
        researched=researched, channel_hit=hit,
    )
    if kb_ is None:
        # no KB: the plain links stay, with honest wording (the engine already added VISA_KB_UNAVAILABLE)
        section.summary = fallbacks.HYBRID_VISA_SUMMARY
    if on_inputs is not None:
        on_inputs(VisaBuildInputs(list(found), research, researched, hit, warnings=[*w, *warnings], prebuild_warnings=list(warnings)))
    return section, [*w, *warnings]


async def build_visa_hybrid(
    web: WebToolkit, req: PlanRequest, brief: TripBrief, official: OfficialDomains, trace: RunTrace, **kw: Any
) -> VisaSection:
    """The visa section only (see `build_visa_hybrid_with_warnings` for the warnings the orchestrator stores)."""
    section, _ = await build_visa_hybrid_with_warnings(web, req, brief, official, trace, **kw)
    return section


__all__ = [
    "EntryResearchInfo",
    "VisaBuildInputs",
    "build_kb_section",
    "build_visa_hybrid",
    "build_visa_hybrid_with_warnings",
    "rebuild_visa_section",
    "visa_search_sites",
]
