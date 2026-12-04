"""A14 snapshot (T10): the Crete brief of the cycle-7 review on the whole hybrid pipeline, on classic and graph.

Two adults (EG and US passports, residence EG), Cairo to Rethymno, 20 Oct to 5 Nov 2027, USD 3400 TOTAL covering food,
activities and local transport, the stay already arranged, three days already planned. Hand-written fixtures only.

Deviation from the plan text: the skip dates are 21, 24 and 29 Oct (days 2, 5 and 10), because the plan's 20 Oct is the
arrival day, which A14.5.1 rejects.
"""

from __future__ import annotations

import logging

import pytest

from .crete_c8 import crete_request
from .test_plan_snapshot_cycle4 import (  # noqa: F401  (fixtures and helpers)
    Router4,
    all_items,
    app_log_text,
    flights_a,
    osm4,
    run4,
)
from .test_plan_snapshot_cycle5 import NOMINATIM_A5

pytestmark = pytest.mark.usefixtures("orchestrator_cls")  # classic and graph

SKIP = ["2027-10-21", "2027-10-24", "2027-10-29"]


async def test_cycle8_crete_brief(settings, osm4, flights_a, caplog):  # noqa: F811
    req = crete_request(extra_prefs={"arranged": True}, dates_extra={"skip_dates": SKIP})
    with caplog.at_level(logging.INFO):
        r, _llm, _cache = await run4(settings, osm4, req, Router4(NOMINATIM_A5), "A")
    # the stay is arranged: no hotel rows, one zero-cost accommodation line
    assert all(not s.recommendations for s in r.hotels.city_stays)
    acc = [ln for ln in r.budget.lines if ln.category.value == "ACCOMMODATION"]
    assert len(acc) == 1 and acc[0].amount.amount == 0
    # three days already planned
    planned = [d.day_number for d in r.itinerary.days if d.items and d.items[0].title == "Already planned by you"]
    assert planned == [2, 5, 10]
    # tier from the ground budget without the hotel share
    assert r.budget.cost_tier is not None and r.budget.cost_tier.value == "MID"
    assert r.budget.total_in_scope is not None and int(r.budget.total_in_scope.amount) == 2418
    # flights search Cairo to Chania, not "no airport"
    assert r.flights.search_params.origin_iata == "CAI" and r.flights.search_params.destination_iata == "CHQ"
    assert not any(w.code == "FLIGHT_NO_AIRPORT" for w in r.overview.warnings)
    # traveller B (US passport): the US row is not shipped, so the answer is unknown; traveller A (EG) has the draft row
    by_ref = {t.traveler_ref: t for t in r.visa.per_traveler}
    assert by_ref["t1"].requirement.value == "VISA_REQUIRED"
    assert by_ref["t2"].requirement.value == "UNKNOWN"
    # the rule-based overview may state the figure; an AI overview may not (test_synth_budget_c8 covers the rejection)
    assert "Budget status: UNDER" in " ".join([r.overview.summary or "", *r.overview.highlights])
