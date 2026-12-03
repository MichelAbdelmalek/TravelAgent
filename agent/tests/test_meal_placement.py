import pytest

from app.services import meal_placement as mpl
from app.services.place_match import haversine_km

C = (52.3702, 4.8952)


def stop(i, t, dlat=0.0, dlon=0.0):
    return mpl.Stop(i, t, C[0] + dlat, C[1] + dlon)


def rest(i, dlat=0.0, dlon=0.0, city="Amsterdam", diet=False):
    return mpl.Candidate(i, city, C[0] + dlat, C[1] + dlon, diet)


def day(n, *stops, city="Amsterdam", center=None):
    return mpl.DayPlan(n, city, tuple(stops), center)


def test_walk_minutes_estimate():
    km = haversine_km(C[0], C[1], C[0] + 0.01, C[1])  # ~1.11 km
    assert mpl.walk_minutes(km, 1.3, 4.8) == round(km * 1.3 / 4.8 * 60)
    assert mpl.walk_minutes(0.0, 1.3, 4.8) == 1


def test_lunch_and_dinner_anchors_and_nearest_stop():
    d = day(1, stop("a", "MORNING", 0.0), stop("b", "MIDDAY", 0.002), stop("c", "EVENING", 0.03))
    a = mpl.anchors(d)
    assert a["LUNCH"][0][0] == pytest.approx(C[0] + 0.001) and [s.item_id for s in a["LUNCH"][1]] == ["a", "b"]
    assert [s.item_id for s in a["DINNER"][1]] == ["c"]
    p = mpl.assign([d], [rest("r1", 0.0005), rest("r2", 0.03)])
    m = p.meals[1]
    assert [(x.slot, x.restaurant_id) for x in m] == [("LUNCH", "r1"), ("DINNER", "r2")]
    assert m[0].near_item_id in ("a", "b") and m[1].near_item_id == "c" and m[0].walk_minutes >= 1


def test_fallback_to_first_and_last_stop_when_no_matching_time():
    d = day(1, stop("a", "AFTERNOON", 0.0), stop("z", "AFTERNOON", 0.04))
    a = mpl.anchors(d)
    assert a["LUNCH"][1][0].item_id == "a" or a["LUNCH"][1][0].item_id == "a"
    assert [s.item_id for s in a["DINNER"][1]] == ["a", "z"]


def test_restaurant_used_once_per_trip_and_deterministic():
    days = [day(1, stop("a", "MIDDAY")), day(2, stop("b", "MIDDAY"))]
    rs = [rest("only", 0.001)]
    p = mpl.assign(days, rs)
    used = [m.restaurant_id for ms in p.meals.values() for m in ms if m.restaurant_id]
    assert used == ["only"]
    assert p == mpl.assign(list(reversed(days)), list(reversed(rs)))


def test_same_city_only_and_walk_cap_gives_empty_slot():
    d = day(1, stop("a", "MIDDAY"))
    far = rest("far", 0.05)  # ~5.5 km
    other_city = rest("paris", 0.0001, city="Paris")
    p = mpl.assign([d], [far, other_city], max_walk_min=20)
    assert [(m.slot, m.restaurant_id) for m in p.meals[1]] == [("LUNCH", ""), ("DINNER", "")]  # city has a restaurant, none in reach
    assert mpl.assign([d], [other_city]).meals == {}  # no restaurant with coordinates in the day's city: no empty rows


def test_diet_match_beats_distance_within_cap():
    d = day(1, stop("a", "MIDDAY"))
    near, vegan = rest("near", 0.0005), rest("vegan", 0.006, diet=True)
    p = mpl.assign([d], [near, vegan], max_walk_min=20)
    assert p.meals[1][0].restaurant_id == "vegan"
    cap = mpl.assign([d], [near, vegan], max_walk_min=3)  # diet match outside the cap loses
    assert cap.meals[1][0].restaurant_id == "near"


def test_day_without_coordinates_uses_city_centre():
    d = day(1, center=C)
    p = mpl.assign([d], [rest("r", 0.001)])
    assert p.meals[1][0].restaurant_id == "r" and p.meals[1][0].near_item_id is None
    assert mpl.assign([day(2)], [rest("r", 0.001)]).meals == {}


def test_greedy_prefers_smallest_walk_across_slots():
    d1 = day(1, stop("a", "MIDDAY", 0.0), stop("e", "EVENING", 0.02))
    p = mpl.assign([d1], [rest("x", 0.0002), rest("y", 0.0204)])
    assert [m.restaurant_id for m in p.meals[1]] == ["x", "y"]
    assert p.restaurant_ids(1) == ["x", "y"]
