"""Task 8: places to visit (top attractions and hidden gems) from Google, phase 1 (itinerary untouched)."""

from __future__ import annotations

import logging

from app.models.common import DataSource, Section
from app.orchestration import enrich, real_places
from app.orchestration.real_places import CityResults, build_places_to_visit
from app.tools.places import GPlace

from .tabs_fixtures import OFFICIAL
from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich
from .test_real_places import FIXTURE_NAMES, FIXTURE_REVIEW_SNIPPETS, FakeClient, on


def gp(pid: str, rating: float | None, count: int | None) -> GPlace:
    return GPlace(
        place_id=pid, name=f"Place {pid}", rating=rating, count=count,
        price_level=None, maps_uri=f"https://maps.google.com/?cid={pid}", reviews=(), summary=None,
    )


def twenty() -> list[GPlace]:
    famous = [gp(f"f{i:02d}", 4.6, 10000 - i * 100) for i in range(12)]
    gems = [gp(f"g{i}", 4.8, 100 + i * 10) for i in range(6)]
    filler = [gp(f"x{i}", 4.0, 300 + i) for i in range(2)]
    return famous + gems + filler


def test_split_into_top_and_gems():
    sec = build_places_to_visit([CityResults("Paris", None, None, twenty())], OFFICIAL, [])
    assert sec is not None
    c = sec.cities[0]
    assert len(c.top) == 6 and 0 < len(c.gems) <= 4
    assert [a.id for a in c.top] == [f"pa{i}" for i in range(1, 7)]
    assert [a.id for a in c.gems] == [f"pg{i}" for i in range(1, len(c.gems) + 1)]
    assert not {a.google.place_id for a in c.top} & {a.google.place_id for a in c.gems}
    assert sec.attribution == real_places.ATTRIBUTION


def test_none_when_no_attractions():
    rs = [CityResults("Paris", None, None, None), CityResults("Lyon", None, None, []), CityResults("Nice", None, None, [gp("low", 2.0, 5)])]
    assert build_places_to_visit(rs, OFFICIAL, []) is None


def test_cities_without_places_omitted():
    rs = [CityResults("Lyon", None, None, []), CityResults("Paris", None, None, twenty())]
    sec = build_places_to_visit(rs, OFFICIAL, [])
    assert sec is not None and [c.city for c in sec.cities] == ["Paris"]


def test_invalid_place_skipped(monkeypatch):
    real = real_places.to_facts

    def flaky(p, official, urls):
        if p.place_id == "f01":
            raise ValueError("bad")
        return real(p, official, urls)

    monkeypatch.setattr(real_places, "to_facts", flaky)
    sec = build_places_to_visit([CityResults("Paris", None, None, twenty())], OFFICIAL, [])
    assert sec is not None
    assert "f01" not in {a.google.place_id for a in sec.cities[0].top}
    assert [a.id for a in sec.cities[0].top] == [f"pa{i}" for i in range(1, len(sec.cities[0].top) + 1)]


def _patch_client(monkeypatch, client):
    real_init = enrich.Enricher.__init__

    def init(self, ctx, sched):
        ctx.places = client
        real_init(self, ctx, sched)

    monkeypatch.setattr(enrich.Enricher, "__init__", init)


async def test_enrich_carries_block_and_itinerary_untouched(settings, monkeypatch):
    _patch_client(monkeypatch, FakeClient())
    res, sections, *_ = await run_enrich(on(settings), FakeRuntime(good_scripts()))
    assert res.places_to_visit is not None and res.places_to_visit.cities
    base_res, base_sections, *_ = await run_enrich(settings, FakeRuntime(good_scripts()))
    assert base_res.places_to_visit is None
    assert sections[Section.ITINERARY].model_dump() == base_sections[Section.ITINERARY].model_dump()


async def test_no_google_text_in_prompts(settings, monkeypatch):
    _patch_client(monkeypatch, FakeClient())
    rt = FakeRuntime(good_scripts())
    await run_enrich(on(settings), rt)
    blob = [c.system + c.user for c in rt.calls]
    assert not any(n in p for p in blob for n in FIXTURE_NAMES + FIXTURE_REVIEW_SNIPPETS)


def _assemble(places):
    from app.jobs.store import JobStore
    from app.orchestration import fallbacks
    from app.orchestration.postprocess import assemble

    from .tabs_fixtures import make_brief, make_req

    req = make_req()
    brief = make_brief(req)
    job = JobStore(3600, 100000).create(req)
    secs = {Section.ITINERARY: fallbacks.itinerary_fallback(req, brief, OFFICIAL)}
    return assemble(job=job, req=req, brief=brief, sections=secs, budget=None, synth=None, official=OFFICIAL, places_to_visit=places)


def test_plan_result_carries_block_and_data_source():
    sec = build_places_to_visit([CityResults("Paris", None, None, twenty())], OFFICIAL, [])
    r = _assemble(sec)
    assert r.places_to_visit is sec and r.data_sources.places is DataSource.GOOGLE_PLACES
    r0 = _assemble(None)
    assert r0.places_to_visit is None and r0.data_sources.places is not DataSource.GOOGLE_PLACES


async def test_apply_failure_never_fails_plan(settings, monkeypatch, caplog):
    _patch_client(monkeypatch, FakeClient())

    def boom(*a, **k):
        raise TypeError("SECRET-CITY-TEXT")

    monkeypatch.setattr(real_places, "apply_dining", boom)
    caplog.set_level(logging.INFO)
    res, sections, *_ = await run_enrich(on(settings), FakeRuntime(good_scripts()))
    assert res.places_to_visit is None
    assert sections[Section.DINING] is not None
    assert "SECRET-CITY-TEXT" not in caplog.text
    assert "TypeError" in caplog.text
    _ = DataSource
