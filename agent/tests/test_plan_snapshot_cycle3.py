"""A9 snapshot: the whole hybrid pipeline for the cycle-3 review brief (Beirut to Berlin and Munich, 14 to 22 June 2027).

LLM and SearXNG are stubbed with fixture outputs that reproduce the review's defects. Unlike cycle 2, the OSM layer is NOT
stubbed at the enrich level: `WebToolkit.fetch_raw` answers for the two OSM hosts from a hand-written router (the first
Overpass request answers 502), so the real PlaceVerifier, find_nearby and find_veg_restaurants run, with a fake clock for
the pacers and the breaker. Fixtures are hand-written JSON, never copied pages. Deviation from the plan: flight research
stays stubbed (its nonstop evidence has unit tests in test_flight_research_a8.py).
"""

from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest

from app.config import PipelineMode
from app.jobs.store import JobStore
from app.llm.client import ChatResult, TokenUsage
from app.models.common import Money
from app.models.request import PlanRequest
from app.models.sections import FigureBasis, FlightLabel, FlightOption, PriceScope, VerifyStatus
from app.orchestration import enrich
from app.orchestration.orchestrator import Services
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains
from app.services.netguard import SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer
from app.tools import place_verify as pv
from app.tools.web import WebToolkit

from .conftest import load_example, orchestrator_class
from .test_flights_agent_hybrid import patch_research, research_result
from .test_plan_snapshot_cycle2 import assert_pct_semantics, walk_strings

OFFICIAL = load_official_domains()
FIXTURE_NAMES = ["Neues Museum", "Hotel Sacher", "Kopps", "Marienplatz", "Brandenburg Gate", "Nymphenburg", "Kellerhof",
                 "Prinz Myshkin", "Hotel Adlon", "Sanssouci", "Berlin", "Munich", "Beirut", "Vienna", "Nuremberg"]

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # every cycle snapshot runs on classic and graph (A13.P1.5)


def request(budget: int = 2500) -> PlanRequest:
    d = load_example("plan-request.json")
    d["residence"] = {"country": "LB", "status": "CITIZEN", "permit_type": None, "permit_expiry": None}
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["destination"] = {"country": "DE", "cities": ["Berlin", "Munich"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-06-14", "end_date": "2027-06-22"}
    d["budget"] = {"amount": budget, "currency": "USD", "scope": "TOTAL", "covers": ["FLIGHTS", "ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]}
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [], "notes": ""}
    d["travelers"] = [d["travelers"][0] | {"age_at_departure": 35, "prior_visas": []}]
    d["preferences"]["accommodation"] = {"min_stars": None, "max_stars": None, "types": ["HOTEL"], "rooms": 1, "must_have": []}
    d["preferences"]["flights"]["preferred_airlines"] = []
    return PlanRequest.model_validate(d)


# ----------------------------------------------------------------------------- OSM fixtures (hand-written)
def _box(lat, lon, s, n, w, e):
    return [{"lat": str(lat), "lon": str(lon), "boundingbox": [str(s), str(n), str(w), str(e)]}]


BERLIN = _box(52.52, 13.405, 52.33, 52.68, 13.08, 13.76)
MUNICH = _box(48.137, 11.575, 48.06, 48.25, 11.36, 11.72)


def nhit(name, lat, lon, cat, typ, oid, details=None, extra=None):
    row = {"lat": str(lat), "lon": str(lon), "name": name, "category": cat, "type": typ, "osm_type": "node", "osm_id": oid}
    if details:
        row["namedetails"] = details
    if extra:
        row["extratags"] = extra
    return row


NOMINATIM = {
    "Berlin": BERLIN,
    "Munich": MUNICH,
    "Brandenburg Gate": [nhit("Brandenburger Tor", 52.5163, 13.3777, "tourism", "attraction", 101, {"name": "Brandenburger Tor", "name:en": "Brandenburg Gate"})],
    "Reichstag Building": [nhit("Reichstagsgebäude", 52.5186, 13.3762, "tourism", "attraction", 102, {"name:en": "Reichstag Building"})],
    "Museum Island": [nhit("Museumsinsel", 52.5169, 13.4010, "tourism", "attraction", 103, {"name:en": "Museum Island"})],
    "Marienplatz": [nhit("Marienplatz", 48.1374, 11.5755, "place", "square", 201)],
    "Viktualienmarkt": [nhit("Viktualienmarkt", 48.1351, 11.5762, "amenity", "marketplace", 202)],
    "Nymphenburg Palace": [nhit("Schloss Nymphenburg", 48.1583, 11.5033, "tourism", "attraction", 203, {"name:en": "Nymphenburg Palace"})],
    "Neues Museum": [nhit("Neues Museum", 52.5208, 13.3980, "tourism", "museum", 104), nhit("Neues Museum", 49.4478, 11.0768, "tourism", "museum", 301)],
    "Hotel Sacher": [nhit("Hotel Sacher", 48.2036, 16.3699, "tourism", "hotel", 401)],
    "Hotel Adlon Kempinski Berlin": [nhit("Hotel Adlon Kempinski Berlin", 52.5160, 13.3790, "tourism", "hotel", 105, extra={"stars": "5"})],
    "Hotel Isar Garni": [nhit("Hotel Isar Garni", 48.1350, 11.5800, "tourism", "hotel", 204, extra={"stars": "3"})],
    "Tian Berlin": [nhit("Tian Berlin", 52.5230, 13.3990, "amenity", "restaurant", 106, extra={"diet:vegetarian": "only"})],
}


def oel(i, name, lat, lon, **tags):
    return {"type": "node", "id": i, "lat": lat, "lon": lon, "tags": {"name": name, **tags}}


BULK = {
    "berlin": [
        oel(101, "Brandenburger Tor", 52.5163, 13.3777, **{"name:en": "Brandenburg Gate", "barrier": "city_gate", "tourism": "attraction"}),
        oel(102, "Reichstagsgebäude", 52.5186, 13.3762, **{"name:en": "Reichstag Building", "tourism": "attraction"}),
        oel(103, "Museumsinsel", 52.5169, 13.4010, **{"name:en": "Museum Island", "tourism": "attraction"}),
        oel(106, "Tian Berlin", 52.5230, 13.3990, amenity="restaurant", **{"diet:vegetarian": "only"}),
        oel(105, "Hotel Adlon Kempinski Berlin", 52.5160, 13.3790, tourism="hotel", stars="5"),
    ],
    "munich": [
        oel(201, "Marienplatz", 48.1374, 11.5755, place="square"),
        oel(202, "Viktualienmarkt", 48.1351, 11.5762, amenity="marketplace"),
        oel(203, "Schloss Nymphenburg", 48.1583, 11.5033, tourism="attraction", **{"name:en": "Nymphenburg Palace"}),
        oel(204, "Hotel Isar Garni", 48.1350, 11.5800, tourism="hotel", stars="3"),
    ],
}


def _veg(city, only, yes):
    base = (52.52, 13.405) if city == "berlin" else (48.137, 11.575)
    rows = [oel(500 + i, n, base[0] + 0.004 * i, base[1], amenity="restaurant", **{"diet:vegetarian": lv})
            for i, (n, lv) in enumerate([(x, "only") for x in only] + [(x, "yes") for x in yes])]
    return rows


VEG = {
    "berlin": _veg("berlin", ["Kopps"], ["Gruene Oase", "Cafe Linde", "Bistro Mitte Vegetarisch"]),
    "munich": _veg("munich", ["Prinz Myshkin"], ["Cafe Isarblick", "Zum Gruenen Hirsch", "Bistro Au Lait"]),
}

SANSSOUCI = oel(900, "Park Sanssouci", 52.4040, 13.0380, historic="castle", tourism="attraction", wikidata="Q1", website="https://spsg.example/")
NEARBY = {"elements": [oel(700 + i, f"City Museum Number {i}", 52.52 + 0.001 * i, 13.40, tourism="museum", wikidata=f"Q{i}") for i in range(60)] + [SANSSOUCI]}


class OsmRouter:
    """Answers for the two OSM hosts; everything else goes to the real WebToolkit (which the test points at a MockTransport)."""

    def __init__(self, overpass_always_502=False):
        self.always_502 = overpass_always_502
        self.overpass_calls = 0
        self.urls: list[str] = []

    def _city(self, text):
        t = unquote(text)
        if "48.06000" in t or "48.13700,11.57500" in t:
            return "munich"
        return "berlin"

    async def fetch(self, orig, tk, url, policy, **kw):
        u = urlsplit(url)
        if u.hostname == "overpass-api.de":
            self.overpass_calls += 1
            self.urls.append(url)
            if self.always_502 or self.overpass_calls == 1:
                return SafeResponse(502, url, "application/json", b"{}", {})
            q = parse_qs(u.query)["data"][0]
            if "->.all" in q:
                data = NEARBY if "52.52000" in q else {"elements": []}
            elif "->.o" in q:
                data = {"elements": VEG[self._city(q)]}
            else:
                data = {"elements": BULK[self._city(q)]}
            return SafeResponse(200, url, "application/json", json.dumps(data).encode(), {})
        if u.hostname == "nominatim.openstreetmap.org":
            q = parse_qs(u.query)["q"][0]
            return SafeResponse(200, url, "application/json", json.dumps(NOMINATIM.get(q.split(",")[0], [])).encode(), {})
        return await orig(tk, url, policy, **kw)


# ----------------------------------------------------------------------------- LLM and SearXNG fixtures
def searx(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/latest"):
        return httpx.Response(200, json={"date": "2026-12-01", "rates": {request.url.params["to"]: 1.1}})
    if request.url.path == "/search":
        return httpx.Response(200, json={"results": [
            {"url": "https://visas-de.tlscontact.com/en-us/country/lb/vac/lbBEY2de", "title": "TLScontact Germany Beirut", "content": "x"},
        ]})
    return httpx.Response(404)


PLACE_BY_DAY = {1: "Brandenburg Gate", 2: "Old Town", 3: "Reichstag Building", 4: "Museum Island", 5: "Viktualienmarkt",
                6: "Marienplatz", 7: "Neues Museum", 8: "Nymphenburg Palace"}


class ScriptedLLM:
    def __init__(self, hotels_named: bool) -> None:
        self.calls: list[str] = []
        self.named = hotels_named

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        user = messages[-1]["content"]
        self.calls.append(user[:200])
        text = "{}"
        if "<visa_facts>" in user:
            facts = json.loads(user.split("<visa_facts>")[1].split("</visa_facts>")[0])
            dates = facts.get("dates", {})
            book, first = dates.get("recommended_book_appointment_by", "2027-04-02"), dates.get("earliest_application_date", "2026-12-14")
            text = json.dumps({"summary": f"The visa appointment is bookable from {book}, with the earliest date being {first}. Prepare your passport first.", "priority_ids": []})
        elif "<flight_facts>" in user:
            text = "An unverified price of $559.94 for a non-stop route is the cheapest pick, and it is a rough estimate only."
        elif "<lean_facts>" in user:
            text = json.dumps({"paragraph": "Cut two nights to save money."})
        elif "Write days" in user:
            days = [int(x) for x in re.findall(r"\d+", user.rsplit("Write days", 1)[-1])]
            entries = []
            for n in days:
                place = PLACE_BY_DAY.get(n, f"Sight number {n}")
                theme = "Food & Gardens" if n == 3 else "Sights"
                entries.append({"day": n, "theme": theme, "items": [{"time": "MORNING", "title": f"Visit {place}", "place": place, "note": "A short visit."}]})
            text = json.dumps({"days": entries, "transport_tips": ["Use the S-Bahn."]})
        elif "food ideas" in user:
            text = json.dumps({
                "diet_summary": "Vegetarian food is easy to find.",
                "ideas": [
                    {"city": "Berlin", "title": "Kellerhof Vegetarian Restaurant", "cuisine": "German", "area": "Mitte", "dishes": ["soup"], "note": "Cosy."},
                    {"city": "Berlin", "title": "Tian Berlin", "cuisine": "Vegetarian", "area": "Mitte", "dishes": ["tasting menu"], "note": "Creative."},
                ],
                "tips": ["Book ahead."],
            })
        elif "where-to-stay" in user:
            text = json.dumps({"cities": [
                {"stay": 1, "city": "Berlin",
                 "areas": [{"name": "Mitte", "why": "Central.", "good_for": "sights"}, {"name": "Prenzlauer Berg", "why": "Quiet.", "good_for": "cafes"}],
                 "hotels": [{"name": "Hotel Sacher", "area": "Mitte", "why": "Classic."}, {"name": "Hotel Adlon Kempinski Berlin", "area": "Mitte", "why": "Landmark."}]},
                {"stay": 2, "city": "Munich",
                 "areas": [{"name": "Altstadt", "why": "Central.", "good_for": "sights"}, {"name": "Schwabing", "why": "Lively.", "good_for": "cafes"}],
                 "hotels": [{"name": "Hotel Isar Garni", "area": "Altstadt", "why": "Simple."}]},
            ]})
        elif "<plan_facts>" in user:
            text = json.dumps({"title": "Weekend away", "summary": "A non-stop flight brings you to Berlin. Verify the visa rules at the official source.", "highlights": ["Two cities"]})
        return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=60))

    async def aclose(self):  # pragma: no cover
        return None


@pytest.fixture
def osm(monkeypatch):
    """Fresh OSM state (fake clock for pacers and breaker), a fresh place cache and the router in place of the network."""
    clock = {"t": 1000.0}

    def now():
        return clock["t"]

    async def sleep(s):
        clock["t"] += s

    state = pv.OsmState(CircuitBreaker(pv.BREAKER_TTL_S, clock=now), HostPacer(1.0, now, sleep), HostPacer(2.0, now, sleep))
    monkeypatch.setattr(pv, "_SHARED", state)
    monkeypatch.setattr(enrich, "_PLACE_CACHE", ResultCache({}))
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
    return holder, state, clock


async def run(settings, osm, *, hotels_named=False, always_502=False, budget=2500, caplog=None):
    holder, state, _clock = osm
    holder["router"] = OsmRouter(always_502)
    s = settings.model_copy(update={
        "deterministic_stage_timeout_s": 20.0, "pipeline_mode": PipelineMode.HYBRID, "nearby_candidates_enabled": True,
        "veg_osm_enabled": True, "hotels_named": hotels_named,
        "nearby_deadline_s": 20.0,  # A10.4a: a retry needs 2 x backoff (16 s) of allowance, so the nearby step gets 20 s
    })
    llm = ScriptedLLM(hotels_named)
    http = httpx.AsyncClient(transport=httpx.MockTransport(searx))
    store = JobStore(3600, 10_000)
    svc = Services(settings=s, store=store, llm=llm, http=http, official=OFFICIAL,  # type: ignore[arg-type]
                   cache=ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
                   fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, s))
    job = store.create(request(budget))
    try:
        await orchestrator_class()(svc).run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    return job.result, llm, holder["router"], state


def all_items(r):
    return [(d, i) for d in r.itinerary.days for i in d.items]


# ----------------------------------------------------------------------------- the default run
@pytest.fixture
def research(monkeypatch):
    opt = FlightOption(id="R1", carriers=["ME"], stops=0, return_stops=None, price_scope=PriceScope.PER_PERSON,
                       price_figure=Money(amount=Decimal("559.94"), currency="USD"), figure_basis=FigureBasis.FLOOR, label=FlightLabel.OTHER)
    patch_research(monkeypatch, research_result([opt], observations=1))


async def test_cycle3_snapshot_default(settings, osm, research, caplog):
    with caplog.at_level(logging.INFO):
        r, llm, router, state = await run(settings, osm)
    warns = {w.code: w.message for w in r.overview.warnings}
    # OSM: one transient 502 was retried, the breaker is closed, no busy line; the vegetarian rows and a day trip are there
    assert router.overpass_calls >= 4 and not state.breaker.is_open("overpass-api.de") and "OSM_BUSY" not in warns
    trips = [i for _d, i in all_items(r) if i.day_trip]
    assert trips and all((i.distance_km or 0) >= 12 for i in trips)
    # places: Brandenburg Gate, Marienplatz and Nymphenburg Palace verified, Old Town a district, at most 2 unchecked
    by_place = {i.place.name: i for _d, i in all_items(r) if i.ai_generated and i.place}
    for name in ("Brandenburg Gate", "Marienplatz", "Nymphenburg Palace", "Reichstag Building", "Museum Island"):
        assert by_place[name].verification.status is VerifyStatus.VERIFIED, name
    assert by_place["Old Town"].verification.status is VerifyStatus.DISTRICT
    ai = [i for i in by_place.values()]
    assert sum(1 for i in ai if i.verification is None or i.verification.status is VerifyStatus.UNCHECKED) <= 2
    # wrong city: Neues Museum left its Munich day for a Berlin day, VERIFIED, with the notice
    day_of = {i.place.name: d for d, i in all_items(r) if i.ai_generated and i.place}
    assert day_of["Neues Museum"].city == "Berlin" and by_place["Neues Museum"].verification.status is VerifyStatus.VERIFIED
    assert "PLACES_WRONG_CITY" in warns and "moved there" in warns["PLACES_WRONG_CITY"]
    # the garden theme needs a tag the brief does not have
    assert not any(d.theme and re.search(r"(?i)garden", d.theme) for d in r.itinerary.days)
    # hotels: area mode, no names, every stay covered, Sacher nowhere in the section
    assert "sacher" not in json.dumps(r.hotels.model_dump(mode="json")).lower()
    for stay in r.hotels.city_stays:
        assert stay.recommendations
        assert all(x.name.startswith("Stay around") or not x.ai_generated for x in stay.recommendations)
    # dining: OSM `only` rows first, three or more rows per city, the unverified AI name last and flagged
    rows = r.dining.restaurants
    assert [x.name for x in rows[:2]] == ["Kopps", "Prinz Myshkin"] or {x.name for x in rows[:2]} == {"Kopps", "Prinz Myshkin"}
    for city in ("Berlin", "Munich"):
        assert sum(1 for x in rows if x.id.startswith("osm_r") and x.city == city) >= 3
    ker = next(x for x in rows if x.name == "Kellerhof Vegetarian Restaurant")
    assert ker.verification.status in (VerifyStatus.NOT_FOUND, VerifyStatus.UNCHECKED) and ker.ai_generated
    non_search = [x for x in rows if not (x.notes or "").startswith("Search link only")]
    assert non_search[-1].name == ker.name and all(x.verification.status is VerifyStatus.VERIFIED for x in non_search[:-1])
    # texts: the rule-based visa text and flights summary, no overclaim
    assert "bookable from" not in (r.visa.explanation or "").lower() and "bookable from" not in r.model_dump_json().lower()
    summary = (r.flights.picks_summary or "").lower()
    assert "non-stop" not in summary and "price of" not in summary
    # budget: within, the margin warning, the pass, the highlight
    b = r.budget
    assert b.status.value == "WITHIN" and b.intercity_at_risk is True
    assert "BUDGET_INTERCITY_MAY_NOT_FIT" in warns and "BUDGET_INTERCITY_MISSING" not in warns
    assert any("before travel between cities" in h for h in r.overview.highlights)
    local = [ln for ln in b.lines if ln.category.value == "LOCAL_TRANSPORT"]
    assert len(local) == 1 and "Deutschlandticket" in local[0].description and local[0].amount.amount <= Decimal("75")
    assert r.essentials.transit_pass and r.essentials.transit_pass.name == "Deutschlandticket"
    # no internal ids, percentage semantics, and no fixture names in the logs
    bad = [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert not bad, bad[:3]
    assert_pct_semantics(r)
    for name in FIXTURE_NAMES:
        assert name not in caplog.text, name


async def test_cycle3_lean_plan_transfer_not_free(settings, osm, research):
    r, *_ = await run(settings, osm, budget=1100)
    lean = r.budget.lean_plan
    assert lean is not None
    items = [i for d in lean.days for i in d.items]
    transfers = [i for i in items if "train" in i.title.lower() and i.neutral]
    assert transfers and all(i.not_priced for i in transfers if i.estimated_cost is None)
    assert not any(i.neutral and i.estimated_cost is not None and i.estimated_cost.amount == 0 for i in items)


async def test_cycle3_named_hotels_respect_the_price_level(settings, osm, research):
    r, *_ = await run(settings, osm, hotels_named=True)
    blob = json.dumps(r.hotels.model_dump(mode="json")).lower()
    assert "sacher" not in blob and "adlon" not in blob  # Sacher exists only in Vienna; the 5-star Adlon is above MID
    assert any("Hotel Isar Garni" == x.name for s in r.hotels.city_stays for x in s.recommendations)
    assert all(s.recommendations for s in r.hotels.city_stays)


async def test_cycle3_overpass_down_everywhere(settings, osm, research, caplog):
    with caplog.at_level(logging.INFO):
        r, _llm, router, state = await run(settings, osm, hotels_named=True, always_502=True)
    msg = next(w.message for w in r.overview.warnings if w.code == "OSM_BUSY")
    assert "day trips" in msg and "the vegetarian list" in msg and "place checks" in msg
    assert "sacher" not in json.dumps(r.hotels.model_dump(mode="json")).lower()
    by_place = {i.place.name: i for _d, i in all_items(r) if i.ai_generated and i.place}
    assert by_place["Brandenburg Gate"].verification.status is VerifyStatus.VERIFIED  # through Nominatim alone
    # a name nothing matched is NOT_FOUND (the Nominatim lookup ran), never UNCHECKED
    assert by_place["Sight number 9"].verification.status is VerifyStatus.NOT_FOUND if "Sight number 9" in by_place else True
    assert not any(x.id.startswith("osm_r") for x in r.dining.restaurants) and router.overpass_calls <= 12
    for name in FIXTURE_NAMES:
        assert name not in caplog.text, name
