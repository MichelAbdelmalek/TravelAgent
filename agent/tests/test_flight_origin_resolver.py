"""Flight multi-airport, task 1: the origin airport is resolved from the origin city (explicit airport_iata wins)."""

from __future__ import annotations

from app.orchestration.fallbacks import deterministic_brief, origin_iata_for
from app.services import flight_data as fd
from app.services.link_policy import load_official_domains

from .test_budget_incomplete import make_req


def test_resolver_known_cities():
    assert fd.resolve_origin_airport("Beirut", "LB").iata == "BEY"
    assert fd.resolve_origin_airport("Cairo", "EG").iata == "CAI"


def test_resolver_never_guesses():
    assert fd.resolve_origin_airport("Atlantis", "EG") is None
    assert fd.resolve_origin_airport(None, "EG") is None
    assert fd.resolve_origin_airport("Cairo", None) is None


def _req(city, iata, country="EG"):
    req = make_req()
    return req.model_copy(update={
        "origin": req.origin.model_copy(update={"city": city, "airport_iata": iata}),
        "residence": req.residence.model_copy(update={"country": country}),
    })


def test_city_only_origin_resolves():
    req = _req("Cairo", None)
    assert origin_iata_for(req) == "CAI"
    assert deterministic_brief(req, load_official_domains()).origin_iata == "CAI"


def test_explicit_airport_wins():
    req = _req("Cairo", "HBE")
    assert origin_iata_for(req) == "HBE"
    assert deterministic_brief(req, load_official_domains()).origin_iata == "HBE"


def test_unknown_city_stays_none():
    assert origin_iata_for(_req("Atlantis", None)) is None


def test_city_name_shared_by_two_countries_stays_unknown():
    # San Jose exists in US and CR: the request has no origin country, so never guess from the residence country
    assert fd.resolve_origin_airport("San Jose", "US") is None
    assert fd.resolve_origin_airport("San Jose", "CR") is None
    assert origin_iata_for(_req("San Jose", None, country="US")) is None
    assert origin_iata_for(_req("San Jose", "SJO", country="US")) == "SJO"  # explicit code still wins
