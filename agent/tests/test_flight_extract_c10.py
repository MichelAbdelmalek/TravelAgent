"""A16 T4: facts stated near a price. Absent wording means null for every field."""

from __future__ import annotations

import json
import time
from decimal import Decimal

from app.models.common import Source
from app.models.sections import BagsStated, ObservedTripKind, PriceScope
from app.tools.flight_extract import extract_details, extract_from_html, extract_from_snippet

SRC = Source(url="https://www.example-airline.com/p", title="t", domain="www.example-airline.com", trust="COMMERCIAL")


def det(text: str, **kw):
    i = text.index("$") if "$" in text else 0
    j = i + 4
    return extract_details(text, (i, j), whole=kw.pop("whole", True), **kw)


def test_nonstop_and_negation():
    assert det("Cairo to Chania nonstop from $120").stops == 0
    assert det("Non-stop flight, $120").stops == 0
    assert det("Direct flights from $120").stops == 0
    assert det("There is no direct flight, from $120").stops is None
    assert det("Cairo to Chania from $120").stops is None


def test_one_stop_via_known_iata_only():
    d = det("1 stop in Athens (ATH) from $120")
    assert d.stops == 1 and d.via_iata == ("ATH",)
    d = det("One stop via Athens, $120")
    assert d.stops == 1 and d.via_iata == ("ATH",)
    d = det("1 stop in Atlantis, $120")
    assert d.stops == 1 and d.via_iata == ()
    assert det("2 stops from $120").stops == 2


def test_duration_bounds():
    assert det("3h 15m from $120").duration_minutes == 195
    assert det("3 hours 15 minutes, $120").duration_minutes == 195
    assert det("3h $120").duration_minutes == 180
    assert det("0h 10m $120").duration_minutes is None
    assert det("99h $120").duration_minutes is None


def test_times_and_next_day():
    d = det("08:35 - 11:50 from $120")
    assert (d.depart_time, d.arrive_time, d.arrive_next_day) == ("08:35", "11:50", None)
    d = det("8:35 am – 11:50 pm +1 $120")
    assert (d.depart_time, d.arrive_time, d.arrive_next_day) == ("08:35", "23:50", True)
    d = det("only 08:35 departs $120")
    assert d.depart_time is None and d.arrive_time is None


def test_bags_phrases():
    assert det("checked bag included $120").bags is BagsStated.CHECKED_INCLUDED
    assert det("23 kg included $120").bags is BagsStated.CHECKED_INCLUDED
    assert det("carry-on only $120").bags is BagsStated.CABIN_ONLY
    assert det("bags not included $120").bags is BagsStated.NOT_INCLUDED
    assert det("checked bags not included $120").bags is not BagsStated.CHECKED_INCLUDED
    assert det("fare $120").bags is None


def test_scope_stated_and_total_divided():
    assert det("$120 per person").scope is PriceScope.PER_PERSON and det("$120 pp").scope_stated
    assert not det("$120").scope_stated
    r = extract_from_snippet("Cairo to Chania flights $400 for 2 travellers round trip", SRC)
    o = r.observations[0]
    assert o.amount.amount == Decimal("200.00") and o.scope is PriceScope.PER_PERSON and o.scope_stated and not o.outlier
    r = extract_from_snippet("Cairo to Chania flights total $400 round trip", SRC)
    assert r.observations[0].outlier is True


def test_two_prices_drop_shared_facts():
    text = "Nonstop 3h 15m $120 one-way, 1 stop $90"
    i1, i2 = text.index("$120"), text.index("$90")
    d = extract_details(text, (i1, i1 + 4), whole=False, other_spans=[(i1, i1 + 4), (i2, i2 + 3)])
    assert d.stops is None and d.duration_minutes is None
    r = extract_from_snippet(text, SRC)
    assert len(r.observations) == 2 and all(o.stops is None and o.duration_minutes is None for o in r.observations)


def test_single_price_snippet_attaches_facts():
    r = extract_from_snippet("EgyptAir Cairo to Chania nonstop 3h 15m from $251 round trip, Oct 20 - 27", SRC, month="2027-10")
    o = r.observations[0]
    assert o.trip_kind is ObservedTripKind.ROUND_TRIP and o.stops == 0 and o.duration_minutes == 195
    assert o.travel_dates_text == "Oct 20 - 27"
    assert extract_from_snippet("from $251 Nov 2", SRC, month="2027-10").observations[0].travel_dates_text is None


def test_jsonld_flight_times():
    ld = {"@type": "Flight", "name": "MS 123", "departureAirport": {"iataCode": "CAI"}, "arrivalAirport": {"iataCode": "CHQ"},
          "departureTime": "2027-10-20T23:35:00+03:00", "arrivalTime": "2027-10-21T01:50:00+03:00",
          "provider": {"name": "EgyptAir"}, "offers": {"@type": "Offer", "price": "250", "priceCurrency": "USD"}}
    html = f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>'
    o = extract_from_html(html, SRC).observations[0]
    assert (o.depart_time, o.arrive_time, o.arrive_next_day) == ("23:35", "01:50", True) and o.carriers == ["EgyptAir"]
    ld2 = {"@type": "Offer", "price": "250", "priceCurrency": "USD"}
    o2 = extract_from_html(f'<script type="application/ld+json">{json.dumps(ld2)}</script>', SRC).observations[0]
    assert o2.depart_time is None and o2.carriers == []


def test_linear_time_on_10k_hostile_input():
    hostile = "$100 " + "1 h " * 2500
    t = time.perf_counter()
    extract_details(hostile, (0, 4), whole=True)
    extract_details("h" * 10_000 + "$1", (10_000, 10_002))
    extract_details(("12:" * 3500) + "$1 stop in " + "A" * 5000, (10_500, 10_502), whole=True)
    extract_from_snippet("$1 " * 5000, SRC)
    assert time.perf_counter() - t < 2.0
