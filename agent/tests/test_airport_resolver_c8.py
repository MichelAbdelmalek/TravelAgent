"""A14.3: one airport resolver, the nearest-airports map, and a loud message when a stay city has no airport."""

from __future__ import annotations

import hashlib
import shutil

import httpx
import pytest

from app.agents import flights as fl
from app.agents.base import AgentContext
from app.agents.flights import FlightAgent
from app.models.common import Severity
from app.models.request import PlanRequest
from app.orchestration.fallbacks import deterministic_brief
from app.services import country_facts as cf
from app.services import flight_data as fd
from app.services.link_policy import load_official_domains
from app.services.usage import UsageTracker
from app.tools.flight_research import FlightResearchResult
from app.tools.web import WebToolkit

from .crete_c8 import crete_request
from .test_flights_agent_hybrid import DummyRuntime, patch_research


def _ctx_env(settings, req: PlanRequest):
    official = load_official_domains()
    return official, deterministic_brief(req, official)


async def _run(settings, monkeypatch, req):
    official, brief = _ctx_env(settings, req)
    patch_research(monkeypatch, FlightResearchResult(missing=["no_data"]))
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official)
        return await FlightAgent(ctx).build_deterministic(req, brief)


async def test_rethymno_resolves_to_chania(settings, monkeypatch):
    req = crete_request()
    official, brief = _ctx_env(settings, req)
    assert fl._with_airports(brief).arrival_airport_iata == "CHQ"
    res = await _run(settings, monkeypatch, req)
    sec = res.section_model
    assert sec.search_params.destination_iata == "CHQ" and sec.search_params.origin_iata == "CAI"
    joined = " ".join(ln.url for ln in sec.search_links)
    assert "CAI" in joined and "CHQ" in joined
    assert any("Heraklion" in t for t in sec.tips)
    assert not any(w.code == "FLIGHT_NO_AIRPORT" for w in res.warnings)


async def test_unknown_village_fails_loud(settings, monkeypatch):
    req = crete_request()
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"cities": ["Zzyzx Village"]})})
    res = await _run(settings, monkeypatch, req)
    sec = res.section_model
    (w,) = [w for w in res.warnings if w.code == "FLIGHT_NO_AIRPORT"]
    assert w.severity == Severity.INFO
    assert w.message == "No airport is known for Zzyzx Village; flights were not searched. Compare fares on the search links."
    assert sec.search_params.destination_iata is None
    assert sec.picks_summary == w.message
    for ln in sec.search_links:
        assert "to%20&" not in ln.url and not ln.url.rstrip("/").endswith("to")


def test_nearest_airports_loader_rejects_unknown_code(tmp_path):
    for f in ("country_facts.yaml", "CHECKSUMS"):
        shutil.copy(cf._DATA_DIR / f, tmp_path / f)
    text = (tmp_path / "country_facts.yaml").read_text().replace("[CHQ, HER]", "[CHQ, XXX]")
    assert "XXX" in text
    (tmp_path / "country_facts.yaml").write_text(text)
    sums = [ln for ln in (tmp_path / "CHECKSUMS").read_text().splitlines() if "country_facts.yaml" not in ln]
    sums.append(hashlib.sha256(text.encode()).hexdigest() + "  country_facts.yaml")
    (tmp_path / "CHECKSUMS").write_text("\n".join(sums) + "\n")
    with pytest.raises(cf.CountryFactsError):
        cf._load(str(tmp_path))
    assert cf.get("GR", tmp_path) is None  # fail closed


def test_nearest_airports_loader_rejects_other_country(tmp_path):
    for f in ("country_facts.yaml", "CHECKSUMS"):
        shutil.copy(cf._DATA_DIR / f, tmp_path / f)
    text = (tmp_path / "country_facts.yaml").read_text().replace("[CHQ, HER]", "[CHQ, BEY]")
    (tmp_path / "country_facts.yaml").write_text(text)
    sums = [ln for ln in (tmp_path / "CHECKSUMS").read_text().splitlines() if "country_facts.yaml" not in ln]
    sums.append(hashlib.sha256(text.encode()).hexdigest() + "  country_facts.yaml")
    (tmp_path / "CHECKSUMS").write_text("\n".join(sums) + "\n")
    with pytest.raises(cf.CountryFactsError):
        cf._load(str(tmp_path))


def test_city_coords_stays_exact():
    assert fd.city_coords("Rethymno", "GR") is None
    assert fd.airport_for_stay("Rethymno", "GR").iata == "CHQ"
    assert [a.iata for a in fd.other_nearby_airports("Rethymno", "GR")] == ["HER"]


def test_diacritic_city_matches():
    assert fd.airport_for_stay("RÉTHYMNO", "GR").iata == "CHQ"
    assert fd.airport_for_stay("Héraklion", "GR").iata == "HER"
    assert fd.airport_for_stay("Zürich", "CH") is None or fd.airport_for_stay("Zürich", "CH").country == "CH"
    assert fd.airport_for_stay("Heraklion", "GR").iata == "HER"
