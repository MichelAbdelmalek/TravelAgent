"""Free flight price research (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.5). A fixed pipeline, NOT LLM-driven.

* up to FLIGHT_RESEARCH_MAX_SEARCHES SearXNG queries built from city names, IATA codes and the month only;
* only official airline domains (airlines.yaml) are ever fetched (no Wikipedia, ever); OTA/metasearch
  numbers come from search snippets only;
* every fetch: breaker check, robots.txt (fail-closed), per-host spacing, `WebToolkit.fetch_raw`
  (SSRF guard + allowlist policy on every hop), challenge detection;
* deterministic extraction, outlier filter, at most 8 candidate options, prices always unverified.

Logs carry domains and counts only, never queries, page text or `context`.
"""

from __future__ import annotations

import asyncio
import dataclasses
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
from urllib.parse import quote

from pydantic import BaseModel, Field

from app.config import Settings
from app.models.common import Confidence, Link, LinkKind, Money
from app.models.sections import (
    AirportComparisonRow,
    DateEvidence,
    ExtractionMethod,
    FigureBasis,
    FlightLabel,
    FlightOption,
    FlightResearch,
    FxRate,
    ObservedTripKind,
    OfferKind,
    PriceBasis,
    PriceObservation,
    PriceScope,
    ResearchSkip,
    RouteFacts,
    RouteInfoItem,
    RouteInfoKind,
    RouteInfoOrigin,
    SkipReason,
    StopsBasis,
)
from app.services import cost_levels as cl
from app.services import flight_data as fd
from app.services.cache import FLIGHT_RESEARCH_CACHE, ResultCache, flight_research_key
from app.services.flight_figure import distance_floor_usd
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

MAX_OPTIONS = 8
STOP_AFTER_OBSERVATIONS = 6
MAX_OBS_PER_OPTION = 10
RESULTS_PER_QUERY = 15  # A16.ASK 3: read 15 results per query (same SearXNG request; server cap is 30)
MAX_SKIPPED = 8
LAYOVER_MIN = 120
CHALLENGE_STATUSES = frozenset({403, 429, 503})
CHALLENGE_MARKERS = (b"cf-chl", b"captcha", b"px-captcha", b"datadome")
CHALLENGE_SCAN_BYTES = 50_000
FETCH_MAX_BYTES = 2_000_000
MAX_CRAWL_DELAY_S = 10.0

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

# Carriers searched by their own domain when snippets name fewer than 2 (A16.2.1). Search targets only, never a
# fact and never an assumed routing; every entry needs a person's check (H-F2, pending).
SEARCH_ONLY_HOME: dict[str, str] = {"A3": "ATH"}

_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December"]
_SAFE_QUERY_RE = re.compile(r"[^\w\s.,'()&/-]", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_NONSTOP_RE = re.compile(r"non[\s-]?stop|\bdirect\b", re.I)
_NONSTOP_NEGATED_RE = re.compile(r"\bno\s+(?:direct|non[\s-]?stop)\b|\bnot\s+(?:direct|non[\s-]?stop)\b", re.I)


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
    alt_dest_iata: str | None = None  # A16.2.6: one further airport of the first stay city, compared from the same budget
    depart_date: dt.date | None = None  # date scan: a dated request; `month` stays the depart month
    return_date: dt.date | None = None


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
    route_info: list[RouteInfoItem] = Field(default_factory=list)
    airport_comparison: list[AirportComparisonRow] = Field(default_factory=list)


# ----------------------------------------------------------------------------- allowlist


def build_flight_allowlist() -> frozenset[str]:
    """Official airline domains from airlines.yaml, minus any OTA/metasearch domain. No Wikipedia."""
    domains: set[str] = set()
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


def date_label(d: dt.date) -> str:
    return f"{d.day} {_MONTHS[d.month - 1]} {d.year}"


def _name_re(name: str) -> re.Pattern[str]:
    flags = 0 if len(name) <= 4 else re.IGNORECASE  # short names (SAS, SWISS) are case-sensitive
    return re.compile(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", flags)


@lru_cache
def _airline_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    return tuple((code, _name_re(a.name)) for code, a in fd.load_airlines().items())


def carriers_named(text: str) -> list[str]:
    """Airline codes whose name appears in the text. A name that only occurs inside a longer matched name
    ("Transavia" inside "Transavia France") is not counted on its own."""
    text = text[:2000]
    spans: list[tuple[str, list[tuple[int, int]]]] = []
    for code, pat in _airline_patterns():
        found = [m.span() for m in pat.finditer(text)]
        if found:
            spans.append((code, found))
    out: list[str] = []
    for code, found in spans:
        inside_longer = all(
            any(o_code != code and os_ <= a and b <= oe and (oe - os_) > (b - a)
                for o_code, o_found in spans for os_, oe in o_found)
            for a, b in found
        )
        if not inside_longer:
            out.append(code)
    return out


def _city_re(city: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z])" + re.escape(city) + r"(?![A-Za-z])", re.IGNORECASE)


# ----------------------------------------------------------------------------- polite fetching


@dataclass
class FetchOutcome:
    kind: str  # ok | breaker_open | robots_disallow | deadline | challenge | http_error | error
    resp: SafeResponse | None = None
    status: int | None = None  # HTTP status for http_error and challenge (A15.T4); None otherwise
    detail: str | None = None  # A16: "crawl_delay" for a robots_disallow caused by a too-long Crawl-delay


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
        user_agent: str = FLIGHT_RESEARCH_USER_AGENT,
    ) -> None:
        self.web = web
        self.policy = policy
        self.state = state
        self.timeout_s = timeout_s
        self.user_agent = user_agent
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
                headers={"User-Agent": self.user_agent},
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

    async def fetch(
        self,
        url: str,
        time_left: float,
        *,
        content_types: frozenset[str] | None = None,
        max_bytes: int | None = None,
    ) -> FetchOutcome:
        """Defaults keep the flight-research behaviour; research callers may narrow the type or the size."""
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
                        return FetchOutcome("robots_disallow", detail="crawl_delay")
                    self.state.pacer.raise_interval(host, verdict.crawl_delay)
                if self.state.breaker.is_open(host):  # the robots request itself may have tripped it
                    return FetchOutcome("breaker_open")
                if self.state.pacer.wait_needed(host) > time_left:
                    return FetchOutcome("deadline")
                resp, challenged = await self._request(
                    url, content_types or frozenset({"text/html", "text/plain", "application/xhtml+xml"}),
                    max_bytes or FETCH_MAX_BYTES, min(self.timeout_s, max(1.0, time_left)),
                )
        except TimeoutError:
            return FetchOutcome("deadline")
        except BlockedURL:
            return FetchOutcome("breaker_open" if self.state.breaker.is_open(host) else "error")
        if challenged:
            return FetchOutcome("challenge", status=resp.status)
        if resp.status >= 400:
            return FetchOutcome("http_error", status=resp.status)
        return FetchOutcome("ok", resp)


# ----------------------------------------------------------------------------- run state


@dataclass
class _Seen:
    obs: PriceObservation
    carrier: str | None
    medium: bool = False
    from_origin: bool | None = None  # A11.5a: the title/snippet legs say "origin to destination" (True) or the other way (False)
    dest: str | None = None  # A16.T9: None = the main destination, else the further airport code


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
    today: dt.date = field(default_factory=lambda: dt.datetime.now(dt.UTC).date())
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
    nonstop_return: set[str] = field(default_factory=set)  # open-jaw: carriers seen nonstop on R -> O
    o_name: str | None = None
    d_name: str | None = None
    r_city: str | None = None
    r_name: str | None = None
    missing: set[str] = field(default_factory=set)
    stats: Counter[str] = field(default_factory=Counter)
    rates: dict[tuple[str, str], Decimal | None] = field(default_factory=dict)
    floor: dict[str, Decimal] = field(default_factory=dict)  # currency -> per-person round-trip distance floor x season
    fx_info: dict[tuple[str, str], FxRate] = field(default_factory=dict)  # A16.T5: rate, date and source of each pair
    skipped: list[ResearchSkip] = field(default_factory=list)  # A16.T10
    route_info: list[RouteInfoItem] = field(default_factory=list)  # A16.T7
    route_info_nonstop: set[str] = field(default_factory=set)  # carriers with a NONSTOP_STATED item
    search_failed: int = 0
    search_empty: int = 0
    alt: str | None = None  # A16.T9: the further airport being searched (observations tagged in _Seen.dest)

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
        return sum(1 for s in self.seen if not s.obs.outlier and s.dest is None)

    def dated_good_count(self) -> int:
        """A16.2.1: only DATED non-outlier observations stop the search; any-date teasers do not."""
        return sum(1 for s in self.seen if not s.obs.outlier and s.dest is None and s.obs.date_evidence == DateEvidence.DATED)

    def skip(self, domain: str, reason: SkipReason) -> None:
        if len(self.skipped) < MAX_SKIPPED and not any(x.domain == domain and x.reason == reason for x in self.skipped):
            self.skipped.append(ResearchSkip(domain=domain[:120], reason=reason))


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
            if r is not None:
                run.fx_info[key] = FxRate.model_validate(
                    {"from": a, "to": b, "rate": r.rate, "as_of": getattr(r, "as_of", None), "source": str(getattr(r, "source", "") or "FX service")}
                )
        except Exception:  # noqa: BLE001 - FX is best effort
            rate = None
    run.rates[key] = rate
    return rate


_DETAIL_FIELDS = ("stops", "duration_minutes", "depart_time", "arrive_time", "arrive_next_day", "bags", "travel_dates_text")


def _merge_into(existing: PriceObservation, new: PriceObservation) -> PriceObservation:
    """Title and snippet of one result give the same price twice (A16.2.1): keep one, take the stated trip kind and any
    stated fact the first copy lacks."""
    upd: dict[str, Any] = {}
    if existing.trip_kind == ObservedTripKind.UNKNOWN and new.trip_kind != ObservedTripKind.UNKNOWN:
        upd["trip_kind"] = new.trip_kind
    for f in _DETAIL_FIELDS:
        if getattr(existing, f) is None and getattr(new, f) is not None:
            upd[f] = getattr(new, f)
    if not existing.carriers and new.carriers:
        upd["carriers"] = new.carriers
    if not existing.via_iata and new.via_iata:
        upd["via_iata"] = new.via_iata
    if not existing.scope_stated and new.scope_stated:
        upd["scope_stated"], upd["scope"] = True, new.scope
    if new.names_other_month and not existing.names_other_month:
        upd["names_other_month"] = True
    return existing.model_copy(update=upd) if upd else existing


async def _add_observations(
    run: _Run,
    observations: list[PriceObservation],
    carrier: str | None,
    *,
    medium: bool,
    missing: list[str],
    evidence: DateEvidence = DateEvidence.DATED,
    from_origin: bool | None = None,
) -> None:
    run.missing.update(missing)
    for o in observations:
        same = [
            s for s in run.seen
            if s.dest == run.alt and s.obs.amount.amount == o.amount.amount and s.obs.amount.currency == o.amount.currency
            and s.obs.source.url == o.source.url
        ]
        dup = next((s for s in same if s.obs.trip_kind == o.trip_kind), None)
        if dup is None and same and (o.trip_kind == ObservedTripKind.UNKNOWN or any(s.obs.trip_kind == ObservedTripKind.UNKNOWN for s in same)):
            dup = same[0]  # same URL and amount: the unknown-kind copy merges into the stated one
        if dup is not None:
            dup.obs = _merge_into(dup.obs, o)
            continue
        o = o.model_copy(update={"date_evidence": evidence})
        target = run.req.target_currency.upper()
        converted: Money | None = None
        if o.amount.currency == target:
            converted = o.amount
        else:
            converted = convert_money(o.amount, target, await _rate(run, o.amount.currency, target))
        if converted is not None:
            o = o.model_copy(update={"amount_converted": converted})
            fx = run.fx_info.get((o.amount.currency, target))
            if fx is not None and o.amount.currency != target:
                o = o.model_copy(update={"fx": fx})
        run.seen.append(
            _Seen(o, carrier, medium and o.extraction in (ExtractionMethod.JSON_LD, ExtractionMethod.MICRODATA), from_origin, run.alt)
        )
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


def _mentions(low: str, iata: str, city: str) -> bool:
    return iata.lower() in low or city.lower() in low


def _text_mentions_route(text: str, run: _Run) -> bool:
    low = text.lower()
    o_ok = _mentions(low, run.req.origin_iata, run.o_city)
    if o_ok and _mentions(low, run.req.dest_iata, run.d_city):
        return True
    # open-jaw: a page about the return leg (return origin and origin) is on route too
    return bool(
        run.req.return_origin_iata and run.r_city and o_ok and _mentions(low, run.req.return_origin_iata, run.r_city)
    )


# A bare "a" is not a separator ("Berlin a Beirut"); it is accepted only inside "de X a Y" (see _leg).
_SEP = (
    r"\s*(?:\bto\b|\bnach\b|\bnaar\b|\bvers\b|\b\u00e0\b|\u0625\u0644\u0649|-|\u2013|\u2014|\u2192|->|>)\s*"
)
_STALE_RE = re.compile(r"next month|this week|this weekend|tomorrow|today only", re.I)


def _endpoint_re(city: str, iata: str, airport_short: str | None = None) -> str:
    """One endpoint: the airport short name, the city (plus up to 2 capitalised words, e.g. 'Berlin Brandenburg',
    optionally with '(XXX)') or the bare IATA code."""
    parts = []
    if airport_short:
        parts.append(re.escape(airport_short))
    parts.append(rf"{re.escape(city)}(?:\s+(?-i:[A-Z])[\w-]*){{0,2}}(?:\s*\([A-Za-z]{{3}}\))?")
    parts.append(rf"\b{re.escape(iata)}\b")
    return "(?:" + "|".join(parts) + ")"


def _leg(text: str, x: str, y: str) -> bool:
    """Does the text say 'X to Y' (any supported language or separator)? Both endpoints are required."""
    pats = (
        x + _SEP + y,
        rf"\bvon\s+{x}\s+nach\s+{y}",
        rf"\bfrom\s+{x}\s+to\s+{y}",
        rf"\bde\s+{x}\s+(?:a|\u00e0)\s+{y}",
        rf"\bvan\s+{x}\s+naar\s+{y}",
    )
    return any(re.search(p, text, re.I) for p in pats)


def _eps(run: _Run) -> tuple[str, str, str | None]:
    o = _endpoint_re(run.o_city, run.req.origin_iata, run.o_name)
    d = _endpoint_re(run.d_city, run.req.dest_iata, run.d_name)
    r = (
        _endpoint_re(run.r_city, run.req.return_origin_iata, run.r_name)
        if run.req.return_origin_iata and run.r_city
        else None
    )
    return o, d, r


def _directions(text: str, run: _Run) -> tuple[bool, bool]:
    """(forward, reverse): does the text say 'origin to destination' and/or 'destination to origin'?"""
    o, d, _ = _eps(run)
    return _leg(text, o, d), _leg(text, d, o)


def _direction_ok(text: str, run: _Run, trip_kind: ObservedTripKind) -> bool:
    """Reject a price whose title or snippet puts the destination before the origin ("X to Y" order), unless it is a
    round trip and both directions appear. Open-jaw (A8.2c): only O->D (outbound) and R->O (return) are accepted;
    D->O and O->R are rejected and the round-trip exception does not apply."""
    o, d, r = _eps(run)
    fwd, rev = _leg(text, o, d), _leg(text, d, o)
    if r is not None:
        wrong = _leg(text, o, r)
        if rev or wrong:
            run.stats["wrong_leg_skipped"] += 1
            return False
        return True
    if not rev:
        return True
    return fwd and trip_kind == ObservedTripKind.ROUND_TRIP


def _stale_phrase(text: str, run: _Run) -> bool:
    """'next month', 'this week' ... only describe the trip month when it is close enough."""
    if not _STALE_RE.search(text):
        return False
    y, m = (int(x) for x in run.req.month.split("-"))
    return (dt.date(y, m, 1) - run.today).days > run.settings.flight_stale_phrase_days


def _date_evidence(text: str, run: _Run) -> DateEvidence:
    """DATED only when the text names the travel month together with the year, or gives an explicit date inside the
    trip month. Anything else is an any-date teaser (ROUTE_MINIMUM)."""
    y, m = (int(x) for x in run.req.month.split("-"))
    full = _MONTHS[m - 1]
    names = rf"(?:{full}|{full[:3]}\.?)"
    day = r"(?:\d{1,2}(?:st|nd|rd|th)?)"
    pats = (
        rf"\b{names}\b[\s,.-]*(?:{day}[\s,.-]*)?(?:of\s+)?{y}\b",
        rf"\b{day}\s+(?:of\s+)?{names}\b[\s,.-]*{y}\b",
        rf"\b{y}-{m:02d}-\d{{2}}\b",
        rf"\b(?:0?{m}[/.-]\d{{1,2}}|\d{{1,2}}[/.-]0?{m})[/.-]{y}\b",
    )
    return DateEvidence.DATED if any(re.search(p, text, re.I) for p in pats) else DateEvidence.ROUTE_MINIMUM


def _page_evidence(text: str, run: _Run) -> DateEvidence | None:
    """None when the page is not about the route. Otherwise DATED (month and year or an explicit date) or
    ROUTE_MINIMUM. The bare word "from" no longer counts as date evidence."""
    if not _text_mentions_route(text, run):
        return None
    return _date_evidence(text, run)


def _page_supports(text: str, run: _Run) -> bool:
    return _page_evidence(text, run) is not None


async def _search(run: _Run, query: str, site: str | None = None) -> list[dict] | None:
    """One SearXNG query (caps, early stop and deadline enforced here). None when skipped or unavailable."""
    if run.stop or run.searches_run >= run.settings.flight_research_max_searches:
        return None
    if run.dated_good_count() >= STOP_AFTER_OBSERVATIONS:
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
            run.web.search_results(clean_query(query), site=site, max_results=RESULTS_PER_QUERY), timeout=left
        )
    except TimeoutError:
        run.deadline_hit = True
        run.stop = True
        return None
    if results is None:
        run.search_failed += 1
        return None
    run.searches_ok += 1
    if not results:
        run.search_empty += 1
    await _process_results(run, results)
    return results


async def _process_results(run: _Run, results: list[dict]) -> None:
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
        if _NONSTOP_RE.search(route_text) and not _NONSTOP_NEGATED_RE.search(route_text) and len(named) <= 2 and (named or host_carrier):
            # A8.2d: both endpoints of one leg must be in the same title+snippet (either order).
            # A9.10d: credit the carrier whose own domain it is, else the single named carrier; two named carriers on
            # an aggregator host credit nobody.
            credited = {host_carrier} if host_carrier else set(named) if len(named) == 1 else set()
            eo, ed, er = _eps(run)
            if _leg(route_text, eo, ed) or _leg(route_text, ed, eo):
                run.nonstop.update(credited)
            elif er is not None and (_leg(route_text, er, eo) or _leg(route_text, eo, er)):
                run.nonstop_return.update(credited)
        carrier = host_carrier or (named[0] if len(named) == 1 else None)
        if host_carrier:
            _route_info_from_snippet(run, route_text, src, host_carrier)
        if _stale_phrase(route_text, run):
            run.stats["stale_phrase_skipped"] += 1
            continue
        evidence = _date_evidence(route_text, run)
        eo, ed, er = _eps(run)
        fwd = _leg(route_text, eo, ed)
        other = _leg(route_text, ed, eo) or (er is not None and (_leg(route_text, er, eo) or _leg(route_text, er, ed)))
        from_origin = True if fwd else (False if other else None)
        for text in (snippet, title):
            res: ExtractionResult = extract_from_snippet(text, src, month=run.req.month, carriers_fn=_carrier_names)
            kept = [ob for ob in res.observations if _direction_ok(route_text, run, ob.trip_kind)]
            run.stats["reverse_direction_skipped"] += len(res.observations) - len(kept)
            await _add_observations(
                run, kept, carrier, medium=False, missing=res.missing, evidence=evidence, from_origin=from_origin
            )


def _carrier_names(window: str) -> list[str]:
    out: list[str] = []
    for c in carriers_named(window):
        a = fd.get_airline(c)
        if a is not None:
            out.append(a.name)
    return out


def _add_route_info(
    run: _Run, kind: RouteInfoKind, carrier: str, src: Any, origin_kind: RouteInfoOrigin,
    *, airport: str | None = None, via: str | None = None,
) -> None:
    if run.alt is not None or len(run.route_info) >= 12:
        return
    a = fd.get_airline(carrier)
    name = a.name if a else carrier
    if any(i.kind == kind and i.carrier == name and i.airport_iata == airport and i.via_iata == via and i.origin_kind == origin_kind
           for i in run.route_info):
        return
    run.route_info.append(
        RouteInfoItem(kind=kind, carrier=name, airport_iata=airport, via_iata=via, source=src,
                      accessed_at=dt.datetime.now(dt.UTC).replace(microsecond=0), origin_kind=origin_kind)
    )
    if kind is RouteInfoKind.NONSTOP_STATED:
        run.route_info_nonstop.add(carrier)


def _route_info_from_snippet(run: _Run, text: str, src: Any, carrier: str) -> None:
    """Snippet text on the airline's OWN domain only (A16.2.3). OTA snippets never become route info."""
    eo, ed, _ = _eps(run)
    fwd = _leg(text, eo, ed) or _leg(text, ed, eo)
    if fwd and _NONSTOP_RE.search(text) and not _NONSTOP_NEGATED_RE.search(text):
        _add_route_info(run, RouteInfoKind.NONSTOP_STATED, carrier, src, RouteInfoOrigin.SEARCH_SNIPPET, airport=run.req.dest_iata)
    elif _mentions(text.lower(), run.req.dest_iata, run.d_city):
        _add_route_info(run, RouteInfoKind.SERVES_AIRPORT, carrier, src, RouteInfoOrigin.SEARCH_SNIPPET, airport=run.req.dest_iata)


def _route_info_from_page(run: _Run, text: str, src: Any, carrier: str) -> None:
    """A fetched page of the airline itself (A16.2.3): nonstop wording next to both endpoints, or the destination named."""
    eo, ed, _ = _eps(run)
    capped = text[:60_000]
    for n, m in enumerate(_NONSTOP_RE.finditer(capped)):
        if n >= 20:
            break
        win = capped[max(0, m.start() - 150): m.end() + 150]
        if not _NONSTOP_NEGATED_RE.search(win) and (_leg(win, eo, ed) or _leg(win, ed, eo)):
            _add_route_info(run, RouteInfoKind.NONSTOP_STATED, carrier, src, RouteInfoOrigin.OFFICIAL_PAGE, airport=run.req.dest_iata)
            return
    if _mentions(capped.lower(), run.req.dest_iata, run.d_city):
        _add_route_info(run, RouteInfoKind.SERVES_AIRPORT, carrier, src, RouteInfoOrigin.OFFICIAL_PAGE, airport=run.req.dest_iata)


def _first_allowlisted(results: list[dict], run: _Run) -> str | None:
    allow = run.fetcher.policy.extra_domains
    for r in results:
        norm = make_source(str(r.get("url", "")), "")
        if norm is None:
            continue
        host = host_of(norm.url)
        if norm.url in run.fetched:
            continue
        if not any(host_matches(host, d) for d in allow):
            run.stats["not_allowlisted"] += 1  # counted only, never fetched (OTA, metasearch, other hosts)
            continue
        return norm.url
    return None


async def _fetch_and_parse(run: _Run, urls: list[str], *, kind: str, partner_city: str = "") -> bool:
    """Fetch the first candidate URL that robots permits. `kind`: 'airline'. True if a page was read."""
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
            run.skip(host_of(url), SkipReason.CRAWL_DELAY_TOO_LONG if out.detail == "crawl_delay" else SkipReason.ROBOTS_DISALLOW)
            continue  # robots verdicts cost no fetch; try the fallback URL
        run.fetches_started += 1
        if out.kind == "deadline":
            run.deadline_hit = True
            run.stop = True
            run.skip(host_of(url), SkipReason.DEADLINE)
            return False
        if out.kind == "breaker_open":
            run.stats["breaker_skipped"] += 1
            run.skip(host_of(url), SkipReason.BREAKER_OPEN)
            return False
        if out.kind == "challenge":
            run.stats["challenges"] += 1
            run.skip(host_of(url), SkipReason.CHALLENGE)
            return False
        if out.kind != "ok" or out.resp is None:
            run.stats["fetch_errors"] += 1
            run.skip(host_of(url), SkipReason.HTTP_ERROR)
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
            run.skip(host_of(url), SkipReason.TIMEOUT)
        return True
    return False


async def _parse_page(run: _Run, html: str, final_url: str, kind: str, partner_city: str) -> None:
    src = make_source(final_url, "Airline page")
    if src is None:
        return
    text = await asyncio.to_thread(html_to_text, html)
    carrier = _carrier_for_host(host_of(src.url))
    if carrier:
        _route_info_from_page(run, text, src, carrier)
    evidence = _page_evidence(text, run)
    if evidence is None:
        run.stats["page_off_route"] += 1
        return
    res: ExtractionResult = await asyncio.to_thread(
        lambda: extract_from_html(html, src, month=run.req.month, carriers_fn=_carrier_names)
    )
    await _add_observations(run, res.observations, carrier, medium=True, missing=res.missing, evidence=evidence)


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


@dataclass(frozen=True)
class _Stats:
    price: Money | None  # median of DATED observations
    low: Money | None
    high: Money | None  # 75th percentile of DATED observations
    max_seen: Money | None  # largest non-outlier DATED amount
    unknown_kind: bool
    route_min_only: bool  # no DATED observation; only any-date teasers
    route_p75: Money | None  # 75th percentile of the teasers (route_min_only only)
    used: tuple[_Seen, ...] = ()  # the observations behind the quantiles (A16.2.5)


def _comparable_items(items: list[_Seen]) -> list[_Seen]:
    """A16.2.5: amounts whose trip type is not stated stay out of the quantiles when any known-kind amount exists."""
    known = [s for s in items if s.obs.trip_kind != ObservedTripKind.UNKNOWN]
    return known or items


def _normalised(items: list[_Seen], req: ResearchRequest) -> tuple[list[Decimal], str | None, bool]:
    """Comparable round-trip-equivalent values in the most common currency of `items`."""
    items = _comparable_items(items)
    if not items:
        return [], None, False
    cur = Counter((s.obs.amount_converted or s.obs.amount).currency for s in items).most_common(1)[0][0]
    vals: list[Decimal] = []
    unknown = False
    for s in items:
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
    return vals, cur, unknown


def _price_stats(items: list[_Seen], req: ResearchRequest) -> _Stats:
    """Statistics from DATED non-outlier observations. With none, the any-date teasers (ROUTE_MINIMUM) only give a
    lowest figure and a p75 used for the budget floor; they never give a typical price or a maximum."""
    usable = [s for s in items if not s.obs.outlier]
    dated = [s for s in usable if s.obs.date_evidence == DateEvidence.DATED]
    teasers = [s for s in usable if s.obs.date_evidence == DateEvidence.ROUTE_MINIMUM]
    if dated:
        vals, cur, unknown = _normalised(dated, req)
        used = tuple(s for s in _comparable_items(dated) if (s.obs.amount_converted or s.obs.amount).currency == cur)
        if vals and cur:
            mx = Money(amount=_q2(max(vals)), currency=cur)
            if len(vals) == 1:
                return _Stats(Money(amount=_q2(vals[0]), currency=cur), None, None, mx, unknown, False, None, used)
            return _Stats(
                Money(amount=_q2(_quantile(vals, Decimal("0.5"))), currency=cur),
                Money(amount=_q2(min(vals)), currency=cur),
                Money(amount=_q2(_quantile(vals, Decimal("0.75"))), currency=cur),
                mx, unknown, False, None, used,
            )
    if teasers:
        vals, cur, unknown = _normalised(teasers, req)
        used = tuple(s for s in _comparable_items(teasers) if (s.obs.amount_converted or s.obs.amount).currency == cur)
        if vals and cur:
            return _Stats(
                None, Money(amount=_q2(min(vals)), currency=cur), None, None, unknown, True,
                Money(amount=_q2(_quantile(vals, Decimal("0.75"))), currency=cur), used,
            )
    return _Stats(None, None, None, None, False, False, None)


def _figure(run: _Run, st: _Stats) -> tuple[Money, FigureBasis] | None:
    """The one price every surface shows (A7.3f) and where it comes from (A8.2a). DATED evidence: its 75th percentile
    (or the single price), basis OBSERVED. Teasers only: max(teaser p75, distance estimate x season); basis FLOOR when
    the floor won, else OBSERVED. Research never produces QUOTED."""
    if st.route_min_only and st.route_p75 is not None:
        floor = run.floor.get(st.route_p75.currency)
        if floor is not None and floor >= st.route_p75.amount:
            return Money(amount=_q2(floor), currency=st.route_p75.currency), FigureBasis.FLOOR
        return Money(amount=_q2(st.route_p75.amount), currency=st.route_p75.currency), FigureBasis.OBSERVED
    fig = st.high if st.high is not None else st.price
    return (fig, FigureBasis.OBSERVED) if fig is not None else None


LOW_END_MIN_RATIO = Decimal("0.4")


LOW_END_CTX = "Used for the low end"


def _figure_low(
    run: _Run, items: list[_Seen], fig: tuple[Money, FigureBasis] | None
) -> tuple[Money | None, list[_Seen], Decimal]:
    """A10.8b / A12.5 (also returns the `_Seen` items behind the median and the season factor). Beside a FLOOR figure only: median of the non-outlier ROUND_TRIP teasers (per person, in the figure's
    currency) x the season factor, when that is below the figure. A teaser is an any-date price, so this is a low end
    for the lean plan and a range end, never a dated fare."""
    none: tuple[Money | None, list[_Seen], Decimal] = (None, [], Decimal(1))
    if fig is None or fig[1] is not FigureBasis.FLOOR:
        return none
    rt = [
        s for s in items
        if not s.obs.outlier and s.obs.date_evidence == DateEvidence.ROUTE_MINIMUM and s.obs.trip_kind == ObservedTripKind.ROUND_TRIP
        and (s.from_origin is True if run.req.return_origin_iata else s.from_origin is not False)  # A11.5a
    ]
    vals, cur, _unknown = _normalised(rt, run.req)
    if not vals or cur != fig[0].currency:
        return none
    factor = season_factor(run)
    low = _q2(_quantile(vals, Decimal("0.5")) * factor)
    if low < LOW_END_MIN_RATIO * fig[0].amount:  # A11.5a: too far below the figure to be the same trip
        return none
    if low >= fig[0].amount:
        return none
    used = [s for s in rt if (s.obs.amount_converted or s.obs.amount).currency == cur]
    return Money(amount=low, currency=cur), used, factor


def _comparable_value(s: _Seen, req: ResearchRequest) -> Decimal:
    """The per-person round-trip-equivalent amount of one observation (the same rule as `_normalised`)."""
    v = (s.obs.amount_converted or s.obs.amount).amount
    if s.obs.trip_kind == ObservedTripKind.ONE_WAY and req.round_trip:
        v *= 2
    elif s.obs.trip_kind == ObservedTripKind.ROUND_TRIP and not req.round_trip:
        v /= 2
    return _q2(v)


def guard_low_end(opt: FlightOption) -> FlightOption:
    """A12.5, fail closed: a low end whose teaser is not among the listed observations is dropped."""
    if opt.figure_low is not None and not any(o.context.startswith(LOW_END_CTX) for o in opt.price_observations):
        return opt.model_copy(update={"figure_low": None})
    return opt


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
    stops_basis: StopsBasis = StopsBasis.UNKNOWN,
    duration_estimated: bool = True,
    extra_note: str | None = None,
) -> tuple[FlightOption, Confidence]:
    st = _price_stats(items, run.req)
    price, low, high, unknown_kind = st.price, st.low, st.high, st.unknown_kind
    good = [s for s in items if not s.obs.outlier]
    basis = PriceBasis.ESTIMATED_RANGE if low is not None else PriceBasis.OBSERVED_UNVERIFIED
    missing: list[str] = []
    if price is None:
        missing.append("price")
    if st.route_min_only:
        missing.append("dated_price")
    if unknown_kind:
        missing.append("trip_kind_unknown")
    if stops == 1:
        missing += ["layover_unknown", "red_eye_unknown"]
    if stops is None:
        missing.append("stops_not_stated")
    if duration is None:
        missing.append("duration")
    domains = sorted({host_of(s.obs.source.url) for s in good})
    note = "Unverified."
    if domains:
        note = f"Unverified. {len(good)} price{'s' if len(good) != 1 else ''} seen on {', '.join(domains[:4])}, accessed {now:%Y-%m-%d} UTC."
    if extra_note:
        note = f"{extra_note} {note}"
    conf = Confidence.MEDIUM if good and all(s.medium for s in good) else Confidence.LOW
    airline = fd.get_airline(carrier)
    name = airline.name if airline else ""
    fig = _figure(run, st)
    figure_low, used, factor = _figure_low(run, items, fig)
    ordered: list[_Seen] = list(used) + [s for s in items if not any(s is u for u in used)]
    observations = []
    for s in ordered:
        obs = s.obs
        if figure_low is not None and any(s is u for u in used):
            n = len(used)
            ctx = (
                f"{LOW_END_CTX}: {_comparable_value(s, run.req)} {figure_low.currency} × season factor {factor.normalize()} = "
                f"{figure_low.amount} {figure_low.currency} (median of {n} round-trip teaser{'s' if n > 1 else ''}); not a dated fare."
            )
            if obs.context:
                ctx += f" · {obs.context}"
            obs = obs.model_copy(update={"context": ctx})
        observations.append(obs)
    if stops_basis is not StopsBasis.STATED:
        return_stops = None  # an assumed or unknown routing is never claimed for the return leg
    elif not run.req.return_origin_iata:
        return_stops = stops  # round trip: the same carrier and routing both ways
    elif carrier is not None and carrier in run.nonstop_return:
        return_stops = 0  # open-jaw with nonstop evidence on the return leg
    else:
        return_stops = None  # open-jaw: the return leg was not checked
    opt = FlightOption(
        id=f"R{idx}",
        kind=OfferKind.ROUTE_STRATEGY,
        price=price,
        price_scope=PriceScope.PER_PERSON,
        price_low=low,
        price_high=high,
        price_max_seen=st.max_seen,
        price_figure=fig[0] if fig else None,
        figure_basis=fig[1] if fig else None,
        figure_low=figure_low,
        label=FlightLabel.OTHER,
        return_stops=return_stops,
        price_basis=basis,
        total_duration_minutes=duration,
        duration_is_estimated=duration_estimated,
        stops=stops,
        stops_basis=stops_basis,
        price_median=price,
        observation_count=len(good),
        arrival_iata=run.req.dest_iata,
        departure_iata=run.req.origin_iata,
        carriers=[carrier] if carrier else [],
        via_iata=via,
        booking_links=_links(run, carrier, " nonstop" if stops == 0 else ""),
        notes=(note if not name else f"{name}. {note}")[:600],
        price_is_indicative=True,
        price_observations=observations[:MAX_OBS_PER_OPTION],
        missing=missing,
    )
    return guard_low_end(opt), conf


def _stated_facts(run: _Run, carrier: str | None, items: list[_Seen]) -> dict[str, Any]:
    """Stops, via and duration STATED in the option's own observations or route info. Aggregated only when every stated
    value agrees (A16.2.4); `varies` carries the readable range when they do not."""
    good = [s.obs for s in items if not s.obs.outlier]
    stops = {o.stops for o in good if o.stops is not None}
    if carrier is not None and carrier in run.route_info_nonstop:
        stops.add(0)
    vias = {tuple(o.via_iata) for o in good if o.stops == 1 and o.via_iata}
    durs = {o.duration_minutes for o in good if o.duration_minutes is not None}
    out: dict[str, Any] = {"stops": None, "via": [], "duration": None, "varies": None}
    if len(stops) == 1:
        out["stops"] = next(iter(stops))
        if out["stops"] == 1 and len(vias) == 1:
            out["via"] = list(next(iter(vias)))
    elif len(stops) > 1:
        out["varies"] = f"{min(stops)}-{max(stops)}"
    if len(durs) == 1:
        out["duration"] = next(iter(durs))
    return out


def _build_options(run: _Run, now: dt.datetime) -> tuple[list[FlightOption], dict[str, Confidence]]:
    facts = fd.route_facts(run.req.origin_iata, run.req.dest_iata)
    by_carrier: dict[str | None, list[_Seen]] = {}
    for s in run.seen:
        if s.dest is None:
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

    def add(carrier: str | None, items: list[_Seen], *, assumed_hub: str | None = None) -> None:
        st = _stated_facts(run, carrier, items)
        stops, via, dur, basis, est, extra = st["stops"], st["via"], st["duration"], StopsBasis.UNKNOWN, False, None
        if stops is not None:
            basis = StopsBasis.STATED
            if dur is None and stops == 0:
                dur, est = facts.nonstop_estimate_minutes, True  # estimate, labelled; never scored (fs-3)
        elif st["varies"]:
            extra = f"Stops vary between sources: {st['varies']}."
        elif assumed_hub is not None:
            d1, d2 = fd.distance_km(run.req.origin_iata, assumed_hub), fd.distance_km(assumed_hub, run.req.dest_iata)
            stops, via, basis, est = 1, [assumed_hub], StopsBasis.ASSUMED_HUB, True
            dur = (
                fd.nonstop_estimate_minutes(d1) + fd.nonstop_estimate_minutes(d2) + LAYOVER_MIN
                if d1 is not None and d2 is not None else None
            )
            extra = f"Typical routing via {assumed_hub} (assumed, not seen in a fare)."
        elif dur is not None:
            est = False
        if dur is not None and st["duration"] is not None and stops is not None:
            est = False
        opt, c = _build_option(
            run, len(options) + 1, now=now, carrier=carrier, items=items, stops=stops, via=via, duration=dur,
            stops_basis=basis, duration_estimated=est, extra_note=extra,
        )
        options.append(opt)
        conf[opt.id] = c

    for c in nonstop:
        add(c, by_carrier.get(c, []))
    for c in one_stop:
        add(c, by_carrier.get(c, []), assumed_hub=HUBS[c])
    if unattributed:
        add(None, unattributed)
    return options, conf


def _home_carriers(run: _Run, exclude: list[str]) -> list[str]:
    """Carriers whose home hub is in the origin or destination country (A16.2.1). Search targets only: they feed no
    option, no assumed routing and no fact."""
    o, d = fd.get_airport(run.req.origin_iata), fd.get_airport(run.req.dest_iata)
    countries = {a.country for a in (o, d) if a is not None}
    ends = {run.req.origin_iata, run.req.dest_iata}
    cands: list[tuple[bool, str]] = []
    for code, hub in {**HUBS, **SEARCH_ONLY_HOME}.items():
        a = fd.get_airline(code)
        h = fd.get_airport(hub)
        if code in exclude or a is None or not a.domains or h is None or h.country not in countries:
            continue
        cands.append((hub not in ends, code))
    return [c for _, c in sorted(cands)]


def _airport_row(run: _Run, iata: str, rank: int | None, items: list[_Seen]) -> AirportComparisonRow:
    good = [s for s in items if not s.obs.outlier]
    vals, cur, _unknown = _normalised(good, run.req)
    ap = fd.get_airport(iata)
    doms = sorted({bare_host(s.obs.source.url) for s in good})
    low = Money(amount=_q2(min(vals)), currency=cur) if vals and cur else None
    med = Money(amount=_q2(_quantile(vals, Decimal("0.5"))), currency=cur) if vals and cur else None
    return AirportComparisonRow(
        iata=iata, name=ap.name if ap else None, rank_in_list=rank, low=low, median=med,
        observation_count=len(vals), nonstop_stated=any(s.obs.stops == 0 for s in good), source_domains=doms[:6],
    )


def bare_host(url: str) -> str:
    h = host_of(url)
    return h[4:] if h.startswith("www.") else h


def season_factor(run: _Run) -> Decimal:
    """LEAN_PEAK_FACTOR when the travel month is a peak month for the destination country, else 1."""
    d = fd.get_airport(run.req.dest_iata)
    rates = cl.lookup(d.country, cl.Tier.MID) if d is not None else None
    month = int(run.req.month.split("-")[1])
    if rates is not None and month in rates.peak_months:
        return Decimal(str(run.settings.lean_peak_factor))
    return Decimal(1)


async def _compute_floor(run: _Run) -> None:
    """Per-person round-trip distance estimate x season, in each currency the observations use (A7.3d)."""
    dist = fd.route_facts(run.req.origin_iata, run.req.dest_iata).distance_km
    if not dist:
        return
    usd = distance_floor_usd(dist, run.req.cabin) * season_factor(run)
    currencies = {(s.obs.amount_converted or s.obs.amount).currency for s in run.seen}
    for cur in currencies:
        rate = Decimal(1) if cur == "USD" else await _rate(run, "USD", cur)
        if rate is not None:
            run.floor[cur] = _q2(usd * rate)


_SKIP_TEXT = {
    SkipReason.ROBOTS_DISALLOW: "robots.txt does not allow automated reading.",
    SkipReason.CRAWL_DELAY_TOO_LONG: "robots.txt asks for a crawl delay that is too long.",
    SkipReason.BREAKER_OPEN: "paused after earlier rate limiting or a human check.",
    SkipReason.CHALLENGE: "asked for a human check (not bypassed).",
    SkipReason.HTTP_ERROR: "the page could not be read.",
    SkipReason.TIMEOUT: "reading the page took too long.",
    SkipReason.DEADLINE: "the research time limit was reached.",
    SkipReason.NOT_ALLOWLISTED: "not an airline site we read.",
}


def _skip_note(x: ResearchSkip) -> str:
    if x.reason is SkipReason.SEARCH_UNAVAILABLE:
        return "Flight search service unavailable."
    if x.reason is SkipReason.NO_RESULTS:
        return "The search returned no results for this route."
    if x.domain == "research":
        return "Research deadline reached."
    return f"{x.domain}: {_SKIP_TEXT.get(x.reason, 'skipped.')}"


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

    alt_ap = fd.get_airport(req.alt_dest_iata) if req.alt_dest_iata and req.alt_dest_iata.upper() != req.dest_iata.upper() else None
    key = flight_research_key(
        req.origin_iata, req.dest_iata + (f"+{alt_ap.iata}" if alt_ap else ""), req.return_origin_iata,
        req.month if req.depart_date is None else f"{req.month}:{req.depart_date}:{req.return_date}", req.cabin,
        version="fs-3",
    )
    if cache is not None and settings.flight_research_cache_ttl > 0:
        cache.register(FLIGHT_RESEARCH_CACHE, settings.flight_research_cache_ttl)
        hit = cache.get(FLIGHT_RESEARCH_CACHE, key)
        if isinstance(hit, FlightResearchResult):
            if trace is not None:
                for u in hit.urls:
                    trace.add_url(u)
            return hit.model_copy(update={"cached": True, "research": hit.research.model_copy(update={"cached": True})})

    state = host_state or shared_host_state(settings.flight_research_breaker_ttl_s, settings.flight_research_host_spacing_s)
    fetcher = PoliteFetcher(
        web, flight_fetch_policy(), state,
        timeout_s=settings.flight_research_fetch_timeout_s, robots_ttl_s=settings.flight_research_robots_ttl_s,
    )
    run = _Run(
        req=req, web=web, settings=settings, fetcher=fetcher, clock=clock,
        deadline=clock() + settings.flight_research_deadline_s, trace=trace, fx=fx,
        o_city=o.city, d_city=d.city,
        o_name=fd.airport_short_name(req.origin_iata), d_name=fd.airport_short_name(req.dest_iata),
    )
    if req.return_origin_iata:
        ra = fd.get_airport(req.return_origin_iata)
        if ra is not None:
            run.r_city, run.r_name = ra.city, fd.airport_short_name(req.return_origin_iata)
    ml = date_label(req.depart_date) if req.depart_date else month_label(req.month)
    ocode, dcode = req.origin_iata.upper(), req.dest_iata.upper()

    async def search_and_fetch(query: str, site: str | None = None) -> list[dict] | None:
        results = await _search(run, query, site)
        if results is None:
            return None
        url = _first_allowlisted(results, run)
        if url is not None and not run.stop:
            await _fetch_and_parse(run, [url], kind="airline")
        return results

    # 1. route-and-month query (and the return leg for open-jaw)
    await search_and_fetch(f"{o.city} to {d.city} flights {ml}")
    if req.return_origin_iata:
        r = fd.get_airport(req.return_origin_iata)
        if r is not None:
            await search_and_fetch(f"{r.city} to {o.city} flights {ml}")
    # 2-3. snippet-oriented queries (A16: query 2 asks for stops and duration; "cheap flights" repeated the OTA teasers)
    await search_and_fetch(f"{o.city} to {d.city} one way round trip flight stops duration")
    await search_and_fetch(f"nonstop flights {ocode} {dcode} airlines")
    # 4-5. carriers' own sites: named in snippets, else home carriers of the two countries (search targets only)
    targets = _top_carriers(run)
    if len(targets) < 2:
        targets += _home_carriers(run, targets)[: 2 - len(targets)]
    for code in targets:
        a = fd.get_airline(code)
        if a is not None and a.domains:
            await search_and_fetch(f"{o.city} {d.city}", a.domains[0])
    # 6. one further airport of the first stay city (same search budget and deadline)
    if alt_ap is not None and not run.stop:
        main = (run.req, run.d_city, run.d_name, run.carriers_seen, run.nonstop)
        run.req, run.d_city, run.d_name = dataclasses.replace(req, dest_iata=alt_ap.iata), alt_ap.city, fd.airport_short_name(alt_ap.iata)
        run.carriers_seen, run.nonstop, run.alt = Counter(), set(), alt_ap.iata
        try:
            await search_and_fetch(f"{o.city} to {alt_ap.city} flights {ml}")
        finally:
            run.req, run.d_city, run.d_name, run.carriers_seen, run.nonstop = main
            run.alt = None

    await _compute_floor(run)
    options, conf = _build_options(run, now)
    comparison: list[AirportComparisonRow] = []
    if alt_ap is not None:
        comparison.append(_airport_row(run, d.iata, None, [s for s in run.seen if s.dest is None]))  # rank: set by the caller
        comparison.append(_airport_row(run, alt_ap.iata, None, [s for s in run.seen if s.dest == alt_ap.iata]))
    good = run.good_count()
    all_failed = run.searches_run > 0 and run.searches_ok == 0
    if all_failed:
        run.skip("search", SkipReason.SEARCH_UNAVAILABLE)
    elif run.searches_ok > 0 and not run.urls:
        run.skip("search", SkipReason.NO_RESULTS)
    if run.deadline_hit:
        run.skip("research", SkipReason.DEADLINE)
    notes: list[str] = [_skip_note(x) for x in run.skipped]
    result = FlightResearchResult(
        options=options,
        observations=[s.obs for s in run.seen if s.dest is None],
        research=FlightResearch(
            searches_run=run.searches_run,
            pages_checked=run.pages_checked,
            observations=good,
            generated_at=now,
            note=" ".join(notes),
            skipped=list(run.skipped),
            cached=False,
            degraded=bool(run.skipped),
        ),
        route_facts=facts.model_copy(update={"nonstop_carriers": sorted(run.route_info_nonstop)}),
        missing=sorted(run.missing),
        option_confidence=conf,
        urls=list(run.urls),
        stats={**run.stats, "deadline_hit": int(run.deadline_hit)},
        route_info=list(run.route_info),
        airport_comparison=comparison,
    )
    reasons = Counter(x.reason.value for x in run.skipped)
    logger.info(
        "flight research done searches=%d pages=%d observations=%d options=%d deadline_hit=%s skipped=%s cached=%s",
        run.searches_run, run.pages_checked, good, len(options), run.deadline_hit,
        dict(sorted(reasons.items())) or "none", False,
    )
    if cache is not None and settings.flight_research_cache_ttl > 0 and not run.deadline_hit and not all_failed:
        cache.put(FLIGHT_RESEARCH_CACHE, key, result)
    return result
