"""Entry-type research for (nationality, destination) pairs the curated list and the dataset cannot answer
(docs/process/PLAN_AMENDMENT_RESEARCH.md A6.2 as amended by A6.D). A fixed pipeline, NOT LLM-driven:

1. SearXNG queries built from ISO2 country names only (no traveller data), restricted to the destination's official
   domains; results are kept only when the server classifies them GOVERNMENT and the visa scope filter keeps them;
2. at most two pages per pair are fetched through `PoliteFetcher` (breaker, robots fail-closed, spacing) with an
   allowlist of the exact result hosts; providers and commercial hosts are never fetched;
3. deterministic extraction (`entry_parse.parse_official_text`); an LLM fallback reads a +-600 char window only
   when the rules find nothing or conflict, and its quote must appear verbatim in the fetched text.

No Wikipedia, no Wikivoyage. The step never raises and logs ISO2 codes, enum outcomes, counts and milliseconds only.
RESEARCHED values never become GOVERNMENT trust, never HIGH confidence and never confirm a channel.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Collection
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from app.agents.base import _load_prompt
from app.config import Settings
from app.models.common import Confidence, FactMethod, FactOrigin, FactRef, FactSourceKind, Trust
from app.models.sections import EntryResearchInfo, EntryResearchOutcome, EntryResearchReason, Requirement
from app.services import channel_extract
from app.services.cache import ResultCache
from app.services.free_movement import free_movement
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_of,
    make_source,
    normalize_url,
    official_sites_by_role,
)
from app.services.passport_index import EntryType, EntryValue
from app.services.politeness import HostState
from app.services.visa_scope import Scope, scope_of
from app.services.visa_start import start_link
from app.tools import entry_parse as ep
from app.tools.visa_research import VisaFetcher, _decode, shared_visa_state
from app.tools.web import FetchPolicy, WebToolkit, extract_text, wrap_untrusted

logger = logging.getLogger(__name__)

CACHE_NS = "ENTRY_RESEARCH"
CACHE_VERSION = "er-1"
MAX_CANDIDATES_PER_PAIR = 6  # search results kept per pair; at most `entry_research_max_fetches_per_pair` are fetched
RETRY_GAP_S = 1.5
RETRY_MIN_LEFT_S = 8.0
RETRY_STATUSES = frozenset({502, 504})  # never 503: it trips the breaker (VisaFetcher._challenged)
MAX_OUTCOME_ROWS = 6
_REFUSED = frozenset({"robots_disallow", "breaker_open", "challenge"})  # policy: final for the job, no retry
_REASON_BY_KIND = {
    "robots_disallow": EntryResearchReason.ROBOTS_DISALLOWED,
    "breaker_open": EntryResearchReason.SOURCE_PAUSED,
    "challenge": EntryResearchReason.BLOCKED,
    "deadline": EntryResearchReason.TIMEOUT,
}
MAX_PAGE_BYTES = 1_500_000
EC_HOST = "home-affairs.ec.europa.eu"
MAX_LLM_PAIRS = 2

# system, user -> model text, or None when the deadline scheduler says there is no time (or the LLM is off)
EntryLlm = Callable[[str, str], Awaitable[str | None]]


class ResearchedEntry(BaseModel):
    nationality: str
    destination: str
    entry_type: Requirement
    max_stay_days: int | None = None
    fact: FactRef
    via_llm: bool = False

    @property
    def value(self) -> EntryValue:
        return EntryValue(EntryType(self.entry_type.value), self.max_stay_days)


class FetchedPage(BaseModel):
    """An official page the research already fetched (bounded), kept for the channel extractor (A7.6). No new fetch."""

    url: str
    text: str
    links: list[tuple[str, str]] = Field(default_factory=list)  # (absolute https URL, anchor text)


MAX_KEPT_PAGES = 4
MAX_KEPT_CHARS = 60_000


class EntryResearchResult(BaseModel):
    pages: list[FetchedPage] = Field(default_factory=list)
    entries: dict[str, ResearchedEntry] = Field(default_factory=dict)  # key "NAT>DEST"
    outcomes: list[EntryResearchInfo] = Field(default_factory=list)
    urls: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)  # keys where research and a curated entry disagree (set by caller)

    def get(self, nat: str, dest: str) -> ResearchedEntry | None:
        return self.entries.get(pair_key(nat, dest))

    def mapping(self) -> dict[tuple[str, str], ResearchedEntry]:
        return {(e.nationality, e.destination): e for e in self.entries.values()}


def pair_key(nat: str, dest: str) -> str:
    return f"{nat.upper()}>{dest.upper()}"


def search_queries(nat: str, dest: str, official: OfficialDomains) -> list[tuple[str, str]]:
    """[(query, site)] built from country names only (A15): the destination's first official site (the application
    portal first), then for Schengen members the European Commission list, otherwise the second official site."""
    nname, dname = ep.country_name(nat), ep.country_name(dest)
    if not nname or not dname:
        return []
    q = f"{dname} visa {nname} citizens"
    sites = official_sites_by_role(dest, official)[:2]
    out: list[tuple[str, str]] = [(q, sites[0])] if sites else []
    if dest.upper() in official.schengen_members:
        if EC_HOST not in sites[:1]:
            out.append((f"Schengen visa list {nname}", EC_HOST))
    elif len(sites) > 1:
        out.append((q, sites[1]))
    return out


def pairs_needing_research(
    pairs: list[tuple[str, str]], resolver: Callable[[str, str], bool], limit: int
) -> list[tuple[str, str]]:
    """Distinct pairs for which `resolver(nat, dest)` says the entry type is UNKNOWN, at most `limit`."""
    out: list[tuple[str, str]] = []
    for nat, dest in pairs:
        if nat == dest or free_movement(nat, dest) or (nat, dest) in out:
            continue
        if resolver(nat, dest):
            out.append((nat, dest))
        if len(out) >= limit:
            break
    return out


class _Run:
    def __init__(self, web: WebToolkit, settings: Settings, official: OfficialDomains, llm: EntryLlm | None,
                 trace: Any, state: HostState | None, today: date) -> None:
        self.web, self.settings, self.official, self.llm, self.trace = web, settings, official, llm, trace
        self.state = state or shared_visa_state()
        self.today = today
        self.searches = 0
        self.fetches = 0
        self.p_searches = 0  # per-pair counters (A15), reset by `pair`
        self.p_fetches = 0
        self.fails: list[tuple[str, str, int | None]] = []  # (host, kind, status) of the current pair
        self.all_fails: list[str] = []
        self.sources: dict[str, Any] = {}
        self.llm_pairs = 0
        self.llm_calls = 0
        self.kept = 0
        self.fetch_outcomes: dict[str, int] = {}
        self.result = EntryResearchResult()

    async def search(self, nat: str, dest: str, res_country: str | None) -> list[tuple[str, str]]:
        kept: list[tuple[str, str]] = []
        seen: set[str] = set()
        for query, site in search_queries(nat, dest, self.official):
            if (self.searches >= self.settings.entry_research_max_searches
                    or self.p_searches >= self.settings.entry_research_max_searches_per_pair):
                break
            self.searches += 1
            self.p_searches += 1
            found = await self.web.search_results(query, site=site, max_results=5)
            for item in found or []:
                url = normalize_url(str(item.get("url", "")))
                if url is None or url in seen or not url.startswith("https://"):
                    continue
                if classify(url, self.official) is not Trust.GOVERNMENT:
                    continue
                title = str(item.get("title", ""))
                if scope_of(url, title, dest, nat, official=self.official) is Scope.OTHER_COUNTRY:
                    continue
                seen.add(url)
                kept.append((url, title))
        self.kept += len(kept)
        return kept

    async def page_text(self, fetcher: VisaFetcher, url: str, time_left: float, deadline: float = 0.0) -> tuple[str, str] | None:
        """(text, final URL). The page is also kept (bounded) with its links for the channel extractor (A7.6)."""
        if (self.fetches >= self.settings.entry_research_max_fetches
                or self.p_fetches >= self.settings.entry_research_max_fetches_per_pair):
            return None
        self.fetches += 1
        self.p_fetches += 1
        out = await fetcher.fetch(url, time_left, max_bytes=MAX_PAGE_BYTES)
        self.fetch_outcomes[out.kind] = self.fetch_outcomes.get(out.kind, 0) + 1
        # A15.2.5: one retry, only for HTTP 502/504 (they do not open the breaker), only with time left. Never for
        # robots, challenge or an open breaker: those are policy and final for the job.
        if (out.kind == "http_error" and out.status in RETRY_STATUSES and deadline
                and deadline - time.monotonic() >= RETRY_MIN_LEFT_S):
            await asyncio.sleep(RETRY_GAP_S)
            out = await fetcher.fetch(url, max(1.0, deadline - time.monotonic()), max_bytes=MAX_PAGE_BYTES)
            self.fetch_outcomes["retry_" + out.kind] = self.fetch_outcomes.get("retry_" + out.kind, 0) + 1
        if out.kind != "ok" or out.resp is None:
            self.fails.append((host_of(url), out.kind, out.status))
            return None
        final = normalize_url(out.resp.url) or url
        raw = _decode(out.resp)
        text = raw if out.resp.content_type == "text/plain" else await asyncio.to_thread(extract_text, raw, final)
        if text and len(self.result.pages) < MAX_KEPT_PAGES and all(p.url != final for p in self.result.pages):
            links = [] if out.resp.content_type == "text/plain" else channel_extract.extract_links(raw, final)
            self.result.pages.append(FetchedPage(url=final, text=text[:MAX_KEPT_CHARS], links=links))
        return (text, final) if text else None

    def fact(self, url: str, title: str, method: FactMethod, quote: str) -> FactRef:
        src = make_source(url, title or "Official page", self.official)
        if self.trace is not None:
            self.trace.add_url(url, title or None)
        self.result.urls.append(url)
        conf = Confidence.MEDIUM if method is FactMethod.TEXT_RULE else Confidence.LOW  # never HIGH
        return FactRef(
            origin=FactOrigin.RESEARCHED, source=src, last_checked=self.today, confidence=conf,
            source_kind=FactSourceKind.OFFICIAL, method=method, quote=quote[:240],
        )

    async def llm_read(self, text: str, nat: str) -> ep.EntryParse | None:
        if self.llm is None or not self.settings.entry_research_llm or self.llm_pairs >= MAX_LLM_PAIRS:
            return None
        window = ep.llm_input(text, nat)
        if not window:
            return None
        system = _load_prompt("entry_extract.md")
        nname = ep.country_name(nat) or nat
        user = f"Nationality: {nname}\n" + wrap_untrusted(window, "official page")
        try:
            raw = await self.llm(system, user)
        except Exception as exc:  # noqa: BLE001 - the LLM fallback is optional
            logger.info("entry_research llm unavailable reason=%s", type(exc).__name__)
            return None
        if raw is None:
            return None
        self.llm_pairs += 1
        self.llm_calls += 1
        return ep.validate_llm(raw, text, nat)

    async def pair(
        self, nat: str, dest: str, res_country: str | None, deadline: float, *, allow_llm: bool = True, ordinary_only: bool = False
    ) -> tuple[EntryResearchOutcome, EntryResearchReason | None]:
        key = pair_key(nat, dest)
        self.p_searches = self.p_fetches = 0
        self.fails = []
        if not search_queries(nat, dest, self.official):
            no_site = not official_sites_by_role(dest, self.official) and dest.upper() not in self.official.schengen_members
            return EntryResearchOutcome.NOT_FOUND, EntryResearchReason.NO_OFFICIAL_SITE if no_site else EntryResearchReason.NO_RESULTS
        pages = await self.search(nat, dest, res_country)
        if not pages:
            return EntryResearchOutcome.NOT_FOUND, EntryResearchReason.NO_RESULTS
        candidates = pages[:MAX_CANDIDATES_PER_PAIR]
        hosts = frozenset(h for h in (host_of(u) for u, _ in candidates) if h)
        fetcher = VisaFetcher(self.web, FetchPolicy(mode="allowlist", extra_domains=hosts), self.state, timeout_s=12.0)
        texts: list[tuple[str, str, str]] = []
        refused: set[str] = set()
        for url, title in candidates:
            if self.p_fetches >= self.settings.entry_research_max_fetches_per_pair:
                break
            if host_of(url) in refused:  # no second try on a refused host: the next host is tried instead
                continue
            got = await self.page_text(fetcher, url, max(1.0, deadline - time.monotonic()), deadline)
            if got is None:
                if self.fails and self.fails[-1][1] in _REFUSED:
                    refused.add(host_of(url))
                continue
            text, final = got
            texts.append((text, final, title))
            parsed = ep.parse_official_text(text, nat, ordinary_only=ordinary_only)
            if parsed is not None and not parsed.conflict:
                self.result.entries[key] = ResearchedEntry(
                    nationality=nat, destination=dest, entry_type=parsed.entry_type, max_stay_days=parsed.max_stay_days,
                    fact=self.fact(final, title, FactMethod.TEXT_RULE, parsed.quote),
                )
                self.sources[key] = self.result.entries[key].fact.source
                return EntryResearchOutcome.FOUND_OFFICIAL, None
        calls_before = self.llm_calls
        for text, final, title in texts if allow_llm else ():
            parsed = await self.llm_read(text, nat)
            if parsed is not None:
                self.result.entries[key] = ResearchedEntry(
                    nationality=nat, destination=dest, entry_type=parsed.entry_type, max_stay_days=parsed.max_stay_days,
                    fact=self.fact(final, title, FactMethod.LLM, parsed.quote), via_llm=True,
                )
                self.sources[key] = self.result.entries[key].fact.source
                return EntryResearchOutcome.FOUND_OFFICIAL, None
        if texts:
            self.sources[key] = make_source(texts[0][1], texts[0][2] or "Official page", self.official)
        self.all_fails.extend(f"{h}:{k}" for h, k, _ in self.fails if h)
        if not texts:
            return EntryResearchOutcome.NOT_FOUND, self._fail_reason()
        if self.llm_calls > calls_before:
            return EntryResearchOutcome.NOT_FOUND, EntryResearchReason.LLM_FAILED
        return EntryResearchOutcome.NOT_FOUND, EntryResearchReason.NO_MATCH

    def _fail_reason(self) -> EntryResearchReason:
        """A15.T4: the reason of the first failed fetch of the pair (policy refusals first), FETCH_FAILED otherwise."""
        kinds = [k for _, k, _ in self.fails]
        for k in ("robots_disallow", "breaker_open", "challenge", "deadline"):
            if k in kinds:
                return _REASON_BY_KIND[k]
        return EntryResearchReason.FETCH_FAILED


async def research_entries(
    pairs: list[tuple[str, str]],
    *,
    web: WebToolkit,
    settings: Settings,
    official: OfficialDomains,
    residence: str | None = None,
    llm: EntryLlm | None = None,
    trace: Any = None,
    cache: ResultCache | None = None,
    host_state: HostState | None = None,
    today: date | None = None,
    confirmed: Collection[tuple[str, str]] = (),
) -> EntryResearchResult:
    """Research each pair (ISO2 nationality, ISO2 destination). Never raises. `pairs` is ordered by the caller
    (UNKNOWN first, then draft or stale curated, then the rest); at most ENTRY_RESEARCH_MAX_PAIRS are processed in
    that order. `confirmed` pairs (a fresh curated row confirmed by a person) come last, are read without the LLM
    fallback, and are reported only when an official page was found; every other result (not reached, not found,
    blocked, timed out) is a SKIPPED row with the reason CONFIRMED_CURATED. At most MAX_OUTCOME_ROWS rows are reported."""
    started = time.monotonic()
    day = today or date.today()
    run = _Run(web, settings, official, llm, trace, host_state, day)
    todo = pairs[: settings.entry_research_max_pairs]
    outcomes: dict[str, EntryResearchOutcome] = {}
    reasons: dict[str, EntryResearchReason | None] = {}
    if not settings.entry_research_enabled:
        todo = []
    ttl = settings.entry_research_cache_ttl
    use_cache = cache is not None and ttl > 0
    if use_cache and cache is not None:
        cache.register(CACHE_NS, ttl)

    async def work() -> None:
        deadline = started + settings.entry_research_deadline_s
        for nat, dest in todo:
            key = pair_key(nat, dest)
            ckey = f"entry|{CACHE_VERSION}|{key}"
            if use_cache and cache is not None:
                hit = cache.get(CACHE_NS, ckey)
                if isinstance(hit, ResearchedEntry):
                    run.result.entries[key] = hit
                    outcomes[key] = EntryResearchOutcome.FOUND_OFFICIAL
                    reasons[key] = EntryResearchReason.CACHED
                    continue
            outcomes[key], reasons[key] = await run.pair(
                nat, dest, residence, deadline, allow_llm=(nat, dest) not in confirmed, ordinary_only=(nat, dest) in confirmed,
            )
            if use_cache and cache is not None and key in run.result.entries and not run.result.entries[key].via_llm:
                cache.put(CACHE_NS, ckey, run.result.entries[key])

    try:
        await asyncio.wait_for(work(), settings.entry_research_deadline_s)
    except TimeoutError:
        pass
    except Exception as exc:  # noqa: BLE001 - research is best effort
        logger.info("entry_research failed reason=%s", type(exc).__name__)
    infos: list[EntryResearchInfo] = []
    for nat, dest in [*pairs, *[c for c in confirmed if c not in pairs]][:MAX_OUTCOME_ROWS]:
        key = pair_key(nat, dest)
        if (nat, dest) not in todo:
            out = EntryResearchOutcome.SKIPPED
        else:
            out = outcomes.get(key, EntryResearchOutcome.TIMEOUT)
        if (nat, dest) in confirmed and out is not EntryResearchOutcome.FOUND_OFFICIAL:
            # the confirmed answer stands; the extra check did not run or found nothing usable: say nothing more
            infos.append(EntryResearchInfo(
                nationality=nat, destination=dest, outcome=EntryResearchOutcome.SKIPPED,
                reason=EntryResearchReason.CONFIRMED_CURATED,
            ))
            continue
        why = reasons.get(key)
        if out is EntryResearchOutcome.TIMEOUT:
            why = EntryResearchReason.TIMEOUT
        elif out is EntryResearchOutcome.SKIPPED:
            why = None
        entry = run.result.entries.get(key)
        src = run.sources.get(key)
        link = None
        if out in (EntryResearchOutcome.NOT_FOUND, EntryResearchOutcome.TIMEOUT):
            link = start_link(dest, official)
            if link is not None and trace is not None:
                trace.add_url(link.url, link.label)
        checked = day if out is not EntryResearchOutcome.SKIPPED else None
        if entry is not None and why is EntryResearchReason.CACHED:
            checked, src = entry.fact.last_checked or day, entry.fact.source
        infos.append(EntryResearchInfo(
            nationality=nat, destination=dest, outcome=out, reason=why, checked_on=checked, source=src, start_link=link,
        ))
    run.result.outcomes = infos
    # ISO2 codes, enums and counts only (A10.1 / A10.10)
    logger.info(
        "entry_research outcome=%s reasons=%s pairs=%d searches=%d kept=%d fetched=%d fetch_outcomes=%s fail_hosts=%s ms=%d",
        ",".join(f"{i.nationality}>{i.destination}:{i.outcome.value}" for i in infos) or "none",
        ",".join(f"{i.nationality}>{i.destination}:{i.reason.value}" for i in infos if i.reason) or "none",
        len(todo), run.searches, run.kept, run.fetches,
        ",".join(f"{k}:{v}" for k, v in sorted(run.fetch_outcomes.items())) or "none",
        ",".join(dict.fromkeys(run.all_fails))[:300] or "none",
        int((time.monotonic() - started) * 1000),
    )
    return run.result
