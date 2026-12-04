"""A14.5.3: `dates.skip_dates` (agent side).

Deviation from the plan text: the plan's example skip dates (20, 24 and 29 October) include the first day of the trip, which
A14.5.1 itself rejects (first and last days are travel days). These tests use 21, 24 and 29 October 2027."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
from decimal import Decimal

import pytest

from app.models.common import BudgetItem
from app.models.sections import ItemKind, ItinerarySection
from app.orchestration import fallbacks, tabs
from app.orchestration.fallbacks import deterministic_brief
from app.services import seasonal
from app.services.budget import BudgetCalculator
from app.services.day_plan import SKIP_DAY_TITLE, day_infos, skipped_transfer_dates
from app.services.link_policy import load_official_domains

from .crete_c8 import crete_request
from .test_budget import FakeFx
from .test_plan_snapshot_cycle4 import Router4, flights_a, osm4, run4  # noqa: F401  (fixtures)
from .test_plan_snapshot_cycle5 import NOMINATIM_A5
from .test_plan_snapshot_cycle6 import searx_6
from .test_seasonal import B1, OFF, TAGS_B1, match

SKIPS = ["2027-10-21", "2027-10-24", "2027-10-29"]
SKIP_DAYS = {2, 5, 10}  # day numbers of the three dates (the trip starts on 20 October)
OFFICIAL = load_official_domains()


def _req(skips=SKIPS, **kw):
    return crete_request(dates_extra={"skip_dates": list(skips)} if skips else None, **kw)


def test_day_infos_mark_exactly_the_skip_days():
    brief = deterministic_brief(_req(), OFFICIAL)
    infos = day_infos(brief)
    assert len(infos) == 17
    assert {i.day for i in infos if i.kind == "SKIP"} == SKIP_DAYS
    assert infos[0].kind == "ARRIVAL" and infos[-1].kind == "DEPARTURE"
    sec = fallbacks.itinerary_fallback(_req(), brief, OFFICIAL)
    for d in sec.days:
        if d.day_number in SKIP_DAYS:
            (item,) = d.items
            assert item.id == f"fb{d.day_number}s" and item.title == "Already planned by you" == SKIP_DAY_TITLE
            assert item.item_kind is ItemKind.FREE_TIME and item.place is None and item.estimated_cost is None
            assert item.booking_link is None and item.description is None
        else:
            assert d.items and d.items[0].title != SKIP_DAY_TITLE


def test_no_skip_day_reaches_the_model(settings):
    req = _req()
    brief = deterministic_brief(req, OFFICIAL)
    settings = settings.model_copy(update={"itinerary_ai_max_days": 30, "itinerary_chunk_days": 5})
    plan = tabs.itinerary_plan(req, brief, settings)
    assert plan.n_gen == 14 and not (set(plan.gen_days) & SKIP_DAYS)
    chunks = tabs.itinerary_chunks(plan, settings)
    assert sorted(d for c in chunks for d in c) == plan.gen_days and len(chunks) == 3
    for days in chunks:
        payload = tabs.itinerary_chunk_payload(plan, days)
        assert {d["day"] for d in payload["days"]} == set(days) and not ({d["day"] for d in payload["days"]} & SKIP_DAYS)
        system, user = tabs.build_itinerary_chunk_prompt(plan, days, "")
        assert not any(f'"day":{n},' in user for n in SKIP_DAYS)
    whole = json.dumps(plan.payload())
    assert not any(f'"day":{n},' in whole for n in SKIP_DAYS) and '"SKIP"' not in whole
    # a model answer for a skip day is dropped
    raw = json.dumps({"days": [{"day": 2, "theme": "x", "items": [{"time": "MORNING", "title": "Old town walk", "place": "Old town", "note": "n"}]},
                               {"day": 3, "theme": "y", "items": [{"time": "MORNING", "title": "Harbour walk", "place": "Harbour", "note": "n"}]}],
                      "transport_tips": []})
    parsed = tabs.parse_itinerary_days(raw, plan, OFFICIAL)
    assert set(parsed.days) == {3}


async def test_activities_skip_days_and_totals():
    req = _req()
    brief = deterministic_brief(req, OFFICIAL)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief)
    amt = {ln.category: ln.amount.amount for ln in b.lines}
    assert amt[BudgetItem.ACTIVITIES] == Decimal("616.00")  # 22 x 2 x 14 days
    assert amt[BudgetItem.FOOD] == Decimal("1530.00") and amt[BudgetItem.LOCAL_TRANSPORT] == Decimal("272.00")
    assert b.total_in_scope.amount == Decimal("2418.00")
    assert round(float(b.total_in_scope.amount / b.budget_total.amount) * 100) == 71


def test_skip_on_a_transfer_day_keeps_the_transfer():
    base = crete_request()
    base = base.model_copy(update={"destination": base.destination.model_copy(update={"cities": ["Rethymno", "Chania"]})})
    infos0 = day_infos(deterministic_brief(base, OFFICIAL))
    transfer = next(i for i in infos0 if i.kind == "TRANSFER")
    req = crete_request(dates_extra={"skip_dates": [transfer.date.isoformat()]})
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"cities": ["Rethymno", "Chania"]})})
    brief = deterministic_brief(req, OFFICIAL)
    infos = day_infos(brief)
    assert next(i for i in infos if i.day == transfer.day).kind == "TRANSFER"
    assert skipped_transfer_dates(brief) == [transfer.date]
    assert not any(i.kind == "SKIP" for i in infos)


def test_seasonal_items_never_land_on_a_skip_day():
    ms = match(["nl.bloemencorso_bollenstreek"], B1, [("Amsterdam", "NL")], TAGS_B1)
    window = {dt.date(2027, 4, 14) + dt.timedelta(days=k) for k in range(5)}
    marked = [dataclasses.replace(i, kind="SKIP") if i.date in window else i for i in B1]
    sec = ItinerarySection(days=[fallbacks.rule_day(i, OFFICIAL, []) for i in marked])
    out: dict[str, str] = {}
    ms2 = seasonal.matches([m.row for m in ms], marked, [("Amsterdam", "NL")], TAGS_B1)
    n = seasonal.place_in_city(sec, [(m, None) for m in ms2], marked, {"amsterdam": (52.3676, 4.9041)}, OFF, [], min_km=12, outcomes=out)
    assert n == 0 or all(d.date not in window for d in sec.days for i in d.items if i.item_kind is ItemKind.EVENT)
    assert not any(i.item_kind is ItemKind.EVENT for d in sec.days if d.date in window for i in d.items)


def test_rule_helpers_leave_skip_days_alone(settings):
    brief = deterministic_brief(_req(), OFFICIAL)
    infos = day_infos(brief)
    sec = fallbacks.itinerary_fallback(_req(), brief, OFFICIAL)
    d = next(x for x in sec.days if x.day_number == 2)
    tabs._rule_fill(d, next(i for i in infos if i.day == 2), tabs.itinerary_plan(_req(), brief, settings), OFFICIAL, [])
    assert [i.title for i in d.items] == [SKIP_DAY_TITLE]
    nearby = {"rethymno": []}
    assert tabs.ensure_day_trip(sec, infos, nearby, 1, OFFICIAL, []) == 0
    first_full = next(i for i in infos if i.kind == "FULL")
    assert first_full.day == 3


@pytest.mark.usefixtures("orchestrator_cls")
async def test_pipeline_skip_days_and_log_count_only(settings, osm4, flights_a, caplog):  # noqa: F811
    req = _req()
    with caplog.at_level(logging.DEBUG):
        r, llm, _ = await run4(settings, osm4, req, Router4(NOMINATIM_A5), "A", searx=searx_6)
    skipped = [d for d in r.itinerary.days if d.items and d.items[0].title == SKIP_DAY_TITLE]
    assert {d.day_number for d in skipped} == SKIP_DAYS and all(len(d.items) == 1 for d in skipped)
    assert {d.day_number for d in r.itinerary.days} == set(range(1, 18))
    text = "\n".join(rec.getMessage() for rec in caplog.records) + caplog.text
    for s in SKIPS:
        assert s not in text.replace("2027-10-21T", "")  # no skip date string in any log record
    assert "skip_dates count=3" in text
    assert r.budget.total_in_scope.amount == Decimal("2418.00")
    assert not any(SKIP_DAY_TITLE in str(m.get("content")) for m in getattr(llm, "seen", []))
