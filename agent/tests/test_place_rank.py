from app.models.common import DietTag
from app.services import place_rank as pr
from app.tools.places import GPlace, PlaceKind


def gp(pid: str, rating: float | None, count: int | None) -> GPlace:
    return GPlace(
        place_id=pid, name=pid, rating=rating, count=count,
        price_level=None, maps_uri=None, reviews=(), summary=None,
    )


def ids(ps: list[GPlace]) -> list[str]:
    return [p.place_id for p in ps]


def test_rank_filters_and_orders():
    ps = [gp("few", 4.9, 10), gp("low", 3.4, 900), gp("a", 4.9, 60), gp("b", 4.6, 2000)]
    assert ids(pr.rank(ps, 5)) == ["b", "a"]


def test_rank_missing_fields_dropped():
    ps = [gp("n1", None, 100), gp("n2", 4.5, None), gp("n3", None, None), gp("ok", 4.0, 20)]
    assert ids(pr.rank(ps, 5)) == ["ok"]
    assert pr.rank([], 5) == []


def test_rank_limit_and_tie_break():
    ps = [gp("z", 4.0, 100), gp("a", 4.0, 100), gp("m", 4.0, 300)]
    out = pr.rank(ps, 5)
    assert ids(out) == ["m", "a", "z"]
    assert ids(pr.rank(list(reversed(ps)), 5)) == ids(out)
    assert ids(pr.rank(ps, 2)) == ["m", "a"]


def test_score_formula():
    p = gp("x", 5.0, 50)
    assert pr.score(p) == 4.5


def test_split_disjoint_and_caps():
    ps = [gp(f"p{i:02d}", 4.5 + (i % 3) * 0.1, 50 + i * 20) for i in range(20)]
    top, gems = pr.split_attractions(ps)
    assert len(top) == 6
    assert len(gems) <= 4
    assert not set(ids(top)) & set(ids(gems))
    assert [p.count for p in top] == sorted((p.count for p in top), reverse=True)


def test_split_empty_and_none():
    assert pr.split_attractions([]) == ([], [])
    top, gems = pr.split_attractions([gp("n", None, None), gp("m", 4.9, None)])
    assert top == [] and gems == []


def test_gem_bounds():
    ps = [gp(f"t{i}", 4.0, 5000 + i) for i in range(6)]
    ps += [gp("in", 4.5, 50), gp("hi", 4.5, 501), gp("lo", 4.4, 200), gp("few", 4.8, 49)]
    top, gems = pr.split_attractions(ps)
    assert ids(gems) == ["in"]


def test_diet_word_priority():
    assert pr.diet_word([DietTag.VEGETARIAN, DietTag.VEGAN]) == "vegan"
    assert pr.diet_word([DietTag.GLUTEN_FREE, DietTag.KOSHER]) == "kosher"
    assert pr.diet_word([DietTag.GLUTEN_FREE]) == "gluten-free"
    assert pr.diet_word([DietTag.LOW_SODIUM]) is None
    assert pr.diet_word([]) is None


def test_query_has_only_city_country_category():
    assert pr.query(PlaceKind.RESTAURANT, "Berlin", "Germany", "vegan") == "vegan restaurants in Berlin, Germany"
    assert pr.query(PlaceKind.RESTAURANT, "Berlin", "Germany", None) == "restaurants in Berlin, Germany"
    assert pr.query(PlaceKind.HOTEL, "Berlin", "Germany", "vegan") == "hotels in Berlin, Germany"
    assert pr.query(PlaceKind.ATTRACTION, "Berlin", "Germany", None) == "top tourist attractions in Berlin, Germany"
