"""A10.6 / A10.7: the curated seasonal file (loader, matching, placement, base hint). Pure; no network."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import pytest

from app.models.sections import ItemKind, ItineraryItem, PlaceRef, TimeOfDay
from app.orchestration import fallbacks, tabs
from app.services import seasonal
from app.services.day_plan import DayInfo
from app.services.link_policy import load_official_domains
from app.services.seasonal import SeasonalMatch

OFF = load_official_domains()
DATA = Path(__file__).resolve().parents[1] / "app" / "data"

AMS, KEUKENHOF, NOORDWIJK, HAARLEM = (52.3676, 4.9041), (52.2697, 4.5462), (52.2396, 4.4455), (52.3874, 4.6462)
BERLIN, PERGAMON = (52.52, 13.405), (52.5212, 13.3969)


def infos(start, spec):
    """spec: [(city, nights)] -> DayInfo list like day_plan.day_infos (first ARRIVAL, last DEPARTURE, city changes TRANSFER)."""
    out, d, n, prev = [], start, 0, None
    total = sum(x[1] for x in spec) + 1
    for city, nights in spec:
        for k in range(nights + (1 if city == spec[-1][0] else 0)):
            kind = "ARRIVAL" if n == 0 else "DEPARTURE" if n == total - 1 else "TRANSFER" if (prev is not None and city != prev and k == 0) else "FULL"
            out.append(DayInfo(day=n + 1, date=d, city=city, kind=kind))
            prev, d, n = city, d + dt.timedelta(days=1), n + 1
    return out


B1 = infos(dt.date(2027, 4, 12), [("Amsterdam", 7)])
B2 = infos(dt.date(2027, 6, 14), [("Berlin", 4), ("Munich", 4)])
B2_REV = infos(dt.date(2027, 6, 14), [("Munich", 4), ("Berlin", 4)])
NL_JUNE = infos(dt.date(2027, 6, 14), [("Amsterdam", 7)])


def section(inf):
    from app.models.sections import ItinerarySection

    return ItinerarySection(days=[fallbacks.rule_day(i, OFF, []) for i in inf])


def by_id():
    return {r.id: r for r in seasonal.load()}


def match(rows_ids, inf, stays, tags):
    rows = [by_id()[i] for i in rows_ids]
    return seasonal.matches(rows, inf, stays, tags)


# ----------------------------------------------------------------------------- loader


def _dir_with(tmp_path: Path, text: str, pin: bool = True) -> Path:
    (tmp_path / "seasonal_highlights.yaml").write_text(text, encoding="utf-8")
    h = hashlib.sha256(text.encode()).hexdigest() if pin else "0" * 64
    (tmp_path / "CHECKSUMS").write_text(f"{h}  seasonal_highlights.yaml\n", encoding="utf-8")
    return tmp_path


GOOD_ROW = """version: 1
rows:
  - id: x.row
    country: NL
    city: Amsterdam
    kind: ANCHOR
    name: Some Park
    geocode: "Some Park, Netherlands"
    tags: [flowers_gardens]
    date_from: 2027-03-18
    date_to: 2027-05-09
    note: A paraphrase.
    official_url: https://example-park.nl/en/
    last_checked: 2026-12-02
    checked_by: agent_curation
"""


def test_loader_ok_and_checksum_fail_closed(tmp_path, caplog):
    assert [r.id for r in seasonal.load(_dir_with(tmp_path, GOOD_ROW))] == ["x.row"]
    assert len(seasonal.load()) == 4  # the shipped file passes its pinned checksum
    bad = tmp_path / "bad"
    bad.mkdir()
    assert seasonal.load(_dir_with(bad, GOOD_ROW, pin=False)) == []
    assert "seasonal_highlights unavailable reason=checksum" in caplog.text


@pytest.mark.parametrize("mutate", [
    lambda t: t.replace("    official_url: https://example-park.nl/en/\n", ""),
    lambda t: t.replace("    last_checked: 2026-12-02\n", ""),
    lambda t: t.replace("[flowers_gardens]", "[not_a_tag]"),
    lambda t: t.replace("https://example-park.nl/en/", "https://www.tripadvisor.com/Attraction-1"),
    lambda t: t.replace("https://example-park.nl/en/", "http://example-park.nl/en/"),
    lambda t: t.replace("date_to: 2027-05-09", "date_to: 2027-01-01"),
    lambda t: t.replace("kind: ANCHOR", "kind: FESTIVAL"),
])
def test_invalid_row_fails_whole_file(tmp_path, mutate):
    assert seasonal.load(_dir_with(tmp_path, mutate(GOOD_ROW))) == []


def test_shipped_rows_dates():
    rows = by_id()
    assert set(rows) == {"nl.keukenhof", "nl.bloemencorso_bollenstreek", "de.pergamonmuseum_reopening", "de.fete_de_la_musique_berlin"}
    k, b, p, f = rows["nl.keukenhof"], rows["nl.bloemencorso_bollenstreek"], rows["de.pergamonmuseum_reopening"], rows["de.fete_de_la_musique_berlin"]
    assert (k.date_from, k.date_to) == (dt.date(2027, 3, 18), dt.date(2027, 5, 9))
    assert (b.date_from, b.date_to) == (dt.date(2027, 4, 14), dt.date(2027, 4, 18)) and b.suggested_base == "Haarlem"
    assert p.date_from == dt.date(2027, 6, 4) and p.date_to is None
    assert (f.date_from, f.date_to, f.free) == (dt.date(2027, 6, 21), dt.date(2027, 6, 21), True)
    assert all(r.last_checked == dt.date(2026, 12, 2) and r.checked_by == "agent_curation" for r in rows.values())
    assert "parade day is not stated yet" in b.note and "price" not in k.note.lower()


# ----------------------------------------------------------------------------- matching and placement (B1, B2)

NL_STAYS = [("Amsterdam", "NL")]
TAGS_B1 = ["flowers_gardens", "markets"]
TAGS_B2 = ["museums", "history", "food"]


def test_b1_bloemencorso_inserted_in_window():
    ms = match(["nl.bloemencorso_bollenstreek", "nl.keukenhof"], B1, NL_STAYS, TAGS_B1)
    sec, urls = section(B1), []
    n = seasonal.place_in_city(sec, [(m, None) for m in ms if m.row.kind == "EVENT"], B1, {"amsterdam": AMS}, OFF, urls, min_km=12)
    assert n == 1
    ev = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.EVENT]
    ((day, item),) = ev
    assert dt.date(2027, 4, 14) <= day.date <= dt.date(2027, 4, 18) and day.city == "Amsterdam"
    assert "14 to 18 April 2027" in item.description and "parade day is not stated" in item.description
    assert item.event_source is not None and item.event_source.url == "https://bloemencorso-bollenstreek.nl/en/"
    assert item.ai_generated is False and item.estimated_cost is None


def test_b1_keukenhof_day_trip():
    (m,) = match(["nl.keukenhof"], B1, NL_STAYS, TAGS_B1)
    cand = seasonal.daytrip_candidate(m, KEUKENHOF, AMS, "https://www.openstreetmap.org/way/1", min_km=12, radius_km=40)
    assert cand is not None and cand.source == "seasonal" and 20 <= cand.distance_km <= 40
    sec, urls = section(B1), []
    assert tabs.ensure_day_trip(sec, B1, {"amsterdam": [cand]}, 3, OFF, urls) == 1
    trips = [(d, i) for d in sec.days for i in d.items if i.day_trip]
    ((day, item),) = trips
    assert item.title == "Day trip: Keukenhof" and day.date >= dt.date(2027, 3, 18) and day.city == "Amsterdam"
    assert "as stated on its official site (checked 2026-12-02)" in item.description
    assert item.event_source is not None and item.event_source.url == "https://keukenhof.nl/en/"


def test_daytrip_needs_a_full_day_in_window_and_distance():
    (m,) = match(["nl.keukenhof"], B1, NL_STAYS, TAGS_B1)
    assert seasonal.daytrip_candidate(m, KEUKENHOF, AMS, None, min_km=12, radius_km=40) is None  # no OSM url
    assert seasonal.daytrip_candidate(m, (52.37, 4.90), AMS, "https://www.openstreetmap.org/way/1", min_km=12, radius_km=40) is None
    assert seasonal.daytrip_candidate(m, (53.5, 9.9), AMS, "https://www.openstreetmap.org/way/1", min_km=12, radius_km=40) is None


def test_b1_base_hint_haarlem():
    msg = seasonal.base_hint(["Keukenhof", "Bloemencorso Bollenstreek (flower parade festival)"], "Amsterdam", "Haarlem", AMS, HAARLEM,
                             [KEUKENHOF, NOORDWIJK])
    assert msg is not None and "Haarlem is closer" in msg and "your plan keeps Amsterdam" in msg and "suggestion only" in msg
    assert seasonal.base_hint(["A", "B"], "Amsterdam", "Haarlem", AMS, (52.3676, 4.9), [AMS, AMS]) is None  # not closer by 5 km
    assert seasonal.base_hint(["A"], "Amsterdam", "Haarlem", AMS, HAARLEM, [KEUKENHOF]) is None  # needs two points


DE_STAYS = [("Berlin", "DE"), ("Munich", "DE")]


def test_b2_fete_not_inserted_on_munich_day():
    ms = match(["de.fete_de_la_musique_berlin"], B2, DE_STAYS, TAGS_B2)
    assert ms == []  # 21 June is a Munich day in this order; the tag nightlife is not among the interests


def test_b2_fete_inserted_when_berlin_that_day():
    (m,) = match(["de.fete_de_la_musique_berlin"], B2_REV, DE_STAYS, TAGS_B2)
    sec, urls = section(B2_REV), []
    assert seasonal.place_in_city(sec, [(m, None)], B2_REV, {"berlin": BERLIN}, OFF, urls, min_km=12, currency="EUR") == 1
    ((day, item),) = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.EVENT]
    assert day.date == dt.date(2027, 6, 21) and day.city == "Berlin" and item.time_of_day is TimeOfDay.AFTERNOON
    assert item.estimated_cost is not None and item.estimated_cost.amount == 0 and "free entry" in item.description


def test_b2_pergamon_on_berlin_full_day():
    (m,) = match(["de.pergamonmuseum_reopening"], B2, DE_STAYS, TAGS_B2)
    sec, urls = section(B2), []
    assert seasonal.place_in_city(sec, [(m, PERGAMON)], B2, {"berlin": BERLIN}, OFF, urls, min_km=12) == 1
    ((day, item),) = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.SIGHT]
    assert day.city == "Berlin" and "from 4 June 2027" in item.description and item.event_source is not None


def test_in_city_anchor_without_point_is_placed():
    (m,) = match(["de.pergamonmuseum_reopening"], B2, DE_STAYS, TAGS_B2)
    sec, out = section(B2), {}
    assert seasonal.place_in_city(sec, [(m, None)], B2, {"berlin": BERLIN}, OFF, [], min_km=12, outcomes=out) == 1
    ((day, item),) = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.SIGHT]
    assert day.city == "Berlin" and "from 4 June 2027" in item.description
    assert out["de.pergamonmuseum_reopening"] == "PLACED"


def test_anchor_without_point_not_in_city_not_placed():
    (m,) = match(["nl.keukenhof"], B1, NL_STAYS, TAGS_B1)
    out = {}
    assert seasonal.place_in_city(section(B1), [(m, None)], B1, {"amsterdam": AMS}, OFF, [], min_km=12, outcomes=out) == 0
    assert out["nl.keukenhof"] == "NO_POINT"


def _bloem_item(**changes):
    import dataclasses

    row = dataclasses.replace(by_id()["nl.bloemencorso_bollenstreek"], **changes)
    (m,) = seasonal.matches([row], B1, NL_STAYS, TAGS_B1)
    sec = section(B1)
    seasonal.place_in_city(sec, [(m, None)], B1, {"amsterdam": AMS}, OFF, [], min_km=12)
    ((day, item),) = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.EVENT]
    return day, item


def test_b1_event_on_middle_day_without_weekday():
    day, _ = _bloem_item(weekday=None)
    assert day.date == dt.date(2027, 4, 16)


def test_b1_event_on_stated_weekday():
    day, item = _bloem_item(weekday=6)
    assert day.date == dt.date(2027, 4, 17)
    assert "the only Saturday in your dates is 17 April" in item.description


def test_shipped_bloemencorso_row_states_saturday():
    assert by_id()["nl.bloemencorso_bollenstreek"].weekday == 6 and by_id()["de.pergamonmuseum_reopening"].in_city
    assert not by_id()["nl.keukenhof"].in_city


def test_event_avoids_day_trip_day():
    row = by_id()["nl.bloemencorso_bollenstreek"]
    import dataclasses

    (m,) = seasonal.matches([dataclasses.replace(row, weekday=None)], B1, NL_STAYS, TAGS_B1)
    sec = section(B1)
    d16 = next(d for d in sec.days if d.date == dt.date(2027, 4, 16))
    d16.items = [*d16.items, ItineraryItem(
        id="trip", time_of_day=TimeOfDay.MORNING, title="Trip", description="x", day_trip=True, item_kind=ItemKind.SIGHT,
        place=PlaceRef(name="Elsewhere"),
    )]
    seasonal.place_in_city(sec, [(m, None)], B1, {"amsterdam": AMS}, OFF, [], min_km=12)
    ((day, _),) = [(d, i) for d in sec.days for i in d.items if i.item_kind is ItemKind.EVENT]
    assert day.date != dt.date(2027, 4, 16) and dt.date(2027, 4, 14) <= day.date <= dt.date(2027, 4, 18)


def test_in_city_and_weekday_loader_rules(tmp_path):
    ev = GOOD_ROW.replace("kind: ANCHOR", "kind: EVENT").replace("date_to: 2027-05-09", "date_to: 2027-03-20")
    assert [r.weekday for r in seasonal.load(_dir_with(tmp_path, ev + "    weekday: 6\n"))] == [6]
    for i, text in enumerate([
        GOOD_ROW + "    in_city: true\n",  # fine for an ANCHOR: control below
        ev + "    in_city: true\n",  # EVENT with in_city
        ev + "    weekday: 8\n",
        GOOD_ROW + "    weekday: 6\n",  # ANCHOR with weekday
        GOOD_ROW.replace("kind: ANCHOR", "kind: EVENT").replace("    date_to: 2027-05-09\n", "") + "    weekday: 6\n",  # open ended
        GOOD_ROW.replace("kind: ANCHOR", "kind: EVENT") + "    weekday: 6\n",  # window over 13 days
        GOOD_ROW + '    in_city: "yes"\n',
    ]):
        d = tmp_path / f"c{i}"
        d.mkdir()
        rows = seasonal.load(_dir_with(d, text))
        assert bool(rows) == (i == 0), i


def _brief(start, stops):
    from app.models.brief import CityStop, ResolvedDates, TripBrief

    plan, d = [], start
    for city, country, nights in stops:
        plan.append(CityStop(city=city, country=country, check_in=d, check_out=d + dt.timedelta(days=nights), nights=nights))
        d += dt.timedelta(days=nights)
    return TripBrief(
        resolved_dates=ResolvedDates(start_date=start, end_date=d, nights=(d - start).days), city_plan=plan,
    )


def test_b2_near_miss_fete():
    brief = _brief(dt.date(2027, 6, 14), [("Berlin", "DE", 4), ("Munich", "DE", 4)])
    (nm,) = seasonal.near_misses(seasonal.load(), brief)
    assert nm.row.id == "de.fete_de_la_musique_berlin" and nm.day == dt.date(2027, 6, 21)
    assert (nm.other_city, nm.first_city, nm.second_city) == ("Munich", "Munich", "Berlin")


def test_no_near_miss_when_already_in_city():
    brief = _brief(dt.date(2027, 6, 14), [("Munich", "DE", 4), ("Berlin", "DE", 4)])
    assert seasonal.near_misses(seasonal.load(), brief) == []


def test_no_near_miss_three_cities():
    brief = _brief(dt.date(2027, 6, 14), [("Berlin", "DE", 2), ("Munich", "DE", 3), ("Hamburg", "DE", 3)])
    assert seasonal.near_misses(seasonal.load(), brief) == []


def test_b1_no_near_miss():
    assert seasonal.near_misses(seasonal.load(), _brief(dt.date(2027, 4, 12), [("Amsterdam", "NL", 7)])) == []


def test_no_duplicate_when_ai_item_exists():
    (m,) = match(["de.pergamonmuseum_reopening"], B2, DE_STAYS, TAGS_B2)
    sec = section(B2)
    sec.days[1].items.append(ItineraryItem(id="a1", title="See the altar", place=PlaceRef(name="Pergamon Museum"), ai_generated=True))
    assert seasonal.place_in_city(sec, [(m, PERGAMON)], B2, {"berlin": BERLIN}, OFF, [], min_km=12) == 0
    assert seasonal.already_in(sec, m.row)
    (k,) = match(["nl.keukenhof"], B1, NL_STAYS, TAGS_B1)
    sec1 = section(B1)
    sec1.days[2].items.append(ItineraryItem(id="a2", title="Tulips", place=PlaceRef(name="Keukenhof Gardens"), ai_generated=True))
    assert seasonal.already_in(sec1, k.row)


def test_no_insertion_outside_window():
    assert match(["nl.keukenhof", "nl.bloemencorso_bollenstreek"], NL_JUNE, NL_STAYS, TAGS_B1) == []


def test_event_in_stay_city_needs_no_tag_but_other_city_needs_one():
    (m,) = match(["nl.bloemencorso_bollenstreek"], B1, NL_STAYS, ["museums"])
    assert isinstance(m, SeasonalMatch)  # an EVENT in the city you are in on those days: no tag needed
    haarlem = infos(dt.date(2027, 4, 12), [("Haarlem", 7)])
    assert match(["nl.bloemencorso_bollenstreek"], haarlem, [("Haarlem", "NL")], ["museums"]) == []
    assert len(match(["nl.bloemencorso_bollenstreek"], haarlem, [("Haarlem", "NL")], ["flowers_gardens"])) == 1


def test_dates_text():
    r = by_id()
    assert seasonal.dates_text(r["nl.keukenhof"]) == "18 March to 9 May 2027"
    assert seasonal.dates_text(r["de.fete_de_la_musique_berlin"]) == "21 June 2027"
