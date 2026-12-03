"""A7.7 (destination-correct facts, funds, insurance, one timeline), A7.4 processing days and A7.8-5 (a/an)."""

from __future__ import annotations

import datetime as dt
import json

from app.models.sections import Requirement, TimelineKind
from app.orchestration.postprocess import visa_lead
from app.services import visa_deadlines as vd

from .test_visa_checklist import TODAY, build
from .visa_v8_helpers import brief_for, make_req


def eg_to_nl(**kw):
    return make_req(nats=("EG",), dest="NL", residence="EG", start=dt.date(2027, 4, 12), nights=7, **kw)


def test_deadlines_for_the_r6_brief():
    d = vd.compute(dt.date(2027, 4, 12), 15, 45, dt.date(2026, 12, 2), lead_days=21)
    assert d.submit_by == dt.date(2027, 2, 19) and d.book_by == dt.date(2027, 1, 29) and d.insurance_by == d.book_by
    assert not d.book_by_passed
    assert vd.compute(dt.date(2027, 4, 12), 15, 45, dt.date(2027, 3, 1), lead_days=21).book_by_passed
    assert vd.compute(dt.date(2027, 4, 12), None, None, TODAY, lead_days=0).decision_days_used == 45  # planning default


def test_nl_trip_cites_no_other_countrys_official_domain():
    s, _ = build(eg_to_nl())
    blob = json.dumps(s.model_dump(mode="json"))
    assert "france-visas" not in blob and "lb.diplomatie" not in blob and "diplomatie.gouv" not in blob
    form = next(d for d in s.documents if d.id == "schengen.form")
    assert "France" not in (form.detail or "")


def test_france_trip_still_cites_france_visas():
    s, _ = build(make_req(nats=("LB",), dest="FR"))
    assert "france-visas.gouv.fr" in json.dumps(s.model_dump(mode="json"))


def test_single_appointment_item_and_insurance_not_after_it():
    s, _ = build(eg_to_nl())
    book = [i for i in s.timeline if i.kind is TimelineKind.BOOK_APPOINTMENT]
    assert len(book) == 1 and book[0].date == dt.date(2027, 1, 29)
    assert s.processing_time.typical_days_min == 15 and s.processing_time.typical_days_max == 45
    req = eg_to_nl()
    s = s.model_copy(update={"per_traveler": [t.model_copy(update={"requirement": Requirement.VISA_REQUIRED}) for t in s.per_traveler]})
    warns, items, due = visa_lead(req, brief_for(req), s, TODAY)
    assert due == dt.date(2027, 1, 29)
    assert sum(1 for i in items if "appointment" in i.task.lower()) == 1


def test_late_booking_date_is_said_plainly():
    s, _ = build(eg_to_nl(), today=dt.date(2027, 3, 1))
    (b,) = [i for i in s.timeline if i.kind is TimelineKind.BOOK_APPOINTMENT]
    assert b.date == dt.date(2027, 3, 1) and "has already passed" in b.label


def test_funds_rule_renders_when_the_data_is_present_and_not_otherwise():
    s, _ = build(eg_to_nl())
    rule = s.funds_check.daily_rule
    assert rule is not None and rule.amount.amount == 55 and rule.amount.currency == "EUR"
    assert rule.source.url.startswith("https://ind.nl/") and rule.last_checked == dt.date(2026, 12, 2)
    s2, _ = build(make_req(nats=("LB",), dest="FR"))
    assert s2.funds_check.daily_rule is None  # no curated rule for France: the honest fallback text stays


def test_insurance_minimum_is_visible_and_flagged_draft():
    s, _ = build(eg_to_nl())
    tip = next(t for t in s.tips if t.id == "g.insurance_min")
    assert "30,000" in tip.text and tip.fact.draft is True


def test_article_follows_the_first_letter():
    from app.services.visa_checklist import _article

    assert [_article(x) for x in ("Egypt", "Lebanon", "Italy", "Netherlands", "Ukraine", "Oman")] == ["an", "a", "an", "a", "a", "an"]
    s, _ = build(make_req(nats=("LB",), dest="FR"))
    assert "Holders of a Lebanese passport" in s.summary  # the demonym, not the country name (A8.10)
