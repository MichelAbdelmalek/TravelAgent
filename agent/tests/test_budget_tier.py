"""A7.1: one cost tier (resolve_tier == budget_level), the hostel bed rate, and the fallback without the table."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.common import AccommodationType, BudgetItem
from app.models.sections import CostTier, TierReason
from app.orchestration import tabs
from app.orchestration.fallbacks import deterministic_brief
from app.services import budget_tier as bt
from app.services import cost_levels as cl
from app.services.budget import BudgetCalculator
from app.services.link_policy import load_official_domains

from .test_budget import FakeFx
from .test_budget_incomplete import make_req


def r1_req(amount=500, stars=None, types=(), travellers=1):
    req = make_req(amount=Decimal(amount))
    acc = req.preferences.accommodation.model_copy(update={"min_stars": stars, "max_stars": stars, "types": list(types)})
    req = req.model_copy(update={
        "preferences": req.preferences.model_copy(update={"accommodation": acc}),
        "travelers": req.travelers[:travellers],
        "destination": req.destination.model_copy(update={"country": "NL"}),
        "budget": req.budget.model_copy(update={"covers": [BudgetItem.FLIGHTS, BudgetItem.ACCOMMODATION, BudgetItem.FOOD,
                                                          BudgetItem.ACTIVITIES, BudgetItem.LOCAL_TRANSPORT]}),
    })
    return req


def r1_brief(req, country="NL", nights=7):
    b = deterministic_brief(req, load_official_domains())
    start = dt.date(2027, 4, 12)
    end = start + dt.timedelta(days=nights)
    stop = b.city_plan[0].model_copy(update={"city": "Amsterdam", "country": country, "nights": nights, "check_in": start, "check_out": end})
    return b.model_copy(update={
        "resolved_dates": b.resolved_dates.model_copy(update={"start_date": start, "end_date": end, "nights": nights}),
        "city_plan": [stop], "origin_iata": None, "arrival_airport_iata": None,
    })


async def test_r1_brief_is_budget_tier_with_bed_rate():
    req = r1_req()
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req))
    assert b.cost_tier is CostTier.BUDGET and b.tier_reason is TierReason.BUDGET_LEVEL
    acc = next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION)
    assert acc.tier is CostTier.BUDGET and "dorm bed, 7 nights × 1 bed" in acc.description and "rough planning figure" in acc.description
    assert acc.amount.amount == Decimal("385.00") and acc.unit_note and "per bed per night" in acc.unit_note  # 7 x 55 (below the room rate)


async def test_four_stars_is_high_and_stars_win():
    req = r1_req(stars=4)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req))
    assert b.cost_tier is CostTier.HIGH and b.tier_reason is TierReason.STARS
    acc = next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION)
    assert "dorm bed" not in acc.description and acc.amount.amount == Decimal("2240.00")  # 7 x 320, one room


async def test_hostel_only_types_use_beds_and_the_cheaper_of_bed_and_room_wins():
    req = r1_req(amount=4000, types=[AccommodationType.HOSTEL], travellers=1)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req))
    assert b.tier_reason is TierReason.HOSTEL_ONLY and b.cost_tier is CostTier.BUDGET
    assert "dorm bed" in next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION).description
    two = r1_req(amount=4000, types=[AccommodationType.HOSTEL], travellers=2)  # 2 beds x 55 x 7 = 770 > one room (700)
    b2 = await BudgetCalculator(FakeFx(1.0)).compute(two, r1_brief(two))
    acc = next(ln for ln in b2.lines if ln.category == BudgetItem.ACCOMMODATION)
    assert "dorm bed" not in acc.description and acc.amount.amount == Decimal("700.00")


async def test_family_party_keeps_the_room_rate_at_budget_tier():
    req = r1_req(travellers=2)  # adult + child: not eligible for the dorm-bed rule
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req))
    acc = next(ln for ln in b.lines if ln.category == BudgetItem.ACCOMMODATION)
    assert "dorm bed" not in acc.description and acc.amount.amount == Decimal("700.00")


async def test_no_fx_means_mid_default():
    req = r1_req()
    req = req.model_copy(update={"budget": req.budget.model_copy(update={"currency": "EUR"})})  # needs EUR->USD
    b = await BudgetCalculator(FakeFx(None)).compute(req, r1_brief(req))
    assert b.cost_tier is CostTier.MID and b.tier_reason is TierReason.DEFAULT


@pytest.mark.parametrize("amount", [100, 300, 500, 900, 1500, 3000, 6000, 12000])
@pytest.mark.parametrize("country", ["NL", "FR", "TH", "ZZ"])
def test_level_agrees_with_tier(amount, country):
    req = r1_req(amount=amount)
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"country": country})})
    brief = r1_brief(req, country=country)
    level = tabs.budget_level(req, brief, 1.0)
    tier, reason = bt.resolve_tier(req, brief, 1.0)
    assert level == bt.budget_level(req, brief, 1.0)
    if bt.mid_daily_ground_usd(req, brief) is None:
        assert (level, tier, reason) == ("MID", cl.Tier.MID, TierReason.DEFAULT)
    else:
        assert level in ("LOW", "MID") and reason is TierReason.BUDGET_LEVEL
        assert {"LOW": cl.Tier.BUDGET, "MID": cl.Tier.MID}[level] is tier


def test_missing_optional_table_keys_fall_back_without_inventing(tmp_path):
    import shutil

    from app.services.cost_levels import _DATA_DIR

    for f in ("cost_levels.yaml", "CHECKSUMS"):
        shutil.copy(_DATA_DIR / f, tmp_path / f)
    text = (tmp_path / "cost_levels.yaml").read_text()
    stripped = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith(("hostel_bed_night", "food_pp_day_cheap", "day_trip_transport_pp", "peak_months")))
    import hashlib

    (tmp_path / "cost_levels.yaml").write_text(stripped)
    sums = [ln for ln in (tmp_path / "CHECKSUMS").read_text().splitlines() if "cost_levels.yaml" not in ln]
    sums.append(hashlib.sha256(stripped.encode()).hexdigest() + "  cost_levels.yaml")
    (tmp_path / "CHECKSUMS").write_text("\n".join(sums) + "\n")
    r = cl.lookup("NL", cl.Tier.BUDGET, data_dir=tmp_path)
    assert r is not None and r.hostel_bed_night is None and r.food_pp_day_cheap is None and r.peak_months == ()
    full = cl.lookup("NL", cl.Tier.BUDGET)
    assert full.hostel_bed_night == 55 and full.food_pp_day_cheap == 25 and 4 in full.peak_months


# ----------------------------------------------------------------------------- A8.1


def _flights(usd="559.94"):
    from app.models.common import Money
    from app.models.sections import DataSource, FlightOption, FlightSection, PriceBasis, PriceScope

    opt = FlightOption(id="R1", price=Money(amount=Decimal(usd), currency="USD"),
                       price_figure=Money(amount=Decimal(usd), currency="USD"), price_scope=PriceScope.PER_PERSON,
                       price_basis=PriceBasis.OBSERVED_UNVERIFIED)
    return FlightSection(data_source=DataSource.WEB_SEARCH, options=[opt])


def test_ground_budget_lb_de_is_mid():
    req = r1_req(amount=2500)
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"country": "DE"})})
    brief = r1_brief(req, country="DE", nights=8)
    tier, reason = bt.resolve_tier(req, brief, 1.0, _flights())
    assert tier is cl.Tier.MID and reason is TierReason.BUDGET_LEVEL
    assert bt.budget_level(req, brief, 1.0, _flights()) == "MID"


async def test_ground_budget_lb_de_within():
    req = r1_req(amount=2500)
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"country": "DE"})})
    brief = r1_brief(req, country="DE", nights=8)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, brief, flights=_flights())
    assert b.cost_tier is CostTier.MID and b.status is not None and b.status.value == "WITHIN"
    assert Decimal(2350) <= b.total_in_scope.amount <= Decimal(2560)
    assert all("option R1" not in ln.description for ln in b.lines)


async def test_eg_nl_still_budget_over():
    req = r1_req(amount=500)
    b = await BudgetCalculator(FakeFx(1.0)).compute(req, r1_brief(req))
    assert b.cost_tier is CostTier.BUDGET and b.status.value == "OVER"


def test_stars_5_gives_high_and_min_stars_4_gives_high():
    for stars in (5, 4):
        req = r1_req(amount=100, stars=stars)
        tier, reason = bt.resolve_tier(req, r1_brief(req), 1.0)
        assert tier is cl.Tier.HIGH and reason is TierReason.STARS
    req = r1_req(amount=100, stars=None)
    acc = req.preferences.accommodation.model_copy(update={"min_stars": 4, "max_stars": None})
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={"accommodation": acc})})
    assert bt.resolve_tier(req, r1_brief(req), 1.0)[0] is cl.Tier.HIGH


def test_never_high_without_stars():
    for amount in (0, 1, 50, 99, 700, 2500, 10_000, 55_555, 100_000):  # sweep (hypothesis is not installed)
        req = r1_req(amount=amount)
        assert bt.resolve_tier(req, r1_brief(req), 1.0)[0] is not cl.Tier.HIGH
        assert tabs.budget_level(req, r1_brief(req), 1.0) != "HIGH"


def test_flights_not_in_scope_not_subtracted():
    req = r1_req(amount=2500)
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"country": "DE"}),
                                 "budget": req.budget.model_copy(update={"covers": [BudgetItem.ACCOMMODATION, BudgetItem.FOOD]})})
    brief = r1_brief(req, country="DE", nights=8)
    assert bt.flight_usd_for_tier(req, brief, _flights(), 1.0) is None


def test_flight_usd_falls_back_to_the_distance_floor():
    req = r1_req(amount=2500)
    brief = r1_brief(req, country="DE", nights=8).model_copy(update={"origin_iata": "BEY", "arrival_airport_iata": "BER"})
    usd = bt.flight_usd_for_tier(req, brief, None, 1.0)
    assert usd is not None and 400 < usd < 1200


def test_saving_tip_wording():
    from app.models.common import Money
    from app.models.sections import BudgetSection
    from app.services.budget import savings_tips_for

    stops = r1_brief(r1_req()).city_plan
    from app.models.sections import UserBudget

    sec = BudgetSection(currency="USD", user_budget=UserBudget(amount=1, currency="USD", scope="TOTAL", covers=[]),
                        travelers_count=1, lines=[], total_estimated=Money(amount=1, currency="USD"),
                        total_in_scope=Money(amount=1, currency="USD"), budget_total=Money(amount=1, currency="USD"),
                        difference=Money(amount=0, currency="USD"))
    for reason, expect in ((TierReason.BUDGET_LEVEL, "used for this estimate"), (TierReason.STARS, "your chosen star level")):
        tips = savings_tips_for(sec, stops=stops, tier=cl.Tier.HIGH, usd_rate=Decimal(1), tier_reason=reason)
        joined = " ".join(tips)
        assert "current level" not in joined and expect in joined
