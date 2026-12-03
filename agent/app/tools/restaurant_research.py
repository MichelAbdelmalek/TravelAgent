"""Menu and review research for verified restaurants (A6.5b; user-approved). Network is a fixed pipeline; the two LLM
steps only read short extracted lines or numbered snippets and every quote is validated against the fetched text.

* menu: the restaurant's OWN site only (OSM `website` tag, else a name+city search with aggregators and review sites
  excluded), the homepage plus at most one same-host menu link, `PoliteFetcher` (robots fail-closed, breaker, spacing),
  https, text/html|text/plain, `DINING_MENU_MAX_BYTES`. PDF and image menus are skipped (link only);
* reviews: search-result snippets (never fetched) plus at most `DINING_REVIEW_MAX_PAGE_FETCHES` press/blog pages that are
  not commercial or aggregator hosts. Google Maps, TripAdvisor, Yelp, TheFork and similar are NEVER fetched (deep links
  only); no scraping, no bot-detection evasion. No rating, star, score or count is ever produced or stored.
* queries contain only the restaurant name and the city; diet tags stay local; logs carry counts and outcomes only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote_plus

from app.agents.base import _load_prompt
from app.config import Settings
from app.models.common import Link, LinkKind, Money
from app.models.sections import MenuDish, MenuMethod, RestaurantMenu, ReviewPoint
from app.orchestration.synthesizer import clean_llm_text
from app.services import cost_levels as cl
from app.services import place_match as pm
from app.services.link_policy import (
    OfficialDomains,
    classify,
    host_of,
    is_never_fetch,
    make_link,
    make_source,
    normalize_url,
)
from app.services.politeness import HostState
from app.tools import menu_parse as mp
from app.tools.entry_parse import normalise
from app.tools.flight_research import PoliteFetcher
from app.tools.place_verify import AGGREGATORS, _filter_site_results
from app.tools.visa_research import shared_visa_state
from app.tools.web import FetchPolicy, WebToolkit, extract_text, wrap_untrusted

logger = logging.getLogger(__name__)

MAX_SOURCES = 6
MAX_SNIPPETS = 4
SNIPPET_CHARS = 320
PAGE_WINDOW = 500
_INJECTION = re.compile(r"ignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above)|instruction|system\s+prompt|as\s+an\s+ai\b|</|<untrusted|assistant\s*:", re.I)
_RATING = re.compile(r"\d+(?:[.,]\d+)?\s*/\s*\d+|\b\d(?:[.,]\d)?\s*(?:stars?|out of)\b|[★⭐]|\brated\b|\brating\b|\bscore\b|\breviews?\s*\(\d", re.I)
SENTIMENT = re.compile(
    r"\b(great|excellent|amazing|wonderful|delicious|tasty|fantastic|lovely|friendly|cozy|cosy|fresh|best|good|nice|"
    r"bad|poor|slow|rude|overpriced|expensive|cheap|noisy|crowded|dirty|bland|disappointing|terrible|awful|mediocre)\b", re.I)


@dataclass(frozen=True)
class Target:
    rid: str
    name: str
    city: str
    country: str
    website: str | None = None  # from OSM; searched for when None


@dataclass
class ReviewSource:
    sid: str
    url: str
    title: str
    text: str  # snippet or page window: the text a quote must come from


@dataclass
class Research:
    rid: str
    site: str | None = None
    menu_url: str | None = None
    menu_text: str = ""
    lines: mp.MenuLines = field(default_factory=mp.MenuLines)
    fetched_at: datetime | None = None
    sources: list[ReviewSource] = field(default_factory=list)
    fetches: int = 0
    outcome: str = "none"


def review_links(name: str, city: str, official: OfficialDomains | None = None) -> list[Link]:
    """Deep links (never fetched) to read reviews. Built from name + city only."""
    n, c = pm.sanitize_name(name), pm.sanitize_name(city)
    if not n or not c:
        return []
    q = quote_plus(f"{n} {c}")
    specs = [
        ("Read reviews on Google Maps", f"https://www.google.com/maps/search/?api=1&query={q}"),
        ("Read reviews on TripAdvisor", f"https://www.tripadvisor.com/Search?q={q}"),
        ("Read reviews on Yelp", f"https://www.yelp.com/search?find_desc={quote_plus(n)}&find_loc={quote_plus(c)}"),
    ]
    out = [ln for label, url in specs if (ln := make_link(url, label, LinkKind.SEARCH, official)) is not None]
    return out[:3]


def rank_targets(targets: list[Target], diet_match: dict[str, bool], dist_rank: dict[str, float], limit: int) -> list[Target]:
    """Diet evidence first, then closest to the day stops (smaller rank value), then id: deterministic."""
    return sorted(targets, key=lambda t: (0 if diet_match.get(t.rid) else 1, dist_rank.get(t.rid, 1e9), t.rid))[: max(0, limit)]


# ----------------------------------------------------------------------------- network


class _Fetcher:
    def __init__(self, web: WebToolkit, settings: Settings, host: str, state: HostState) -> None:
        self.f = PoliteFetcher(web, FetchPolicy(mode="allowlist", extra_domains=frozenset({host})), state, timeout_s=10.0,
                               user_agent=settings.place_verify_user_agent)
        self.settings = settings

    async def get(self, url: str, left: float, max_bytes: int) -> tuple[str, str] | None:
        if left <= 1 or is_never_fetch(url):
            return None
        out = await self.f.fetch(url, left, content_types=frozenset({"text/html", "text/plain"}), max_bytes=max_bytes)
        if out.kind != "ok" or out.resp is None:
            return None
        return out.resp.body.decode("utf-8", errors="replace"), normalize_url(out.resp.url) or url


async def _menu(web: WebToolkit, settings: Settings, official: OfficialDomains, t: Target, r: Research, state: HostState, deadline: float) -> None:
    site = normalize_url(t.website) if t.website else None
    if site is None:
        found = await web.search_results(f'"{t.name}" {t.city}', max_results=6)
        site = _filter_site_results(found or [], t.name, official)
    if not site or not site.startswith("https://") or is_never_fetch(site, official) or classify(site, official).value == "COMMERCIAL":
        return
    host = host_of(site)
    if any(host == a or host.endswith("." + a) for a in AGGREGATORS):
        return
    r.site = site
    fx = _Fetcher(web, settings, host, state)
    home = await fx.get(site, deadline - time.monotonic(), settings.dining_menu_max_bytes)
    r.fetches += 1
    if home is None:
        return
    html, final = home
    texts = [await asyncio.to_thread(extract_text, html, final)]
    r.menu_url = final
    link = mp.find_menu_link(html, final)
    if link and r.fetches < 2:
        page = await fx.get(link, deadline - time.monotonic(), settings.dining_menu_max_bytes)
        r.fetches += 1
        if page is not None:
            texts.append(await asyncio.to_thread(extract_text, page[0], page[1]))
            r.menu_url = page[1]
    r.menu_text = "\n".join(t_ for t_ in texts if t_)[:200_000]
    r.lines = mp.menu_lines(r.menu_text)
    r.fetched_at = datetime.now(UTC).replace(microsecond=0)
    r.outcome = "menu"


def _name_tokens(name: str) -> list[str]:
    return [t for t in pm.fold(name).split() if t not in pm._STOP and t not in pm._GENERIC]


_TITLE_CUTS = (" - ", " | ", " – ", " — ", ": ", " · ")
_NOISE_WORDS = frozenset({
    "restaurant", "restaurants", "cafe", "bar", "bistro", "brasserie", "eatery", "diner", "review", "reviews", "menu",
    "tripadvisor", "photos",
})


def title_names_place(name: str, city: str, title: str) -> bool:
    """A11.7. True only when the lead of a result title (before the first separator) IS the venue's name, ignoring the
    city and noise words: "De Koffiehuis Amsterdam | Tripadvisor" yes, "Koffiehuis De Hoek - Amsterdam" no."""
    idx = [i for i in (title.find(sep) for sep in _TITLE_CUTS) if i >= 0]
    lead = title[: min(idx)] if idx else title
    city_tokens = set(pm.fold(city).split())

    def clean(text: str) -> str:
        toks = [t for t in pm.fold(text).split() if t not in city_tokens and t not in _NOISE_WORDS]
        return " ".join(toks)

    c = clean(name)
    return bool(c) and clean(lead) == c


def _window(text: str, name: str) -> str:
    tokens = _name_tokens(name)
    f = text
    if not tokens:
        return ""
    m = re.search(re.escape(tokens[0]), f, re.I)
    if not m:
        return ""
    lo = max(0, m.start() - PAGE_WINDOW // 2)
    return re.sub(r"\s+", " ", f[lo : lo + PAGE_WINDOW]).strip()


async def _reviews(web: WebToolkit, settings: Settings, official: OfficialDomains, t: Target, r: Research, state: HostState, deadline: float) -> None:
    if settings.dining_review_max_searches <= 0:
        return
    found = await web.search_results(f'"{t.name}" {t.city} review', max_results=8) or []
    pages: list[tuple[str, str]] = []
    for item in found:
        url = normalize_url(str(item.get("url", "")))
        if url is None:
            continue
        title = str(item.get("title", ""))[:200]
        snip = re.sub(r"\s+", " ", str(item.get("snippet", ""))).strip()[:SNIPPET_CHARS]
        if not title_names_place(t.name, t.city, title):  # A11.7: the venue itself, not one that shares some words
            continue
        if len(r.sources) < MAX_SNIPPETS and snip:
            r.sources.append(ReviewSource(f"S{len(r.sources) + 1}", url, title, snip))  # snippet only, any host, not fetched
        host = host_of(url)
        if (url.startswith("https://") and not is_never_fetch(url, official) and classify(url, official).value != "COMMERCIAL"
                and not any(host == a or host.endswith("." + a) for a in AGGREGATORS | official.commercial)
                and host != host_of(r.site or "") and len(pages) < settings.dining_review_max_page_fetches):
            pages.append((url, title))
    for url, title in pages:
        if len(r.sources) >= MAX_SOURCES or deadline - time.monotonic() <= 1:
            break
        fx = _Fetcher(web, settings, host_of(url), state)
        got = await fx.get(url, deadline - time.monotonic(), 600_000)
        r.fetches += 1
        if got is None:
            continue
        text = await asyncio.to_thread(extract_text, got[0], got[1])
        win = _window(text, t.name)
        if win:
            r.sources.append(ReviewSource(f"S{len(r.sources) + 1}", got[1], title, win))


async def gather(
    targets: list[Target], *, web: WebToolkit, settings: Settings, official: OfficialDomains, trace: Any = None,
    state: HostState | None = None,
) -> dict[str, Research]:
    """Network phase for the ranked targets: 2 restaurants at a time, per-restaurant and global deadlines. Never raises."""
    started = time.monotonic()
    global_deadline = started + settings.dining_deep_deadline_s
    st = state or shared_visa_state()
    out: dict[str, Research] = {}
    sem = asyncio.Semaphore(2)

    async def one(t: Target) -> None:
        r = Research(t.rid)
        out[t.rid] = r
        async with sem:
            deadline = min(global_deadline, time.monotonic() + settings.dining_deep_per_restaurant_s)
            if deadline - time.monotonic() <= 1:
                return
            try:
                await asyncio.wait_for(_menu(web, settings, official, t, r, st, deadline), max(1.0, deadline - time.monotonic()))
            except Exception as exc:  # noqa: BLE001 - one restaurant never fails the others
                logger.info("restaurant menu research failed reason=%s", type(exc).__name__)
            try:
                if deadline - time.monotonic() > 1:
                    await asyncio.wait_for(_reviews(web, settings, official, t, r, st, deadline), max(1.0, deadline - time.monotonic()))
            except Exception as exc:  # noqa: BLE001
                logger.info("restaurant review research failed reason=%s", type(exc).__name__)

    try:
        await asyncio.wait_for(asyncio.gather(*(one(t) for t in targets)), settings.dining_deep_deadline_s)
    except TimeoutError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.info("restaurant research failed reason=%s", type(exc).__name__)
    if trace is not None:
        for r in out.values():
            if r.menu_url:
                trace.add_url(r.menu_url, "Menu")
            for s in r.sources:
                trace.add_url(s.url, s.title or None)
    logger.info(
        "restaurant_research restaurants=%d menus=%d review_sources=%d fetches=%d ms=%d",
        len(out), sum(1 for r in out.values() if r.menu_url), sum(len(r.sources) for r in out.values()),
        sum(r.fetches for r in out.values()), int((time.monotonic() - started) * 1000),
    )
    return out


# ----------------------------------------------------------------------------- deterministic output


def price_level_for(menu_text_prices: list[tuple[Decimal, str]], country: str, usd_per_unit: dict[str, Decimal]) -> tuple[Any, Money | None, Money | None]:
    """(PriceLevel, min, max) from price tokens: min/max in the menu currency; the level uses the cost table of the
    country and an FX rate (USD per unit of the menu currency). UNKNOWN when there is no table or rate."""
    from app.models.sections import PriceLevel

    stats = mp.price_stats(menu_text_prices)
    if stats is None:
        return PriceLevel.UNKNOWN, None, None
    lo, hi = Money(amount=stats.low, currency=stats.currency), Money(amount=stats.high, currency=stats.currency)
    rate = Decimal(1) if stats.currency == "USD" else usd_per_unit.get(stats.currency)
    tiers = tuple(cl.lookup(country, t) for t in (cl.Tier.BUDGET, cl.Tier.MID, cl.Tier.HIGH))
    if rate is None or any(t is None for t in tiers):
        return PriceLevel.UNKNOWN, lo, hi
    return mp.price_level(stats.median * rate, None, tiers), lo, hi  # type: ignore[arg-type]


def deterministic_menu(r: Research, official: OfficialDomains | None = None) -> RestaurantMenu | None:
    """Menu block from keyword and price lines alone (no LLM). None when the page gave nothing usable."""
    if not r.menu_url or r.fetched_at is None:
        return None
    mentions = [ln[:200] for ln, _ in r.lines.diet_lines[:4]]
    toks = mp.price_tokens(r.menu_text)
    stats = mp.price_stats(toks)
    if not mentions and stats is None:
        return None
    src = make_source(r.menu_url, "Menu page", official)
    if src is None:
        return None
    src = src.model_copy(update={"accessed_at": r.fetched_at})
    return RestaurantMenu(
        source=src, dishes=[], mentions=mentions,
        price_min=Money(amount=stats.low, currency=stats.currency) if stats else None,
        price_max=Money(amount=stats.high, currency=stats.currency) if stats else None,
        method=MenuMethod.RULE,
    )


# ----------------------------------------------------------------------------- MENU_READ


def menu_schema(diets: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"dishes": {"type": "array", "maxItems": 4, "items": {
            "type": "object",
            "properties": {"name": {"type": "string", "maxLength": 60},
                           "fits": {"type": "array", "items": {"type": "string", "enum": diets or ["NONE"]}},
                           "quote": {"type": "string", "maxLength": 160}},
            "required": ["name", "fits", "quote"], "additionalProperties": False}}},
        "required": ["dishes"], "additionalProperties": False,
    }


def menu_prompt(r: Research, diets: list[str]) -> tuple[str, str] | None:
    text = r.lines.llm_text()
    if not text or not diets:
        return None
    system = _load_prompt("menu_read.md")
    user = f"<diets>{', '.join(diets)}</diets>\n" + wrap_untrusted(text, "restaurant menu page")
    return system, user


def validate_menu(raw: str | dict, fetched_text: str, diets: list[str]) -> list[MenuDish] | None:
    """Dishes whose quote is a verbatim (normalised) substring of the fetched text, whose name occurs inside the quote
    and whose diet fit is stated by a diet word inside the quote. Failing dishes are dropped. None when none remain."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return None
    items = data.get("dishes") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    haystack = normalise(fetched_text)
    allowed = {d.upper() for d in diets}
    out: list[MenuDish] = []
    seen: set[str] = set()
    for it in items[:8]:
        if not isinstance(it, dict):
            continue
        name, quote, fits = it.get("name"), it.get("quote"), it.get("fits")
        if not isinstance(name, str) or not isinstance(quote, str) or not isinstance(fits, list):
            continue
        name, quote = clean_llm_text(name, 60), quote.strip()
        if not name or not (3 <= len(quote) <= 160) or _INJECTION.search(quote) or _INJECTION.search(name):
            continue
        if normalise(quote) not in haystack or normalise(name) not in normalise(quote) or name.lower() in seen:
            continue
        fit_tags = [f for f in fits if isinstance(f, str) and f.upper() in allowed]
        in_quote = mp.diet_tags_in(quote)
        if not fit_tags or any(f.upper() not in in_quote for f in fit_tags):
            continue
        seen.add(name.lower())
        out.append(MenuDish(name=name, fits=[f.upper() for f in fit_tags], quote=quote))
        if len(out) == 4:
            break
    return out or None


# ----------------------------------------------------------------------------- REVIEW_SUMMARY


def review_schema(n_sources: int) -> dict[str, Any]:
    ids = [f"S{i}" for i in range(1, max(1, n_sources) + 1)]
    return {
        "type": "object",
        "properties": {"points": {"type": "array", "maxItems": 3, "items": {
            "type": "object",
            "properties": {"text": {"type": "string", "maxLength": 120}, "source": {"type": "string", "enum": ids},
                           "quote": {"type": "string", "maxLength": 160}},
            "required": ["text", "source", "quote"], "additionalProperties": False}}},
        "required": ["points"], "additionalProperties": False,
    }


def review_prompt(r: Research) -> tuple[str, str] | None:
    if not r.sources:
        return None
    system = _load_prompt("review_summary.md")
    parts = [f"[{s.sid}]\n" + wrap_untrusted(s.text[:SNIPPET_CHARS if len(s.text) <= SNIPPET_CHARS else PAGE_WINDOW], s.sid) for s in r.sources[:MAX_SOURCES]]
    return system, "\n".join(parts)


def validate_reviews(raw: str | dict, sources: list[ReviewSource], official: OfficialDomains | None = None) -> list[ReviewPoint]:
    """Points whose quote is verbatim in the cited source, whose sentiment words and numbers occur in the quote, with no
    rating wording at all. The server attaches the Source from its own record; URLs in model text are ignored."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    items = data.get("points") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    by_id = {s.sid: s for s in sources}
    out: list[ReviewPoint] = []
    for it in items[:6]:
        if not isinstance(it, dict):
            continue
        text, sid, quote = it.get("text"), it.get("source"), it.get("quote")
        if not isinstance(text, str) or not isinstance(quote, str) or sid not in by_id:
            continue
        text, quote = clean_llm_text(text, 120), quote.strip()
        if not text or not (8 <= len(quote) <= 160) or _INJECTION.search(text + " " + quote) or _RATING.search(text) or _RATING.search(quote):
            continue
        src = by_id[sid]
        if normalise(quote) not in normalise(src.text):
            continue
        qn = normalise(quote)
        if any(w.lower() not in qn for w in SENTIMENT.findall(text)):
            continue
        if any(n not in re.findall(r"\d+", quote) for n in re.findall(r"\d+", text)):
            continue
        s = make_source(src.url, src.title or "Source", official)
        if s is None:
            continue
        out.append(ReviewPoint(text=text, quote=quote, source=s))
        if len(out) == 3:
            break
    return out


_ = (date, normalize_url)
