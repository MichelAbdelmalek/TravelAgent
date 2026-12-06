"""Scoring version fs-3 (A16.ASK 4): no number where data is missing."""

from __future__ import annotations

from decimal import Decimal

from app.models.common import Money
from app.models.sections import FlightOption, StopsBasis
from app.services.flight_scoring import score_flights


def usd(x: str) -> Money:
    return Money(amount=Decimal(x), currency="USD")


def test_no_comfort_when_stops_not_stated():
    o = score_flights([FlightOption(id="a", stops=None, price=usd("100"))]).options[0]
    assert o.comfort_score is None


def test_no_value_without_comfort():
    r = score_flights([FlightOption(id="a", stops=None, price=usd("100"))])
    assert r.options[0].value_score is None and r.picks.best_value_id is None


def test_assumed_hub_not_scored():
    o = FlightOption(id="a", stops=1, stops_basis=StopsBasis.ASSUMED_HUB, via_iata=["DOH"], price=usd("100"))
    s = score_flights([o]).options[0]
    assert s.comfort_score is None and s.value_score is None
    assert "assumed" in " ".join(s.reasons).lower()


def test_estimated_duration_not_scored():
    stated = dict(stops=0, stops_basis=StopsBasis.STATED, total_duration_minutes=180, price=usd("100"), red_eye=False)
    est = score_flights([FlightOption(id="a", duration_is_estimated=True, **stated)]).options[0]
    real = score_flights([FlightOption(id="a", duration_is_estimated=False, **stated)]).options[0]
    assert est.duration_score is None and real.duration_score == 100
    assert est.comfort_score is not None and est.value_score is not None
