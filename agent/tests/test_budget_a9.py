"""A9.8: margin guard for an unpriced leg between cities, and the Deutschlandticket cap on local transport."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.common import AgeGroup, BudgetItem
from app.models.sections import BudgetStatus
from app.services import cost_levels as cl
from app.services.budget import BudgetCalculator, CostProfile

from .test_budget import FakeFx
from .test_budget_tier import r1_brief, r1_req
from .test_lean_plan import flights


def de_trip(amount, *, start=dt.date(2027, 6, 14), nights=8, travellers=1, covers=None, ages=None):
    req = r1_req(amount=amount, travellers=travellers)
    if covers is not None:
        req = req.model_copy(update={"budget": req.budget.model_copy(update={"covers": covers})})
    if ages:
        req = req.model_copy(update={"travelers": [t.model_copy(update={"age_group": a}) for t, a in zip(req.travelers, ages, strict=False)]})
    brief = r1_brief(req, country="DE", nights=nights)
    a = brief.city_plan[0].model_copy(update={"city": "Berlin", "country": "DE", "nights": 4, "airport_iata": "BER",
                                              "check_in": start, "check_out": start + dt.timedelta(days=4)})
    b = a.model_copy(update={"city": "Munich", "airport_iata": "MUC", "nights": nights - 4, "check_in": a.check_out,
                             "check_out": start + dt.timedelta(days=nights)})
    brief = brief.model_copy(update={
        "city_plan": [a, b],
        "resolved_dates": brief.resolved_dates.model_copy(update={"start_date": start, "end_date": start + dt.timedelta(days=nights), "nights": nights}),
    })
    return req, brief


async def compute(req, brief, rate=1.0856):
    return await BudgetCalculator(FakeFx(rate)).compute_with_warnings(req, brief, flights=flights())


async def snug(margin: int, **kw):
    """A trip whose in-scope total is `margin` below the budget (ratio kept above 0.9 by a big total)."""
    req, brief = de_trip(100000, **kw)
    sec, _ = await compute(req, brief)
    total = sec.total_in_scope.amount
    req2, brief2 = de_trip(int(total) + margin, **kw)
    return await compute(req2, brief2)


async def test_margin_guard_fires_lb_de():
    sec, warns = await snug(86)
    assert sec.status is BudgetStatus.WITHIN and sec.intercity_at_risk is True
    codes = [w.code for w in warns]
    assert "BUDGET_INTERCITY_MAY_NOT_FIT" in codes and "BUDGET_INTERCITY_MISSING" not in codes
    w = next(w for w in warns if w.code == "BUDGET_INTERCITY_MAY_NOT_FIT")
    assert w.severity.value == "MEDIUM" and "Berlin" in w.message and "Munich" in w.message and "may not cover" in w.message
    assert "$" not in w.message and "fare of" not in w.message  # no fare figure


async def test_margin_guard_quiet_with_large_margin():
    sec, warns = await snug(900)
    assert sec.intercity_at_risk is False
    assert [w.code for w in warns if w.code.startswith("BUDGET_INTERCITY")] == ["BUDGET_INTERCITY_MISSING"]


async def test_margin_guard_no_rate_uses_share(monkeypatch):
    monkeypatch.setattr(cl, "max_rail_rate_usd_per_km", lambda data_dir=None: None)
    hi, _ = await snug(40)  # about 97-99% of the budget
    assert hi.intercity_at_risk is True
    lo, _ = await compute(*de_trip(100000))
    assert lo.intercity_at_risk is False  # far below 90%


async def test_margin_guard_needs_local_transport_in_scope():
    covers = [BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD, BudgetItem.ACTIVITIES]
    sec, warns = await snug(86, covers=covers)
    assert sec.intercity_at_risk is False and "BUDGET_INTERCITY_MAY_NOT_FIT" not in [w.code for w in warns]


def test_max_rail_rate_is_the_cautious_table_value():
    assert cl.max_rail_rate_usd_per_km() == Decimal("0.33")


async def test_transit_pass_caps_local_transport():
    req, brief = de_trip(100000, nights=8)  # 9 days, one calendar month
    sec = await BudgetCalculator(FakeFx(1.0856)).compute(req, brief, flights=flights())
    lt = [ln for ln in sec.lines if ln.category == BudgetItem.LOCAL_TRANSPORT and ln.line_kind is None]
    assert len(lt) == 1 and "Deutschlandticket" in lt[0].description and "1 calendar month(s)" in lt[0].description
    assert lt[0].amount.amount == Decimal("72.52") and "monthly pass" in lt[0].unit_note  # 66.80 x 1.0856


async def test_transit_pass_not_applied_with_child():
    req, brief = de_trip(100000, travellers=2, ages=[AgeGroup.ADULT, AgeGroup.CHILD])
    sec = await BudgetCalculator(FakeFx(1.0856)).compute(req, brief, flights=flights())
    assert not any("Deutschlandticket" in ln.description for ln in sec.lines)


async def test_transit_pass_price_by_date():
    req, brief = de_trip(100000, start=dt.date(2026, 12, 3), nights=8)
    sec = await BudgetCalculator(FakeFx(1.0856)).compute(req, brief, flights=flights())
    lt = next(ln for ln in sec.lines if "Deutschlandticket" in ln.description)
    assert lt.amount.amount == Decimal("68.39")  # 63.00 x 1.0856, one month in Dec 2026


async def test_transit_pass_two_months():
    req, brief = de_trip(100000, start=dt.date(2027, 6, 30), nights=20)  # 30 Jun to 20 Jul touches two months
    sec = await BudgetCalculator(FakeFx(1.0856)).compute(req, brief, flights=flights())
    lt = next(ln for ln in sec.lines if "Deutschlandticket" in ln.description)
    assert "2 calendar month(s)" in lt.description and lt.amount.amount == Decimal("145.04")  # 2 x 66.80 x 1.0856


async def test_transit_pass_not_applied_without_fx():
    req, brief = de_trip(100000)
    sec = await BudgetCalculator(FakeFx(None)).compute(req, brief, flights=flights())
    assert not any("Deutschlandticket" in ln.description for ln in sec.lines)


@pytest.mark.parametrize("nights", [2])
async def test_pass_not_applied_when_daily_total_is_lower(nights):
    req, brief = de_trip(100000, nights=nights)
    brief = brief.model_copy(update={"city_plan": brief.city_plan[:1]})
    sec = await BudgetCalculator(FakeFx(1.0856)).compute(req, brief, flights=flights())
    assert not any("Deutschlandticket" in ln.description for ln in sec.lines)


async def test_highlight_before_intercity():
    from app.orchestration import fallbacks

    sec, _ = await snug(86)
    req, brief = de_trip(5000)
    hl = fallbacks.deterministic_highlights(req, brief, budget=sec)
    assert "Budget status: WITHIN before travel between cities (estimate)" in hl
    quiet, _ = await snug(900)
    assert f"Budget status: {quiet.status.value} (estimate)" in fallbacks.deterministic_highlights(req, brief, budget=quiet)


async def test_synth_payload_flag():
    from app.orchestration import synthesizer as syn

    sec, warns = await snug(86)
    req, brief = de_trip(5000)
    p = syn.synth_payload_compact(req, brief, visa=None, flights=None, hotels=None, itinerary=None, dining=None,
                                  budget=sec, warnings=warns, max_tokens=2000)
    assert p["budget"]["intercity_at_risk"] is True


# ---- A10.8 / A10.9a
def _nl_rates(bed):
    return cl.CostRates(
        country="NL", tier=cl.Tier.BUDGET, hotel_room_night=Decimal(150), food_pp_day=Decimal(35), activities_pp_day=Decimal(15),
        local_transport_pp_day=Decimal(7), matched="country", hostel_bed_night=bed,
    )


def _over_section():
    from app.models.common import Money
    from app.models.sections import Basis, BudgetLine, BudgetScope, UserBudget

    ln = BudgetLine(category=BudgetItem.FOOD, description="x", amount=Money(amount=Decimal(300), currency="USD"), basis=Basis.ESTIMATED, in_scope=True)
    return __import__("app.models.sections", fromlist=["BudgetSection"]).BudgetSection(
        currency="USD", user_budget=UserBudget(amount=100, currency="USD", scope=BudgetScope.TOTAL, covers=[BudgetItem.FOOD]),
        travelers_count=1, lines=[ln], total_estimated=Money(amount=Decimal(300), currency="USD"),
        total_in_scope=Money(amount=Decimal(300), currency="USD"), budget_total=Money(amount=Decimal(100), currency="USD"),
        difference=Money(amount=Decimal(-200), currency="USD"),
    )


def _shorten(monkeypatch, *, bed_used):
    from types import SimpleNamespace

    from app.services.budget import savings_tips_for

    monkeypatch.setattr(cl, "lookup", lambda country, tier: _nl_rates(Decimal(55)))
    tips = savings_tips_for(_over_section(), stops=[SimpleNamespace(country="NL")], tier=cl.Tier.BUDGET, rooms=1,
                            usd_rate=Decimal(1), riders=1, bed_used=bed_used)
    return next(t for t in tips if t.startswith("Shortening the trip"))


def test_shorten_tip_uses_dorm_rate_b1(monkeypatch):
    assert "saves roughly 112 USD" in _shorten(monkeypatch, bed_used=True)  # 55 + 35 + 15 + 7


def test_shorten_tip_room_rate_when_no_bed(monkeypatch):
    assert "saves roughly 207 USD" in _shorten(monkeypatch, bed_used=False)  # 150 + 35 + 15 + 7


async def test_lean_uses_low_end_and_as_planned_keeps_figure():
    from app.models.common import Money
    from app.models.sections import FigureBasis, FlightOption, FlightSection, PriceScope

    from .test_budget_incomplete import make_brief, make_req

    opt = FlightOption(id="R1", price_figure=Money(amount=Decimal("680.41"), currency="USD"), price_scope=PriceScope.PER_PERSON,
                       figure_basis=FigureBasis.FLOOR, figure_low=Money(amount=Decimal("341.55"), currency="USD"))
    req = make_req(amount=Decimal(8000))
    brief = make_brief(req)
    fl = FlightSection(options=[opt])
    planned = await BudgetCalculator(FakeFx()).compute(req, brief, flights=fl)
    lean = await BudgetCalculator(FakeFx()).compute(req, brief, flights=fl, profile=CostProfile.LEAN)
    p = next(x for x in planned.lines if x.category == BudgetItem.FLIGHTS)
    ln = next(x for x in lean.lines if x.category == BudgetItem.FLIGHTS)
    assert p.amount.amount == Decimal("680.41") * len(req.travelers) and "distance estimate; no dated fare found" in p.description
    assert ln.amount.amount == Decimal("341.55") * len(req.travelers)
    assert "lowest round-trip teaser seen × season factor; not a dated fare" in ln.description
    assert "floor" not in p.description.lower() and "floor" not in ln.description.lower()


# ---- A11.5b / A11.6
def _one_trip_itinerary(brief, keep_day=3):
    from .test_lean_plan import itinerary

    itin = itinerary(brief)
    for d in itin.days:
        for x in d.items:
            if x.day_trip and d.day_number != keep_day:
                x.day_trip = False
    return itin


async def test_planned_includes_day_trip_transport_nl():
    from .test_lean_plan import lean_budget  # noqa: F401  (same fixtures)

    req = r1_req(amount=2000)
    brief = r1_brief(req, country="NL")
    sec = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=flights(), itinerary=_one_trip_itinerary(brief))
    (ln,) = [x for x in sec.lines if x.description.startswith("Day-trip transport")]
    assert ln.category == BudgetItem.LOCAL_TRANSPORT and ln.amount.amount == Decimal("30.00") * len(req.travelers)
    assert "1 day trip(s)" in ln.description


async def test_no_key_no_day_trip_line():
    req = r1_req(amount=2000)
    brief = r1_brief(req, country="FR")
    sec = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=flights(), itinerary=_one_trip_itinerary(brief))
    assert not [x for x in sec.lines if x.description.startswith("Day-trip transport")]


async def test_lean_transport_not_above_planned_b1(caplog):
    import logging

    from .test_lean_plan import lean_budget

    with caplog.at_level(logging.INFO):
        b, *_ = await lean_budget()
    lean = b.lean_plan
    cat = lambda sec: sum((x.amount.amount for x in sec.lines if x.category == BudgetItem.LOCAL_TRANSPORT), Decimal(0))  # noqa: E731
    assert lean is not None and cat(b) >= cat(lean)
    assert "lean_category_above_planned" not in caplog.text
    lt = next(x for x in lean.lines if x.category == BudgetItem.LOCAL_TRANSPORT)
    assert "includes" in lt.description and "day trip(s)" in lt.description


async def test_lean_note_lowest_plausible_when_low_end():
    from app.models.common import Money
    from app.models.sections import FigureBasis, FlightOption, FlightSection, PriceScope

    opt = FlightOption(id="R1", price_figure=Money(amount=Decimal("680.41"), currency="USD"), price_scope=PriceScope.PER_PERSON,
                       figure_basis=FigureBasis.FLOOR, figure_low=Money(amount=Decimal("341.55"), currency="USD"))
    req = r1_req(amount=500)
    from .test_lean_plan import PARAMS

    b = await BudgetCalculator(FakeFx(1.0), lean=PARAMS).compute(req, r1_brief(req, country="NL"), flights=FlightSection(options=[opt]))
    assert b.lean_plan is not None and b.minimum_note.startswith("Lowest plausible for these dates")
    assert b.lean_plan.notes[0] == b.minimum_note


async def test_lean_note_realistic_without_low_end():
    from .test_lean_plan import lean_budget

    b, *_ = await lean_budget()
    assert b.minimum_note.startswith("Realistic minimum for these dates")
