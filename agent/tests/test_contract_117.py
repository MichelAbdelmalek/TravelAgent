"""Contract 1.17: fare picks and fare search on FlightSection (additive, server-only)."""

import json
import re
from pathlib import Path

from app.llm.schema import tool_schema
from app.models.result import PlanResult
from app.models.sections import FarePickLabel, FareSource, FlightSection, PriceBasis

from .conftest import load_example

SPEC = (Path(__file__).resolve().parents[2] / "contracts" / "openapi.yaml").read_text()


def _schema_block(name: str) -> str:
    m = re.search(rf"^    {name}:\n(.*?)(?=^    [A-Za-z]+:\n)", SPEC, re.S | re.M)
    assert m, name
    return m.group(1)


def _pick(i: int) -> dict:
    return {
        "id": f"fp_{i}",
        "source": "AVIASALES_CACHED",
        "price_basis": "OBSERVED_UNVERIFIED",
        "price_per_person": {"amount": 300 + i, "currency": "USD"},
        "outbound": {"from_iata": "BEY", "to_iata": "BER"},
    }


def test_openapi_version_117_and_schemas():
    assert 'version: "1.20"' in SPEC
    for name in ("FarePick", "FareLeg", "FareSearch", "FareSkip"):
        assert "1.17, server-only" in _schema_block(name)
    fs = _schema_block("FlightSection")
    assert "fare_picks: { type: array, maxItems: 3" in fs and "fare_search:" in fs
    assert "AVIASALES_CACHED" in SPEC and "BEST_BALANCE" in SPEC and "PARTY_HAS_MINORS" in SPEC


def test_example_117_parses_with_picks():
    r = PlanResult.model_validate(load_example("plan_result_1_17.json"))
    picks = r.flights.fare_picks
    assert len(picks) == 3 and picks[0].labels == [FarePickLabel.BEST_BALANCE, FarePickLabel.NON_STOP]
    assert all(p.source == FareSource.AVIASALES_CACHED and p.price_basis == PriceBasis.OBSERVED_UNVERIFIED for p in picks)
    assert all(p.book_link and p.book_link.url.startswith("https://www.aviasales.com/") for p in picks)
    assert r.flights.fare_search.answered == [FareSource.AVIASALES_CACHED]


def test_example_117_search_params_match_the_picks():
    """M9: picks are never produced for an open-jaw search, so the example must not describe one."""
    r = PlanResult.model_validate(load_example("plan_result_1_17.json"))
    sp = r.flights.search_params
    assert sp.trip_type.value == "ROUND_TRIP" and not sp.return_origin_iata
    assert all((p.outbound.from_iata, p.outbound.to_iata) == (sp.origin_iata, sp.destination_iata) for p in r.flights.fare_picks)
    assert sp.children == 0 and sp.infants == 0  # Aviasales cached fares are not used for a party with minors


def test_fare_picks_capped_at_three():
    s = FlightSection.model_validate({"fare_picks": [_pick(i) for i in range(5)]})
    assert [p.id for p in s.fare_picks] == ["fp_0", "fp_1", "fp_2"]


def test_fare_fields_hidden_from_llm_schema():
    schema = json.dumps(tool_schema(FlightSection))
    assert "fare_picks" not in schema and "fare_search" not in schema


def test_old_examples_still_parse():
    for n in ("plan_result_1_16.json", "plan_result_1_12.json"):
        assert PlanResult.model_validate(load_example(n)).flights.fare_picks == []
