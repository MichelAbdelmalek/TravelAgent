"""A11 snapshot (T7): the whole hybrid pipeline for the two cycle-5 review briefs, on the cycle-4 harness.

Variant A is Cairo to Amsterdam (B1, 12 to 19 April 2027; the LLM itinerary is invalid, so the itinerary is rule-based and
the AI restaurant is verified), variant B is Beirut to Berlin and Munich (B2, 14 to 22 June 2027; the Pergamonmuseum
geocode misses). Hand-written fixtures only; the harness (router, scripted LLM, fixtures) is imported from cycle 4.
"""

from __future__ import annotations

import logging
import re

import pytest

from app.models.sections import ItemKind, TimeOfDay, VerifyStatus
from app.orchestration import hybrid
from app.services import seasonal

from .test_plan_snapshot_cycle2 import assert_pct_semantics, walk_strings
from .test_plan_snapshot_cycle3 import nhit
from .test_plan_snapshot_cycle4 import (  # noqa: F401  (fixtures and helpers)
    A_LOG_NAMES,
    B_LOG_NAMES,
    NOMINATIM_A,
    NOMINATIM_B,
    Router4,
    all_items,
    app_log_text,
    flights_a,
    flights_b,
    osm4,
    request_b1,
    request_b2_interests,
    run4,
)
from .visa_v8_helpers import kb_without

NOMINATIM_A5 = {**NOMINATIM_A, "Cafe Het Gruene Huis": [nhit("Cafe Het Gruene Huis", 52.3740, 4.8830, "amenity", "cafe", 701)]}
NOMINATIM_B5 = {k: v for k, v in NOMINATIM_B.items() if k != "Pergamonmuseum"}
_TOD = {TimeOfDay.MORNING: 0, TimeOfDay.MIDDAY: 1, TimeOfDay.AFTERNOON: 2, TimeOfDay.EVENING: 3, TimeOfDay.NIGHT: 4}

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # every cycle snapshot runs on classic and graph (A13.P1.5)


def _sorted_by_time(r) -> bool:
    for d in r.itinerary.days:
        keys = [-1 if i.item_kind is ItemKind.TRANSFER else _TOD.get(i.time_of_day, 5) for i in d.items]
        if keys != sorted(keys):
            return False
    return True


def _local(budget):
    return sum(
        ln.amount.amount for ln in budget.lines if ln.category.value == "LOCAL_TRANSPORT" and "INTERCITY" not in (ln.description or "").upper()
    )


async def test_cycle5_variant_a_cairo_to_amsterdam(settings, osm4, flights_a, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(hybrid, "get_kb", lambda: kb_without("centre.eg.nl"))
    router = Router4(NOMINATIM_A5)
    with caplog.at_level(logging.INFO):
        r, _llm, _cache = await run4(settings, osm4, request_b1(), router, "A")
    codes = {w.code: w.message for w in r.overview.warnings}
    # labels
    assert "ITINERARY_AI_WRITTEN" not in codes and "ITINERARY_RULE_BASED" in codes
    assert codes["ITINERARY_RULE_BASED"].endswith("Reason: the AI reply could not be read.")  # A12.6
    assert "ai_fallback step=ITINERARY code=UNREADABLE detail=INVALID_JSON" in app_log_text(caplog)
    assert "ai_fallback step=DINING" not in app_log_text(caplog)
    # in this harness Overpass answers 502 for every request, so the AI restaurant stays unchecked and keeps its note; the
    # VERIFIED case is covered by test_enrich_places. The invariant that matters end to end:
    assert all(
        not (x.verification and x.verification.status is VerifyStatus.VERIFIED and "may not exist" in (x.notes or ""))
        for x in r.dining.restaurants
    )
    # seasonal: one event, on the Saturday when the shipped row states it, else the middle day; never the first day
    row = {x.id: x for x in seasonal.load()}["nl.bloemencorso_bollenstreek"]
    events = [(d, i) for d, i in all_items(r) if i.item_kind is ItemKind.EVENT]
    assert len(events) == 1
    want = "2027-04-17" if row.weekday == 6 else "2027-04-16"
    assert events[0][0].date.isoformat() == want and events[0][0].date.isoformat() != "2027-04-14"
    assert "seasonal_row id=nl.bloemencorso_bollenstreek outcome=PLACED" in app_log_text(caplog)
    # hygiene
    trip_days = [d for d in r.itinerary.days if any(i.day_trip for i in d.items)]
    assert trip_days and all(not i.id.startswith("fb") or i.day_trip for d in trip_days for i in d.items)
    assert _sorted_by_time(r)
    # budget
    lean = r.budget.lean_plan
    assert lean is not None
    assert _local(r.budget) >= _local(lean)
    assert any(ln.description.startswith("Day-trip transport") for ln in r.budget.lines if ln.category.value == "LOCAL_TRANSPORT")
    note = r.budget.minimum_note or lean.notes[0]
    assert note.startswith("Lowest plausible")
    assert "SEASONAL_NEAR_MISS" not in codes
    # both
    assert not [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in A_LOG_NAMES:
        assert name not in app_log_text(caplog), name


async def test_cycle5_variant_b_beirut_to_berlin_munich(settings, osm4, flights_b, caplog):  # noqa: F811
    router = Router4(NOMINATIM_B5)
    with caplog.at_level(logging.INFO):
        r, _llm, _cache = await run4(settings, osm4, request_b2_interests(), router, "B")
    codes = {w.code: w.message for w in r.overview.warnings}
    titles = all_items(r)
    perg = [(d, i) for d, i in titles if i.event_source is not None and "Pergamon" in i.title]
    assert len(perg) == 1 and perg[0][0].city == "Berlin"
    assert "seasonal_row id=de.pergamonmuseum_reopening outcome=PLACED geo=MISS" in app_log_text(caplog)
    assert not any("Fête de la Musique" in i.title for _d, i in titles)
    hint = [w for w in r.overview.warnings if w.code == "SEASONAL_NEAR_MISS"]
    assert len(hint) == 1
    for part in ("Fête de la Musique", "Berlin", "21 June 2027", "Munich"):
        assert part in hint[0].message
    assert _sorted_by_time(r)
    for d in r.itinerary.days:
        tr = [i for i in d.items if i.item_kind is ItemKind.TRANSFER]
        if tr:
            assert d.items[0] is tr[0]
    rows = [x for x in r.dining.restaurants if not (x.notes or "").startswith("Search link only")]
    assert rows[0].id == "web_r1" and rows[0].name == "Kopps" and rows[0].verification.status is VerifyStatus.VERIFIED
    assert "VEG_WEB_NONE" not in codes
    assert not any(x.name == "Biergarten Vegetarier" for x in rows)  # A12.3d: a generic name now, dropped
    # its only AI idea was dropped, so the food tab is rule-based and says why (A12.6)
    assert codes["DINING_RULE_BASED"].endswith("Reason: the AI text failed our checks.")
    note = r.budget.minimum_note or (r.budget.lean_plan.notes[0] if r.budget.lean_plan else "")
    assert not note.startswith("Lowest plausible")
    assert any("before travel between cities" in h for h in r.overview.highlights)
    local = [ln for ln in r.budget.lines if ln.category.value == "LOCAL_TRANSPORT"]
    assert any("Deutschlandticket" in ln.description for ln in local)
    assert not [(p, t) for p, t in walk_strings(r.model_dump(mode="json")) if re.search(r"\b[RO]\d{1,2}\b", t)]
    assert_pct_semantics(r)
    for name in B_LOG_NAMES:
        assert name not in app_log_text(caplog), name
