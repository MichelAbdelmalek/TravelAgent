"""A11.3a: itinerary items are ordered by time of day (pure)."""

from __future__ import annotations

import datetime as dt

from app.models.sections import ItemKind, ItineraryDay, ItineraryItem, ItinerarySection, PlaceRef, TimeOfDay
from app.orchestration import tabs


def it(i: str, tod: TimeOfDay | None, kind: ItemKind = ItemKind.SIGHT) -> ItineraryItem:
    return ItineraryItem(id=i, title=i, description="x", time_of_day=tod, item_kind=kind, place=PlaceRef(name=i))


def sec(*items: ItineraryItem) -> ItinerarySection:
    return ItinerarySection(days=[ItineraryDay(day_number=1, date=dt.date(2027, 4, 14), city="Amsterdam", items=list(items))])


def ids(s: ItinerarySection) -> list[str]:
    return [x.id for x in s.days[0].items]


def test_sort_morning_before_afternoon():
    s = sec(it("m1", TimeOfDay.MORNING), it("a1", TimeOfDay.AFTERNOON), it("ev", TimeOfDay.MORNING))
    assert tabs.sort_day_items(s) == 1
    assert ids(s) == ["m1", "ev", "a1"]  # the appended event keeps its place after the first morning item


def test_sort_transfer_first():
    s = sec(it("e", TimeOfDay.EVENING), it("tr", TimeOfDay.AFTERNOON, ItemKind.TRANSFER), it("m", TimeOfDay.MORNING))
    assert tabs.sort_day_items(s) == 1
    assert ids(s) == ["tr", "m", "e"]


def test_sort_is_stable_for_none():
    n1, n2 = it("n1", TimeOfDay.MORNING), it("n2", TimeOfDay.MORNING)
    n1.time_of_day = n2.time_of_day = None  # type: ignore[assignment]  # the field is Optional in practice
    s = sec(n1, n2, it("m", TimeOfDay.MORNING))
    tabs.sort_day_items(s)
    assert ids(s) == ["m", "n1", "n2"]
    assert tabs.sort_day_items(s) == 0
