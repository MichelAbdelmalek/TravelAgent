"""Flight multi-airport, task 4: search the destination country's hubs, rank the choices, honest notices."""

from __future__ import annotations

import logging
from decimal import Decimal

import pytest

from app.models.common import Money
from app.models.sections import (
    FareLeg,
    FarePick,
    FarePickLabel,
    FareSearch,
    FareSkip,
    FareSkipReason,
    FareSource,
    FlightChoice,
    FlightNoticeCode,
    PriceBasis,
)
from app.orchestration.fallbacks import deterministic_brief
from app.services import flight_data as fd
from app.services.fare_service import FareOutcome
from app.services.flight_choices import build_flight_choices, rank_choices
from app.services.link_policy import load_official_domains

from .test_budget_incomplete import make_req


def make_pick(pid: int, price: int, *, stops: int = 1, dur: int | None = 600, carrier: str = "LH", out_t: str | None = None,
              in_t: str | None = None, src=FareSource.AVIASALES_CACHED) -> FarePick:
    return FarePick(
        id=f"fp_{pid}",
        labels=[FarePickLabel.CHEAPEST],
        source=src,
        price_basis=PriceBasis.OBSERVED_UNVERIFIED,
        price_per_person=Money(amount=Decimal(price), currency="USD"),
        outbound=FareLeg(from_iata="CAI", to_iata="XXX", stops=stops, carriers=[carrier], depart_at_local=out_t,
                         duration_minutes=dur),
        inbound=FareLeg(from_iata="XXX", to_iata="CAI", stops=stops, carriers=[carrier], depart_at_local=in_t,
                        duration_minutes=dur),
    )


def outcome(picks, refs=None, skipped=()):
    return FareOutcome(
        picks=list(picks),
        search=FareSearch(asked=[FareSource.AVIASALES_CACHED], answered=[FareSource.AVIASALES_CACHED] if picks else [],
                          skipped=list(skipped)),
        offer_refs=refs or {},
        urls=[],
    )


class FakeFares:
    """One scripted answer per arrival airport; records every call."""

    def __init__(self, script: dict[str, FareOutcome | None]) -> None:
        self.script, self.calls, self.kws = script, [], []

    async def picks_for(self, req, brief, **kw):
        self.calls.append((brief.arrival_airport_iata, brief.departure_airport_iata))
        self.kws.append(kw)
        return self.script.get(brief.arrival_airport_iata)


def hub(iata, city="C"):
    return fd.Airport(iata=iata, name=iata, city=city, country="DE", lat=0.0, lon=0.0, tz="UTC")


@pytest.fixture
def ctx():
    req = make_req()
    req = req.model_copy(update={
        "origin": req.origin.model_copy(update={"city": "Cairo", "airport_iata": None}),
        "residence": req.residence.model_copy(update={"country": "EG"}),
    })
    return req, deterministic_brief(req, load_official_domains())


async def test_three_hubs_two_offers_each_ranked(ctx):
    req, brief = ctx
    fares = FakeFares({
        "FRA": outcome([make_pick(1, 500, stops=1), make_pick(2, 700, stops=0)]),
        "MUC": outcome([make_pick(1, 400, stops=1, out_t="a"), make_pick(2, 650, stops=0, out_t="b")]),
        "BER": outcome([make_pick(1, 450, stops=2), make_pick(2, 800, stops=0)]),
    })
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC"), hub("BER")])
    assert len(res.choices) == 6 and res.notice is None
    assert res.choices[0].airport_iata == "MUC" and "CHEAPEST" in res.choices[0].rank_reasons
    assert [c.pick.id for c in res.choices] == [f"fp_{n}" for n in range(4, 10)]
    assert fares.calls == [("FRA", "FRA"), ("MUC", "MUC"), ("BER", "BER")]


async def test_same_offer_from_two_hubs_once(ctx):
    req, brief = ctx
    same = lambda: make_pick(1, 400, carrier="LH", out_t="2027-05-01T08:00", in_t="2027-05-10T09:00")  # noqa: E731
    fares = FakeFares({"FRA": outcome([same()]), "MUC": outcome([same()])})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert len(res.choices) == 1 and res.choices[0].airport_iata == "FRA"


async def test_unstated_times_never_merged(ctx):
    req, brief = ctx
    fares = FakeFares({"FRA": outcome([make_pick(1, 400)]), "MUC": outcome([make_pick(1, 400)])})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert len(res.choices) == 2


async def test_budget_cut_short_after_two_hubs(ctx):
    req, brief = ctx
    spent = outcome([], skipped=[FareSkip(source=FareSource.AVIASALES_CACHED, reason=FareSkipReason.BUDGET_SPENT)])
    fares = FakeFares({
        "FRA": outcome([make_pick(1, 500)]), "MUC": outcome([make_pick(1, 400, out_t="x")]),
        "BER": spent, "HAM": outcome([make_pick(1, 100, out_t="y")]),
    })
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC"), hub("BER"), hub("HAM")])
    assert {c.airport_iata for c in res.choices} == {"FRA", "MUC"}
    assert res.notice is not None and res.notice.code == FlightNoticeCode.BUDGET_CUT_SHORT
    assert [c[0] for c in fares.calls] == ["FRA", "MUC", "BER"]  # HAM was never asked


async def test_deadline_stops_further_hubs(ctx):
    req, brief = ctx
    now = {"t": 0.0}

    class Slow(FakeFares):
        async def picks_for(self, req, brief, **kw):
            now["t"] += 30.0
            return await super().picks_for(req, brief)

    fares = Slow({"FRA": outcome([make_pick(1, 500)]), "MUC": outcome([make_pick(1, 400, out_t="x")]),
                  "BER": outcome([make_pick(1, 100, out_t="y")])})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC"), hub("BER")],
                                     deadline_s=45.0, clock=lambda: now["t"])
    assert {c.airport_iata for c in res.choices} == {"FRA", "MUC"}
    assert res.notice.code == FlightNoticeCode.BUDGET_CUT_SHORT
    assert [c[0] for c in fares.calls] == ["FRA", "MUC"]


async def test_refs_keyed_per_hub_when_local_ids_collide(ctx):
    req, brief = ctx
    fares = FakeFares({
        "FRA": outcome([make_pick(1, 500, src=FareSource.DUFFEL_LIVE)], refs={"fp_1": "off_A"}),
        "MUC": outcome([make_pick(1, 400, src=FareSource.DUFFEL_LIVE)], refs={"fp_1": "off_B"}),
    })
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    by_hub = {c.airport_iata: res.offer_refs[c.pick.id] for c in res.choices}
    assert by_hub == {"FRA": "off_A", "MUC": "off_B"}


async def test_no_hubs_notice_no_calls(ctx):
    req, brief = ctx
    fares = FakeFares({})
    res = await build_flight_choices(req, brief, fares, [])
    assert res.choices == [] and res.notice.code == FlightNoticeCode.NO_DEST_AIRPORT and fares.calls == []


async def test_unknown_origin_notice_no_calls(ctx):
    req, _ = ctx
    req = req.model_copy(update={"origin": req.origin.model_copy(update={"city": "Atlantis", "airport_iata": None})})
    brief = deterministic_brief(req, load_official_domains())
    fares = FakeFares({"FRA": outcome([make_pick(1, 500)])})
    res = await build_flight_choices(req, brief, fares, [hub("FRA")])
    assert res.choices == [] and res.notice.code == FlightNoticeCode.NO_ORIGIN_AIRPORT and fares.calls == []


async def test_picks_for_none_gives_no_fares_with_reason(ctx, monkeypatch):
    req, brief = ctx
    from app.models.sections import FareSkipReason
    monkeypatch.setattr(
        "app.services.flight_choices.fare_query", lambda r, b: (None, FareSkipReason.NOT_EXACT_DATES)
    )
    fares = FakeFares({})  # every call returns None
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert res.choices == [] and res.notice.code == FlightNoticeCode.NO_FARES
    assert "exact dates" in res.notice.text
    assert len(fares.calls) == 1  # same reason for every hub: no point asking again


async def test_hub_with_no_result_is_skipped_then_no_fares(ctx):
    req, brief = ctx
    none = outcome([], skipped=[FareSkip(source=FareSource.AVIASALES_CACHED, reason=FareSkipReason.NO_RESULT)])
    fares = FakeFares({"FRA": none, "MUC": none})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert res.notice.code == FlightNoticeCode.NO_FARES and "No fares were found" in res.notice.text and len(fares.calls) == 2


async def test_offer_refs_follow_renumbered_ids_and_exception_is_survived(ctx):
    req, brief = ctx

    class Boom(FakeFares):
        async def picks_for(self, req, brief, **kw):
            if brief.arrival_airport_iata == "FRA":
                raise RuntimeError("boom")
            return await super().picks_for(req, brief)

    fares = Boom({"MUC": outcome([make_pick(2, 400, src=FareSource.DUFFEL_LIVE)], refs={"fp_2": "off_X"})})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert [c.pick.id for c in res.choices] == ["fp_4"] and res.offer_refs == {"fp_4": "off_X"}


async def test_logs_only_codes_and_iata(ctx, caplog):
    caplog.set_level(logging.INFO)
    req, brief = ctx
    fares = FakeFares({"FRA": outcome([make_pick(1, 500)])})
    await build_flight_choices(req, brief, fares, [hub("FRA")])
    blob = " ".join(str(r.__dict__) for r in caplog.records if r.getMessage().startswith("flight_choices"))
    assert "Cairo" not in blob


def _row(iata, price, stops, dur=600, n=1):
    return FlightChoice(airport_iata=iata, pick=make_pick(n, price, stops=stops, dur=dur))


def test_rank_ties_prefer_fewer_stops_then_hub_order():
    rows = [_row("AAA", 400, 1, n=1), _row("BBB", 400, 0, n=2), _row("CCC", 400, 0, n=3)]
    assert [c.airport_iata for c in rank_choices(rows)] == ["BBB", "CCC", "AAA"]
    assert [c.airport_iata for c in rank_choices(list(rows))] == ["BBB", "CCC", "AAA"]


def test_rank_reasons_and_cap():
    rows = [_row("AAA", 300, 2, dur=1200, n=1), _row("BBB", 900, 0, dur=300, n=2), _row("CCC", 500, 1, dur=6000, n=3)]
    ranked = {c.airport_iata: c for c in rank_choices(rows)}
    assert ranked["AAA"].rank_reasons == ["CHEAPEST"]
    assert ranked["BBB"].rank_reasons == ["FEWEST_STOPS"]
    assert ranked["CCC"].rank_reasons == ["BEST_PER_HOUR"]
    many = [_row("AAB", 300 + i, 1, n=i % 9 + 1) for i in range(9)]
    assert len(rank_choices(many)) == 6


async def test_hung_source_is_cut_at_the_deadline(ctx):
    import asyncio
    req, brief = ctx

    class Hung(FakeFares):
        async def picks_for(self, req, brief, **kw):
            if brief.arrival_airport_iata == "MUC":
                await asyncio.sleep(30)
            return await super().picks_for(req, brief)

    fares = Hung({"FRA": outcome([make_pick(1, 500)]), "MUC": outcome([make_pick(1, 400, out_t="x")]),
                  "BER": outcome([make_pick(1, 100, out_t="y")])})
    res = await asyncio.wait_for(
        build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC"), hub("BER")], deadline_s=0.2, call_cap_s=5.0), 5)
    assert {c.airport_iata for c in res.choices} == {"FRA"}
    assert res.notice.code == FlightNoticeCode.BUDGET_CUT_SHORT and res.asked == ["FRA", "MUC"]


def test_every_skip_reason_has_a_plain_sentence():
    import re

    from app.services.flight_choices import no_fares_text

    for r in FareSkipReason:
        t = no_fares_text(r)
        assert t and not re.search(r"\b[A-Z]+_[A-Z_]+\b", t), r
    assert no_fares_text(None)
    assert "exact dates" in no_fares_text(FareSkipReason.NOT_EXACT_DATES)


async def test_notice_text_has_no_enum_names(ctx):
    import re
    req, brief = ctx
    none = outcome([], skipped=[FareSkip(source=FareSource.AVIASALES_CACHED, reason=FareSkipReason.NO_RESULT)])
    res = await build_flight_choices(req, brief, FakeFares({"FRA": none}), [hub("FRA")])
    assert not re.search(r"[A-Z]+_[A-Z_]+", res.notice.text)


async def test_skip_iata_is_not_asked_again(ctx):
    req, brief = ctx
    fares = FakeFares({"FRA": outcome([make_pick(1, 500)]), "MUC": outcome([make_pick(1, 400, out_t="x")])})
    res = await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")], skip_iata="FRA")
    assert [c[0] for c in fares.calls] == ["MUC"] and res.asked == ["MUC"]


# ---- nearby dates (contract 1.20)
async def test_hub_calls_ask_nearby(ctx):
    req, brief = ctx
    fares = FakeFares({"FRA": outcome([make_pick(1, 500)]), "MUC": outcome([make_pick(1, 450, out_t="x")])})
    await build_flight_choices(req, brief, fares, [hub("FRA"), hub("MUC")])
    assert len(fares.kws) == 2 and all(k.get("nearby") is True for k in fares.kws)


async def test_dates_differ_copied_from_nearby_ids(ctx):
    req, brief = ctx
    a = outcome([make_pick(1, 300, out_t="a")])
    a.nearby_ids = frozenset({"fp_1"})
    b = outcome([make_pick(1, 400, out_t="b")])
    res = await build_flight_choices(req, brief, FakeFares({"FRA": a, "MUC": b}), [hub("FRA"), hub("MUC")])
    by = {c.airport_iata: c for c in res.choices}
    assert by["FRA"].dates_differ is True and by["MUC"].dates_differ is False
    assert sorted(c.pick.id for c in res.choices) == ["fp_4", "fp_5"]


def _nrow(iata, price, n, near):
    return FlightChoice(airport_iata=iata, pick=make_pick(n, price, out_t=f"t{n}"), dates_differ=near)


def test_exact_rank_before_nearby():
    ranked = rank_choices([_nrow("AAA", 100, 1, True), _nrow("BBB", 400, 2, False)])
    assert [c.airport_iata for c in ranked] == ["BBB", "AAA"]
    assert ranked[1].rank_reasons == [] and ranked[0].rank_reasons


def test_all_nearby_keep_reasons_and_cap():
    rows = [_nrow("AAB", 300 + i, i + 1, True) for i in range(8)]
    r1, r2 = rank_choices(rows), rank_choices(list(rows))
    assert len(r1) == 6 and "CHEAPEST" in r1[0].rank_reasons
    assert [c.model_dump() for c in r1] == [c.model_dump() for c in r2]


def test_first_reason_prefers_a_real_empty_answer_over_a_not_live_source():
    from app.models.sections import FareSkip, FareSkipReason, FareSource
    from app.services.flight_choices import _first_reason

    out = outcome([], skipped=[FareSkip(source=FareSource.DUFFEL_LIVE, reason=FareSkipReason.NOT_LIVE),
                               FareSkip(source=FareSource.AVIASALES_CACHED, reason=FareSkipReason.NO_RESULT)])
    assert _first_reason(out) == FareSkipReason.NO_RESULT
