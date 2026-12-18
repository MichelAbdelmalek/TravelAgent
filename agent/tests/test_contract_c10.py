"""Contract 1.12 (A16): flight evidence fields. All additive and server-only."""

from __future__ import annotations

import re
from pathlib import Path

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import (
    BagsStated,
    FlightOption,
    FlightResearch,
    FlightSection,
    PriceObservation,
    SkipReason,
    StopsBasis,
)

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def test_example_1_12_validates():
    r = PlanResult.model_validate(load_example("plan_result_1_12.json"))
    assert r.contract_version == "1.12"
    o = r.flights.options[0]
    assert o.stops_basis is StopsBasis.STATED and o.price_observations[0].bags is BagsStated.CABIN_ONLY
    assert o.price_observations[0].fx.source == "ECB via Frankfurter"
    assert r.flights.route_info[0].kind.value == "NONSTOP_STATED"
    assert r.flights.research.skipped[0].reason is SkipReason.ROBOTS_DISALLOW
    old = PlanResult.model_validate(load_example("plan_result_1_11.json"))
    assert old.flights.options[0].stops_basis is StopsBasis.UNKNOWN
    assert old.flights.route_info == [] and old.flights.airport_comparison == []


def test_new_fields_server_only():
    for model, names in (
        (PriceObservation, ("carriers", "duration_minutes", "depart_time", "bags", "scope_stated", "fx")),
        (FlightOption, ("stops_basis", "price_median", "observation_count", "arrival_iata")),
        (FlightResearch, ("skipped", "cached", "degraded")),
        (FlightSection, ("route_info", "airport_comparison")),
    ):
        text = str(tool_schema(model))
        for n in names:
            assert f"'{n}'" not in text, (model.__name__, n)


def test_openapi_parity():
    assert 'version: "1.20"' in SPEC
    for enum, schema in ((SkipReason, "SkipReason"), (BagsStated, "BagsStated"), (StopsBasis, "StopsBasis")):
        m = re.search(schema + r": \{ type: string, enum: \[([^\]]+)\]", SPEC)
        assert {x.strip() for x in m.group(1).split(",")} == {k.value for k in enum}


def test_observation_cap_ten():
    obs = [{"amount": {"amount": 100 + i, "currency": "USD"},
            "source": {"url": "https://x.example/", "title": "t", "domain": "x.example", "trust": "COMMERCIAL"}}
           for i in range(12)]
    assert len(FlightOption.model_validate({"price_observations": obs}).price_observations) == 10
