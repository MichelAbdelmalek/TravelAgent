"""Task 7: real Google restaurants replace AI restaurant rows per city."""

from __future__ import annotations

from app.models.common import Section
from app.models.sections import Confidence, DiningSection, PlaceSource, PriceLevel, Restaurant
from app.orchestration.real_places import CityResults, apply_dining, fetch_real_places
from app.tools.places import PlaceKind

from .tabs_fixtures import OFFICIAL
from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich
from .test_real_places import FIXTURE_NAMES, FIXTURE_REVIEW_SNIPPETS, FakeClient, fixture, on, setup


def row(rid: str, city: str, *, ai: bool = False, source: PlaceSource = PlaceSource.AI_SUGGESTION) -> Restaurant:
    return Restaurant(id=rid, name=f"Name {rid}", city=city, source=source, ai_generated=ai)


def section() -> DiningSection:
    return DiningSection(
        restaurants=[
            row("r1", "Paris", ai=True),
            row("r2", "Paris", source=PlaceSource.AI_SUGGESTION),
            row("r3", "Paris", source=PlaceSource.WEB_SEARCH),
            row("r4", "Lyon", ai=True),
        ]
    )


def paris() -> list[CityResults]:
    return [CityResults("Paris", None, fixture(PlaceKind.RESTAURANT), None)]


def test_replaces_ai_rows_for_city_only():
    sec = section()
    n = apply_dining(sec, paris(), "vegan", OFFICIAL, [])
    assert n > 0
    paris_rows = [r for r in sec.restaurants if r.city == "Paris"]
    assert not any(r.ai_generated or r.source is PlaceSource.AI_SUGGESTION for r in paris_rows)
    assert any(r.id == "r3" for r in paris_rows)
    assert [r.id for r in sec.restaurants if r.city == "Lyon"] == ["r4"]
    g = [r for r in paris_rows if r.source is PlaceSource.GOOGLE_PLACES]
    assert len(g) == n and all(r.google is not None and r.map_link == r.google.maps_link for r in g)


def test_empty_results_keep_ai_rows():
    for res in ([CityResults("Paris", None, [], None)], [CityResults("Paris", None, None, None)]):
        sec = section()
        before = sec.model_dump()
        assert apply_dining(sec, res, "vegan", OFFICIAL, []) == 0
        assert sec.model_dump() == before


def test_diet_note_and_confidence():
    sec = section()
    apply_dining(sec, paris(), "vegan", OFFICIAL, [])
    g = [r for r in sec.restaurants if r.source is PlaceSource.GOOGLE_PLACES]
    assert all(r.notes == "Found by a Google search for vegan restaurants; check the menu." for r in g)
    assert all(r.diet_confidence is Confidence.LOW and r.diet_tags == [] for r in g)
    assert all(isinstance(r.price_level, PriceLevel) for r in g)
    sec2 = section()
    apply_dining(sec2, paris(), None, OFFICIAL, [])
    assert all(r.notes is None for r in sec2.restaurants if r.source is PlaceSource.GOOGLE_PLACES)


def test_attribution_set_only_when_added():
    sec = section()
    apply_dining(sec, [CityResults("Paris", None, [], None)], "vegan", OFFICIAL, [])
    assert sec.attribution is None
    apply_dining(sec, paris(), "vegan", OFFICIAL, [])
    assert sec.attribution == "Contains data from Google Maps"


def test_ids_unique_after_merge():
    sec = section()
    apply_dining(sec, paris() + [CityResults("Lyon", None, fixture(PlaceKind.RESTAURANT), None)], None, OFFICIAL, [])
    ids = [r.id for r in sec.restaurants]
    assert len(ids) == len(set(ids)) and all(i.startswith("r") for i in ids)


def test_one_invalid_place_is_dropped(monkeypatch):
    from app.orchestration import real_places

    real = real_places.to_facts
    calls = {"n": 0}

    def flaky(p, official, urls):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("boom")
        return real(p, official, urls)

    monkeypatch.setattr(real_places, "to_facts", flaky)
    sec = section()
    n = apply_dining(sec, paris(), None, OFFICIAL, [])
    assert n == len([r for r in sec.restaurants if r.source is PlaceSource.GOOGLE_PLACES]) and n >= 1


async def test_restaurant_query_uses_diet_word(settings):
    req, brief = setup(tags=("VEGAN",))
    c = FakeClient()
    await fetch_real_places(c, on(settings), req, brief)
    assert "vegan restaurants in Paris, France" in [q for q, k, _ in c.calls if k is PlaceKind.RESTAURANT]


async def test_enrich_flow_no_google_text_in_prompts(settings, monkeypatch):
    from app.orchestration import enrich

    rt = FakeRuntime(good_scripts())
    client = FakeClient()
    real_init = enrich.Enricher.__init__

    def init(self, ctx, sched):
        ctx.places = client
        real_init(self, ctx, sched)

    monkeypatch.setattr(enrich.Enricher, "__init__", init)
    _res, sections, *_ = await run_enrich(on(settings), rt)
    dining = sections[Section.DINING]
    assert any(r.source is PlaceSource.GOOGLE_PLACES for r in dining.restaurants)
    assert dining.attribution == "Contains data from Google Maps"
    ids = [r.id for r in dining.restaurants]
    assert len(ids) == len(set(ids))
    blob = [c.system + c.user for c in rt.calls]
    assert not any(n in p for p in blob for n in FIXTURE_NAMES + FIXTURE_REVIEW_SNIPPETS)


def test_new_ids_never_reuse_removed_ids():
    sec = DiningSection(
        restaurants=[row(f"r{i}", "Paris", ai=True) for i in range(5, 11)] + [row(f"r{i}", "Lyon", ai=True) for i in range(1, 5)]
    )
    removed = {r.id for r in sec.restaurants}
    apply_dining(sec, paris() + [CityResults("Lyon", None, fixture(PlaceKind.RESTAURANT), None)], None, OFFICIAL, [])
    new = [r.id for r in sec.restaurants if r.source is PlaceSource.GOOGLE_PLACES]
    assert new and not (set(new) & removed) and all(int(i[1:]) > 10 for i in new)
    assert len({r.id for r in sec.restaurants}) == len(sec.restaurants)


def _verified(rid: str) -> Restaurant:
    from app.models.sections import PlaceVerification, VerifyStatus

    r = row(rid, "Paris", ai=True)
    r.verification = PlaceVerification(status=VerifyStatus.VERIFIED, lat=48.85, lon=2.35)
    return r


def test_verified_ai_row_survives_and_stays_a_meal_candidate():
    from app.orchestration import places

    sec = DiningSection(restaurants=[_verified("r1"), row("r2", "Paris", ai=True)])
    apply_dining(sec, paris(), None, OFFICIAL, [])
    ids = [r.id for r in sec.restaurants]
    assert "r1" in ids and "r2" not in ids
    assert [c.restaurant_id for c in places.candidates(sec, [])] == ["r1"]
