"""Free flight price research (PLAN_AMENDMENT_FLIGHTS A2.5). A fixed pipeline, NOT LLM-driven.

* up to FLIGHT_RESEARCH_MAX_SEARCHES SearXNG queries built from city names, IATA codes and the month only;
* only official airline domains (airlines.yaml) and en.wikipedia.org are ever fetched; OTA/metasearch
  numbers come from search snippets only;
* every fetch: breaker check, robots.txt (fail-closed), per-host spacing, `WebToolkit.fetch_raw`
  (SSRF guard + allowlist policy on every hop), challenge detection;
* deterministic extraction, outlier filter, at most 8 candidate options, prices always unverified.

Logs carry domains and counts only, never queries, page text or `context`.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from typing import Any, Protocol
from urllib.parse import quote, unquote, urlsplit

from pydantic import BaseModel, Field

from app.config import Settings
from app.models.common import Confidence, Link, LinkKind, Money
from app.models.sections import (
    ExtractionMethod,
    FlightOption,
    FlightResearch,
    ObservedTripKind,
    OfferKind,
    PriceBasis,
    PriceObservation,
    PriceScope,
    RouteFacts,
)
from app.services import flight_data as fd
from app.services.cache import FLIGHT_RESEARCH_CACHE, ResultCache, flight_research_key
from app.services.flight_normalize import convert_money
from app.services.link_policy import host_matches, host_of, make_link, make_source
from app.services.netguard import BlockedURL, SafeResponse
from app.services.politeness import HostState, shared_host_state
from app.services.robots import ROBOTS_MAX_BYTES, RobotsCache
from app.tools.flight_extract import (
    ExtractionResult,
    extract_from_html,
    extract_from_snippet,
    flag_outliers,
    html_to_text,
)
from app.tools.web import FLIGHT_RESEARCH_USER_AGENT, FetchPolicy, WebToolkit

logger = logging.getLogger(__name__)

WIKIPEDIA_HOST = "en.wikipedia.org"
MAX_OPTIONS = 8
STOP_AFTER_OBSERVATIONS = 6
MAX_OBS_PER_OPTION = 10
LAYOVER_MIN = 120
CHALLENGE_STATUSES = frozenset({403, 429, 503})
CHALLENGE_MARKERS = (b"cf-chl", b"captcha", b"px-captcha", b"datadome")
CHALLENGE_SCAN_BYTES = 50_000
FETCH_MAX_BYTES = 2_000_000
MAX_CRAWL_DELAY_S = 10.0
MAX_WIKI_ROWS = 3000

# Never fetched, whatever a data file says: OTA, metasearch and Google domains (snippets only).
NEVER_FETCH = frozenset(
    {
        "google.com", "booking.com", "skyscanner.com", "skyscanner.net", "kayak.com", "momondo.com",
        "cheapflights.com", "expedia.com", "kiwi.com", "amadeus.com", "tripadvisor.com", "trip.com",
        "priceline.com", "orbitz.com", "travelocity.com", "opodo.com", "edreams.com", "cheapoair.com",
    }
)

# Hub carriers for ONE_STOP strategies (hub IATA must exist in airports.csv and not be an endpoint).
HUBS: dict[str, str] = {
    "EK": "DXB", "QR": "DOH", "EY": "AUH", "TK": "IST", "WY": "MCT", "GF": "BAH", "KU": "KWI",
    "MS": "CAI", "RJ": "AMM", "LH": "FRA", "AF": "CDG", "KL": "AMS", "BA": "LHR", "LX": "ZRH",
    "OS": "VIE", "SN": "BRU", "IB": "MAD", "TP": "LIS", "AY": "HEL", "SK": "CPH", "AZ": "FCO",
    "LO": "WAW", "ET": "ADD", "SQ": "SIN", "CX": "HKG", "AC": "YYZ", "UA": "EWR", "DL": "ATL", "AA": "DFW",
}

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"]
_SAFE_QUERY_RE = re.compile(r"[^\w\s.,'()&/-]", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_NONSTOP_RE = re.compile(r"non[\s-]?stop|\bdirect\b", re.I)


class UrlSink(Protocol):
    def add_url(self, url: str | None, title: str | None = None) -> None: ...


@dataclass(frozen=True)
class ResearchRequest:
    """Everything research may know about the trip. Deliberately no traveler counts, ages or names."""

    origin_iata: str
    dest_iata: str
    month: str  # "YYYY-MM"
    cabin: str = "ECONOMY"
    return_origin_iata: str | None = None  # open-jaw: the return leg starts here
    round_trip: bool = True
    target_currency: str = "USD"


class FlightResearchResult(BaseModel):
    options: list[FlightOption] = Field(default_factory=list)
    observations: list[PriceObservation] = Field(default_factory=list)
    research: FlightResearch = Field(default_factory=FlightResearch)
    route_facts: RouteFacts = Field(default_factory=RouteFacts)
    missing: list[str] = Field(default_factory=list)
    # option id -> price confidence (never HIGH, never QUOTED)
    option_confidence: dict[str, Confidence] = Field(default_factory=dict)
    # every URL that appeared (search results, fetched pages, builder links) for provenance
    urls: list[str] = Field(default_factory=list)
    stats: dict[str, int] = Field(default_factory=dict)
    cached: bool = False


# ----------------------------------------------------------------------------- allowlist


def build_flight_allowlist() -> frozenset[str]:
    """Official airline domains from airlines.yaml plus en.wikipedia.org, minus any OTA/metasearch domain."""
    domains: set[str] = {WIKIPEDIA_HOST}
    for a in fd.load_airlines().values():
        domains.update(d.lower() for d in a.domains)
    return frozenset(d for d in domains if not any(host_matches(d, n) for n in NEVER_FETCH))


def flight_fetch_policy() -> FetchPolicy:
    return FetchPolicy(mode="allowlist", extra_domains=build_flight_allowlist())


def _carrier_for_host(host: str) -> str | None:
    for code, a in fd.load_airlines().items():
        if any(host_matches(host, d) for d in a.domains):
            return code
    return None


# ----------------------------------------------------------------------------- queries and names


def clean_query(q: str) -> str:
    """Defence in depth: plain words only, bounded."""
    return _WS_RE.sub(" ", _SAFE_QUERY_RE.sub(" ", q)).strip()[:200]


def month_label(month: str) -> str:
    y, m = month.split("-")
    return f"{_MONTHS[int(m) - 1]} {y}"


def _name_re(name: str) -> re.Pattern[str]:
    flags = 0 if len(name) <= 4 else re.IGNORECASE  # short names (SAS, SWISS) are case-sensitive
    return re.compile(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", flags)


@lru_cache
def _airline_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((code, _name_re(a.name)) for code, a in fd.load_airlines().items())


def carriers_named(text: str) -> list[str]:
    text = text[:2000]
    return [code for code, pat in _airline_patterns() if pat.search(text)]


def _city_re(city: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z])" + re.escape(city) + r"(?![A-Za-z])", re.IGNORECASE)


def wiki_candidate_urls(url: str) -> list[str]:
    """REST HTML URL first, canonical article URL as fallback (used only if robots disallows the first)."""
    parts = urlsplit(url)
    if (parts.hostname or "").lower() != WIKIPEDIA_HOST or not parts.path.startswith("/wiki/"):
        return []
    raw = unquote(parts.path[len("/wiki/"):])
    if not raw or len(raw) > 200 or "/" in raw or ":" in raw:
        return []
    title = quote(raw, safe="()_,'-.~!")
    return [f"https://{WIKIPEDIA_HOST}/api/rest_v1/page/html/{title}", f"https://{WIKIPEDIA_HOST}/wiki/{title}"]


def parse_destination_rows(html: str, partner_city: str) -> tuple[set[str], bool]:
    """Airline rows of a Wikipedia 'airlines and destinations' table that list `partner_city`.

    Returns (carrier codes, whether any row lists the city). Linear: str.find over `<tr`, bounded rows.
    """
    html = html[:2_000_000]
    low = html.lower()
    city = _city_re(partner_city)
    carriers: set[str] = set()
    listed = False
    pos = 0
    for _ in range(MAX_WIKI_ROWS):
        i = low.find("<tr", pos)
        if i < 0:
            break
        j = low.find("</tr", i)
        if j < 0:
            j = min(len(low), i + 5000)
        pos = max(j, i + 3)
        row = html_to_text(html[i:j], limit=2000)
        if not city.search(row):
            continue
        listed = True
        first = row[:80]
        for code, pat in _airline_patterns():
            if pat.search(first):
                carriers.add(code)
    return carriers, listed


# ----------------------------------------------------------------------------- polite fetching


@dataclass
class FetchOutcome:
    kind: str  # ok | breaker_open | robots_disallow | deadline | challenge | http_error | error
    resp: SafeResponse | None = None


class PoliteFetcher:
    """Breaker + robots.txt + per-host spacing around `WebToolkit.fetch_raw` (allowlist policy)."""

    def __init__(
        self,
        web: WebToolkit,
        policy: FetchPolicy,
        state: HostState,
        *,
        timeout_s: float = 15.0,
        robots_ttl_s: float = 86400.0,
    ) -> None:
        self.web = web
        self.policy = policy
        self.state = state
        self.timeout_s = timeout_s
        self.robots = RobotsCache(self._robots_fetch, ttl_s=robots_ttl_s)

    async def _request(
        self, url: str, content_types: frozenset[str], max_bytes: int, timeout: float
    ) -> tuple[SafeResponse, bool]:
        host = host_of(url)
        if self.state.breaker.is_open(host):
            raise BlockedURL("breaker open")
        async with self.state.pacer.slot(host):
            resp = await self.web.fetch_raw(
                url,
                self.policy,
                headers={"User-Agent": FLIGHT_RESEARCH_USER_AGENT},
                max_bytes=max_bytes,
                timeout=timeout,
                allowed_content_types=content_types,
            )
        challenged = self._challenged(resp)
        if challenged:
            for h in {host, host_of(resp.url)}:
                self.state.breaker.trip(h, f"status_{resp.status}" if resp.status in CHALLENGE_STATUSES else "challenge")
        return resp, challenged

    @staticmethod
    def _challenged(resp: SafeResponse) -> bool:
        if resp.status in CHALLENGE_STATUSES or "retry-after" in resp.headers:
            return True
        head = resp.body[:CHALLENGE_SCAN_BYTES].lower()
        return any(m in head for m in CHALLENGE_MARKERS)

    async def _robots_fetch(self, url: str) -> SafeResponse:
        resp, challenged = await self._request(url, frozenset({"text/plain"}), ROBOTS_MAX_BYTES, self.timeout_s)
        if challenged:
            raise BlockedURL("challenge on robots.txt")
        return resp

    async def fetch(self, url: str, time_left: float) -> FetchOutcome:
        host = host_of(url)
        if time_left <= 0:
            return FetchOutcome("deadline")
        if self.state.breaker.is_open(host):
            return FetchOutcome("breaker_open")
        try:
            async with asyncio.timeout(time_left):
                verdict = await self.robots.check(url)
                if not verdict.allowed:
                    return FetchOutcome("robots_disallow")
                if verdict.crawl_delay:
                    if verdict.crawl_delay > MAX_CRAWL_DELAY_S:
                        return FetchOutcome("robots_disallow")
                    self.state.pacer.raise_interval(host, verdict.crawl_delay)
                if self.state.breaker.is_open(host):  # the robots request itself may have tripped it
                    return FetchOutcome("breaker_open")
                if self.state.pacer.wait_needed(host) > time_left:
                    return FetchOutcome("deadline")
                resp, challenged = await self._request(
                    url, frozenset({"text/html", "text/plain", "application/xhtml+xml"}), FETCH_MAX_BYTES,
                    min(self.timeout_s, max(1.0, time_left)),
                )
        except TimeoutError:
            return FetchOutcome("deadline")
        except BlockedURL:
            return FetchOutcome("breaker_open" if self.state.breaker.is_open(host) else "error")
        if challenged:
            return FetchOutcome("challenge")
        if resp.status >= 400:
            return FetchOutcome("http_error")
        return FetchOutcome("ok", resp)


# ----------------------------------------------------------------------------- run state


@dataclass
class _Seen:
    obs: PriceObservation
    carrier: str | None
    medium: bool = False


@dataclass
class _Run:
    req: ResearchRequest
    web: WebToolkit
    settings: Settings
    fetcher: PoliteFetcher
    clock: Callable[[], float]
    deadline: float
    trace: UrlSink | None
    fx: Any
    o_city: str
    d_city: str
    seen: list[_Seen] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    fetched: set[str] = field(default_factory=set)
    searches_run: int = 0
    searches_ok: int = 0
    pages_checked: int = 0
    fetches_started: int = 0
    stop: bool = False
    deadline_hit: bool = False
    carriers_seen: Counter[str] = field(default_factory=Counter)
    nonstop: set[str] = field(default_factory=set)
    missing: set[str] = field(default_factory=set)
    stats: Counter[str] = field(default_factory=Counter)
    rates: dict[tuple[str, str], Decimal | None] = field(default_factory=dict)
    wiki_listed_origin: bool = False

    def remaining(self) -> float:
        return self.deadline - self.clock()

    def add_url(self, url: str | None, title: str | None = None) -> None:
        if not url:
            return
        if url not in self.urls:
            self.urls.append(url)
        if self.trace is not None:
            self.trace.add_url(url, title)

    def good_count(self) -> int:
        return sum(1 for s in self.seen if not s.obs.outlier)


async def _rate(run: _Run, a: str, b: str) -> Decimal | None:
    if a == b:
        return Decimal(1)
    key = (a, b)
    if key in run.rates:
        return run.rates[key]
    rate: Decimal | None = None
    if run.fx is not None and run.remaining() > 1:
        try:
            r = await asyncio.wait_for(run.fx.rate(a, b), timeout=min(10.0, run.remaining()))
            rate = Decimal(str(r.rate)) if r is not None else None
        except Exception:  # noqa: BLE001 - FX is best effort
            rate = None
    run.rates[key] = rate
    return rate


async def _add_observations(
    run: _Run, observations: list[PriceObservation], carrier: str | None, *, medium: bool, missing: list[str]
) -> None:
    run.missing.update(missing)
    known = {(s.obs.amount.amount, s.obs.amount.currency, s.obs.trip_kind, s.obs.source.url) for s in run.seen}
    for o in observations:
        key = (o.amount.amount, o.amount.currency, o.trip_kind, o.source.url)
        if key in known:
            continue
        known.add(key)
        target = run.req.target_currency.upper()
        converted: Money | None = None
        if o.amount.currency == target:
            converted = o.amount
        else:
            converted = convert_money(o.amount, target, await _rate(run, o.amount.currency, target))
        if converted is not None:
            o = o.model_copy(update={"amount_converted": converted})
        run.seen.append(_Seen(o, carrier, medium and o.extraction in (ExtractionMethod.JSON_LD, ExtractionMethod.MICRODATA)))
    await _flag(run)


async def _flag(run: _Run) -> None:
    """Re-run the outlier filter per comparable currency (range check needs a USD value)."""
    facts = fd.route_facts(run.req.origin_iata, run.req.dest_iata)
    groups: dict[str, list[int]] = {}
    for i, s in enumerate(run.seen):
        cur = (s.obs.amount_converted or s.obs.amount).currency
        groups.setdefault(cur, []).append(i)
    for cur, idxs in groups.items():
        usd = None if cur == "USD" else await _rate(run, cur, "USD")
        flagged = flag_outliers(
            [run.seen[i].obs for i in idxs],
            distance_km=facts.distance_km,
            cabin=run.req.cabin,
            usd_per_unit=usd,
        )
        for i, o in zip(idxs, flagged, strict=True):
            run.seen[i].obs = o


# ----------------------------------------------------------------------------- pipeline steps


def _text_mentions_route(text: str, run: _Run) -> bool:
    low = text.lower()
    o = run.req.origin_iata.lower(), run.o_city.lower()
    d = run.req.dest_iata.lower(), run.d_city.lower()
    return any(x in low for x in o) and any(x in low for x in d)


def _page_supports(text: str, run: _Run) -> bool:
    """Both endpoints and the travel month (or 'from' pricing) appear on the page."""
    if not _text_mentions_route(text, run):
        return False
    low = text.lower()
    mname = _MONTHS[int(run.req.month.split("-")[1]) - 1].lower()
    return mname in low or "from" in low


async def _search(run: _Run, query: str, site: str | None = None) -> list[dict] | None:
    """One SearXNG query (caps, early stop and deadline enforced here). None when skipped or unavailable."""
    if run.stop or run.searches_run >= run.settings.flight_research_max_searches:
        return None
    if run.good_count() >= STOP_AFTER_OBSERVATIONS:
        run.stop = True
        return None
    left = run.remaining()
    if left <= 0.5:
        run.deadline_hit = True
        run.stop = True
        return None
    run.searches_run += 1
    try:
        results = await asyncio.wait_for(
            run.web.search_results(clean_query(query), site=site, max_results=8), timeout=left
        )
    except TimeoutError:
        run.deadline_hit = True
        run.stop = True
        return None
    if results is None:
        return None
    run.searches_ok += 1
    await _process_results(run, results)
    return results


async def _process_results(run: _Run, results: list[dict]) -> None:
    o_re, d_re = _city_re(run.o_city), _city_re(run.d_city)
    for r in results:
        url, title, snippet = str(r.get("url", "")), str(r.get("title", "")), str(r.get("snippet", ""))
        src = make_source(url, title)
        if src is None:
            continue
        run.add_url(src.url, title)
        host_carrier = _carrier_for_host(host_of(src.url))
        named = carriers_named(f"{title} {snippet}")
        for c in {*named, *([host_carrier] if host_carrier else [])}:
            run.carriers_seen[c] += 1
        route_text = f"{title} {snippet}"
        if (
            _NONSTOP_RE.search(route_text)
            and 0 < len(named) <= 2
            and (o_re.search(route_text) or d_re.search(route_text))
        ):
            run.nonstop.update(named)
        carrier = host_carrier or (named[0] if len(named) == 1 else None)
        for text in (snippet, title):
            res: ExtractionResult = extract_from_snippet(text, src)
            await _add_observations(run, res.observations, carrier, medium=False, missing=res.missing)


def _first_allowlisted(results: list[dict], run: _Run, *, wiki: bool) -> str | None:
    allow = run.fetcher.policy.extra_domains
    for r in results:
        norm = make_source(str(r.get("url", "")), "")
        if norm is None:
            continue
        host = host_of(norm.url)
        if norm.url in run.fetched or not any(host_matches(host, d) for d in allow):
            continue
        if (host == WIKIPEDIA_HOST) == wiki:
            return norm.url
    return None


async def _fetch_and_parse(run: _Run, urls: list[str], *, kind: str, partner_city: str = "") -> bool:
    """Fetch the first candidate URL that robots permits. `kind`: 'wiki' or 'airline'. True if a page was read."""
    for url in urls:
        if run.fetches_started >= run.settings.flight_research_max_fetches or run.stop:
            return False
        left = run.remaining()
        if left <= 0:
            run.deadline_hit = True
            run.stop = True
            return False
        run.fetched.add(url)
        out = await run.fetcher.fetch(url, left)
        if out.kind == "robots_disallow":
            run.stats["robots_blocked"] += 1
            continue  # robots verdicts cost no fetch; try the fallback URL
        run.fetches_started += 1
        if out.kind == "deadline":
            run.deadline_hit = True
            run.stop = True
            return False
        if out.kind == "breaker_open":
            run.stats["breaker_skipped"] += 1
            return False
        if out.kind == "challenge":
            run.stats["challenges"] += 1
            return False
        if out.kind != "ok" or out.resp is None:
            run.stats["fetch_errors"] += 1
            return False
        resp = out.resp
        run.pages_checked += 1
        run.add_url(url)
        run.add_url(resp.url)
        html = resp.body.decode("utf-8", errors="replace")
        try:
            await asyncio.wait_for(_parse_page(run, html, resp.url, kind, partner_city), timeout=max(0.5, run.remaining()))
        except TimeoutError:
            run.deadline_hit = True
            run.stop = True
        return True
    return False


async def _parse_page(run: _Run, html: str, final_url: str, kind: str, partner_city: str) -> None:
    if kind == "wiki":
        carriers, listed = await asyncio.to_thread(parse_destination_rows, html, partner_city)
        run.nonstop.update(carriers)
        for c in carriers:
            run.carriers_seen[c] += 1
        if listed and partner_city == run.o_city:
            run.wiki_listed_origin = True
        elif not listed:
            run.stats["wiki_no_match"] += 1
        return
    src = make_source(final_url, "Airline page")
    if src is None:
        return
    text = await asyncio.to_thread(html_to_text, html)
    if not _page_supports(text, run):
        run.stats["page_off_route"] += 1
        return
    carrier = _carrier_for_host(host_of(src.url))
    res: ExtractionResult = await asyncio.to_thread(extract_from_html, html, src)
    await _add_observations(run, res.observations, carrier, medium=True, missing=res.missing)


def _top_carriers(run: _Run, n: int = 2) -> list[str]:
    scored: list[tuple[int, int, str]] = []
    for code in set(run.nonstop) | set(run.carriers_seen):
        a = fd.get_airline(code)
        if a is None or not a.domains:
            continue
        scored.append((1 if code in run.nonstop else 0, run.carriers_seen[code], code))
    scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
    return [c for _, _, c in scored[:n]]


# ----------------------------------------------------------------------------- building options


def _quantile(vals: list[Decimal], q: Decimal) -> Decimal:
    vs = sorted(vals)
    if len(vs) == 1:
        return vs[0]
    pos = q * (len(vs) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(vs) - 1)
    return vs[lo] + (vs[hi] - vs[lo]) * (pos - lo)


def _q2(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"))


def _price_stats(items: list[_Seen], req: ResearchRequest) -> tuple[Money | None, Money | None, Money | None, bool]:
    """(price, low, high, trip_kind_unknown_used) from non-outlier items in the most common currency."""
    usable = [s for s in items if not s.obs.outlier]
    if not usable:
        return None, None, None, False
    cur = Counter((s.obs.amount_converted or s.obs.amount).currency for s in usable).most_common(1)[0][0]
    vals: list[Decimal] = []
    unknown = False
    for s in usable:
        m = s.obs.amount_converted or s.obs.amount
        if m.currency != cur:
            continue
        v = m.amount
        kind = s.obs.trip_kind
        if kind == ObservedTripKind.ONE_WAY and req.round_trip:
            v *= 2
        elif kind == ObservedTripKind.ROUND_TRIP and not req.round_trip:
            v /= 2
        elif kind == ObservedTripKind.UNKNOWN:
            unknown = True
        vals.append(v)
    if not vals:
        return None, None, None, False
    if len(vals) == 1:
        return Money(amount=_q2(vals[0]), currency=cur), None, None, unknown
    low, mid, high = min(vals), _quantile(vals, Decimal("0.5")), _quantile(vals, Decimal("0.75"))
    return (
        Money(amount=_q2(mid), currency=cur),
        Money(amount=_q2(low), currency=cur),
        Money(amount=_q2(high), currency=cur),
        unknown,
    )


def _links(run: _Run, carrier: str | None, label_extra: str) -> list[Link]:
    links: list[Link] = []
    a = fd.get_airline(carrier)
    if a is not None and a.domains:
        official = make_link(f"https://{a.domains[0]}/", f"{a.name} official site", LinkKind.OFFICIAL)
        if official:
            links.append(official)
    q = f"{run.req.origin_iata} to {run.req.dest_iata} {month_label(run.req.month)}{label_extra}"
    if a is not None:
        q += f" {a.name}"
    g = make_link("https://www.google.com/travel/flights?q=" + quote(q), "Google Flights search", LinkKind.SEARCH)
    if g:
        links.append(g)
    for ln in links:
        run.add_url(ln.url)
    return links


def _build_option(
    run: _Run,
    idx: int,
    *,
    carrier: str | None,
    items: list[_Seen],
    stops: int | None,
    via: list[str],
    duration: int | None,
    now: dt.datetime,
) -> tuple[FlightOption, Confidence]:
    price, low, high, unknown_kind = _price_stats(items, run.req)
    good = [s for s in items if not s.obs.outlier]
    basis = PriceBasis.ESTIMATED_RANGE if low is not None else PriceBasis.OBSERVED_UNVERIFIED
    missing: list[str] = []
    if price is None:
        missing.append("price")
    if unknown_kind:
        missing.append("trip_kind_unknown")
    if stops == 1:
        missing += ["layover_unknown", "red_eye_unknown"]
    if duration is None:
        missing.append("duration")
    domains = sorted({host_of(s.obs.source.url) for s in good})
    note = "Unverified."
    if domains:
        note = f"Unverified. Seen on {', '.join(domains[:4])} ({len(good)} sources), accessed {now:%Y-%m-%d} UTC."
    conf = Confidence.MEDIUM if good and all(s.medium for s in good) else Confidence.LOW
    airline = fd.get_airline(carrier)
    name = airline.name if airline else ""
    opt = FlightOption(
        id=f"R{idx}",
        kind=OfferKind.ROUTE_STRATEGY,
        price=price,
        price_scope=PriceScope.PER_PERSON,
        price_low=low,
        price_high=high,
        price_basis=basis,
        total_duration_minutes=duration,
        duration_is_estimated=True,
        stops=stops,
        carriers=[carrier] if carrier else [],
        via_iata=via,
        booking_links=_links(run, carrier, " nonstop" if stops == 0 else ""),
        notes=(note if not name else f"{name}. {note}")[:600],
        price_is_indicative=True,
        price_observations=[s.obs for s in items[:MAX_OBS_PER_OPTION]],
        missing=missing,
    )
    return opt, conf


def _build_options(run: _Run, now: dt.datetime) -> tuple[list[FlightOption], dict[str, Confidence]]:
    facts = fd.route_facts(run.req.origin_iata, run.req.dest_iata)
    by_carrier: dict[str | None, list[_Seen]] = {}
    for s in run.seen:
        by_carrier.setdefault(s.carrier, []).append(s)

    def has_price(code: str) -> bool:
        return any(not s.obs.outlier for s in by_carrier.get(code, []))

    nonstop = sorted((c for c in run.nonstop if fd.get_airline(c)), key=lambda c: (not has_price(c), c))
    one_stop: list[str] = []
    for c in sorted(run.carriers_seen, key=lambda c: (-run.carriers_seen[c], c)):
        hub = HUBS.get(c)
        if c in run.nonstop or hub is None or hub in (run.req.origin_iata, run.req.dest_iata):
            continue
        if fd.get_airport(hub) is None or fd.distance_km(run.req.origin_iata, hub) is None:
            continue
        if fd.get_airline(c) is not None:
            one_stop.append(c)
    unattributed = by_carrier.get(None, [])
    slots = MAX_OPTIONS - (1 if unattributed else 0)
    n_stop_slots = min(len(one_stop), 3)
    nonstop = nonstop[: max(0, slots - n_stop_slots)]
    one_stop = one_stop[: max(0, slots - len(nonstop))]

    options: list[FlightOption] = []
    conf: dict[str, Confidence] = {}

    def add(**kw: Any) -> None:
        opt, c = _build_option(run, len(options) + 1, now=now, **kw)
        options.append(opt)
        conf[opt.id] = c

    for c in nonstop:
        add(carrier=c, items=by_carrier.get(c, []), stops=0, via=[], duration=facts.nonstop_estimate_minutes)
    for c in one_stop:
        hub = HUBS[c]
        d1, d2 = fd.distance_km(run.req.origin_iata, hub), fd.distance_km(hub, run.req.dest_iata)
        dur = (
            fd.nonstop_estimate_minutes(d1) + fd.nonstop_estimate_minutes(d2) + LAYOVER_MIN
            if d1 is not None and d2 is not None
            else None
        )
        add(carrier=c, items=by_carrier.get(c, []), stops=1, via=[hub], duration=dur)
    if unattributed:
        add(carrier=None, items=unattributed, stops=None, via=[], duration=None)
    return options, conf


# ----------------------------------------------------------------------------- entry point


async def research_flights(
    req: ResearchRequest,
    *,
    web: WebToolkit,
    settings: Settings,
    cache: ResultCache | None = None,
    fx: Any = None,
    trace: UrlSink | None = None,
    host_state: HostState | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FlightResearchResult:
    """Run the fixed research pipeline. Never raises for network problems; returns what it found."""
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    o, d = fd.get_airport(req.origin_iata), fd.get_airport(req.dest_iata)
    facts = fd.route_facts(req.origin_iata, req.dest_iata)
    if not settings.flight_research_enabled or settings.flight_research_max_searches <= 0:
        return FlightResearchResult(route_facts=facts, missing=["research_disabled"],
                                    research=FlightResearch(generated_at=now, note="Research disabled."))
    if o is None or d is None:
        return FlightResearchResult(route_facts=facts, missing=["airport_unknown"],
                                    research=FlightResearch(generated_at=now, note="Unknown airport."))

    key = flight_research_key(req.origin_iata, req.dest_iata, req.return_origin_iata, req.month, req.cabin)
    if cache is not None and settings.flight_research_cache_ttl > 0:
        cache.register(FLIGHT_RESEARCH_CACHE, settings.flight_research_cache_ttl)
        hit = cache.get(FLIGHT_RESEARCH_CACHE, key)
        if isinstance(hit, FlightResearchResult):
            if trace is not None:
                for u in hit.urls:
                    trace.add_url(u)
            hit.cached = True
            return hit

    state = host_state or shared_host_state(settings.flight_research_breaker_ttl_s, settings.flight_research_host_spacing_s)
    fetcher = PoliteFetcher(
        web, flight_fetch_policy(), state,
        timeout_s=settings.flight_research_fetch_timeout_s, robots_ttl_s=settings.flight_research_robots_ttl_s,
    )
    run = _Run(
        req=req, web=web, settings=settings, fetcher=fetcher, clock=clock,
        deadline=clock() + settings.flight_research_deadline_s, trace=trace, fx=fx,
        o_city=o.city, d_city=d.city,
    )
    ml = month_label(req.month)
    ocode, dcode = req.origin_iata.upper(), req.dest_iata.upper()

    async def search_and_fetch(query: str, site: str | None = None) -> list[dict] | None:
        results = await _search(run, query, site)
        if results is None:
            return None
        url = _first_allowlisted(results, run, wiki=False)
        if url is not None and not run.stop:
            await _fetch_and_parse(run, [url], kind="airline")
        return results

    # 1. route-and-month query (and the return leg for open-jaw)
    await search_and_fetch(f"{o.city} to {d.city} flights {ml}")
    if req.return_origin_iata:
        r = fd.get_airport(req.return_origin_iata)
        if r is not None:
            await search_and_fetch(f"{r.city} to {o.city} flights {ml}")
    # 2-3. snippet-oriented queries
    await search_and_fetch(f"cheap flights {ocode} to {dcode}")
    await search_and_fetch(f"nonstop flights {ocode} {dcode} airlines")
    # 4. Wikipedia airport pages (destination first, origin if the destination table does not list the origin)
    for airport, partner in ((d, o), (o, d)):
        if airport is o and run.wiki_listed_origin:
            break
        results = await _search(run, f"{airport.name} airlines and destinations", WIKIPEDIA_HOST)
        if results:
            wurl = _first_allowlisted(results, run, wiki=True)
            if wurl:
                await _fetch_and_parse(run, wiki_candidate_urls(wurl), kind="wiki", partner_city=partner.city)
        if airport is d and run.wiki_listed_origin:
            break
    # 5-6. top carriers' own sites
    for code in _top_carriers(run):
        a = fd.get_airline(code)
        if a is not None and a.domains:
            await search_and_fetch(f"{o.city} {d.city}", a.domains[0])

    options, conf = _build_options(run, now)
    good = run.good_count()
    notes: list[str] = []
    if run.deadline_hit:
        notes.append("Research deadline reached.")
    if run.stats["robots_blocked"] or run.stats["breaker_skipped"] or run.stats["challenges"]:
        notes.append("Some sites were skipped (robots.txt or rate limiting).")
    result = FlightResearchResult(
        options=options,
        observations=[s.obs for s in run.seen],
        research=FlightResearch(
            searches_run=run.searches_run,
            pages_checked=run.pages_checked,
            observations=good,
            generated_at=now,
            note=" ".join(notes),
        ),
        route_facts=facts,
        missing=sorted(run.missing),
        option_confidence=conf,
        urls=list(run.urls),
        stats={**run.stats, "deadline_hit": int(run.deadline_hit)},
    )
    logger.info(
        "flight research done searches=%d pages=%d observations=%d options=%d deadline_hit=%s",
        run.searches_run, run.pages_checked, good, len(options), run.deadline_hit,
    )
    all_failed = run.searches_run > 0 and run.searches_ok == 0
    if cache is not None and settings.flight_research_cache_ttl > 0 and not run.deadline_hit and not all_failed:
        cache.put(FLIGHT_RESEARCH_CACHE, key, result)
    return result
