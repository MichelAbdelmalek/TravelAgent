"""A8 snapshot: the whole hybrid pipeline for the cycle-2 review brief (Beirut to Berlin and Munich), LLM and network
stubbed with fixture outputs that reproduce the review's defects. Asserts the fixes together."""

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
from app.models.sections import FigureBasis, FlightLabel, FlightOption, PriceScope
from app.orchestration import enrich
from app.orchestration.orchestrator import Services
from app.services import cost_levels
from app.services.cache import ResultCache
from app.services.fx import FxService
from app.services.link_checker import LinkChecker
from app.services.link_policy import load_official_domains
from app.tools import veg_restaurants as vr
from app.tools.nearby_candidates import NearbyCandidate, NearbyOutcome, NearbyResult
from app.tools.place_verify import PlaceResult

from .conftest import load_example, orchestrator_class
from .test_flights_agent_hybrid import patch_research, research_result

OFFICIAL = load_official_domains()
FIXTURE_NAMES = ["Beirut", "Berlin", "Munich", "Hotel Sacher", "Kopps", "Sanssouci Park"]

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # every cycle snapshot runs on classic and graph (A13.P1.5)


def request() -> PlanRequest:
    d = load_example("plan-request.json")
    d["residence"] = {"country": "LB", "status": "CITIZEN", "permit_type": None, "permit_expiry": None}
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["destination"] = {"country": "DE", "cities": ["Berlin", "Munich"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-06-14", "end_date": "2027-06-22"}
    d["budget"] = {"amount": 2500, "currency": "USD", "scope": "TOTAL", "covers": ["FLIGHTS", "ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]}
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [], "notes": ""}
    d["travelers"] = [d["travelers"][0] | {"age_at_departure": 35, "prior_visas": []}]
    d["preferences"]["accommodation"] = {"min_stars": None, "max_stars": None, "types": ["HOTEL"], "rooms": 1, "must_have": []}
    d["preferences"]["flights"]["preferred_airlines"] = []
    return PlanRequest.model_validate(d)


def searx(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/latest"):
        return httpx.Response(200, json={"date": "2026-12-01", "rates": {request.url.params["to"]: 1.1}})
    if request.url.path == "/search":
        return httpx.Response(200, json={"results": [
            {"url": "https://visas-de.tlscontact.com/en-us/country/lb/vac/lbBEY2de", "title": "TLScontact Germany Beirut", "content": "x"},
            {"url": "https://blsinternational.com/germany/lebanon/", "title": "BLS Germany Lebanon", "content": "x"},
        ]})
    return httpx.Response(404)


class ScriptedLLM:
    """Routes by prompt text and returns the review's defective outputs."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        user = messages[-1]["content"]
        self.calls.append(user[:200])
        text = "{}"
        if "<lean_facts>" in user:
            text = json.dumps({"paragraph": "Cut two nights to save money."})
        elif "return_days" in user or "Write days" in user:
            days = [int(x) for x in re.findall(r"\d+", user.rsplit("Write days", 1)[-1])] if "Write days" in user else []
            entries = []
            for n in days:
                place = "Brandenburg Gate" if n in (1, 4) else f"Sight number {n}"
                entries.append({"day": n, "theme": "Gardens" if n == 2 else "Sights", "items": [
                    {"time": "MORNING", "title": f"Visit {place}", "place": place, "note": "A short visit."}]})
            text = json.dumps({"days": entries, "transport_tips": ["Use the S-Bahn."]})
        elif "food ideas" in user:
            text = json.dumps({
                "diet_summary": "Many places are dairy-free. Vegetarian food is easy to find.",
                "ideas": [
                    {"city": "Berlin", "title": "Vegetarian Bistro at Mitte", "cuisine": "German", "area": "Mitte", "dishes": ["soup"], "note": "Cosy."},
                    {"city": "Berlin", "title": "Green Garden Bistro", "cuisine": "German", "area": "", "dishes": ["salad"], "note": "Dairy-free menu."},
                    {"city": "Berlin", "title": "Tian Berlin", "cuisine": "Vegetarian", "area": "Mitte", "dishes": ["tasting menu"], "note": "Creative."},
                ],
                "tips": ["Ask for no animal products.", "Book ahead."],
            })
        elif "where-to-stay" in user:
            text = json.dumps({"cities": [
                {"stay": 1, "city": "Berlin", "hotels": [{"name": "Hotel Sacher", "area": "Mitte", "why": "Classic."}]},
            ]})  # Munich is missing: it must still be covered
        elif "<plan_facts>" in user:
            text = json.dumps({"title": "Weekend away", "summary": "A non-stop flight brings you to Berlin. Verify the visa rules at the official source.", "highlights": ["Two cities"]})
        return ChatResult(content=text, usage=TokenUsage(input_tokens=500, output_tokens=60))

    async def aclose(self):  # pragma: no cover
        return None


def walk_strings(model, path=""):
    """Every user-facing string of a result: skips ids, *_id fields, source_item_id and URLs."""
    if isinstance(model, dict):
        for k, v in model.items():
            if k == "id" or k.endswith("_id") or k.endswith("_ids") or k in ("url", "osm_url"):
                continue
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(model, list):
        for i, v in enumerate(model):
            yield from walk_strings(v, f"{path}[{i}]")
    elif isinstance(model, str) and not model.startswith("http"):
        yield path, model


def assert_pct_semantics(result) -> None:
    """Any `N%` next to 'budget' equals the budget share; any `N%` next to 'planned total' or 'of the plan' is the lean/plan ratio."""
    b = result.budget
    texts = [b.fit_explanation or ""]
    if b.lean_plan is not None:
        texts += [b.lean_plan.intro_text or "", b.lean_plan.true_minimum_statement or ""]
    for text in texts:
        for m in re.finditer(r"(\d[\d,]*)%\s+of\s+your\s+budget", text):
            want = b.lean_plan.share_of_budget_pct if b.lean_plan is not None else b.share_of_budget_pct
            assert int(m.group(1).replace(",", "")) == want, text


@pytest.fixture
def stubs(monkeypatch):
    opt = FlightOption(id="R1", carriers=["ME"], stops=0, return_stops=None, price_scope=PriceScope.PER_PERSON,
                       price_figure=Money(amount=Decimal("559.94"), currency="USD"), figure_basis=FigureBasis.FLOOR, label=FlightLabel.OTHER)
    patch_research(monkeypatch, research_result([opt], observations=1))
    cand = NearbyCandidate(n=1, name="Sanssouci Park", kind="garden", distance_km=27, lat=52.4, lon=13.04, osm_url="https://www.openstreetmap.org/way/7")

    async def fake_nearby(verifier, cities, tags, settings, **kw):
        return NearbyResult(by_city={"berlin": [cand]}, outcome=NearbyOutcome.OK, urls=[cand.osm_url])

    async def fake_veg(verifier, cities, diets, settings, **kw):
        c = [vr.VegCandidate(name="Kopps", lat=52.53, lon=13.40, osm_url="https://www.openstreetmap.org/node/5", level="only", tag="diet:vegetarian", website="https://kopps.example/")]
        return vr.VegResult(by_city={"berlin": c}, outcome=vr.VegOutcome.OK)

    async def verify(self, queries, other_cities=None):
        out = {}
        for q in queries:
            if q.name == "Hotel Sacher":
                from app.models.sections import PlaceVerification, VerifyStatus

                out[q.key] = PlaceResult(q.key, PlaceVerification(status=VerifyStatus.NOT_FOUND), elsewhere=True)
        return out

    monkeypatch.setattr(enrich, "find_nearby", fake_nearby)
    monkeypatch.setattr(enrich.veg_restaurants, "find_veg_restaurants", fake_veg)
    monkeypatch.setattr(enrich.PlaceVerifier, "verify", verify)
    monkeypatch.setattr(cost_levels, "intercity_rail_rate", lambda c, t, data_dir=None: Decimal("0.10") if c == "DE" else None)


async def run(settings, llm):
    s = settings.model_copy(update={
        "deterministic_stage_timeout_s": 20.0, "pipeline_mode": PipelineMode.HYBRID, "nearby_candidates_enabled": True,
        "veg_osm_enabled": True})
    http = httpx.AsyncClient(transport=httpx.MockTransport(searx))
    store = JobStore(3600, 10_000)
    svc = Services(settings=s, store=store, llm=llm, http=http, official=OFFICIAL,  # type: ignore[arg-type]
                   cache=ResultCache({"VISA": 60, "ESSENTIALS": 60, "FLIGHTS": 60, "HOTELS": 60}),
                   fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, s))
    job = store.create(request())
    try:
        await orchestrator_class()(svc).run(job)
    finally:
        await http.aclose()
    assert job.result is not None
    return job.result


async def test_cycle2_review_brief_snapshot(settings, monkeypatch, stubs, caplog):
    llm = ScriptedLLM()
    with caplog.at_level(logging.INFO):
        r = await run(settings, llm)
    blob = r.model_dump_json()
    low = blob.lower()
    # overview wording
    assert r.overview.title.startswith("Beirut to Berlin and Munich") and "· 14–22 Jun 2027" in r.overview.title
    assert "An 8-night trip" in r.overview.summary  # the AI overview claimed non-stop flights: rejected, the rule-based one is used
    assert "Holders of a Lebanese passport" in r.visa.summary and "Lebanon passport" not in blob
    # visa: curated VFS wins, no other provider family anywhere
    assert "tlscontact" not in low and "blsinternational" not in low and r.visa.application.channel.value == "VFS_GLOBAL"
    # budget: ground budget fits MID, WITHIN, Between cities line
    b = r.budget
    assert b.cost_tier.value == "MID" and b.status.value == "WITHIN" and "Over budget" not in blob
    assert any(ln.line_kind and ln.line_kind.value == "INTERCITY" for ln in b.lines)
    # flights: one figure with the FLOOR basis; the AI claim of non-stop flights is rejected
    fl = r.flights.options[0]
    assert fl.figure_basis is FigureBasis.FLOOR and fl.return_stops is None
    assert any("distance estimate" in ln.description for ln in b.lines if ln.category.value == "FLIGHTS")
    assert "non-stop flight brings you" not in r.overview.summary.lower()
    # fs-3: stops are not stated, so no pick and no flight highlight
    assert r.flights.picks.cheapest_id is None and not any("flight:" in h for h in r.overview.highlights)
    # hotels: no Sacher, Munich covered
    assert "sacher" not in low
    munich = next(s for s in r.hotels.city_stays if s.city == "Munich")
    assert munich.recommendations and munich.coverage_note
    # dining: no dairy / animal products, generic names gone, real names kept, the phrase comes from the table
    dining = json.dumps(r.dining.model_dump(mode="json")).lower()
    assert "dairy" not in dining and "animal products" not in dining
    names = [x.name for x in r.dining.restaurants]
    assert "Kopps" in names and "Tian Berlin" in names and "Vegetarian Bistro at Mitte" not in names and "Green Garden Bistro" not in names
    assert [p.phrase for p in r.dining.phrases][:1] == ["Ich esse kein Fleisch und keinen Fisch."]
    # itinerary: no FULL day anchored only by Day 1's place, a day trip of at least 12 km, a transfer to bahn.de
    days = r.itinerary.days
    full_places = {d.day_number: [i.place.name for i in d.items if i.place and i.ai_generated] for d in days}
    assert full_places.get(4) != ["Brandenburg Gate"]
    trips = [i for d in days for i in d.items if i.day_trip]
    assert trips and all((i.distance_km or 0) >= 12 for i in trips)
    transfer = [i for d in days for i in d.items if i.item_kind and i.item_kind.value == "TRANSFER"]
    assert transfer and "bahn.de" in transfer[0].booking_link.url
    # no internal ids in any user-facing string
    bad = [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert not bad, bad[:3]
    assert_pct_semantics(r)
    # LEAN_TEXT is not a default step: no call for it, and the lean intro (if any) is the fixed template
    assert not any("<lean_facts>" in c for c in llm.calls)
    if b.lean_plan is not None:
        assert b.lean_plan.intro_ai_generated is False and "Cut two nights" not in blob
    # logs: none of the fixture names
    for name in FIXTURE_NAMES:
        assert name not in caplog.text, name
