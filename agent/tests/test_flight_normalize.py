from datetime import datetime
from decimal import Decimal

import pytest

from app.models.common import Money
from app.models.sections import FlightSegment
from app.services import flight_normalize as fn


def seg(frm, to, dep, arr, dur=None, code="XX", num="1"):
    return FlightSegment(
        carrier_code=code, flight_number=num, from_iata=frm, to_iata=to,
        depart_at_local=dep, arrive_at_local=arr, duration_minutes=dur,
    )


# ------------------------------------------------------------------ money


def test_party_total_excludes_infants():
    assert fn.per_person_to_total(Decimal("199.99"), 2, 1) == Decimal("599.97")
    assert fn.per_person_to_total(Decimal("100"), 1, 0) == Decimal("100.00")
    assert fn.infant_reason(0) is None
    assert "1 infant" in fn.infant_reason(1)
    assert "2 infants" in fn.infant_reason(2)


def test_conversion_half_up():
    assert fn.convert_amount(Decimal("10.05"), 0.5) == Decimal("5.03")  # 5.025 -> half up
    assert fn.convert_amount(Decimal("1"), "0.005") == Decimal("0.01")
    m = Money(amount=Decimal("100"), currency="usd")
    assert fn.convert_money(m, "EUR", 0.9).amount == Decimal("90.00")
    assert fn.convert_money(m, "EUR", None) is None
    same = fn.convert_money(m, "usd", None)
    assert same.currency == "USD" and same.amount == Decimal("100.00")


# ------------------------------------------------------------------ durations


def test_trip_duration_mean_or_known():
    assert fn.trip_duration(300, 400) == 350
    assert fn.trip_duration(301, 400) == 351  # 350.5 half up
    assert fn.trip_duration(300, None) == 300
    assert fn.trip_duration(None, 410) == 410
    assert fn.trip_duration(None, None) is None


def test_segment_minutes_reported_and_derived():
    assert fn.segment_minutes(seg("BEY", "CDG", "2027-05-12T08:00", "2027-05-12T12:00", 275)) == 275
    # BEY (UTC+3 in May) 08:00 -> CDG (UTC+2) 11:40 local = 09:40 UTC - 05:00 UTC = 280 min
    derived = fn.segment_minutes(seg("BEY", "CDG", "2027-05-12T08:00", "2027-05-12T11:40"))
    if derived is not None:  # None only without a system tz database
        assert derived == 280
    assert fn.segment_minutes(seg("BEY", "ZZZ", "2027-05-12T08:00", "2027-05-12T11:40")) is None
    assert fn.segment_minutes(seg("BEY", "CDG", "garbage", "2027-05-12T11:40")) is None


# ------------------------------------------------------------------ layover


def test_layover_same_airport():
    a = seg("BEY", "IST", "2027-05-12T08:00", "2027-05-12T10:00", 120)
    b = seg("IST", "CDG", "2027-05-12T12:30", "2027-05-12T15:00", 210)
    assert fn.layover_minutes(a, b) == 150


def test_layover_airport_change_is_none_and_flagged():
    a = seg("BEY", "LGW", "2027-05-12T08:00", "2027-05-12T12:00", 240)
    b = seg("LHR", "JFK", "2027-05-12T16:00", "2027-05-12T19:00", 420)
    assert fn.layover_minutes(a, b) is None
    facts = fn.analyze_direction([a, b])
    assert facts.airport_change is True
    assert facts.longest_layover_minutes is None
    assert facts.overnight_layover is None  # unknown, not a guess
    assert facts.via_iata == ["LGW"]
    assert "layover" in facts.missing


def test_layover_negative_or_garbage_is_none():
    a = seg("BEY", "IST", "2027-05-12T08:00", "2027-05-12T10:00")
    assert fn.layover_minutes(a, seg("IST", "CDG", "2027-05-12T09:00", "2027-05-12T12:00")) is None
    assert fn.layover_minutes(a, seg("IST", "CDG", "bad", "x")) is None


@pytest.mark.parametrize(
    "arr,dep,expected",
    [
        ("2027-05-12T22:00", "2027-05-13T07:00", True),  # sleeps through the night
        ("2027-05-12T23:30", "2027-05-13T03:30", True),  # exactly 4 h, overlaps 00:00-05:00
        ("2027-05-12T23:30", "2027-05-13T03:29", False),  # under 4 h
        ("2027-05-12T10:00", "2027-05-12T18:00", False),  # long but daytime
        ("2027-05-12T05:00", "2027-05-12T09:00", False),  # starts exactly when window closes
        ("2027-05-12T01:00", "2027-05-12T06:00", True),
        ("2027-05-12T12:00", "2027-05-13T12:00", True),  # 24 h spans a night
    ],
)
def test_overnight_layover(arr, dep, expected):
    assert fn.is_overnight_layover(datetime.fromisoformat(arr), datetime.fromisoformat(dep)) is expected


def test_direction_overnight_and_longest():
    a = seg("BEY", "DOH", "2027-05-12T18:00", "2027-05-12T21:30", 210)
    b = seg("DOH", "CDG", "2027-05-13T06:40", "2027-05-13T12:30", 410)
    facts = fn.analyze_direction([a, b])
    assert facts.stops == 1 and facts.via_iata == ["DOH"]
    assert facts.longest_layover_minutes == 550  # 9h10m
    assert facts.overnight_layover is True
    assert facts.airport_change is False
    assert facts.duration_minutes == 210 + 550 + 410


def test_direction_nonstop():
    facts = fn.analyze_direction([seg("BEY", "CDG", "2027-05-12T08:00", "2027-05-12T11:40", 220)])
    assert facts.stops == 0 and facts.via_iata == []
    assert facts.longest_layover_minutes is None
    assert facts.overnight_layover is False and facts.airport_change is False
    assert facts.red_eye is False
    assert facts.duration_minutes == 220


def test_empty_direction_is_all_unknown():
    facts = fn.analyze_direction([])
    assert facts.stops is None and facts.overnight_layover is None and facts.red_eye is None
    assert facts.duration_minutes is None


# ------------------------------------------------------------------ red-eye


def test_red_eye_true():
    s = seg("JFK", "LHR", "2027-05-12T21:30", "2027-05-13T09:30", 420)  # airborne 21:30-04:30
    assert fn.is_red_eye_segment(s) is True


def test_red_eye_early_morning_departure():
    s = seg("DOH", "LHR", "2027-05-12T02:00", "2027-05-12T07:00", 420)  # 02:00-09:00, overlaps 01-05
    assert fn.is_red_eye_segment(s) is True


def test_not_red_eye_short_air_time():
    s = seg("BEY", "CDG", "2027-05-12T22:00", "2027-05-13T02:00", 239)
    assert fn.is_red_eye_segment(s) is False


def test_not_red_eye_daytime_departure():
    s = seg("JFK", "LHR", "2027-05-12T12:00", "2027-05-13T00:00", 420)
    assert fn.is_red_eye_segment(s) is False


def test_departure_boundaries():
    # 21:00 qualifies, 20:59 does not, 03:59 qualifies, 04:00 does not (air time 6 h each)
    assert fn.is_red_eye_segment(seg("JFK", "LHR", "2027-05-12T21:00", "x", 360)) is True
    assert fn.is_red_eye_segment(seg("JFK", "LHR", "2027-05-12T20:59", "x", 360)) is False
    assert fn.is_red_eye_segment(seg("JFK", "LHR", "2027-05-12T03:59", "x", 360)) is True
    assert fn.is_red_eye_segment(seg("JFK", "LHR", "2027-05-12T04:00", "x", 360)) is False


def test_red_eye_night_departure_not_covering_window():
    # departs 21:00, 4 h air time lands 01:00: touches but does not enter 01:00-05:00
    assert fn.is_red_eye_segment(seg("JFK", "LHR", "2027-05-12T21:00", "x", 240)) is False


def test_red_eye_unknown_when_undecidable():
    assert fn.is_red_eye_segment(seg("BEY", "ZZZ", "2027-05-12T22:00", "2027-05-13T03:00")) is None
    assert fn.is_red_eye_segment(seg("BEY", "CDG", "garbage", "x", 300)) is None
    # daytime departure is decidable even with unknown air time
    assert fn.is_red_eye_segment(seg("BEY", "ZZZ", "2027-05-12T10:00", "x")) is False


# ------------------------------------------------------------------ combined


def test_analyze_itinerary_round_trip():
    out = [seg("BEY", "CDG", "2027-05-12T08:00", "2027-05-12T11:40", 220)]
    back = [
        seg("CDG", "IST", "2027-05-20T20:00", "2027-05-21T00:10", 190),
        seg("IST", "BEY", "2027-05-21T07:00", "2027-05-21T09:00", 120),
    ]
    facts = fn.analyze_itinerary(out, back)
    assert facts.stops == 1
    assert facts.via_iata == ["IST"]
    assert facts.overnight_layover is True  # 00:10 -> 07:00 = 6h50m
    assert facts.longest_layover_minutes == 410
    assert facts.duration_minutes == fn.trip_duration(220, 190 + 410 + 120)


def test_analyze_itinerary_only_outbound_and_none():
    out = [seg("BEY", "CDG", "2027-05-12T08:00", "2027-05-12T11:40", 220)]
    assert fn.analyze_itinerary(out).duration_minutes == 220
    empty = fn.analyze_itinerary([], [])
    assert empty.stops is None and empty.duration_minutes is None
    assert empty.overnight_layover is None


def test_parse_local_rejects_offsets_and_junk():
    assert fn.parse_local("2027-05-12T08:35") == datetime(2027, 5, 12, 8, 35)
    assert fn.parse_local("2027-05-12T08:35+03:00") is None
    assert fn.parse_local(None) is None
    assert fn.parse_local("tomorrow") is None
