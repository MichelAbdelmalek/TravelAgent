"""LIVE check of exact official visa pages (docs/process/PLAN_AMENDMENT_VISA.md A3.3.3 as amended: visa rules change daily). Fixed
pipeline, NOT LLM-driven.

* every plan request re-reads the pages: `VISA_SOURCE_CACHE_TTL` defaults to 0 (no cross-job cache). Results are
  reused only inside one job, through the `job_memo` dict the caller passes (or a per-call one);
* only URLs from `visa_sources.yaml` entries with `fetch: true` for the (destination, residence) pair or the
  destination's generic (`residence: "*"`) entries, at most `VISA_SOURCE_MAX_FETCHES` (5) per job, https only;
* `FetchPolicy(mode="allowlist")` with the exact hosts of the selected entries, so a redirect to any other host is
  rejected on every hop; every request goes through `WebToolkit.fetch_raw` (SSRF guard, pinned connection);
* VFS, TLScontact, BLS (and passportindex, which is COMMERCIAL) are never fetched unless `VISA_PROVIDER_FETCH=true`
  (never for passportindex): their hosts never enter the allowlist and no robots.txt request is made for them;
* per page: breaker, robots.txt (fail closed), per-host spacing, challenge detection (no retry, no bypass), the shared
  deadline (`VISA_RESEARCH_DEADLINE_S`, 30 s), then deterministic extraction in a worker thread (`visa_extract`);
* each source gets a live-check status (`LiveStatus`) comparing the content hash with the hash recorded in the KB;
* up to 3 SearXNG queries (destination, residence country names and the year only, no traveller data) look for
  official notices; results are filtered to GOVERNMENT / AUTHORIZED_PROVIDER hosts and `visa_scope`, and are returned
  as links only (never fetched).

Never raises for network problems. Logs carry source ids, outcome enums, counts and milliseconds only.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Protocol

import pycountry
from pydantic import BaseModel, Field

from app.config import Settings
from app.models.common import Confidence, FactMethod, FactOrigin, FactRef, FactSourceKind, Trust
from app.services.cache import ResultCache
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_of,
    load_official_domains,
    make_source,
    normalize_url,
)
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.services.visa_centres import provider_family
from app.services.visa_kb import KbEntry, VisaKb, effective_state
from app.services.visa_scope import Scope, scope_of
from app.services.visa_titles import clean_source_title
from app.tools.flight_research import PoliteFetcher
from app.tools.visa_extract import (
    DocAliases,
    ExtractedFacts,
    ProfileError,
    SourceProfile,
    extract_items,
    extract_page,
    match_documents,
    page_changed,
    scan_html,
)
from app.tools.web import FetchPolicy, WebToolkit

logger = logging.getLogger(__name__)

CACHE_VERSION = "vx-1"
POS_CACHE = "VISA_SRC"
NEG_CACHE = "VISA_SRC_NEG"
NEG_TTL_S = 86400
FETCH_TIMEOUT_S = 12.0
BREAKER_TTL_S = 3600
SPACING_S = 2.0
MAX_NOTICE_QUERIES = 3
MAX_NOTICES = 8

# detailed outcomes (logs and tests)
OK = "ok"
CHANGED = "changed"
PARSE_EMPTY = "parse_empty"
ROBOTS_DENIED = "robots_denied"
BLOCKED = "blocked"
CHALLENGE = "challenge"
TIMEOUT = "timeout"
UNREACHABLE = "unreachable"
SKIPPED_PROVIDER = "skipped_provider"
SKIPPED_CAP = "skipped_cap"

W_CHANGED = "VISA_SOURCE_CHANGED"
W_UNAVAILABLE = "VISA_SOURCE_UNAVAILABLE"

_CHALLENGE_STATUSES = frozenset({401, 403, 429, 503})
_CHALLENGE_MARKERS = (b"cf-chl", b"captcha", b"challenge-platform", b"datadome", b"px-captcha", b"just a moment")
_SCAN_BYTES = 50_000
_META_RE = re.compile(r"<meta[^>]{0,300}charset=[\"']?([A-Za-z0-9_-]{2,20})", re.IGNORECASE)


class LiveStatus(StrEnum):
    """Per-source live-check status shown as 'Checked live at <time>' (or the reason it was not)."""

    OK_UNCHANGED = "OK_UNCHANGED"  # readable; content hash equals the hash recorded in the KB (or none is recorded)
    OK_CHANGED = "OK_CHANGED"  # readable; hash differs (or the anchor heading is gone): verify before relying on curated items
    BLOCKED = "BLOCKED"  # 403/429/challenge, robots.txt, breaker
    UNREACHABLE = "UNREACHABLE"  # timeout, DNS, transport, other HTTP errors, redirect off the allowlist
    SKIPPED = "SKIPPED"  # provider site, or the per-job cap was reached


_STATUS_OF: dict[str, LiveStatus] = {
    OK: LiveStatus.OK_UNCHANGED,
    CHANGED: LiveStatus.OK_CHANGED,
    PARSE_EMPTY: LiveStatus.OK_CHANGED,
    ROBOTS_DENIED: LiveStatus.BLOCKED,
    BLOCKED: LiveStatus.BLOCKED,
    CHALLENGE: LiveStatus.BLOCKED,
    TIMEOUT: LiveStatus.UNREACHABLE,
    UNREACHABLE: LiveStatus.UNREACHABLE,
    SKIPPED_PROVIDER: LiveStatus.SKIPPED,
    SKIPPED_CAP: LiveStatus.SKIPPED,
}


class UrlSink(Protocol):
    def add_url(self, url: str | None, title: str | None = None) -> None: ...


# ----------------------------------------------------------------------------- models


class FetchedItem(BaseModel):
    text: str
    fact: FactRef  # origin FETCHED, last_checked = today (UTC date of the live read)
    fetched_at: datetime


class ResearchWarning(BaseModel):
    code: str  # VISA_SOURCE_CHANGED (MEDIUM) | VISA_SOURCE_UNAVAILABLE (INFO)
    severity: str = "INFO"
    message: str
    source_id: str | None = None


class SourceResult(BaseModel):
    source_id: str
    kind: str  # DOC_LIST | FEES | PROCESSING
    status: LiveStatus
    outcome: str  # detailed: ok | changed | parse_empty | robots_denied | blocked | challenge | timeout | unreachable | skipped_*
    url: str  # the curated URL
    final_url: str | None = None
    fetched_at: datetime | None = None  # UTC time of the live read (None when not read)
    checked_live_label: str | None = None  # "Checked live at 2026-12-01 14:03 UTC"
    reused_in_job: bool = False  # served from the per-job memo or the optional cache, not re-fetched
    changed: bool = False
    baseline: bool = False  # the KB entry records a content_hash
    recorded_hash: str | None = None
    content_hash: str | None = None
    facts: ExtractedFacts | None = None
    fact: FactRef | None = None  # shared provenance of the page's items (origin FETCHED)
    items: list[FetchedItem] = Field(default_factory=list)
    curated_checked: date | None = None  # last_checked of the KB entry (fallback warning text)


class Notice(BaseModel):
    """'Latest official notices' link: official host, scope-filtered, never fetched."""

    url: str
    title: str
    domain: str
    trust: Trust
    scope: str  # MATCH | GENERIC


class ConfirmedItem(BaseModel):
    """A line found on an official page by `confirm_drafts` (A6.3b): researched, not reviewed."""

    text: str
    fact: FactRef  # origin RESEARCHED, source_kind OFFICIAL, method TEXT_RULE, draft=True


class VisaResearchResult(BaseModel):
    confirmed_docs: dict[str, ConfirmedItem] = Field(default_factory=dict)  # draft doc id -> confirming line
    confirmed_extras: list[ConfirmedItem] = Field(default_factory=list)  # official lines matching no catalogue document
    sources: list[SourceResult] = Field(default_factory=list)
    notices: list[Notice] = Field(default_factory=list)
    warnings: list[ResearchWarning] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)  # every URL shown (provenance): fetched pages and notices
    stats: dict[str, int] = Field(default_factory=dict)
    deadline_hit: bool = False

    def for_source(self, source_id: str) -> SourceResult | None:
        return next((s for s in self.sources if s.source_id == source_id), None)

    def usable(self) -> list[SourceResult]:
        """Pages that were read and yielded items (OK_UNCHANGED or OK_CHANGED)."""
        return [s for s in self.sources if s.facts is not None and s.facts.items]

    def changed_refs(self) -> frozenset[str]:
        """Source ids and normalised URLs of OK_CHANGED sources. Pass to `classify_traveller(changed=...)` so curated
        entries backed by them are downgraded to VERIFY."""
        out: set[str] = set()
        for s in self.sources:
            if s.status is LiveStatus.OK_CHANGED:
                out.add(s.source_id)
                if s.url:
                    out.add(s.url)
        return frozenset(out)


class _Negative(BaseModel):
    outcome: str


# ----------------------------------------------------------------------------- selection


def cache_key(url: str) -> str:
    return f"visa_src|{CACHE_VERSION}|{hashlib.sha256(url.encode('utf-8')).hexdigest()}"


def _pair_matches(entry: KbEntry, destination: str, residence: str) -> int | None:
    """0 = exact residence pair, 1 = destination-generic entry, None = not for this trip."""
    pair = entry.data.get("pair")
    if not isinstance(pair, dict):
        return None
    if str(pair.get("destination", "")).upper() != destination:
        return None
    res = str(pair.get("residence", "*")).upper()
    if res == residence:
        return 0
    return 1 if res == "*" else None


def is_provider_url(url: str) -> bool:
    return provider_family(url) is not None


def select_sources(
    kb: VisaKb | None, destination: str, residence: str, *, provider_fetch: bool, max_fetches: int
) -> tuple[list[KbEntry], list[tuple[KbEntry, str]]]:
    """(entries to read, [(entry, skip outcome)]). Exact pair first, then generic; provider and over-cap are skipped."""
    if kb is None:
        return [], []
    dest, res = destination.strip().upper(), residence.strip().upper()
    ranked: list[tuple[int, int, KbEntry]] = []
    skipped: list[tuple[KbEntry, str]] = []
    for i, e in enumerate(kb.collection("sources")):
        if e.data.get("fetch") is not True:
            continue
        rank = _pair_matches(e, dest, res)
        if rank is None:
            continue
        url = normalize_url(str(e.data.get("url", "")))
        if url is None or not url.startswith("https://"):
            continue
        if classify(url) not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
            skipped.append((e, SKIPPED_PROVIDER))  # COMMERCIAL / unknown: never fetched (passportindex.org)
            continue
        if is_provider_url(url) and not provider_fetch:
            skipped.append((e, SKIPPED_PROVIDER))
            continue
        ranked.append((rank, i, e))
    ranked.sort(key=lambda t: (t[0], t[1]))
    limit = max(0, max_fetches)
    skipped.extend((e, SKIPPED_CAP) for _, _, e in ranked[limit:])
    return [e for _, _, e in ranked[:limit]], skipped


# ----------------------------------------------------------------------------- fetching


class VisaFetcher(PoliteFetcher):
    """`PoliteFetcher` with the visa challenge rules: 401/403/429/503, Retry-After or a challenge marker open the breaker."""

    @staticmethod
    def _challenged(resp: SafeResponse) -> bool:
        if resp.status in _CHALLENGE_STATUSES or "retry-after" in resp.headers:
            return True
        head = resp.body[:_SCAN_BYTES].lower()
        return any(m in head for m in _CHALLENGE_MARKERS)


_SHARED: HostState | None = None


def shared_visa_state() -> HostState:
    """Process-wide breaker and pacer for visa hosts (separate from flight research)."""
    global _SHARED
    if _SHARED is None:
        _SHARED = HostState(CircuitBreaker(BREAKER_TTL_S), HostPacer(SPACING_S))
    return _SHARED


def _decode(resp: SafeResponse) -> str:
    charset = "utf-8"
    ctype = resp.headers.get("content-type", "")
    m = re.search(r"charset=([A-Za-z0-9_-]{2,20})", ctype, re.IGNORECASE) or _META_RE.search(
        resp.body[:2048].decode("ascii", errors="ignore")
    )
    if m:
        charset = m.group(1)
    try:
        return resp.body.decode(charset, errors="replace")
    except LookupError:
        return resp.body.decode("utf-8", errors="replace")


def _fact_for(entry: KbEntry, final_url: str, fetched_at: datetime, stale_days: int | None) -> FactRef:
    eff = effective_state(entry, today=fetched_at.date(), stale_days=stale_days)
    source = make_source(final_url, str(entry.data.get("title") or "Official page"))
    fresh = not eff.draft and not eff.stale
    conf = Confidence.HIGH if (source is not None and source.trust is Trust.GOVERNMENT and fresh) else Confidence.MEDIUM
    return FactRef(
        origin=FactOrigin.FETCHED, source_id=entry.id, source=source, last_checked=fetched_at.date(), confidence=conf, stale=False
    )


def _unavailable(src: SourceResult) -> ResearchWarning:
    when = src.curated_checked.isoformat() if src.curated_checked else "not yet dated"
    return ResearchWarning(
        code=W_UNAVAILABLE,
        message=(
            f"The official page could not be read automatically; the checklist uses our curated list, last checked {when}. "
            "Open the official page to confirm."
        ),
        source_id=src.source_id,
    )


def _changed_warning(src: SourceResult) -> ResearchWarning:
    when = src.curated_checked.isoformat() if src.curated_checked else "our last check"
    return ResearchWarning(
        code=W_CHANGED,
        severity="MEDIUM",
        message=(
            f"The official page has changed since our last check ({when}). Verify that source before relying on the "
            "curated items; they are shown as VERIFY."
        ),
        source_id=src.source_id,
    )


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def checked_label(at: datetime) -> str:
    return f"Checked live at {at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"


# ----------------------------------------------------------------------------- notices


def _country_name(iso2: str) -> str | None:
    c = pycountry.countries.get(alpha_2=iso2.strip().upper())
    return getattr(c, "name", None) if c is not None else None


def notice_queries(destination: str, residence: str, year: int) -> list[str]:
    """At most 3 queries built from country names and the year only (no traveller data)."""
    d, r = _country_name(destination), _country_name(residence)
    if d is None:
        return []
    qs = [f"{d} visa entry requirements official announcement {year}", f"{d} embassy visa notice update {year}"]
    if r is not None and r != d:
        qs.append(f"{d} visa for {r} residents official notice {year}")
    return qs[:MAX_NOTICE_QUERIES]


async def find_notices(
    destination: str, residence: str, *, web: WebToolkit, year: int, trace: UrlSink | None = None
) -> list[Notice]:
    seen: set[str] = set()
    out: list[Notice] = []
    dname = _country_name(destination)
    for q in notice_queries(destination, residence, year):
        results = await web.search_results(q, max_results=10)
        for r in results or []:
            url = normalize_url(str(r.get("url", "")))
            if url is None or url in seen:
                continue
            trust = classify(url)
            if trust not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
                continue
            title = str(r.get("title", ""))
            sc = scope_of(url, title, destination, residence)
            if sc is Scope.OTHER_COUNTRY:
                continue
            seen.add(url)
            clean = clean_source_title(title, host_of(url), dname)
            out.append(Notice(url=url, title=clean, domain=host_of(url), trust=trust, scope=sc.value))
    out.sort(key=lambda n: 0 if n.scope == "MATCH" else 1)  # stable
    out = out[:MAX_NOTICES]
    if trace is not None:
        for n in out:
            trace.add_url(n.url, n.title)
    return out


# ----------------------------------------------------------------------------- pipeline


def _status_of(outcome: str) -> LiveStatus:
    return _STATUS_OF[outcome]


async def research_visa_sources(
    destination: str,
    residence: str,
    *,
    kb: VisaKb | None,
    web: WebToolkit,
    settings: Settings,
    cache: ResultCache | None = None,
    job_memo: dict[str, ExtractedFacts | _Negative] | None = None,
    trace: UrlSink | None = None,
    host_state: HostState | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = _utc_now,
    notices: bool = True,
) -> VisaResearchResult:
    """Live-check the official pages the KB lists for this trip and look for official notices.

    Inputs are destination and residence only (no traveller data). `job_memo` lets several calls of one job share
    results; with `VISA_SOURCE_CACHE_TTL=0` (default) nothing outlives the job.
    """
    started = clock()
    entries, skipped = select_sources(
        kb, destination, residence, provider_fetch=settings.visa_provider_fetch, max_fetches=settings.visa_source_max_fetches
    )
    result = VisaResearchResult()
    memo = job_memo if job_memo is not None else {}
    deadline = started + settings.visa_research_deadline_s
    ttl = settings.visa_source_cache_ttl
    cache_on = cache is not None and ttl > 0
    if cache_on and cache is not None:
        cache.register(POS_CACHE, ttl)
        cache.register(NEG_CACHE, min(NEG_TTL_S, ttl))
    stats = {"selected": len(entries), "skipped": len(skipped), "fetched": 0, "reused": 0}

    for entry, why in skipped:
        try:
            prof = SourceProfile.from_entry(entry)
        except Exception:  # noqa: BLE001
            logger.info("visa source entry skipped: bad profile")
            continue
        s = _blank(entry, prof, why)
        _add(result, s, prof)
        _log(s, 0.0)

    async def run_sources() -> None:
        if not entries:
            return
        hosts = frozenset(host_of(normalize_url(str(e.data["url"])) or "") for e in entries)
        fetcher = VisaFetcher(web, FetchPolicy(mode="allowlist", extra_domains=hosts - {""}), host_state or shared_visa_state(), timeout_s=FETCH_TIMEOUT_S)
        for entry in entries:
            await _one(entry, fetcher)

    async def _one(entry: KbEntry, fetcher: VisaFetcher) -> None:
        url = normalize_url(str(entry.data["url"])) or ""
        try:
            profile = SourceProfile.from_entry(entry)
        except Exception:  # noqa: BLE001 - a malformed entry is skipped, never fatal
            return
        t0 = clock()
        key = cache_key(url)
        src = _blank(entry, profile, OK)
        held: ExtractedFacts | _Negative | None = memo.get(key)
        if held is None and cache_on and cache is not None:
            neg = cache.get(NEG_CACHE, key)
            pos = cache.get(POS_CACHE, key)
            held = neg if isinstance(neg, _Negative) else (pos if isinstance(pos, ExtractedFacts) else None)
        if held is not None:
            src.reused_in_job = True
            stats["reused"] += 1
            if isinstance(held, _Negative):
                _fill(src, held.outcome, None, profile, entry, settings, trace, result)
            else:
                _fill(src, OK, held, profile, entry, settings, trace, result)
            _add(result, src, profile)
            _log(src, clock() - t0)
            return

        time_left = deadline - clock()
        if time_left <= 0:
            result.deadline_hit = True
            _fill(src, TIMEOUT, None, profile, entry, settings, trace, result)
            _add(result, src, profile)
            _log(src, clock() - t0)
            return

        stats["fetched"] += 1
        outcome = await fetcher.fetch(url, time_left)
        facts: ExtractedFacts | None = None
        detail = OK
        if outcome.kind == "ok" and outcome.resp is not None:
            resp = outcome.resp
            final = normalize_url(resp.url) or url
            try:
                async with asyncio.timeout(max(0.5, deadline - clock())):
                    facts = await asyncio.to_thread(
                        extract_page, _decode(resp), profile, final_url=final, fetched_at=now()
                    )
            except TimeoutError:
                result.deadline_hit = True
                detail = TIMEOUT
            except ProfileError:
                detail = PARSE_EMPTY
        else:
            detail = {
                "robots_disallow": ROBOTS_DENIED,
                "challenge": CHALLENGE,
                "breaker_open": BLOCKED,
                "deadline": TIMEOUT,
            }.get(outcome.kind, UNREACHABLE)
            if detail == TIMEOUT:
                result.deadline_hit = True

        if facts is not None:
            memo[key] = facts
            if cache_on and cache is not None and facts.items:
                cache.put(POS_CACHE, key, facts)
        elif detail in (ROBOTS_DENIED, BLOCKED, CHALLENGE):
            memo[key] = _Negative(outcome=detail)
            if cache_on and cache is not None:
                cache.put(NEG_CACHE, key, _Negative(outcome=detail))
        _fill(src, detail, facts, profile, entry, settings, trace, result)
        _add(result, src, profile)
        _log(src, clock() - t0)

    async def run_notices() -> None:
        if not notices:
            return
        try:
            async with asyncio.timeout(max(0.5, deadline - clock())):
                result.notices = await find_notices(destination, residence, web=web, year=now().year, trace=trace)
        except TimeoutError:
            result.deadline_hit = True
        except Exception:  # noqa: BLE001 - notices are a bonus; never fail the job
            logger.info("visa notices unavailable")
        for n in result.notices:
            result.urls.append(n.url)

    await asyncio.gather(run_sources(), run_notices())
    result.stats = {**stats, "notices": len(result.notices)}
    return result


def _blank(entry: KbEntry, profile: SourceProfile, outcome: str) -> SourceResult:
    return SourceResult(
        source_id=entry.id, kind=profile.kind, status=_status_of(outcome), outcome=outcome,
        url=normalize_url(profile.url) or profile.url, curated_checked=entry.last_checked,
        recorded_hash=profile.content_hash, baseline=profile.content_hash is not None,
    )


def _fill(
    src: SourceResult,
    outcome: str,
    facts: ExtractedFacts | None,
    profile: SourceProfile,
    entry: KbEntry,
    settings: Settings,
    trace: UrlSink | None,
    result: VisaResearchResult,
) -> None:
    """Set status, provenance and live-check stamp from the read (or the failure) of one source."""
    if facts is not None:
        at = facts.fetched_at
        if not facts.items:
            outcome = PARSE_EMPTY
        else:
            src.facts = facts
            src.content_hash = facts.content_hash
            src.changed = page_changed(facts, profile)
            outcome = CHANGED if src.changed else OK
            if at is not None:
                src.fact = _fact_for(entry, facts.final_url, at, int(settings.visa_kb_stale_days))
                src.items = [FetchedItem(text=t, fact=src.fact, fetched_at=at) for t in facts.items]
            result.urls.append(facts.final_url)
            if trace is not None:
                trace.add_url(facts.final_url, profile.title or None)
        src.final_url = facts.final_url
        src.fetched_at = at
        src.checked_live_label = checked_label(at) if at is not None else None
        if outcome == PARSE_EMPTY:
            src.changed = True  # the anchor heading is gone: the page structure changed
    src.outcome = outcome
    src.status = _status_of(outcome)


def _add(result: VisaResearchResult, src: SourceResult, profile: SourceProfile) -> None:
    if src.status is LiveStatus.OK_CHANGED:
        result.warnings.append(_changed_warning(src))
    if src.outcome == PARSE_EMPTY or src.status in (LiveStatus.BLOCKED, LiveStatus.UNREACHABLE) or src.outcome == SKIPPED_CAP:
        result.warnings.append(_unavailable(src))
    result.sources.append(src)


def _log(src: SourceResult, elapsed_s: float) -> None:
    logger.info(
        "visa source id=%s status=%s outcome=%s reused=%s items=%d ms=%d",
        src.source_id, src.status.value, src.outcome, src.reused_in_job, len(src.items), int(elapsed_s * 1000),
    )


# ----------------------------------------------------------------------------- draft confirmation (A6.3b)

DRAFT_QUERY_MAX = 2
DRAFT_PAGES_MAX = 2
DRAFT_ANCHOR = r"(?i)document|pi[eè]ces|justificatif"
MAX_DRAFT_EXTRAS = 20


def _items_of(html: str, profile: SourceProfile) -> list[str]:
    return extract_items(scan_html(html), profile)


def draft_queries(destination: str, residence: str, official: OfficialDomains) -> list[tuple[str, str]]:
    """[(query, site)]: at most 2, built from country names only, restricted to the destination's official domains
    and to the residence-scoped mission domain (`{res}.<domain>` for domains listed as embassy subdomain domains)."""
    d, r = _country_name(destination), _country_name(residence)
    if d is None or r is None:
        return []
    query = f"{d} visa required documents {r}"
    gov = sorted(official.by_country.get(destination.upper(), ()))
    sites: list[str] = []
    for dom in sorted(official.embassy_subdomain_domains):
        if dom in gov:
            sites.append(f"{residence.lower()}.{dom}")
            break
    sites.extend(g for g in gov if g not in sites)
    return [(query, s) for s in sites[:DRAFT_QUERY_MAX]]


async def confirm_drafts(
    destination: str,
    residence: str,
    drafts: list[DocAliases],
    *,
    web: WebToolkit,
    settings: Settings,
    official: OfficialDomains | None = None,
    trace: UrlSink | None = None,
    host_state: HostState | None = None,
    today: date | None = None,
    time_left_s: float | None = None,
) -> tuple[dict[str, ConfirmedItem], list[ConfirmedItem]]:
    """Try to confirm draft KB documents on official pages found by search. Returns (doc id -> confirming line,
    unmatched official lines). Never raises. At most 2 queries and 2 fetched pages; only GOVERNMENT, in-scope, https
    pages (provider pages are never fetched); robots fail-closed through `VisaFetcher`. A matched draft stays a draft
    (`FactRef.draft=True`): only its label and status change."""
    official = official or load_official_domains()
    if not drafts or not settings.visa_draft_confirm_enabled:
        return {}, []
    started = time.monotonic()
    budget = min(settings.visa_research_deadline_s, time_left_s if time_left_s is not None else 1e9)
    day = today or date.today()
    matched: dict[str, ConfirmedItem] = {}
    extras: list[ConfirmedItem] = []

    async def work() -> None:
        kept: list[tuple[str, str]] = []
        seen: set[str] = set()
        for query, site in draft_queries(destination, residence, official):
            for item in await web.search_results(query, site=site, max_results=5) or []:
                url = normalize_url(str(item.get("url", "")))
                if url is None or url in seen or not url.startswith("https://") or is_provider_url(url):
                    continue
                if classify(url, official) is not Trust.GOVERNMENT:
                    continue
                title = str(item.get("title", ""))
                if scope_of(url, title, destination, residence, official=official) is Scope.OTHER_COUNTRY:
                    continue
                seen.add(url)
                kept.append((url, title))
        chosen = kept[:DRAFT_PAGES_MAX]
        hosts = frozenset(h for h in (host_of(u) for u, _ in chosen) if h)
        if not hosts:
            return
        fetcher = VisaFetcher(web, FetchPolicy(mode="allowlist", extra_domains=hosts), host_state or shared_visa_state(), timeout_s=FETCH_TIMEOUT_S)
        profile = SourceProfile(id="draft.confirm", url="", kind="DOC_LIST", anchor=DRAFT_ANCHOR)
        for url, title in chosen:
            out = await fetcher.fetch(url, max(1.0, budget - (time.monotonic() - started)))
            if out.kind != "ok" or out.resp is None:
                continue
            final = normalize_url(out.resp.url) or url
            html = _decode(out.resp)
            try:
                items = await asyncio.to_thread(_items_of, html, profile)
            except ProfileError:
                continue
            if not items:
                continue
            src = make_source(final, clean_source_title(title, host_of(final), _country_name(destination)) if title else "Official page", official)
            if trace is not None:
                trace.add_url(final, title or None)
            res = match_documents(items, drafts)
            for doc_id, text in res.matched.items():
                if doc_id not in matched:
                    fact = FactRef(
                        origin=FactOrigin.RESEARCHED, source_id=doc_id, source=src, last_checked=day, confidence=Confidence.MEDIUM,
                        source_kind=FactSourceKind.OFFICIAL, method=FactMethod.TEXT_RULE, quote=text[:240], draft=True,
                    )
                    matched[doc_id] = ConfirmedItem(text=text, fact=fact)
            for text in res.unmatched:
                if len(extras) < MAX_DRAFT_EXTRAS and src is not None:
                    fact = FactRef(
                        origin=FactOrigin.RESEARCHED, source=src, last_checked=day, confidence=Confidence.MEDIUM,
                        source_kind=FactSourceKind.OFFICIAL, method=FactMethod.TEXT_RULE, quote=text[:240],
                    )
                    extras.append(ConfirmedItem(text=text, fact=fact))

    try:
        await asyncio.wait_for(work(), max(1.0, budget))
    except TimeoutError:
        pass
    except Exception as exc:  # noqa: BLE001 - confirmation is a bonus; the draft labels stay
        logger.info("visa draft confirmation unavailable reason=%s", type(exc).__name__)
    logger.info("visa draft confirm matched=%d extras=%d ms=%d", len(matched), len(extras), int((time.monotonic() - started) * 1000))
    return matched, extras
