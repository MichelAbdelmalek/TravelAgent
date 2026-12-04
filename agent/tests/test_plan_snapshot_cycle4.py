"""A10 snapshot (T13): the whole hybrid pipeline for the two cycle-4 review briefs.

Variant A is Cairo to Amsterdam (B1, 12 to 19 April 2027), variant B is Beirut to Berlin and Munich (B2, 14 to 22 June
2027) with the interests "museums, history, beer gardens" and a vegetarian diet. Built like the cycle-3 snapshot: the OSM
hosts and the official page come from a hand-written router in place of the network (`WebToolkit.fetch_raw`), SearXNG is a
`httpx.MockTransport` that honours `site:`, the LLM is a scripted stub, the pacers and the breaker use a fake clock.
Fixtures are hand-written paraphrases, never copied pages.

Deviations from the plan text: flight research is stubbed (the FLOOR figure and its low end have their own unit tests in
test_flight_research_a8.py and test_budget_a9.py); the LLM itinerary of variant A is invalid in every chunk (one INVALID
outcome), because the itinerary is chunked.
"""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal

import httpx
import pytest

from app.config import PipelineMode
from app.jobs.store import JobStore
from app.llm.client import ChatResult, TokenUsage
from app.models.common import Money
from app.models.request import PlanRequest
from app.models.sections import (
    EntryResearchOutcome,
    FigureBasis,
    FlightLabel,
    FlightOption,
    ItemKind,
    PriceScope,
    Requirement,
    VerifyStatus,
)
from app.orchestration import enrich, hybrid
from app.orchestration.orchestrator import Services
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.tools import entry_research as er
from app.tools import place_verify as pv
from app.tools.web import WebToolkit

from .conftest import load_example, orchestrator_class
from .test_flights_agent_hybrid import patch_research, research_result
from .test_plan_snapshot_cycle2 import assert_pct_semantics, walk_strings
from .test_plan_snapshot_cycle3 import NOMINATIM, OsmRouter, ScriptedLLM, _box, nhit
from .test_plan_snapshot_cycle3 import request as request_b2
from .visa_v8_helpers import kb_without

OFFICIAL = load_official_domains()
PORTAL_HOST = "www.netherlandsworldwide.nl"
PORTAL_URL = f"https://{PORTAL_HOST}/visa-the-netherlands/schengen-visa/apply-egypt"
PORTAL_HTML = """<html><body><main>
<h1>Applying for a Schengen visa in Egypt</h1>
<p>Egyptian nationals need a visa for a short stay of up to 90 days within any 180-day period.</p>
<p>If you live in Egypt, you apply at the VFS Global application centre in Cairo and book the appointment online.</p>
<p><a href="https://consular.mfaservices.nl/schengen-visa/short-stay">Fill out the Schengen visa application form online</a></p>
</main></body></html>"""

A_LOG_NAMES = ["Egypt", "Cairo", "Keukenhof", "Haarlem", "Noordwijk", "Amsterdam"]
B_LOG_NAMES = ["Kopps", "Biergarten Vegetarier", "Pergamon", "Marienplatz", "Berlin", "Munich", "Beirut"]

AMSTERDAM = _box(52.3676, 4.9041, 52.28, 52.43, 4.73, 5.07)
NOMINATIM_A = {
    "Amsterdam": AMSTERDAM,
    "Haarlem": _box(52.3874, 4.6462, 52.33, 52.42, 4.55, 4.72),
    "Noordwijk": _box(52.2396, 4.4455, 52.22, 52.26, 4.40, 4.48),
    "Keukenhof": [{**_box(52.2697, 4.5462, 52.26, 52.28, 4.53, 4.56)[0], "osm_type": "way", "osm_id": 555}],
}
NOMINATIM_B = {
    **NOMINATIM,
    "Kopps": [nhit("Kopps", 52.5300, 13.4000, "amenity", "restaurant", 601, extra={"diet:vegan": "only"})],
    "Pergamonmuseum": [{**_box(52.5212, 13.3969, 52.520, 52.522, 13.395, 13.399)[0], "osm_type": "way", "osm_id": 602}],
}

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # every cycle snapshot runs on classic and graph (A13.P1.5)


class Router4(OsmRouter):
    """OsmRouter with its own Nominatim table, Overpass 502 on every request, and the official page host."""

    def __init__(self, nominatim, serve_portal=False):
        super().__init__(overpass_always_502=True)
        self.nominatim, self.serve_portal = nominatim, serve_portal
        self.page_fetches = 0
        self.nominatim_queries: list[str] = []

    async def fetch(self, orig, tk, url, policy, **kw):
        from urllib.parse import parse_qs, urlsplit

        u = urlsplit(url)
        if u.hostname == "nominatim.openstreetmap.org":
            q = parse_qs(u.query)["q"][0]
            self.nominatim_queries.append(q)
            return SafeResponse(200, url, "application/json", json.dumps(self.nominatim.get(q.split(",")[0], [])).encode(), {})
        if u.hostname == PORTAL_HOST:
            if u.path == "/robots.txt":
                return SafeResponse(200, url, "text/plain", b"User-agent: *\nAllow: /\n", {})
            self.page_fetches += 1
            return SafeResponse(200, url, "text/html", PORTAL_HTML.encode(), {})
        return await super().fetch(orig, tk, url, policy, **kw)


def searx_4(request: httpx.Request) -> httpx.Response:
    """SearXNG: honours `site:` (the portal page only for site:netherlandsworldwide.nl) and answers the vegetarian queries."""
    if request.url.path.endswith("/latest"):
        return httpx.Response(200, json={"date": "2026-12-01", "rates": {request.url.params["to"]: 1.1}})
    if request.url.path != "/search":
        return httpx.Response(404)
    q = request.url.params["q"]
    if "site:netherlandsworldwide.nl" in q:
        return httpx.Response(200, json={"results": [
            {"url": PORTAL_URL, "title": "Apply for a Schengen visa in Egypt", "content": "x"}]})
    if "site:" in q:
        return httpx.Response(200, json={"results": []})
    if q == "vegetarian restaurant Berlin":
        return httpx.Response(200, json={"results": [
            {"url": "https://kopps-berlin.example/", "title": "Kopps | Vegan Restaurant Berlin", "content": "vegan fine dining"},
            {"url": "https://www.tripadvisor.com/Restaurants-g187323", "title": "THE 10 BEST Vegetarian Restaurants in Berlin", "content": "x"},
        ]})
    return httpx.Response(200, json={"results": []})


class LLM4(ScriptedLLM):
    def __init__(self, variant: str) -> None:
        super().__init__(hotels_named=False)
        self.variant = variant

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        user = messages[-1]["content"]
        if self.variant == "A":
            if "Write days" in user:  # invalid in every chunk: one INVALID outcome for the step
                self.calls.append(user[:100])
                return ChatResult(content="this is not json", usage=TokenUsage(input_tokens=500, output_tokens=20))
            if "<visa_facts>" in user:  # valid JSON, but the number is not in the facts: rejected, not invalid
                self.calls.append(user[:100])
                text = json.dumps({"summary": "Your document pack holds 77 items; start with the passport and the fee.", "priority_ids": []})
                return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=40))
            if "food ideas" in user:
                self.calls.append(user[:100])
                text = json.dumps({"diet_summary": "Plenty of choice.", "ideas": [
                    {"city": "Amsterdam", "title": "Cafe Het Gruene Huis", "cuisine": "Dutch", "area": "Jordaan", "dishes": ["stew"], "note": "Cosy."}],
                    "tips": ["Book ahead."]})
                return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=60))
            if "where-to-stay" in user:
                self.calls.append(user[:100])
                text = json.dumps({"cities": [{"stay": 1, "city": "Amsterdam",
                    "areas": [{"name": "Jordaan", "why": "Central.", "good_for": "sights"}, {"name": "De Pijp", "why": "Lively.", "good_for": "cafes"}],
                    "hotels": []}]})
                return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=60))
        else:
            if "Write days" in user:
                self.calls.append(user[:100])
                days = [int(x) for x in re.findall(r"\d+", user.rsplit("Write days", 1)[-1])]
                entries = []
                for n in days:
                    items = [{"time": t, "title": f"Visit stop {n} {k}", "place": f"Stop {n} {k}", "note": "A short visit."}
                             for k, t in enumerate(("MORNING", "AFTERNOON", "EVENING"), start=1)]
                    entries.append({"day": n, "theme": "Sights", "items": items})
                return ChatResult(content=json.dumps({"days": entries, "transport_tips": ["Use the S-Bahn."]}),
                                  usage=TokenUsage(input_tokens=500, output_tokens=60))
            if "food ideas" in user:
                self.calls.append(user[:100])
                text = json.dumps({"diet_summary": "Vegetarian food is easy to find.", "ideas": [
                    {"city": "Berlin", "title": "Biergarten Vegetarier", "cuisine": "German", "area": "Mitte", "dishes": ["salad"], "note": "Cosy."}],
                    "tips": ["Book ahead."]})
                return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=60))
        return await super().chat(model, messages, tools, response_format, temperature, max_tokens, tool_choice)


def request_b1() -> PlanRequest:
    d = load_example("plan-request.json")
    d["residence"] = {"country": "EG", "status": "CITIZEN", "permit_type": None, "permit_expiry": None}
    d["origin"] = {"city": "Cairo", "airport_iata": "CAI"}
    d["destination"] = {"country": "NL", "cities": ["Amsterdam"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-04-12", "end_date": "2027-04-19"}
    d["budget"] = {"amount": 1500, "currency": "USD", "scope": "TOTAL", "covers": ["FLIGHTS", "ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]}
    d["dietary"] = {"tags": [], "allergies": [], "notes": ""}
    d["travelers"] = [d["travelers"][0] | {"age_at_departure": 35, "prior_visas": [], "nationalities": ["EG"]}]
    d["preferences"]["interests"] = ["tulip fields, Keukenhof, flower markets"]
    d["preferences"]["travel_styles"] = ["CULTURE"]
    d["preferences"]["accommodation"] = {"min_stars": None, "max_stars": None, "types": ["HOTEL"], "rooms": 1, "must_have": []}
    d["preferences"]["flights"]["preferred_airlines"] = []
    return PlanRequest.model_validate(d)


def request_b2_interests() -> PlanRequest:
    d = request_b2().model_dump(mode="json")
    d["preferences"]["interests"] = ["museums, history, beer gardens"]
    d["preferences"]["travel_styles"] = ["CULTURE"]
    return PlanRequest.model_validate(d)


@pytest.fixture
def osm4(monkeypatch):
    clock = {"t": 1000.0}

    def now():
        return clock["t"]

    async def sleep(s):
        clock["t"] += s

    state = pv.OsmState(CircuitBreaker(pv.BREAKER_TTL_S, clock=now), HostPacer(1.0, now, sleep), HostPacer(2.0, now, sleep))
    monkeypatch.setattr(pv, "_SHARED", state)
    monkeypatch.setattr(enrich, "_PLACE_CACHE", ResultCache({}))
    visa_state = HostState(CircuitBreaker(), HostPacer(0.0))
    monkeypatch.setattr(er, "shared_visa_state", lambda: visa_state)
    monkeypatch.setattr(hybrid, "research_entries", er.research_entries)  # the real entry research (conftest stubs it)
    holder: dict = {}
    orig = WebToolkit.fetch_raw
    orig_search = WebToolkit.search_results

    async def fetch_raw(self, url, policy, **kw):
        return await holder["router"].fetch(orig, self, url, policy, **kw)

    async def search_results(self, query, **kw):
        if query.startswith('"'):  # a place's own website lookup: nothing found
            return []
        return await orig_search(self, query, **kw)

    monkeypatch.setattr(WebToolkit, "fetch_raw", fetch_raw)
    monkeypatch.setattr(WebToolkit, "search_results", search_results)
    return holder, state


@pytest.fixture
def flights_a(monkeypatch):
    opt = FlightOption(
        id="R1", carriers=["MS"], stops=0, return_stops=None, price_scope=PriceScope.PER_PERSON,
        price_figure=Money(amount=Decimal("680.41"), currency="USD"), figure_basis=FigureBasis.FLOOR,
        figure_low=Money(amount=Decimal("341.55"), currency="USD"), label=FlightLabel.OTHER,
    )
    patch_research(monkeypatch, research_result([opt], observations=1))


@pytest.fixture
def flights_b(monkeypatch):
    opt = FlightOption(id="R1", carriers=["ME"], stops=0, return_stops=None, price_scope=PriceScope.PER_PERSON,
                       price_figure=Money(amount=Decimal("559.94"), currency="USD"), figure_basis=FigureBasis.FLOOR, label=FlightLabel.OTHER)
    patch_research(monkeypatch, research_result([opt], observations=1))


async def run4(settings, osm, req, router, variant, *, cache=None, monkeypatch=None, searx=None, llm_cls=None):
    holder, _state = osm
    holder["router"] = router
    s = settings.model_copy(update={
        "deterministic_stage_timeout_s": 20.0, "pipeline_mode": PipelineMode.HYBRID, "nearby_candidates_enabled": True,
        "veg_osm_enabled": True, "veg_web_enabled": True, "seasonal_highlights_enabled": True, "visa_channel_fetch_enabled": True,
        "nearby_deadline_s": 20.0, "hotels_named": False,
    })
    llm = (llm_cls or LLM4)(variant)
    http = httpx.AsyncClient(transport=httpx.MockTransport(searx or searx_4))
    store = JobStore(3600, 10_000)
    cache = cache or ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60})
    svc = Services(settings=s, store=store, llm=llm, http=http, official=OFFICIAL,  # type: ignore[arg-type]
                   cache=cache, fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, s))
    job = store.create(req)
    try:
        await orchestrator_class()(svc).run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    return job.result, llm, cache


def app_log_text(caplog) -> str:
    """Our own log lines only: the httpx client logger (production sets it to WARNING) prints request URLs."""
    return "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app."))


def all_items(r):
    return [(d, i) for d in r.itinerary.days for i in d.items]


# ----------------------------------------------------------------------------- variant A: Cairo to Amsterdam
async def test_cycle4_variant_a_cairo_to_amsterdam(settings, osm4, flights_a, monkeypatch, caplog):
    monkeypatch.setattr(hybrid, "get_kb", lambda: kb_without("centre.eg.nl", "req.eg.schengen"))  # exercise the research and the channel lookup
    router = Router4(NOMINATIM_A)
    with caplog.at_level(logging.INFO):
        r, _llm, cache = await run4(settings, osm4, request_b1(), router, "A")
    warns = {w.code: w.message for w in r.overview.warnings}
    v = r.visa
    # visa: entry rule researched on the official page (portal first), channel named on it, never confirmed
    assert v.entry_research and v.entry_research[0].outcome is EntryResearchOutcome.FOUND_OFFICIAL
    assert v.per_traveler[0].requirement is Requirement.VISA_REQUIRED
    app = v.application
    assert app.channel_origin is not None and app.channel_origin.value == "OFFICIAL_PAGE" and app.channel.value == "VFS_GLOBAL"
    assert app.channel_confirmed is False and app.channel_quote and "VFS Global application centre" in PORTAL_HTML
    assert "VFS Global application centre" in app.channel_quote
    assert app.application_form_link is not None and app.application_form_link.domain == "consular.mfaservices.nl"
    blob = " ".join(f"{s.title} {s.detail or ''} {s.link.url if s.link else ''}" for s in v.steps).lower()
    assert "tlscontact" not in blob and "blsinternational" not in blob
    assert router.page_fetches == 1  # one fetch of the portal page for the whole job
    # itinerary: a day per date, full days with two or more items, the festival window, a day trip, the base hint
    days = r.itinerary.days
    assert len(days) == 8 and [d.day_number for d in days] == list(range(1, 9))
    assert len(days[0].items) >= 1 and all(len(d.items) >= 2 or (len(d.items) == 1 and d.items[0].day_trip) for d in days[1:7])  # A11.3b
    events = [(d, i) for d, i in all_items(r) if i.item_kind is ItemKind.EVENT]
    assert len(events) == 1
    ev_day, ev = events[0]
    assert "2027-04-14" <= ev_day.date.isoformat() <= "2027-04-18" and "parade day is not stated" in ev.description
    assert ev.event_source is not None and ev.event_source.url == "https://bloemencorso-bollenstreek.nl/en/"
    trips = [i for _d, i in all_items(r) if i.day_trip]
    assert [t.title for t in trips] == ["Day trip: Keukenhof"] and trips[0].event_source.url == "https://keukenhof.nl/en/"
    assert "SEASONAL_BASE_HINT" in warns and "Haarlem is closer" in warns["SEASONAL_BASE_HINT"]
    # the model: one rejected visa text and an invalid itinerary do not make it unreliable; the tabs after it still run
    assert "MODEL_UNRELIABLE" not in warns and "DINING_AI_WRITTEN" in warns and "HOTELS_AI_WRITTEN" in warns
    # budget and flights
    assert any("saves roughly 112 USD" in t for t in r.budget.savings_tips), r.budget.savings_tips
    assert r.flights.options[0].figure_low.amount == Decimal("341.55")
    lean = r.budget.lean_plan
    assert lean is not None
    lean_fl = next(ln for ln in lean.lines if ln.category.value == "FLIGHTS")
    assert lean_fl.amount.amount == Decimal("341.55") and "not a dated fare" in lean_fl.description
    planned_fl = next(ln for ln in r.budget.lines if ln.category.value == "FLIGHTS")
    assert planned_fl.amount.amount == Decimal("680.41") and "floor" not in planned_fl.description.lower()
    # OSM: busy notice, and the outage memo stops further Overpass requests after the first two transient trips
    assert "OSM_BUSY" in warns and router.overpass_calls <= 3
    # honest strings
    assert not [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in A_LOG_NAMES:
        assert name not in app_log_text(caplog), name
    # a second run with the same caches keeps the channel and never fetches the page again
    fetches = router.page_fetches
    r2, _l2, _c = await run4(settings, osm4, request_b1(), router, "A", cache=cache)
    assert router.page_fetches == fetches
    a2 = r2.visa.application
    assert a2.channel_origin is not None and a2.channel_origin.value == "OFFICIAL_PAGE" and a2.channel_quote == app.channel_quote
    assert a2.channel_checked_on == app.channel_checked_on


# ----------------------------------------------------------------------------- variant B: Beirut to Berlin and Munich
async def test_cycle4_variant_b_beirut_to_berlin_munich(settings, osm4, flights_b, caplog):
    router = Router4(NOMINATIM_B)
    with caplog.at_level(logging.INFO):
        r, _llm, _cache = await run4(settings, osm4, request_b2_interests(), router, "B")
    # no flowers from "beer gardens"
    assert "flowers_gardens" not in (r.itinerary.interest_tags or [])
    assert not any(d.theme and re.search(r"(?i)garden", d.theme) for d in r.itinerary.days)
    # every FULL day has a checked AI place, or honestly none checked and the OSM_BUSY notice (the Nominatim cap, which the
    # name-only "elsewhere" check also uses, is shared between the two cities instead of going to Berlin alone)
    from app.orchestration.fallbacks import deterministic_brief
    from app.services.day_plan import day_infos

    infos = {i.day: i for i in day_infos(deterministic_brief(request_b2_interests(), OFFICIAL))}
    checked_days: dict[str, int] = {}
    for d in r.itinerary.days:
        if infos[d.day_number].kind != "FULL":
            continue
        ai = [i for i in d.items if i.ai_generated and i.place]
        ok = any(i.verification and i.verification.status is not VerifyStatus.UNCHECKED for i in ai)
        checked_days[d.city] = checked_days.get(d.city, 0) + int(ok)
        assert ok or "OSM_BUSY" in {w.code for w in r.overview.warnings}, d.day_number
    assert checked_days.get("Berlin", 0) >= 1 and checked_days.get("Munich", 0) >= 1, checked_days
    # dining: the web row first, verified, with its tag; the AI name stays after every verified row, flagged
    rows = [x for x in r.dining.restaurants if not (x.notes or "").startswith("Search link only")]
    assert rows[0].id == "web_r1" and rows[0].name == "Kopps" and rows[0].verification.status is VerifyStatus.VERIFIED
    assert any("diet:vegan=only" in e for e in rows[0].verification.diet_evidence)
    # A12.3d: "Biergarten Vegetarier" is a generic name now (dropped); every remaining row is VERIFIED
    assert not any(x.name == "Biergarten Vegetarier" for x in rows)
    assert all(x.verification.status is VerifyStatus.VERIFIED for x in rows if x.verification)
    # seasonal: no Fete de la Musique (21 June is a Munich day), the Pergamonmuseum on a Berlin day
    titles = [(d, i) for d, i in all_items(r)]
    assert not any("Fête de la Musique" in i.title for _d, i in titles)
    perg = [(d, i) for d, i in titles if i.event_source is not None and "Pergamon" in i.title]
    assert len(perg) == 1 and perg[0][0].city == "Berlin"
    # the A9 assertions that do not depend on Overpass still hold
    assert any("before travel between cities" in h for h in r.overview.highlights)
    local = [ln for ln in r.budget.lines if ln.category.value == "LOCAL_TRANSPORT"]
    assert len(local) == 1 and "Deutschlandticket" in local[0].description
    # honest strings and logs
    assert not [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in B_LOG_NAMES:
        assert name not in app_log_text(caplog), name
