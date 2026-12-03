import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from app.services import cost_levels as cl
from app.services.cost_levels import CostLevelsError, Tier

DATA = Path(cl.__file__).resolve().parent.parent / "data"


def test_pinned_file_loads_and_exact_country_wins():
    r = cl.lookup("fr", Tier.MID)
    assert r is not None and r.matched == "country" and r.country == "FR"
    assert (r.hotel_room_night, r.food_pp_day, r.activities_pp_day, r.local_transport_pp_day) == (
        Decimal(160), Decimal(60), Decimal(30), Decimal(12))


@pytest.mark.parametrize("iso", ["FR", "DE", "ES", "IT", "GB", "US", "TR", "AE", "EG", "JO", "LB", "JP", "TH"])
def test_required_countries_exist_with_ordered_tiers(iso):
    lo, mid, hi = (cl.lookup(iso, t) for t in (Tier.BUDGET, Tier.MID, Tier.HIGH))
    assert lo and mid and hi
    assert lo.hotel_room_night <= mid.hotel_room_night <= hi.hotel_room_night
    assert lo.food_pp_day <= mid.food_pp_day <= hi.food_pp_day


def test_region_fallback_and_unknown_country():
    r = cl.lookup("AT", Tier.HIGH)
    assert r is not None and r.matched == "EU_WEST_OTHER" and r.hotel_room_night == Decimal(290)
    assert cl.lookup("ZZ") is None and cl.lookup(None) is None and cl.lookup("") is None


@pytest.mark.parametrize("mn,mx,hostel,tier", [
    (None, None, False, Tier.MID), (3, 3, False, Tier.MID), (2, 2, False, Tier.BUDGET), (1, None, False, Tier.BUDGET),
    (4, 5, False, Tier.HIGH), (None, 4, False, Tier.HIGH), (4, 5, True, Tier.BUDGET)])
def test_tier_for(mn, mx, hostel, tier):
    assert cl.tier_for(mn, mx, hostel) == tier


def test_exact_decimal_maths_uses_q2():
    r = cl.lookup("FR", Tier.MID)
    assert r
    assert cl.hotel_cost(r, 1, 10) == Decimal("1600.00")
    assert cl.food_cost(r, Decimal("1.6"), 11) == Decimal("1056.00")
    assert cl.activities_cost(r, Decimal("1.5"), Decimal("1.3"), 11) == Decimal("643.50")
    assert cl.transport_cost(r, 2, 11) == Decimal("264.00")
    assert cl.daily_food_per_person(r) == Decimal("60.00") and cl.daily_transport_per_person(r) == Decimal("12.00")
    assert cl.food_cost(r, Decimal("0.6"), 3) == Decimal("108.00")


def test_tampered_data_fails_closed(tmp_path):
    for n in ("CHECKSUMS", "cost_levels.yaml"):
        shutil.copy(DATA / n, tmp_path / n)
    cl.load_cost_levels(tmp_path)  # untouched copy verifies
    (tmp_path / "cost_levels.yaml").write_text((DATA / "cost_levels.yaml").read_text() + "\n# tampered\n")
    with pytest.raises(CostLevelsError):
        cl._load.cache_clear()
        cl.load_cost_levels(tmp_path)
    assert cl.lookup("FR", Tier.MID, data_dir=tmp_path) is None


def test_missing_pin_fails_closed(tmp_path):
    shutil.copy(DATA / "cost_levels.yaml", tmp_path / "cost_levels.yaml")
    (tmp_path / "CHECKSUMS").write_text("# nothing pinned\n")
    with pytest.raises(CostLevelsError):
        cl.load_cost_levels(tmp_path)


def test_intercity_rail_rate_only_where_sourced():
    from decimal import Decimal

    assert cl.intercity_rail_rate("NL", cl.Tier.MID) == Decimal("0.18") and cl.intercity_rail_rate("NL", cl.Tier.HIGH) == Decimal("0.33")
    assert cl.intercity_rail_rate("NL", cl.Tier.BUDGET) == Decimal("0.18")  # no saver fare: falls back to MID, the higher figure
    for iso in ("DE", "FR", "IT", "ES", "AT", "CH", "BE", "ZZ", None):  # researched, no defensible source
        assert cl.intercity_rail_rate(iso, cl.Tier.MID) is None
