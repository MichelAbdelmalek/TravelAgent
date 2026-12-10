"""A13 Part 2 gap detector (pure) tests, A13.P2.2."""

import datetime as dt
import socket

import pytest

from app.models.request import PlanRequest
from app.orchestration import gaps
from app.orchestration.gaps import Gap, GapCode, GapFacts, apply_answer, detect_gaps

from .conftest import load_example

ALL = frozenset(GapCode)


def req(**over) -> PlanRequest:
    d = load_example("plan-request.json")
    d["dates"] = {"mode": "EXACT", "start_date": "2027-05-01", "end_date": "2027-05-09"}
    d["dietary"] = {"tags": ["VEGAN"], "allergies": [], "notes": None}
    d["destination"]["country"] = "DE"
    for k, v in over.items():
        d[k] = v
    return PlanRequest.model_validate(d)


def facts(**kw) -> GapFacts:
    base = dict(entry_by_nat={}, residence_may_change=False, mid_ground_usd_pppn=None, usd_per_unit=None,
                flight_usd_total=None, nights=7)
    base.update(kw)
    return GapFacts(**base)


def run(r, f=None, enabled=ALL):
    return detect_gaps(r, f or facts(), enabled=enabled, dates_min_slack_days=7, tier_ratio=1.0)


def flex(start, end, length, flex_days=0):
    return {"mode": "FLEXIBLE", "window_start": start, "window_end": end, "length_days": length, "flex_days": flex_days}


def two_nat(nats):
    d = load_example("plan-request.json")["travelers"][0]
    d["nationalities"] = nats
    return [d]


def test_no_gap_for_exact_request():
    assert run(req()) == []


def test_example_request_only_asks_dates():
    # the contract example has a 31 day window for a 10 day trip, so DATES_START is the one expected gap
    r = PlanRequest.model_validate(load_example("plan-request.json"))
    assert [g.code for g in run(r)] == [GapCode.DATES_START]


def test_passport_choice_when_types_differ():
    r = req(travelers=two_nat(["LB", "CA"]))
    f = facts(entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}})
    (g,) = run(r, f)
    assert g.traveler_ref == "t1" and g.default_choice == "best"
    assert [c.id for c in g.choices] == ["nat_1", "nat_2", "best"]
    assert [c.country for c in g.choices] == ["LB", "CA", None]
    f2 = facts(entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "UNKNOWN"}})
    assert run(r, f2)


def test_passport_choice_skipped_when_types_equal_or_destination_is_nationality():
    r = req(travelers=two_nat(["LB", "CA"]))
    assert run(r, facts(entry_by_nat={"t1": {"LB": "VISA_FREE", "CA": "VISA_FREE"}})) == []
    r2 = req(travelers=two_nat(["DE", "CA"]))
    assert run(r2, facts(entry_by_nat={"t1": {"DE": "NOT_REQUIRED_RESIDENT", "CA": "VISA_FREE"}})) == []


def test_residence_other_asks_and_citizen_never():
    res = {"country": "AE", "status": "OTHER"}
    r = req(residence=res)
    (g,) = run(r, facts(residence_may_change=True))
    assert g.code == GapCode.RESIDENCE_STATUS and g.default_choice == "visitor"
    assert run(r, facts(residence_may_change=False)) == []
    r2 = req(residence={"country": "LB", "status": "OTHER"})  # LB is the traveller's nationality
    assert run(r2, facts(residence_may_change=True)) == []
    r3 = req(residence={"country": "AE", "status": "CITIZEN"})
    assert run(r3, facts(residence_may_change=True)) == []


def test_dates_slack_threshold():
    assert [g.code for g in run(req(dates=flex("2027-04-01", "2027-04-30", 8)))] == [GapCode.DATES_START]
    assert run(req(dates=flex("2027-04-01", "2027-04-30", 28))) == []


def test_apply_dates_middle_and_end():
    r = req(dates=flex("2027-04-01", "2027-04-30", 8))
    (g,) = run(r)
    mid = apply_answer(r, g, "middle")
    assert mid.dates.window_start == dt.date(2027, 4, 12)
    assert apply_answer(r, g, "end").dates.window_start == dt.date(2027, 4, 23)
    assert apply_answer(r, g, "start") == r
    PlanRequest.model_validate(mid.model_dump(mode="json"))


def test_apply_dates_end_with_flex_beyond_window():
    r = req(dates=flex("2027-04-01", "2027-04-03", 3, 7))
    (g,) = run(r)
    out = apply_answer(r, g, "end")
    assert out.dates.window_start == dt.date(2027, 4, 8) and out.dates.window_end == dt.date(2027, 4, 8)


def _budget_req(amount, scope="TOTAL"):
    b = load_example("plan-request.json")["budget"]
    b.update(amount=amount, scope=scope, currency="USD")
    t = load_example("plan-request.json")["travelers"]
    t2 = dict(t[0], ref="t2")
    return req(travelers=[t[0], t2], budget=b)


def test_budget_scope_fires_only_when_tiers_differ():
    f = facts(mid_ground_usd_pppn=100.0, usd_per_unit=1.0, flight_usd_total=0.0, nights=7)
    (g,) = run(_budget_req(1000), f)
    assert g.code == GapCode.BUDGET_SCOPE and g.default_choice == "TOTAL"
    assert run(_budget_req(3000), f) == []
    assert run(_budget_req(500), f) == []
    assert run(_budget_req(1000, "PER_PERSON"), f) == []


def test_budget_scope_needs_facts():
    assert run(_budget_req(1000), facts(mid_ground_usd_pppn=None, usd_per_unit=1.0)) == []
    assert run(_budget_req(1000), facts(mid_ground_usd_pppn=100.0, usd_per_unit=None)) == []


def test_diet_other_only():
    def d(tags, notes=None, allergies=()):
        return req(dietary={"tags": tags, "allergies": list(allergies), "notes": notes})

    assert [g.code for g in run(d(["OTHER"]))] == [GapCode.DIET_OTHER]
    assert run(d(["OTHER", "VEGAN"])) == []
    assert run(d(["OTHER"], notes="x")) == []
    assert run(d(["OTHER"], allergies=["nuts"])) == []
    r = req(dietary={"tags": ["OTHER"]}, options={"sections": ["VISA"]})
    assert run(r) == []


def test_apply_diet_residence_budget_passport():
    r = req(dietary={"tags": ["OTHER"]})
    (g,) = run(r)
    assert apply_answer(r, g, "HALAL").dietary.tags == ["HALAL"]
    assert apply_answer(r, g, "none") == r
    rb = _budget_req(1000)
    gb = Gap(GapCode.BUDGET_SCOPE, None, (gaps.Choice("TOTAL"), gaps.Choice("PER_PERSON")), "TOTAL")
    assert apply_answer(rb, gb, "PER_PERSON").budget.scope.value == "PER_PERSON"
    rp = req(travelers=two_nat(["LB", "CA"]))
    gp = run(rp, facts(entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}}))[0]
    assert apply_answer(rp, gp, "nat_2").travelers[0].nationalities == ["CA"]
    assert apply_answer(rp, gp, "best") == rp


def test_priority_and_single_question():
    r = req(travelers=two_nat(["LB", "CA"]), dates=flex("2027-04-01", "2027-04-30", 8))
    out = run(r, facts(entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}}))
    assert [g.code for g in out] == [GapCode.PASSPORT_CHOICE, GapCode.DATES_START]


def test_disabled_codes_skipped():
    r = req(travelers=two_nat(["LB", "CA"]), dates=flex("2027-04-01", "2027-04-30", 8))
    f = facts(entry_by_nat={"t1": {"LB": "VISA_REQUIRED", "CA": "VISA_FREE"}})
    assert [g.code for g in run(r, f, frozenset({GapCode.DATES_START}))] == [GapCode.DATES_START]


def test_apply_unknown_choice_raises():
    r = req(dates=flex("2027-04-01", "2027-04-30", 8))
    (g,) = run(r)
    with pytest.raises(ValueError):
        apply_answer(r, g, "nope")


def test_detect_is_pure(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("socket opened")

    monkeypatch.setattr(socket.socket, "connect", boom)
    r = req(dates=flex("2027-04-01", "2027-04-30", 8))
    before = r.model_dump()
    run(r)
    assert r.model_dump() == before


def test_labels_never_name_a_country():
    g = Gap(GapCode.PASSPORT_CHOICE, "t1", (gaps.Choice("nat_1", "LB"), gaps.Choice("best")), "best")
    assert "LB" not in gaps.answer_label(g, "nat_1") and "t1" in gaps.answer_label(g, "nat_1")


# ------------------------------------------------------------------ DATES_FLIGHT (contract 1.15)
from decimal import Decimal  # noqa: E402

from app.models.common import DatesMode, Money  # noqa: E402
from app.services.flight_date_scan import DateOption, DatePrice, OptionTag, ScanOutcome  # noqa: E402


def opt(day: int, amount: int, tags=(OptionTag.CHEAPEST,), stops=1, carriers=("LH",), length=7) -> DateOption:
    s = dt.date(2027, 3, day)
    return DateOption(DatePrice(s, s + dt.timedelta(days=length), Money(amount=Decimal(amount), currency="USD"), stops, carriers), tuple(tags))


def outcome(checked=5, options=()) -> ScanOutcome:
    return ScanOutcome(checked, tuple(o.price for o in options), tuple(options))


def flex_req() -> PlanRequest:
    return req(dates=flex("2027-03-05", "2027-03-20", 7))  # starts 5 to 14 March are possible (slack 9)


def flight_gap() -> Gap:
    g = gaps.dates_flight_gap(outcome(options=[opt(7, 300), opt(13, 330, tags=(OptionTag.OTHER_DATES,))]))
    assert g is not None
    return g


def test_dates_flight_gap_ids_default_and_counts():
    g = flight_gap()
    assert g.code == GapCode.DATES_FLIGHT and gaps.GAP_PRIORITY[0] == GapCode.DATES_FLIGHT
    assert [c.id for c in g.choices] == ["d_20270307", "d_20270313"] and g.default_choice == "d_20270307"
    assert (g.dates_checked, g.dates_priced) == (5, 2)


def test_dates_flight_gap_default_is_cheapest_even_if_listed_later():
    g = gaps.dates_flight_gap(outcome(options=[opt(7, 340), opt(13, 300)]))
    assert g.default_choice == "d_20270313"


def test_dates_flight_gap_none_below_two():
    assert gaps.dates_flight_gap(outcome(options=[opt(7, 300)])) is None
    assert gaps.dates_flight_gap(outcome(options=[])) is None


def test_apply_dates_flight_sets_exact():
    r = apply_answer(flex_req(), flight_gap(), "d_20270313")
    d = r.dates
    assert (d.mode, d.start_date, d.end_date) == (DatesMode.EXACT, dt.date(2027, 3, 13), dt.date(2027, 3, 20))
    assert (d.window_start, d.window_end, d.length_days, d.flex_days) == (None, None, None, None)
    assert gaps.answer_label(flight_gap(), "d_20270313") == "the trip dates you chose"


def _forged(*options) -> Gap:
    return gaps.dates_flight_gap(outcome(options=list(options)))


def test_apply_dates_flight_rejects_out_of_range_and_leaves_request_unchanged():
    r = flex_req()
    before = r.model_dump(mode="json")
    bad_start = DateOption(DatePrice(dt.date(2027, 4, 30), dt.date(2027, 5, 7), Money(amount=Decimal(1), currency="USD"), 0, ()), ())
    with pytest.raises(ValueError):
        apply_answer(r, _forged(opt(7, 300), bad_start), "d_20270430")
    bad_end = DateOption(DatePrice(dt.date(2027, 3, 8), dt.date(2027, 3, 20), Money(amount=Decimal(1), currency="USD"), 0, ()), ())
    with pytest.raises(ValueError):
        apply_answer(r, _forged(opt(7, 300), bad_end), "d_20270308")
    assert r.model_dump(mode="json") == before


def test_apply_dates_flight_rejects_unknown_id():
    with pytest.raises(ValueError):
        apply_answer(flex_req(), flight_gap(), "d_20270399")


def test_apply_dates_flight_rejects_non_flexible_request():
    with pytest.raises(ValueError):
        apply_answer(req(), flight_gap(), "d_20270307")


def test_detect_gaps_never_returns_dates_flight():
    assert all(g.code != GapCode.DATES_FLIGHT for g in run(flex_req()))


def test_set_awaiting_maps_option_fields():
    from app.jobs.store import JobStore

    st = JobStore(3600, 1000)
    job = st.create(PlanRequest.model_validate(load_example("plan-request.json")))
    st.set_awaiting(job, flight_gap(), 600)
    q = job.question
    assert q.code == "DATES_FLIGHT" and q.dates_checked == 5 and q.dates_priced == 2
    c = q.choices[0]
    assert c.price.currency == "USD" and c.figure_basis == "OBSERVED" and c.stops == 1 and c.carriers == ["LH"]
    assert (c.start_date, c.end_date) == (dt.date(2027, 3, 7), dt.date(2027, 3, 14)) and c.tags == ["CHEAPEST"]
    assert q.choices[1].tags == ["OTHER_DATES"]
    old = st.create(PlanRequest.model_validate(load_example("plan-request.json")))
    st.set_awaiting(old, Gap(GapCode.DATES_START, None, (gaps.Choice("start"), gaps.Choice("end")), "start"), 600)
    assert old.question.choices[0].price is None and old.question.dates_checked is None


def test_hitl_gaps_setting_accepts_dates_flight():
    from app.config import Settings

    Settings(hitl_gaps="DATES_FLIGHT,DATES_START")
