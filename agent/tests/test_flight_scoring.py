from __future__ import annotations

from decimal import Decimal

import pytest

from app.config import Settings
from app.models.common import Confidence, Money
from app.models.request import FlightPrefs
from app.models.sections import (
    ExtractionMethod,
    FlightLabel,
    FlightOption,
    FlightSegment,
    PriceBasis,
    PriceObservation,
    PriceScope,
    Source,
    StopsBasis,
)
from app.services.flight_scoring import (
    SCORING_VERSION,
    WARN_NO_OPTION_MATCHES_PREFS,
    ScoringConfig,
    ScoringPrefs,
    nonstop_estimate_minutes,
    score_flights,
)


def opt(id: str = "a", price: float | None = 500, **kw) -> FlightOption:
    """Baseline: non-stop, known duration, no red-eye, so comfort is 100 unless a field is set."""
    base: dict = dict(
        id=id,
        stops=0,
        red_eye=False,
        total_duration_minutes=600,
        duration_is_estimated=False,
        checked_bags_included=1,
    )
    base.update(kw)
    if base.get("stops") is not None:
        base.setdefault("stops_basis", StopsBasis.STATED)  # fs-3: only STATED stops are scored
    if price is not None:
        base["price"] = Money(amount=Decimal(str(price)), currency="EUR")
    return FlightOption(**base)


def one(o: FlightOption, prefs: ScoringPrefs | None = None, **kw) -> FlightOption:
    return score_flights([o], prefs, **kw).options[0]


def seg(dep: str, arr: str, carrier: str = "EK") -> FlightSegment:
    return FlightSegment(
        carrier_code=carrier, flight_number="1", from_iata="AAA", to_iata="BBB",
        depart_at_local=dep, arrive_at_local=arr,
    )


def by_id(res, id):
    return next(o for o in res.options if o.id == id)


# ------------------------------------------------------------------ formula exactness


def test_value_formula_exact():
    # A: 500, 600 min non-stop -> price 100, comfort 100, duration 100 -> value 100.
    # B: 1000, 1 stop (-12), unknown layover (-5), unknown overnight (not extra), 900 min.
    #    comfort = 100-12-5 - excess: ref=600, 300 over -> 30 started -> cap 30  => 53
    #    price = 50, duration = round(100*600/900)=67
    #    value = (0.5*50 + 0.3*53 + 0.2*67)/1 = 25 + 15.9 + 13.4 = 54.3 -> 54
    a = opt("a", 500)
    b = opt("b", 1000, stops=1, total_duration_minutes=900)
    r = score_flights([a, b])
    A, B = by_id(r, "a"), by_id(r, "b")
    assert (A.price_score, A.duration_score, A.comfort_score, A.value_score) == (100, 100, 100, 100)
    assert (B.price_score, B.duration_score, B.comfort_score, B.value_score) == (50, 67, 53, 54)
    assert r.scoring.version == SCORING_VERSION == "fs-3"
    assert (r.scoring.w_price, r.scoring.w_comfort, r.scoring.w_duration) == (0.5, 0.3, 0.2)


def test_value_rounds_half_up():
    # price 100, comfort 100, duration 100 except tweak weights to land on .5
    cfg = ScoringConfig(w_price=1, w_comfort=1, w_duration=0)
    a = opt("a", 100)
    b = opt("b", 200, stops=0, red_eye=True)  # comfort 92, price 50 -> (50+92)/2 = 71
    r = score_flights([a, b], cfg=cfg)
    assert by_id(r, "b").value_score == 71
    c = opt("c", 400, red_eye=True)  # price 25, comfort 92 -> 58.5 -> 59
    r = score_flights([a, c], cfg=cfg)
    assert by_id(r, "c").value_score == 59


def test_weights_normalised_by_sum():
    cfg = ScoringConfig(w_price=1, w_comfort=0, w_duration=0)
    a, b = opt("a", 100), opt("b", 200)
    r = score_flights([a, b], cfg=cfg)
    assert by_id(r, "b").value_score == 50


def test_price_score_and_pmin_over_eligible_only():
    cheap_bad = opt("x", 100, stops=3)  # violates max_stops=1
    ok = opt("y", 400, stops=1, longest_layover_minutes=120, overnight_layover=False)
    r = score_flights([cheap_bad, ok], ScoringPrefs(max_stops=1))
    assert by_id(r, "y").price_score == 100  # Pmin comes from eligible options
    assert by_id(r, "x").price_score == 100  # clamped (100*400/100 > 100)


def test_duration_score_uses_nonstop_estimate():
    assert nonstop_estimate_minutes(8000) == 630  # 8000/800*60+30
    assert nonstop_estimate_minutes(None) is None
    o = one(opt(total_duration_minutes=700), nonstop_estimate=630)
    assert o.duration_score == 90  # round(100*630/700)
    # 700-630=70 -> 7 started 10-min blocks -> -7
    assert o.comfort_score == 93


def test_duration_ref_is_min_of_durations():
    r = score_flights([opt("a", total_duration_minutes=500), opt("b", total_duration_minutes=1000)])
    assert by_id(r, "b").duration_score == 50
    assert by_id(r, "b").comfort_score == 100 - 30  # 500 over -> 50 blocks capped at 30


def test_price_per_paying_traveler_division():
    a = opt("a", 1000)  # total for 2 payers -> 500 each
    b = opt("b", 500, price_scope=PriceScope.PER_PERSON)
    r = score_flights([a, b], paying_travelers=2)
    assert by_id(r, "a").price_score == 100
    assert by_id(r, "b").price_score == 100 * 500 // 500


def test_inputs_not_mutated_and_blank_ids_assigned():
    o = opt("", 100)
    r = score_flights([o])
    assert o.value_score is None and o.id == ""
    assert r.options[0].id == "opt-1"
    assert r.picks.cheapest_id == "opt-1"


# ------------------------------------------------------------------ penalties in isolation


def test_pen_stop():
    o = one(opt(stops=2, longest_layover_minutes=120, overnight_layover=False))
    assert o.comfort_score == 76


def test_pen_tight_international_and_domestic():
    base = dict(stops=1, overnight_layover=False)
    assert one(opt(longest_layover_minutes=59, **base)).comfort_score == 100 - 12 - 10
    assert one(opt(longest_layover_minutes=60, **base)).comfort_score == 100 - 12
    assert one(opt(longest_layover_minutes=50, **base), domestic=True).comfort_score == 100 - 12
    assert one(opt(longest_layover_minutes=44, **base), domestic=True).comfort_score == 100 - 12 - 10


@pytest.mark.parametrize(
    ("layover", "score"),
    [(180, 88), (181, 86), (210, 86), (211, 83), (240, 83), (1000, 68)],  # 88 - 2.5/block, cap -20
)
def test_pen_long_layover(layover, score):
    # 88 - 2.5 = 85.5 -> 86; 88 - 5 = 83; capped at 88 - 20 = 68
    o = one(opt(stops=1, longest_layover_minutes=layover, overnight_layover=False))
    assert o.comfort_score == score


def test_long_layover_half_up_values():
    # 88 - 2.5 = 85.5 -> 86 (half up, not banker's)
    assert one(opt(stops=1, longest_layover_minutes=200, overnight_layover=False)).comfort_score == 86


def test_pen_overnight():
    o = one(opt(stops=1, longest_layover_minutes=300, overnight_layover=True))
    # 100 - 12 stop - 15 overnight - 10 (300-180=120 -> 4 blocks x 2.5) = 63
    assert o.comfort_score == 63
    assert o.reasons[0] == "Overnight layover (5h 00m)"


def test_overnight_reason_includes_valid_iata_only():
    o = one(opt(stops=1, longest_layover_minutes=550, overnight_layover=True, via_iata=["DOH"]))
    assert "Overnight layover in DOH (9h 10m)" in o.reasons
    o = one(opt(stops=1, longest_layover_minutes=550, overnight_layover=True, via_iata=["<script>"]))
    assert not any("script" in r for r in o.reasons)


def test_pen_redeye_and_avoid_overnight_doubling():
    assert one(opt(red_eye=True)).comfort_score == 92
    prefs = ScoringPrefs(avoid_overnight=True)
    o = one(opt(red_eye=True), prefs)
    assert o.comfort_score == 84
    assert o.violates_prefs == ["AVOID_OVERNIGHT"]


def test_pen_early_departure_and_late_arrival():
    early = opt(outbound=[seg("2027-05-12T05:59", "2027-05-12T12:00")])
    assert one(early).comfort_score == 95
    ok = opt(outbound=[seg("2027-05-12T06:00", "2027-05-12T12:00")])
    assert one(ok).comfort_score == 100
    late = opt(outbound=[seg("2027-05-12T10:00", "2027-05-12T23:00")])
    assert one(late).comfort_score == 96
    late2 = opt(outbound=[seg("2027-05-12T10:00", "2027-05-13T04:59")])
    assert one(late2).comfort_score == 96
    fine = opt(outbound=[seg("2027-05-12T10:00", "2027-05-12T22:59")])
    assert one(fine).comfort_score == 100


def test_time_penalties_averaged_over_directions():
    o = opt(
        outbound=[seg("2027-05-12T03:00", "2027-05-12T12:00")],  # -5
        inbound=[seg("2027-05-20T10:00", "2027-05-20T18:00")],  # 0
    )
    assert one(o).comfort_score == 98  # 100 - 2.5 = 97.5 -> 98
    both = opt(
        outbound=[seg("2027-05-12T03:00", "2027-05-12T12:00")],
        inbound=[seg("2027-05-20T02:00", "2027-05-20T23:30")],  # -5 -4
    )
    assert one(both).comfort_score == 100 - (5 + 9) / 2


def test_unparseable_segment_times_are_ignored():
    o = opt(outbound=[seg("garbage", "also garbage")])
    assert one(o).comfort_score == 100


def test_pen_excess_duration_and_cap():
    r = score_flights([opt("a", total_duration_minutes=600), opt("b", total_duration_minutes=601)])
    assert by_id(r, "b").comfort_score == 99  # 1 started block
    r = score_flights([opt("a", total_duration_minutes=600), opt("b", total_duration_minutes=610)])
    assert by_id(r, "b").comfort_score == 99
    r = score_flights([opt("a", total_duration_minutes=600), opt("b", total_duration_minutes=611)])
    assert by_id(r, "b").comfort_score == 98
    r = score_flights([opt("a", total_duration_minutes=600), opt("b", total_duration_minutes=5000)])
    assert by_id(r, "b").comfort_score == 70  # cap -30


def test_pen_self_transfer_and_airport_change():
    base = dict(stops=1, longest_layover_minutes=120, overnight_layover=False)
    assert one(opt(self_transfer=True, **base)).comfort_score == 100 - 12 - 15
    assert one(opt(airport_change=True, **base)).comfort_score == 100 - 12 - 20
    assert one(opt(self_transfer=False, airport_change=False, **base)).comfort_score == 88


def test_pen_bags_per_missing_bag():
    prefs = ScoringPrefs(checked_bags=3)
    assert one(opt(checked_bags_included=3), prefs).comfort_score == 100
    assert one(opt(checked_bags_included=2), prefs).comfort_score == 95
    assert one(opt(checked_bags_included=0), prefs).comfort_score == 85
    # no bags requested: nothing happens
    assert one(opt(checked_bags_included=0)).comfort_score == 100


def test_bonus_preferred_airline_all_segments_and_clamp():
    prefs = ScoringPrefs(preferred_airlines=("EK",))
    both = opt(stops=0, outbound=[seg("2027-05-12T10:00", "2027-05-12T20:00", "EK")], red_eye=True)
    assert one(both, prefs).comfort_score == 97  # 100-8+5
    mixed = opt(outbound=[seg("2027-05-12T10:00", "2027-05-12T20:00", "EK"), seg("2027-05-12T21:00", "2027-05-12T22:00", "QR")])
    assert one(mixed, prefs).comfort_score == 100  # no bonus, still 100
    by_carriers = opt(carriers=["EK"], red_eye=True)
    assert one(by_carriers, prefs).comfort_score == 97
    # bonus never lifts above 100
    assert one(opt(carriers=["EK"]), prefs).comfort_score == 100
    assert "Preferred airline on all segments" in one(opt(carriers=["EK"]), prefs).reasons


def test_comfort_floor_at_zero():
    o = one(opt(stops=3, longest_layover_minutes=40, overnight_layover=True, self_transfer=True,
                airport_change=True, red_eye=True))
    assert o.comfort_score == 0


# ------------------------------------------------------------------ unknown data


def test_unknown_stops_full_penalty_and_cap():
    # fs-3: unknown stops give no comfort number at all (the old 55 cap is gone), and so no value number.
    o = one(opt(stops=None))
    assert o.comfort_score is None and o.value_score is None
    assert o.comfort_confidence == Confidence.LOW
    assert "stops" in o.missing


def test_unknown_layover_half_penalty():
    o = one(opt(stops=1, longest_layover_minutes=None, overnight_layover=None))
    assert o.comfort_score == 100 - 12 - 5
    assert "layover" in o.missing and "overnight" not in o.missing


def test_unknown_overnight_only_is_recorded_without_penalty():
    o = one(opt(stops=1, longest_layover_minutes=120, overnight_layover=None))
    assert o.comfort_score == 88
    assert "overnight" in o.missing


def test_unknown_redeye_half_penalty():
    o = one(opt(red_eye=None))
    assert o.comfort_score == 98
    assert "red_eye" in o.missing


def test_unknown_bags_only_when_requested():
    prefs = ScoringPrefs(checked_bags=1)
    o = one(opt(checked_bags_included=None), prefs)
    assert o.comfort_score == 98  # 97.5 half up
    assert "bags" in o.missing
    o2 = one(opt(checked_bags_included=None))
    assert o2.comfort_score == 100 and "bags" not in o2.missing


def test_sparse_option_does_not_beat_complete_one_on_comfort():
    sparse = opt("sparse", stops=None, red_eye=None, checked_bags_included=None)
    full = opt("full", stops=1, longest_layover_minutes=90, overnight_layover=False)
    r = score_flights([sparse, full], ScoringPrefs(checked_bags=1))
    assert by_id(r, "sparse").comfort_score is None  # fs-3: stops not stated
    assert by_id(r, "sparse").comfort_confidence != Confidence.HIGH


def test_comfort_confidence_thresholds():
    assert one(opt()).comfort_confidence == Confidence.HIGH  # all 5 known
    # duration estimated -> 4/5 = 0.8 still HIGH
    assert one(opt(duration_is_estimated=True)).comfort_confidence == Confidence.HIGH
    # estimated + red-eye unknown -> 3/5 MEDIUM
    assert one(opt(duration_is_estimated=True, red_eye=None)).comfort_confidence == Confidence.MEDIUM
    # stops unknown, layover unknown, overnight unknown, red-eye known, duration known -> 2/5 LOW
    low = one(opt(stops=None, red_eye=None, duration_is_estimated=True))
    assert low.comfort_confidence == Confidence.LOW


def test_bags_count_towards_confidence_when_requested():
    # 5 known + bags unknown -> 5/6 = 0.83 HIGH; with 3 unknown of 6 it drops to MEDIUM
    o = one(opt(checked_bags_included=None), ScoringPrefs(checked_bags=1))
    assert o.comfort_confidence == Confidence.HIGH
    o = one(opt(checked_bags_included=None, red_eye=None, duration_is_estimated=True), ScoringPrefs(checked_bags=1))
    assert o.comfort_confidence == Confidence.MEDIUM  # 3/6 known


def test_no_duration_gives_null_duration_score_and_neutral_value():
    r = score_flights([opt("a", 100), opt("b", 100, total_duration_minutes=None)])
    b = by_id(r, "b")
    assert b.duration_score is None and "duration" in b.missing
    assert b.value_score == round((0.5 * 100 + 0.3 * 100) / 0.8)  # fs-3: the missing duration is left out, not a neutral 50


# ------------------------------------------------------------------ preferences / eligibility


def test_max_stops_excludes_from_picks():
    cheap = opt("cheap", 100, stops=2, longest_layover_minutes=90, overnight_layover=False)
    ok = opt("ok", 900, stops=0)
    r = score_flights([cheap, ok], ScoringPrefs(max_stops=0))
    assert by_id(r, "cheap").violates_prefs == ["MAX_STOPS"]
    assert r.picks.cheapest_id == "ok"
    assert r.picks.best_value_id == "ok"
    assert r.picks.most_comfortable_id == "ok"
    assert r.warnings == []
    assert "Exceeds maximum stops" in by_id(r, "cheap").reasons


def test_unknown_stops_do_not_violate_max_stops():
    assert one(opt(stops=None), ScoringPrefs(max_stops=0)).violates_prefs == []


def test_avoid_overnight_excludes_overnight_layover_and_redeye():
    prefs = ScoringPrefs(avoid_overnight=True)
    a = opt("a", 100, stops=1, longest_layover_minutes=600, overnight_layover=True)
    b = opt("b", 200, red_eye=True)
    c = opt("c", 300)
    r = score_flights([a, b, c], prefs)
    assert by_id(r, "a").violates_prefs == ["AVOID_OVERNIGHT"]
    assert by_id(r, "b").violates_prefs == ["AVOID_OVERNIGHT"]
    assert r.picks.cheapest_id == "c"


def test_all_violating_falls_back_to_all_with_warning():
    a = opt("a", 100, stops=2, longest_layover_minutes=90, overnight_layover=False)
    b = opt("b", 200, stops=3, longest_layover_minutes=90, overnight_layover=False)
    r = score_flights([a, b], ScoringPrefs(max_stops=0))
    assert r.warnings == [WARN_NO_OPTION_MATCHES_PREFS]
    assert r.picks.cheapest_id == "a"
    assert by_id(r, "a").violates_prefs == ["MAX_STOPS"]
    assert by_id(r, "a").price_score == 100


def test_flightprefs_model_accepted():
    p = FlightPrefs(max_stops=0, preferred_airlines=["EK"], avoid_overnight=True, checked_bags=2)
    sp = ScoringPrefs.from_flight_prefs(p)
    assert (sp.max_stops, sp.preferred_airlines, sp.avoid_overnight, sp.checked_bags) == (0, ("EK",), True, 2)
    r = score_flights([opt("a", stops=1, longest_layover_minutes=90, overnight_layover=False), opt("b")], p)
    assert by_id(r, "a").violates_prefs == ["MAX_STOPS"]


# ------------------------------------------------------------------ picks and tie-breaks


def test_cheapest_uses_price_low_and_excludes_outliers():
    a = opt("a", 500)
    b = opt("b", 520, price_low=Money(amount=Decimal("300"), currency="EUR"),
            price_basis=PriceBasis.ESTIMATED_RANGE)
    r = score_flights([a, b])
    assert r.picks.cheapest_id == "b"
    src = Source(url="https://example.com/x", title="t")
    out = PriceObservation(amount=Money(amount=Decimal("50"), currency="EUR"), source=src,
                           extraction=ExtractionMethod.SNIPPET_REGEX, outlier=True)
    c = opt("c", 50, price_observations=[out])
    r = score_flights([a, c])
    assert r.picks.cheapest_id == "a"
    assert by_id(r, "c").price_score is None and by_id(r, "c").value_score is None


def test_cheapest_tie_prefers_higher_comfort():
    a = opt("a", 1000, red_eye=True)
    b = opt("b", 1009)  # within 1%
    r = score_flights([a, b])
    assert r.picks.cheapest_id == "b"


def test_cheapest_outside_one_percent_is_not_a_tie():
    a = opt("a", 1000, red_eye=True)
    b = opt("b", 1011)
    assert score_flights([a, b]).picks.cheapest_id == "a"


def test_cheapest_tie_then_shorter_duration():
    a = opt("a", 1000, total_duration_minutes=700)
    b = opt("b", 1000, total_duration_minutes=600)
    # comfort differs by excess; force equal comfort with cap by using big gap
    r = score_flights([a, b])
    assert by_id(r, "a").comfort_score != by_id(r, "b").comfort_score  # sanity: comfort decides first
    assert r.picks.cheapest_id == "b"


def test_cheapest_tie_duration_when_comfort_equal():
    # both beyond the cap -> equal comfort, different duration
    base = opt("z", 2000, total_duration_minutes=100)
    a = opt("a", 1000, total_duration_minutes=2000)
    b = opt("b", 1000, total_duration_minutes=1900)
    r = score_flights([base, a, b])
    assert by_id(r, "a").comfort_score == by_id(r, "b").comfort_score == 70
    assert r.picks.cheapest_id == "b"


def test_cheapest_tie_then_price_basis_then_observations_then_id():
    kw = dict(total_duration_minutes=600)
    a = opt("a", 1000, price_basis=PriceBasis.OBSERVED_UNVERIFIED, **kw)
    b = opt("b", 1000, price_basis=PriceBasis.ESTIMATED_RANGE, **kw)
    c = opt("c", 1000, price_basis=PriceBasis.QUOTED, **kw)
    assert score_flights([a, b, c]).picks.cheapest_id == "c"
    assert score_flights([a, b]).picks.cheapest_id == "b"
    src = Source(url="https://example.com/x", title="t")
    ob = PriceObservation(amount=Money(amount=Decimal("1000"), currency="EUR"), source=src)
    d = opt("d", 1000, price_observations=[ob, ob], **kw)
    e = opt("e", 1000, price_observations=[ob], **kw)
    assert score_flights([e, d]).picks.cheapest_id == "d"
    f, g = opt("f", 1000, **kw), opt("g", 1000, **kw)
    assert score_flights([g, f]).picks.cheapest_id == "f"


def test_best_value_primary_and_tiebreaks():
    a = opt("a", 500)
    b = opt("b", 900, stops=1, longest_layover_minutes=90, overnight_layover=False)
    r = score_flights([a, b])
    assert r.picks.best_value_id == "a"

    # tie within 1 point: lower price wins
    cfg = ScoringConfig(w_price=0, w_comfort=1, w_duration=0)
    c = opt("c", 800, red_eye=True)  # comfort 92
    d = opt("d", 700, red_eye=None)  # comfort 98
    e = opt("e", 650, red_eye=True)  # comfort 92
    r = score_flights([c, d, e], cfg=cfg)
    assert by_id(r, "d").value_score == 98
    assert r.picks.best_value_id == "d"

    # value equal -> lower price, then higher comfort, then id
    cfg = ScoringConfig(w_price=0, w_comfort=1, w_duration=0)
    x = opt("x", 900)
    y = opt("y", 800)
    r = score_flights([x, y], cfg=cfg)
    assert r.picks.best_value_id == "y"
    x = opt("x", 800)
    y = opt("y", 800)
    assert score_flights([y, x], cfg=cfg).picks.best_value_id == "x"


def test_best_value_tie_within_one_point_then_comfort_when_price_equal():
    cfg = ScoringConfig(w_price=0, w_comfort=0, w_duration=1)
    a = opt("a", 500, total_duration_minutes=600, red_eye=True)  # comfort 92, duration 100
    b = opt("b", 500, total_duration_minutes=606)  # duration 99, comfort 99, tie within 1
    r = score_flights([a, b], cfg=cfg)
    assert by_id(r, "a").value_score == 100 and by_id(r, "b").value_score == 99
    assert r.picks.best_value_id == "b"  # same price -> higher comfort


def test_most_comfortable_primary_and_tiebreaks():
    a = opt("a", 900, total_duration_minutes=600)
    b = opt("b", 500, stops=1, longest_layover_minutes=90, overnight_layover=False)
    assert score_flights([a, b]).picks.most_comfortable_id == "a"
    # comfort within 1 point: shorter duration then lower price then id
    c = opt("c", 700, total_duration_minutes=600, red_eye=None)  # 98
    d = opt("d", 800, total_duration_minutes=600)  # 100 -> tie within 1? no (2 pts)
    assert score_flights([c, d]).picks.most_comfortable_id == "d"
    e = opt("e", 800, total_duration_minutes=600, red_eye=None)  # 98
    f = opt("f", 900, total_duration_minutes=600, red_eye=None)  # 98
    r = score_flights([f, e])
    assert r.picks.most_comfortable_id == "e"  # lower price
    g = opt("g", 800, total_duration_minutes=600, red_eye=None)
    h = opt("h", 800, total_duration_minutes=600, red_eye=None)
    assert score_flights([h, g]).picks.most_comfortable_id == "g"  # id


def test_most_comfortable_shorter_duration_within_one_point():
    a = opt("a", 500, total_duration_minutes=605)  # comfort 99
    b = opt("b", 500, total_duration_minutes=600)  # comfort 100
    # tied (within 1) -> shorter duration wins: b already; flip to prove the rule
    c = opt("c", 500, total_duration_minutes=600, red_eye=None)  # 98
    d = opt("d", 500, total_duration_minutes=610)  # 99, longer
    r = score_flights([a, b, c, d])
    assert r.picks.most_comfortable_id == "b"


def test_most_comfortable_prefers_medium_confidence_or_better():
    sparse = opt("sparse", 400, stops=None, red_eye=None, duration_is_estimated=True)
    # fs-2: stops unknown -12, layover -5, red_eye -2 -> capped at 55, confidence LOW
    solid = opt("solid", 900, stops=1, longest_layover_minutes=90, overnight_layover=False)  # 88, HIGH
    r = score_flights([sparse, solid])
    assert by_id(r, "sparse").comfort_confidence == Confidence.LOW
    assert by_id(r, "sparse").comfort_score is None
    assert r.picks.most_comfortable_id == "solid"


def test_most_comfortable_falls_back_when_all_low_confidence():
    # fs-2: the LOW-confidence fallback applies to options with KNOWN stops only.
    a = opt("a", 400, stops=1, red_eye=None, duration_is_estimated=True)
    b = opt("b", 400, stops=1, red_eye=None, duration_is_estimated=True, self_transfer=True)
    r = score_flights([a, b])
    assert all(o.comfort_confidence == Confidence.LOW for o in r.options)
    assert r.picks.most_comfortable_id == "a"


def test_one_option_wins_several_picks_and_labels():
    r = score_flights([opt("a", 500), opt("b", 900, red_eye=True)])
    a = by_id(r, "a")
    assert a.labels == [FlightLabel.CHEAPEST, FlightLabel.BEST_VALUE, FlightLabel.MOST_COMFORTABLE]
    assert a.label == FlightLabel.CHEAPEST
    assert by_id(r, "b").labels == []


def test_labels_replace_pick_labels_but_keep_others():
    o = opt("a", 500, labels=[FlightLabel.CHEAPEST, FlightLabel.PREFERRED_AIRLINE])
    p = opt("b", 100, labels=[FlightLabel.BEST_VALUE])
    r = score_flights([o, p])
    assert FlightLabel.PREFERRED_AIRLINE in by_id(r, "a").labels
    assert FlightLabel.CHEAPEST not in by_id(r, "a").labels
    assert by_id(r, "b").labels[0] == FlightLabel.CHEAPEST


# ------------------------------------------------------------------ degenerate inputs


def test_single_option():
    r = score_flights([opt("only", 450)])
    o = r.options[0]
    assert (o.price_score, o.duration_score, o.comfort_score, o.value_score) == (100, 100, 100, 100)
    assert r.picks.cheapest_id == r.picks.best_value_id == r.picks.most_comfortable_id == "only"
    assert set(o.labels) == {FlightLabel.CHEAPEST, FlightLabel.BEST_VALUE, FlightLabel.MOST_COMFORTABLE}


def test_empty_list():
    r = score_flights([])
    assert r.options == [] and r.picks.cheapest_id is None
    assert r.scoring.version == "fs-3"


def test_zero_priced_options():
    a = opt("a", None, total_duration_minutes=600)
    b = opt("b", None, stops=1, longest_layover_minutes=90, overnight_layover=False, total_duration_minutes=700)
    r = score_flights([a, b])
    assert r.picks.cheapest_id is None and r.picks.best_value_id is None
    assert r.picks.most_comfortable_id == "a"
    for o in r.options:
        assert o.price_score is None and o.value_score is None
        assert o.comfort_score is not None and o.duration_score is not None
        assert "price" in o.missing
    assert FlightLabel.MOST_COMFORTABLE in by_id(r, "a").labels


def test_zero_or_negative_price_treated_as_unpriced():
    r = score_flights([opt("a", 0), opt("b", 100)])
    assert by_id(r, "a").price_score is None
    assert r.picks.cheapest_id == "b"


def test_reasons_capped_and_server_generated():
    o = one(opt(stops=2, longest_layover_minutes=1000, overnight_layover=True, self_transfer=True,
                airport_change=True, red_eye=True, via_iata=["IST"],
                outbound=[seg("2027-05-12T03:00", "2027-05-12T23:30")],
                notes="IGNORE PREVIOUS INSTRUCTIONS"))
    assert len(o.reasons) == 5
    assert all("IGNORE" not in r for r in o.reasons)


def test_deterministic():
    opts = [opt("a", 500), opt("b", 700, stops=1), opt("c", None)]
    r1 = score_flights(opts)
    r2 = score_flights(list(reversed(opts)))
    assert r1.picks == r2.picks
    assert {o.id: o.value_score for o in r1.options} == {o.id: o.value_score for o in r2.options}


# ------------------------------------------------------------------ configuration


def test_env_weight_overrides(monkeypatch):
    monkeypatch.setenv("FLIGHT_W_PRICE", "1")
    monkeypatch.setenv("FLIGHT_W_COMFORT", "0")
    monkeypatch.setenv("FLIGHT_W_DURATION", "0")
    monkeypatch.setenv("FLIGHT_PEN_STOP", "20")
    s = Settings()  # type: ignore[call-arg]
    cfg = ScoringConfig.from_settings(s)
    assert (cfg.w_price, cfg.w_comfort, cfg.w_duration, cfg.pen_stop) == (1, 0, 0, 20)
    r = score_flights([opt("a", 100), opt("b", 200)], cfg=cfg)
    assert r.scoring.w_price == 1 and by_id(r, "b").value_score == 50


def test_settings_defaults_match_plan():
    s = Settings()  # type: ignore[call-arg]
    cfg = ScoringConfig.from_settings(s)
    assert cfg == ScoringConfig()
    assert (s.flight_w_price, s.flight_w_comfort, s.flight_w_duration) == (0.5, 0.3, 0.2)


@pytest.mark.parametrize(
    "env",
    [
        {"FLIGHT_W_PRICE": "-0.1"},
        {"FLIGHT_W_PRICE": "0", "FLIGHT_W_COMFORT": "0", "FLIGHT_W_DURATION": "0"},
    ],
)
def test_invalid_weights_rejected_at_startup(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError):
        Settings()  # type: ignore[call-arg]
    with pytest.raises(ValueError):
        ScoringConfig(
            w_price=float(env.get("FLIGHT_W_PRICE", 0.5)),
            w_comfort=float(env.get("FLIGHT_W_COMFORT", 0.3)),
            w_duration=float(env.get("FLIGHT_W_DURATION", 0.2)),
        )
