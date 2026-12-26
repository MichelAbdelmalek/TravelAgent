"""Task 6: real-places step (fake PlacesClient with the recorded fixtures) and its hotels integration."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from pydantic import SecretStr

from app.models.common import DataSource, Section
from app.orchestration import fallbacks, real_places
from app.orchestration.real_places import CityResults, apply_hotels, fetch_real_places
from app.tools.places import PlaceKind, PlacesSkip, PlacesUnavailable, parse_places

from .tabs_fixtures import OFFICIAL, make_brief, make_req
from .test_enrich_tabs import FakeRuntime, good_scripts, run_enrich

FIX = Path(__file__).parent / "fixtures" / "places"
FILES = {PlaceKind.HOTEL: "hotels", PlaceKind.RESTAURANT: "restaurants", PlaceKind.ATTRACTION: "attractions"}


def fixture(kind: PlaceKind):
    return parse_places(json.loads((FIX / f"text_search_{FILES[kind]}.json").read_text()))


ALL = [p for k in FILES for p in fixture(k)]
FIXTURE_NAMES = [p.name for p in ALL]
FIXTURE_REVIEW_SNIPPETS = sorted({r.text for p in ALL for r in p.reviews} | {p.summary.text for p in ALL if p.summary})


class FakeClient:
    def __init__(self, allow: int | None = None, fail: PlacesSkip | None = None, fail_kind: PlaceKind | None = None):
        self.calls: list[tuple[str, PlaceKind, int]] = []
        self.allow, self.fail, self.fail_kind = allow, fail, fail_kind

    async def text_search(self, query, kind, *, language, page_size):
        self.calls.append((query, kind, page_size))
        if self.allow is not None and len(self.calls) > self.allow:
            raise PlacesUnavailable(PlacesSkip.CAP_REACHED)
        if self.fail and (self.fail_kind is None or self.fail_kind is kind):
            raise PlacesUnavailable(self.fail)
        return fixture(kind)


def on(settings, **kw):
    return settings.model_copy(update={"places_flag": True, "google_places_api_key": SecretStr("k"), **kw})


def setup(cities=("Paris",), **kw):
    req = make_req(cities=cities, **kw)
    return req, make_brief(req)


async def test_flag_off_no_calls_no_notice(settings):
    req, brief = setup()
    c = FakeClient()
    assert await fetch_real_places(None, settings, req, brief) == ([], [])
    assert await fetch_real_places(c, settings.model_copy(update={"places_flag": False}), req, brief) == ([], [])
    assert c.calls == []


async def test_key_missing_notice(settings):
    req, brief = setup()
    s = settings.model_copy(update={"places_flag": True, "google_places_api_key": None})
    c = FakeClient()
    res, warns = await fetch_real_places(c, s, req, brief)
    assert res == [] and [w.code for w in warns] == ["PLACES_KEY_MISSING"] and c.calls == []


async def test_country_only_no_calls(settings):
    req, brief = setup(cities=())
    c = FakeClient()
    res, warns = await fetch_real_places(c, on(settings), req, brief)
    assert res == [] and [w.code for w in warns] == ["PLACES_NO_CITY"] and c.calls == []


async def test_empty_city_plan_gives_no_city_notice(settings):
    req, brief = setup()
    brief = brief.model_copy(update={"city_plan": []})
    c = FakeClient()
    res, warns = await fetch_real_places(c, on(settings), req, brief)
    assert res == [] and [w.code for w in warns] == ["PLACES_NO_CITY"] and c.calls == []


async def test_arranged_skips_hotels_only(settings):
    req, brief = setup()
    req.preferences.accommodation.arranged = True
    c = FakeClient()
    res, _ = await fetch_real_places(c, on(settings), req, brief)
    assert {k for _, k, _ in c.calls} == {PlaceKind.RESTAURANT, PlaceKind.ATTRACTION}
    assert res[0].hotels is None and res[0].restaurants


async def test_city_limit_and_page_sizes(settings):
    req, brief = setup(cities=("Paris", "Lyon", "Nice", "Lille", "Brest"))
    c = FakeClient()
    res, warns = await fetch_real_places(c, on(settings, places_max_cities_per_plan=3), req, brief)
    assert len(c.calls) == 9 and len(res) == 3 and warns == []
    assert sorted({(k.value, n) for _, k, n in c.calls}) == [("lodging", 10), ("restaurant", 10), ("tourist_attraction", 20)]


async def test_cap_mid_plan_keeps_partial(settings):
    req, brief = setup(cities=("Paris", "Lyon"))
    c = FakeClient(allow=4)
    res, warns = await fetch_real_places(c, on(settings), req, brief)
    assert [w.code for w in warns] == ["PLACES_CAP_REACHED"]
    assert res[0].hotels and res[0].restaurants and res[0].attractions
    assert sum(x is not None for x in (res[1].hotels, res[1].restaurants, res[1].attractions)) == 1


async def test_store_error_notice_once(settings):
    req, brief = setup(cities=("Paris", "Lyon"))
    res, warns = await fetch_real_places(FakeClient(fail=PlacesSkip.STORE_ERROR), on(settings), req, brief)
    assert [w.code for w in warns] == ["PLACES_STORE_ERROR"]
    assert all(r.hotels is None and r.restaurants is None for r in res)


async def test_google_error_notice_and_fallback(settings):
    req, brief = setup()
    res, warns = await fetch_real_places(FakeClient(fail=PlacesSkip.HTTP_ERROR, fail_kind=PlaceKind.HOTEL), on(settings), req, brief)
    assert [w.code for w in warns] == ["PLACES_UNAVAILABLE"]
    sec = fallbacks.hotels_fallback(req, brief, OFFICIAL)
    before = sec.model_dump()
    assert apply_hotels(sec, res, req, brief, OFFICIAL, []) == 0
    assert all(s.google_hotels == [] for s in sec.city_stays) and sec.model_dump() == before


def test_apply_hotels_shape():
    req, brief = setup()
    sec = fallbacks.hotels_fallback(req, brief, OFFICIAL)
    results = [CityResults("Paris", fixture(PlaceKind.HOTEL), None, None)]
    urls: list[str] = []
    assert apply_hotels(sec, results, req, brief, OFFICIAL, urls) == 3
    gh = sec.city_stays[0].google_hotels
    assert [h.id for h in gh] == ["gh1", "gh2", "gh3"] and gh[0].name == "Hotel Lumiere" and not gh[0].ai_generated
    assert "booking.com" in gh[0].links[0].url and gh[0].map_link == gh[0].google.maps_link
    assert len(gh[0].google.excerpts) == 2 and gh[0].google.review_summary is not None
    assert sec.data_source is DataSource.GOOGLE_PLACES and urls


async def test_no_google_text_in_llm_prompts_and_hotels_set(settings, monkeypatch):
    from app.orchestration import enrich

    rt = FakeRuntime(good_scripts())
    client = FakeClient()
    real_init = enrich.Enricher.__init__

    def init(self, ctx, sched):
        ctx.places = client
        real_init(self, ctx, sched)

    monkeypatch.setattr(enrich.Enricher, "__init__", init)
    _res, sections, *_ = await run_enrich(on(settings), rt)
    assert client.calls and rt.calls
    blob = [c.system + c.user for c in rt.calls]
    assert not any(n in p for p in blob for n in FIXTURE_NAMES + FIXTURE_REVIEW_SNIPPETS)
    assert sections[Section.HOTELS].city_stays[0].google_hotels


def test_real_places_logs_clean(caplog):
    import asyncio

    from app.config import Settings

    req, brief = setup()
    s = Settings().model_copy(update={"places_flag": True, "google_places_api_key": SecretStr("k")})
    with caplog.at_level(logging.DEBUG):
        asyncio.run(fetch_real_places(FakeClient(fail=PlacesSkip.HTTP_ERROR), s, req, brief))
    txt = caplog.text
    assert "Paris" not in txt and not any(n in txt for n in FIXTURE_NAMES + FIXTURE_REVIEW_SNIPPETS)
    assert real_places.logger.name == "app.real_places"


async def test_hotels_section_not_requested_no_hotel_calls(settings):
    req, brief = setup(sections=["DINING", "ITINERARY"])
    c = FakeClient()
    await fetch_real_places(c, on(settings), req, brief)
    assert PlaceKind.HOTEL not in {k for _, k, _ in c.calls} and c.calls


async def test_hotels_section_missing_no_hotel_calls(settings):
    req, brief = setup()
    c = FakeClient()
    await fetch_real_places(c, on(settings), req, brief, {Section.DINING, Section.ITINERARY})
    assert PlaceKind.HOTEL not in {k for _, k, _ in c.calls} and c.calls


async def test_no_kind_left_no_calls(settings):
    req, brief = setup(sections=["FLIGHTS"])
    c = FakeClient()
    assert await fetch_real_places(c, on(settings), req, brief) == ([], [])
    assert c.calls == []


def test_same_city_twice_uses_each_stays_dates():
    import copy

    req, brief = setup()
    sec = fallbacks.hotels_fallback(req, brief, OFFICIAL)
    s2 = copy.deepcopy(sec.city_stays[0])
    s2.check_in, s2.check_out = s2.check_out, s2.check_out.replace(day=s2.check_out.day + 2)
    sec.city_stays.append(s2)
    apply_hotels(sec, [CityResults("Paris", fixture(PlaceKind.HOTEL), None, None)], req, brief, OFFICIAL, [])
    u1, u2 = (st.google_hotels[0].links[0].url for st in sec.city_stays)
    assert sec.city_stays[0].check_in.isoformat() in u1 and sec.city_stays[1].check_in.isoformat() in u2 and u1 != u2


async def test_overall_timeout_keeps_finished(settings, monkeypatch):
    monkeypatch.setattr(real_places, "OVERALL_TIMEOUT_S", 0.2)

    class Slow(FakeClient):
        async def text_search(self, query, kind, *, language, page_size):
            if kind is PlaceKind.ATTRACTION:
                await asyncio.sleep(5)
            return await super().text_search(query, kind, language=language, page_size=page_size)

    req, brief = setup()
    res, warns = await fetch_real_places(Slow(), on(settings), req, brief)
    assert res[0].hotels and res[0].restaurants and res[0].attractions is None
    assert [w.code for w in warns] == ["PLACES_UNAVAILABLE"]
