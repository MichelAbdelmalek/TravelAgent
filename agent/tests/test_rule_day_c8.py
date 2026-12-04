"""A14.6: arrival and departure blocks, and interest-driven rule days (a search per matched existing tag)."""

from __future__ import annotations

import re
import urllib.parse

from app.models.sections import TimeOfDay
from app.orchestration import fallbacks
from app.orchestration.fallbacks import deterministic_brief
from app.services.day_plan import day_infos
from app.services.link_policy import load_official_domains, make_link

from .crete_c8 import crete_request

OFFICIAL = load_official_domains()
INTERESTS = ["local food and coffee", "hiking", "live music", "history"]


def _days(**kw):
    req = crete_request(interests=kw.pop("interests", INTERESTS), **kw)
    brief = deterministic_brief(req, OFFICIAL)
    return req, brief, fallbacks.itinerary_fallback(req, brief, OFFICIAL).days


def test_interest_titles_vary_over_the_full_days():
    req, brief, days = _days()
    titles = {i.title for d in days if 2 <= d.day_number <= 16 for i in d.items}
    assert len(titles) >= 4, titles
    assert {"Hiking trails near Rethymno", "Historic sites in Rethymno", "Live music in Rethymno", "Local food in Rethymno"} <= titles
    # rotation by day number: consecutive full days differ
    seconds = [d.items[1].title for d in days if len(d.items) == 2]
    assert seconds[0] != seconds[1]


def test_arrival_and_departure_blocks():
    _req, _brief, days = _days()
    first, last = days[0], days[-1]
    assert first.items[0].time_of_day is TimeOfDay.AFTERNOON
    assert first.items[0].title == "After arrival: things to do in Rethymno"
    assert not any(i.time_of_day is TimeOfDay.MORNING for i in first.items)
    assert last.items[0].time_of_day is TimeOfDay.MORNING
    assert last.items[0].title == "Before you leave: things to do in Rethymno"


def test_new_links_are_google_maps_searches_that_pass_make_link():
    _req, _brief, days = _days()
    for d in days:
        for i in d.items:
            assert i.id.startswith("fb")  # still a rule line for tabs._is_filler
            link = i.place.map_link
            assert link is not None and link.url.startswith("https://www.google.com/maps/search/?api=1&query=")
            again = make_link(link.url, link.label, link.kind, OFFICIAL)
            assert again is not None and again.url == link.url
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(link.url).query)["query"][0]
            assert "Rethymno" in q and re.fullmatch(r"[A-Za-z ]+", q)


def test_no_interests_gives_todays_full_day_titles():
    req = crete_request(interests=[])
    req = req.model_copy(update={"preferences": req.preferences.model_copy(update={"travel_styles": []})})
    brief = deterministic_brief(req, OFFICIAL)
    days = fallbacks.itinerary_fallback(req, brief, OFFICIAL).days
    for d, info in zip(days, day_infos(brief), strict=True):
        if info.kind == "FULL":
            assert [i.title for i in d.items] == ["Things to do in Rethymno", "Parks, viewpoints and walks in Rethymno"]
