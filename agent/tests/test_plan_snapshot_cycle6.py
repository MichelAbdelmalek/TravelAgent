"""A12 snapshot (T8): the whole hybrid pipeline for the two cycle-6 review briefs, on the cycle-4 harness.

Variant A is Cairo to Amsterdam (B1; the LLM itinerary is unreadable, the fallback reason is shown and logged). Variant B is
Beirut to Berlin and Munich (B2) with a scripted model that: names internal document ids in the visa text, cites the
teaser low end alone in the overview, puts a CJK character in an itinerary place, proposes a generic restaurant name and
Marienplatz as an area. Hand-written fixtures only.

Deviations from the plan text: the fixture title of the Munich result is "Vegetarisches Restaurant München | Max Pett"
(the plan's own pick rule needed a right-segment brand that the host label also carries, see `veg_candidates.pick_name`).
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
from decimal import Decimal

import httpx
import pytest

from app.llm.client import ChatResult, TokenUsage
from app.models.common import Money
from app.models.sections import FigureBasis, FlightLabel, FlightOption, PriceScope, StopsBasis, VerifyStatus
from app.orchestration import hybrid

from .test_flights_agent_hybrid import patch_research, research_result
from .test_plan_snapshot_cycle2 import assert_pct_semantics, walk_strings
from .test_plan_snapshot_cycle3 import nhit
from .test_plan_snapshot_cycle4 import (  # noqa: F401  (fixtures and helpers)
    A_LOG_NAMES,
    B_LOG_NAMES,
    LLM4,
    NOMINATIM_A,
    NOMINATIM_B,
    Router4,
    all_items,
    app_log_text,
    flights_a,
    osm4,
    request_b1,
    request_b2_interests,
    run4,
    searx_4,
)
from .test_plan_snapshot_cycle5 import NOMINATIM_A5
from .visa_v8_helpers import kb_without

NOMINATIM_B6 = {
    **NOMINATIM_B,
    "Max Pett": [nhit("Max Pett", 48.1351, 11.5650, "amenity", "restaurant", 604, extra={"diet:vegan": "only"})],
    "Marienplatz": [{**nhit("Marienplatz", 48.1374, 11.5755, "highway", "pedestrian", 603), "osm_type": "way"}],
}
FIGURE_RE = re.compile(r"(?i)\b[a-z]{2,}\.[a-z0-9_]{2,}\b")
CJK_RE = re.compile("[⺀-鿿가-퟿＀-￯]")

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # every cycle snapshot runs on classic and graph (A13.P1.5)


def searx_6(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/search" and request.url.params.get("q") == "vegetarisches Restaurant Munich":
        return httpx.Response(200, json={"results": [
            {"url": "https://max-pett.example/", "title": "Vegetarisches Restaurant München | Max Pett", "content": "vegan und vegetarisch"},
            {"url": "https://www.happycow.net/reviews/max-pett-munich-1", "title": "Max Pett - Munich Restaurant - HappyCow", "content": "vegan"},
            {"url": "https://www.tripadvisor.de/Restaurant_Review-x", "title": "Max Pett, München - Bewertungen", "content": "vegetarisch"},
        ]})
    return searx_4(request)


class LLM6(LLM4):
    """LLM4 for variant A; for variant B the cycle-6 prompts (visa ids, low end alone, CJK place, generic name, Marienplatz)."""

    ids: list[str]

    def __init__(self, variant: str) -> None:
        super().__init__(variant)
        self.ids = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        user = messages[-1]["content"]
        if self.variant == "B":
            ok = TokenUsage(input_tokens=500, output_tokens=60)
            if "<visa_facts>" in user:
                self.calls.append(user[:100])
                facts = json.loads(user.split("<visa_facts>")[1].split("</visa_facts>")[0])
                self.ids = [d[0] for d in facts["documents"] if re.match(r"^[a-z]{2}\.", d[0])][:3]
                i1, i2, i3 = self.ids
                text = {"summary": f"Prepare {i1}, {i2.replace('_', '')} and **{i3}** before you book the appointment.", "priority_ids": []}
                return ChatResult(content=json.dumps(text), usage=ok)
            if "<plan_facts>" in user:
                self.calls.append(user[:100])
                text = {"title": "Berlin and Munich", "summary": "A trip to Berlin and Munich with museums and history.",
                        "highlights": ["Flight from BEY to BER with estimated price of USD 263.35 per person"]}
                return ChatResult(content=json.dumps(text), usage=ok)
            if "Write days" in user:
                self.calls.append(user[:100])
                days = [int(x) for x in re.findall(r"\d+", user.rsplit("Write days", 1)[-1])]
                entries = []
                for n in days:
                    items = [{"time": t, "title": f"Visit stop {n} {k}", "place": f"Stop {n} {k}", "note": "A short visit."}
                             for k, t in enumerate(("MORNING", "AFTERNOON", "EVENING"), start=1)]
                    if n == 8:
                        items[1] = {"time": "AFTERNOON", "title": "Museum of Fine Arts", "place": "Mun或", "note": "A short visit."}
                    entries.append({"day": n, "theme": "Sights", "items": items})
                return ChatResult(content=json.dumps({"days": entries, "transport_tips": ["Use the S-Bahn."]}), usage=ok)
            if "food ideas" in user:
                self.calls.append(user[:100])
                text = {"diet_summary": "Vegetarian food is easy to find.", "ideas": [
                    {"city": "Berlin", "title": "Biergarten Vegetarian", "cuisine": "German", "area": "Mitte", "dishes": ["salad"], "note": "Cosy."},
                    {"city": "Berlin", "title": "Kaiser Kellner", "cuisine": "German", "area": "Mitte", "dishes": ["salad"], "note": "Classic."}],
                    "tips": ["Book ahead."]}
                return ChatResult(content=json.dumps(text), usage=ok)
            if "where-to-stay" in user:
                self.calls.append(user[:100])
                text = {"cities": [
                    {"stay": 1, "city": "Berlin", "areas": [{"name": "Mitte", "why": "Central.", "good_for": "sights"}], "hotels": []},
                    {"stay": 2, "city": "Munich", "areas": [{"name": "Marienplatz", "why": "Central.", "good_for": "sights"}], "hotels": []}]}
                return ChatResult(content=json.dumps(text), usage=ok)
        return await super().chat(model, messages, tools, response_format, temperature, max_tokens, tool_choice)


@pytest.fixture
def flights_b6(monkeypatch):
    opt = FlightOption(
        id="R1", carriers=["ME"], stops=0, stops_basis=StopsBasis.STATED, return_stops=None, price_scope=PriceScope.PER_PERSON,
        price_figure=Money(amount=Decimal("559.94"), currency="USD"), figure_basis=FigureBasis.FLOOR,
        figure_low=Money(amount=Decimal("263.35"), currency="USD"), label=FlightLabel.OTHER,
    )
    patch_research(monkeypatch, research_result([opt], observations=1))


def user_strings(r) -> list[str]:
    out = [t for _p, t in walk_strings(r.model_dump(mode="json"))]
    return out + [urllib.parse.unquote(t) for t in out if t.startswith("http")]


async def run6(settings, osm, req, router, variant):
    return await run4(settings, osm, req, router, variant, searx=searx_6, llm_cls=LLM6)


async def test_cycle6_variant_a_cairo_to_amsterdam(settings, osm4, flights_a, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(hybrid, "get_kb", lambda: kb_without("centre.eg.nl"))
    router = Router4(NOMINATIM_A5)
    with caplog.at_level(logging.INFO):
        r, _llm, _cache = await run6(settings, osm4, request_b1(), router, "A")
    codes = {w.code: w.message for w in r.overview.warnings}
    log = app_log_text(caplog)
    assert codes["ITINERARY_RULE_BASED"].endswith("Reason: the AI reply could not be read.")
    assert "ai_fallback step=ITINERARY code=UNREADABLE detail=INVALID_JSON" in log
    assert "ai_fallback step=DINING" not in log
    strings = user_strings(r)
    assert not any(CJK_RE.search(t) for t in strings)
    expl = r.visa.explanation or ""
    assert not any(m.group(0).lower().startswith(("eg.", "nl.", "schengen.")) for m in FIGURE_RE.finditer(expl))
    assert not any("341" in h and "680" not in h for h in r.overview.highlights)
    assert not [t for t in strings if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in A_LOG_NAMES:
        assert name not in log, name


async def test_cycle6_variant_b_beirut_to_berlin_munich(settings, osm4, flights_b6, caplog):  # noqa: F811
    router = Router4(NOMINATIM_B6)
    with caplog.at_level(logging.INFO):
        r, llm, _cache = await run6(settings, osm4, request_b2_interests(), router, "B")
    codes = {w.code: w.message for w in r.overview.warnings}
    log = app_log_text(caplog)
    strings = user_strings(r)
    # visa: no internal id, the name of the first id is in the text
    assert r.visa.content_origin.value == "AI_DRAFT"
    expl = r.visa.explanation or ""
    assert not FIGURE_RE.search(expl), expl
    names = {d.id: d.name for d in r.visa.documents if d.id}
    assert names[llm.ids[0]] in expl
    # overview: the low end alone is refused, with the reason
    assert codes["OVERVIEW_RULE_BASED"].endswith("Reason: the AI text failed our checks.")
    assert "ai_fallback step=SYNTH code=FAILED_CHECKS detail=LOW_END_ALONE" in log
    assert not any("263" in h and "559" not in h for h in r.overview.highlights)
    # itinerary: the CJK place is dropped, no CJK anywhere (decoded URLs included)
    museum = [i for _d, i in all_items(r) if i.title == "Museum of Fine Arts"]
    assert len(museum) == 1 and museum[0].place is None
    assert not any(CJK_RE.search(t) for t in strings)
    # dining: the generic name is dropped; the own-site row is found and guides never appear as an own website
    rows = [x for x in r.dining.restaurants if not (x.notes or "").startswith("Search link only")]
    assert not any(x.name == "Biergarten Vegetarian" for x in rows)
    pett = [x for x in rows if x.id.startswith("web_r") and x.name == "Max Pett"]
    assert len(pett) == 1 and pett[0].website is not None and pett[0].website.domain == "max-pett.example"
    assert pett[0].verification.status is VerifyStatus.VERIFIED
    assert not any(x.website is not None and re.search(r"happycow|tripadvisor", x.website.url) for x in r.dining.restaurants)
    assert rows[0].name == "Kopps" and rows[0].verification.status is VerifyStatus.VERIFIED
    assert "veg_web cities=2 searches=4" in log
    # hotels: Marienplatz is confirmed on the map, unless the place check was unavailable (then unchecked, never not found)
    area = next(rec for st in r.hotels.city_stays for rec in st.recommendations if rec.neighborhood == "Marienplatz")
    if "PLACE_VERIFY_UNAVAILABLE_HOTELS" in codes:
        assert area.verification is None or area.verification.status is VerifyStatus.UNCHECKED
    else:
        assert area.verification is not None and area.verification.status is VerifyStatus.VERIFIED
    # budget, as in cycle 5
    assert any("before travel between cities" in h for h in r.overview.highlights)
    assert any("Deutschlandticket" in ln.description for ln in r.budget.lines if ln.category.value == "LOCAL_TRANSPORT")
    assert not [t for t in strings if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in [*B_LOG_NAMES, "Max Pett", "Kaiser Kellner"]:
        assert name not in log, name
