import inspect
from datetime import UTC, datetime
from decimal import Decimal

from app.models.common import Money
from app.models.sections import FareLeg, FarePickLabel, FareSource, FxRate, PriceBasis
from app.services.fare_picks import build_fare_picks, convert_offers, dedupe_key
from app.tools.fares.base import FareOffer

D = Decimal
BEST_BALANCE, CHEAPEST, NON_STOP = FarePickLabel.BEST_BALANCE, FarePickLabel.CHEAPEST, FarePickLabel.NON_STOP
AV, DU = FareSource.AVIASALES_CACHED, FareSource.DUFFEL_LIVE


def leg(a, b, stops, depart="2027-05-12T08:00", carriers=("LH",)):
    return FareLeg(from_iata=a, to_iata=b, stops=stops, depart_at_local=depart, carriers=list(carriers))


def off(amount, stops, ccy="USD", source=AV, out_t="2027-05-12T08:00", in_t="2027-05-22T09:00", carriers=("LH",),
        in_stops="same", seen_at=None):
    ins = stops if in_stops == "same" else in_stops
    return FareOffer(
        source=source,
        price_per_person=Money(amount=D(amount), currency=ccy),
        price_total=None,
        outbound=leg("BEY", "BER", stops, out_t, carriers),
        inbound=leg("BER", "BEY", ins, in_t, carriers),
        checked_bags=None,
        cabin_bag=None,
        seen_at=seen_at,
        expires_at=None,
        book_url=None,
        offer_ref=None,
    )


class FakeFx:
    def __init__(self, rates):
        self.rates = rates

    async def rate(self, a, b):
        if a == b:
            return FxRate(**{"from": a}, to=b, rate=1.0, source="identity")
        r = self.rates.get((a, b))
        return None if r is None else FxRate(**{"from": a}, to=b, rate=r, source="t")


def test_three_distinct_picks():
    rows = build_fare_picks([(off(500, 1, out_t="a"), D(500)), (off(380, 2, out_t="b"), D(380)),
                             (off(610, 0, out_t="c"), D(610))], "USD")
    assert [(r.id, r.labels) for r in rows] == [("fp_1", [BEST_BALANCE]), ("fp_2", [CHEAPEST]), ("fp_3", [NON_STOP])]
    assert [r.price_per_person.amount for r in rows] == [Decimal(500), Decimal(380), Decimal(610)]


def test_one_offer_three_labels():
    rows = build_fare_picks([(off(300, 0), D(300)), (off(450, 1, out_t="x"), D(450))], "USD")
    assert len(rows) == 1 and rows[0].labels == [BEST_BALANCE, CHEAPEST, NON_STOP]


def test_best_balance_falls_back_to_fewest_stops():
    priced = [(off(300, 3, out_t="a"), D(300)), (off(400, 2, out_t="b"), D(400)), (off(350, 2, out_t="c"), D(350))]
    rows = build_fare_picks(priced, "USD")
    best = rows[0]
    assert BEST_BALANCE in best.labels and best.price_per_person.amount == 350 and best.outbound.stops == 2


def test_best_balance_uses_worse_leg():
    # outbound direct, inbound 2 stops: max is 2, not "at most 1"
    priced = [(off(200, 0, in_stops=2, out_t="a"), D(200)), (off(500, 1, out_t="b"), D(500))]
    rows = build_fare_picks(priced, "USD")
    assert rows[0].labels == [BEST_BALANCE] and rows[0].price_per_person.amount == 500


def test_no_nonstop_row_when_none():
    rows = build_fare_picks([(off(300, 1, out_t="a"), D(300)), (off(200, 2, out_t="b"), D(200))], "USD")
    assert all(NON_STOP not in r.labels for r in rows)


def test_unknown_stops_never_nonstop_or_best():
    priced = [(off(200, None, out_t="a"), D(200)), (off(500, 1, out_t="b"), D(500))]
    rows = build_fare_picks(priced, "USD")
    unknown = next(r for r in rows if r.price_per_person.amount == 200)
    assert unknown.labels == [CHEAPEST]
    assert next(r for r in rows if r.price_per_person.amount == 500).labels == [BEST_BALANCE]


def test_only_unknown_stops_gives_only_cheapest():
    rows = build_fare_picks([(off(200, None), D(200))], "USD")
    assert [r.labels for r in rows] == [[CHEAPEST]]


def test_aviasales_without_times_not_merged():
    a = off(400, 1, source=AV, out_t=None, in_t=None)
    d = off(420, 0, source=DU, out_t=None, in_t=None)
    assert dedupe_key(a) is None
    rows = build_fare_picks([(a, D(400)), (d, D(420))], "USD")
    assert len(rows) == 2 and {r.source for r in rows} == {AV, DU}  # both survive dedupe, each wins a label


def test_duplicate_keeps_duffel():
    a = off(400, 1, source=AV)
    d = off(420, 1, source=DU)
    assert dedupe_key(a) == dedupe_key(d) is not None
    rows = build_fare_picks([(a, D(400)), (d, D(420))], "USD")
    assert len(rows) == 1 and rows[0].source == DU and rows[0].price_per_person.amount == 420


def test_duplicate_same_source_keeps_cheaper():
    rows = build_fare_picks([(off(450, 1), D(450)), (off(400, 1), D(400))], "USD")
    assert len(rows) == 1 and rows[0].price_per_person.amount == 400


def test_dedupe_key_needs_both_times_and_carriers_differ():
    assert dedupe_key(off(1, 0, in_t=None)) is None
    assert dedupe_key(off(1, 0, carriers=("LH",))) != dedupe_key(off(1, 0, carriers=("TK",)))


def test_tie_prefers_duffel_then_earlier_time_then_order():
    a = off(300, 0, source=AV, out_t="2027-05-12T06:00", carriers=("AA",))
    d = off(300, 0, source=DU, out_t="2027-05-12T09:00", carriers=("BB",))
    assert build_fare_picks([(a, D(300)), (d, D(300))], "USD")[0].source == DU
    e = off(300, 0, source=AV, out_t="2027-05-12T09:00", carriers=("CC",))
    f = off(300, 0, source=AV, out_t="2027-05-12T06:00", carriers=("DD",))
    assert build_fare_picks([(e, D(300)), (f, D(300))], "USD")[0].outbound.depart_at_local == "2027-05-12T06:00"
    g = off(300, 0, carriers=("EE",))
    h = off(300, 0, carriers=("FF",))
    assert build_fare_picks([(g, D(300)), (h, D(300))], "USD")[0].outbound.carriers == ["EE"]


def test_price_basis_by_source():
    rows = build_fare_picks([(off(500, 1, source=DU, out_t="a"), D(500)), (off(380, 2, out_t="b"), D(380))], "USD")
    by = {r.source: r.price_basis for r in rows}
    assert by == {DU: PriceBasis.QUOTED, AV: PriceBasis.OBSERVED_UNVERIFIED}


def test_rank_ignores_everything_but_price_stops_times():
    assert list(inspect.signature(build_fare_picks).parameters) == ["priced", "currency"]
    assert not hasattr(FareOffer, "commission")


async def test_unconvertible_offer_left_out():
    fx = FakeFx({("EUR", "USD"): None})
    priced, dropped = await convert_offers([off(300, 0, ccy="EUR"), off(500, 1)], "USD", fx)
    assert dropped == 1 and [p[1] for p in priced] == [Decimal("500.00")]


async def test_no_fx_service_drops_foreign_currency():
    priced, dropped = await convert_offers([off(300, 0, ccy="EUR"), off(500, 1)], "USD", None)
    assert dropped == 1 and len(priced) == 1


async def test_converted_amount_and_original_kept():
    fx = FakeFx({("EUR", "USD"): 1.10})
    priced, dropped = await convert_offers([off(400, 1, ccy="EUR")], "USD", fx)
    assert dropped == 0 and priced[0][1] == Decimal("440.00")
    rows = build_fare_picks(priced, "USD")
    assert rows[0].price_per_person == Money(amount=D(400), currency="EUR")
    assert rows[0].price_converted == Money(amount=D("440.00"), currency="USD")


def test_price_converted_unset_when_same_currency():
    rows = build_fare_picks([(off(400, 1), D(400))], "USD")
    assert rows[0].price_converted is None


def test_naive_seen_at_treated_as_utc():
    naive = off(300, 0, seen_at=datetime(2027, 1, 1, 12, 0))
    aware = off(300, 0, seen_at=datetime(2027, 1, 1, 12, 0, tzinfo=UTC), out_t="2027-05-12T10:00")
    rows = build_fare_picks([(naive, D(300))], "USD")
    assert rows[0].seen_at is not None and rows[0].seen_at.tzinfo is not None
    assert rows[0].seen_at == datetime(2027, 1, 1, 12, 0, tzinfo=UTC)
    # mixed naive and aware inputs never raise
    assert len(build_fare_picks([(naive, D(300)), (aware, D(300))], "USD")) >= 1


def test_empty_input_gives_no_rows():
    assert build_fare_picks([], "USD") == []
