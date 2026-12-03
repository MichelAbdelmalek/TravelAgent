"""A9.10c: the shared claims check for the overview and the flights summary."""

import json

from app.orchestration import synthesizer as syn


def _facts(**pick):
    base = {"carriers": ["EW"], "price": {"amount": "559.94", "currency": "USD"}, "figure_basis": "FLOOR",
            "outbound_stops": 0, "return_stops": None}
    base.update(pick)
    return json.dumps({"picks": {"cheapest": base, "best_value": None}})


def test_flights_summary_nonstop_rejected_open_jaw():
    text = "The cheapest pick is a non-stop route at an estimate of about 559 USD."
    assert syn.validate_flights_summary(text, _facts()) is None  # return_stops None


def test_flights_summary_nonstop_accepted_when_both_ways_nonstop():
    text = "The cheapest pick is a non-stop route, an estimate of about 559 USD."
    assert syn.validate_flights_summary(text, _facts(return_stops=0)) == text


def test_flights_summary_floor_price_rejected():
    assert syn.validate_flights_summary("The pick has an unverified price of $559.94 for the trip.", _facts()) is None


def test_flights_summary_floor_estimate_ok():
    text = "The pick is an estimate of about $559 for the whole trip, based on distance."
    assert syn.validate_flights_summary(text, _facts()) == text


def test_flights_summary_quoted_price_ok():
    text = "The pick costs about 559 USD, an unverified price."
    assert syn.validate_flights_summary(text, _facts(figure_basis="OBSERVED")) == text


def test_overview_uses_shared_check():
    facts = json.dumps({"flights": {"picks": {"cheapest": json.loads(_facts())["picks"]["cheapest"]}}})
    assert not syn.overview_consistent("A non-stop flight from Beirut.", facts)
    assert syn.overview_consistent("Flights are an estimate of about 559 USD.", facts)
    assert syn.claims_consistent("x", []) is True
