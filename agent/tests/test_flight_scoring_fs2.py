"""Scoring version fs-2 (A2.11.3a): unknown stops cost the same as a known stop and can never win comfort."""

from __future__ import annotations

from decimal import Decimal

from app.models.common import Confidence, Money
from app.models.sections import FlightOption, PriceBasis, PriceScope, StopsBasis
from app.services.flight_scoring import (
    SCORING_VERSION,
    WARN_COMFORT_NOT_DETERMINED,
    score_flights,
)


def usd(x: str) -> Money:
    return Money(amount=Decimal(x), currency="USD")


def real_run_options() -> list[FlightOption]:
    r1 = FlightOption(
        id="R1", carriers=["Turkish Airlines"], stops=1, stops_basis=StopsBasis.STATED, longest_layover_minutes=120, overnight_layover=False,
        red_eye=False, total_duration_minutes=480, duration_is_estimated=False, checked_bags_included=1,
        price=usd("190"), price_basis=PriceBasis.QUOTED,
    )
    r2 = FlightOption(
        id="R2", stops=None, red_eye=False, total_duration_minutes=420, duration_is_estimated=True,
        price=usd("170"), price_low=usd("130"), price_high=usd("217"), price_basis=PriceBasis.ESTIMATED_RANGE,
        price_scope=PriceScope.PER_PERSON,
    )
    return [r1, r2]


def by_id(res, id):
    return next(o for o in res.options if o.id == id)


def test_version_is_fs3():
    assert SCORING_VERSION == "fs-3"  # fs-2 rules for unknown stops were replaced by fs-3 (A16)
    assert score_flights(real_run_options()).scoring.version == "fs-3"


def test_unknown_stops_give_no_comfort_number():
    r = score_flights([FlightOption(id="u", stops=None, red_eye=False, total_duration_minutes=600,
                                    duration_is_estimated=False, price=usd("100"))])
    o = r.options[0]
    assert o.comfort_score is None and o.value_score is None
    assert o.comfort_confidence == Confidence.LOW
    assert "stops" in o.missing


def test_unknown_never_beats_known_one_stop_same_facts():
    known = FlightOption(id="k", stops=1, stops_basis=StopsBasis.STATED, longest_layover_minutes=90, overnight_layover=False, red_eye=False,
                         total_duration_minutes=600, duration_is_estimated=False)
    unk = FlightOption(id="u", stops=None, red_eye=False, total_duration_minutes=600, duration_is_estimated=False)
    r = score_flights([known, unk])
    assert by_id(r, "u").comfort_score is None and by_id(r, "k").comfort_score is not None


def test_real_run_fixture_known_one_stop_wins_comfort():
    r = score_flights(real_run_options())
    assert by_id(r, "R2").comfort_score is None
    assert by_id(r, "R2").comfort_confidence == Confidence.LOW
    assert r.picks.most_comfortable_id == "R1"
    assert not r.warnings


def test_all_unknown_gives_no_most_comfortable_and_warning():
    a = FlightOption(id="a", stops=None, price=usd("100"))
    b = FlightOption(id="b", stops=None, price=usd("120"))
    r = score_flights([a, b])
    assert r.picks.most_comfortable_id is None
    assert WARN_COMFORT_NOT_DETERMINED in r.warnings
    assert r.picks.cheapest_id == "a"
    assert all("most_comfortable" not in str(o.labels).lower() for o in r.options)


def test_unknown_option_excluded_even_when_known_is_low_confidence():
    known_low = FlightOption(id="k", stops=2, stops_basis=StopsBasis.STATED, red_eye=None, price=usd("300"))
    unk = FlightOption(id="u", stops=None, red_eye=False, total_duration_minutes=300, duration_is_estimated=False)
    r = score_flights([known_low, unk])
    assert r.picks.most_comfortable_id == "k"
