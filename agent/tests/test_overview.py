"""A8.10: server-built title, a/an, restaurant count, visa note, overview consistency, plug line, demonym."""

from __future__ import annotations

import datetime as dt
import json

from app.orchestration import fallbacks, synthesizer
from app.services.text_util import a_an

from .tabs_fixtures import OFFICIAL, make_brief, make_req


def _req_brief(cities=("Berlin", "Munich"), nights=8):
    req = make_req(cities=cities, nights=nights)
    brief = make_brief(req)
    return req, brief


def test_title_has_origin():
    req, brief = _req_brief()
    t = fallbacks.trip_title(req, brief)
    assert t.startswith("Dubai to Berlin and Munich") or " to Berlin and Munich · " in t
    assert " · 1–9 May 2027" in t
    req2 = req.model_copy(update={"origin": req.origin.model_copy(update={"city": "Beirut"})})
    assert fallbacks.trip_title(req2, brief).startswith("Beirut to Berlin and Munich · ")
    r3, b3 = _req_brief(("Paris",), 5)
    assert " to Paris · " in fallbacks.trip_title(r3, b3)


def test_title_spans_months_and_years():
    req, brief = _req_brief()
    rd = brief.resolved_dates.model_copy(update={"start_date": dt.date(2027, 6, 28), "end_date": dt.date(2027, 7, 5)})
    assert "28 Jun–5 Jul 2027" in fallbacks.trip_title(req, brief.model_copy(update={"resolved_dates": rd}))
    rd = brief.resolved_dates.model_copy(update={"start_date": dt.date(2027, 12, 28), "end_date": dt.date(2028, 1, 4)})
    assert "28 Dec 2027–4 Jan 2028" in fallbacks.trip_title(req, brief.model_copy(update={"resolved_dates": rd}))


def test_an_8_night():
    req, brief = _req_brief()
    _, summary = fallbacks.deterministic_overview(req, brief)
    assert summary.startswith("An 8-night trip")
    assert [a_an(x) for x in ("8", "11", "18", "7", "10", "80", "Egypt", "Lebanese", "Italian", "")] == ["an", "an", "an", "a", "a", "a", "an", "a", "an", "a"]


def test_restaurant_count_excludes_search():
    from app.models.sections import DiningSection, Restaurant

    req, brief = _req_brief()
    d = fallbacks.dining_fallback(req, brief, OFFICIAL)
    assert all(fallbacks.is_search_row(r) for r in d.restaurants)
    d.restaurants.append(Restaurant(id="ai1", name="Kopps", city="Berlin", ai_generated=True))
    out = synthesizer.synth_payload_compact(req, brief, visa=None, flights=None, hotels=None, itinerary=None, dining=d, budget=None, warnings=[], max_tokens=5000)
    assert out["restaurant_count"] == 1 and out["origin"]["country"]
    assert isinstance(d, DiningSection)


def test_visa_note_draft_and_reviewed():
    from app.models.common import Confidence, FactOrigin, FactRef
    from app.models.sections import ChannelOrigin, Requirement, TravelerVisa, VisaApplication, VisaSection

    def sec(fact, **app):
        return VisaSection(destination_country="DE", residence_country="LB", summary="x", per_traveler=[TravelerVisa(traveler_ref="t1", requirement=Requirement.VISA_REQUIRED, fact=fact)],
                           application=VisaApplication(**app) if app else None)

    draft = FactRef(origin=FactOrigin.CURATED, draft=True)
    assert "not confirmed" in synthesizer.visa_note(sec(draft))
    ok = FactRef(origin=FactOrigin.CURATED, confidence=Confidence.MEDIUM, last_checked=dt.date(2026, 12, 2))
    n = synthesizer.visa_note(sec(ok))
    assert "not confirmed" not in n and "checked 2026-12-02" in n
    n2 = synthesizer.visa_note(sec(ok, provider_name="VFS Global", channel_origin=ChannelOrigin.CURATED))
    assert n2.endswith("Apply through VFS Global (named by the embassy).")
    n3 = synthesizer.visa_note(sec(draft, provider_name="VFS Global", channel_origin=ChannelOrigin.OFFICIAL_PAGE))
    assert "not confirmed" in n3 and "named on the official page (unconfirmed)" in n3
    assert "not confirmed" in synthesizer.visa_note(sec(None))


def test_visa_note_counts_a_rule_as_reviewed():
    from app.models.common import Confidence, FactOrigin, FactRef
    from app.models.sections import Requirement, TravelerVisa, VisaSection

    rule = FactRef(origin=FactOrigin.RULE, confidence=Confidence.HIGH)  # no date: a rule is not a dated source
    ok = FactRef(origin=FactOrigin.CURATED, confidence=Confidence.MEDIUM, last_checked=dt.date(2026, 12, 6))

    def sec(*facts):
        return VisaSection(destination_country="DE", residence_country="LB", summary="x", per_traveler=[
            TravelerVisa(traveler_ref=f"t{i}", requirement=Requirement.VISA_REQUIRED, fact=f) for i, f in enumerate(facts)])

    mixed = synthesizer.visa_note(sec(rule, ok))
    assert "not confirmed" not in mixed and "checked 2026-12-06" in mixed
    only_rule = synthesizer.visa_note(sec(rule))
    assert "not confirmed" not in only_rule and "rule" in only_rule
    draft = FactRef(origin=FactOrigin.CURATED, draft=True)
    assert "not confirmed" in synthesizer.visa_note(sec(rule, draft))  # one unreviewed traveller still makes it "not confirmed"


def test_overview_nonstop_rejected_open_jaw():
    facts = json.dumps({"flights": {"picks": {"best_value": {"outbound_stops": 0, "return_stops": None, "figure_basis": "FLOOR"}}}})
    assert not synthesizer.overview_consistent("A non-stop flight from Beirut.", facts)
    assert not synthesizer.overview_consistent("Flights cost about 560 USD, a fair fare.", facts)  # FLOOR called a price
    assert synthesizer.overview_consistent("Flights are an estimate of about 560 USD.", facts)
    both = json.dumps({"flights": {"picks": {"cheapest": {"outbound_stops": 0, "return_stops": 0, "figure_basis": "OBSERVED"}}}})
    assert synthesizer.overview_consistent("A non-stop flight both ways.", both)


def test_rule_based_highlight_says_return_not_checked():
    from decimal import Decimal

    from app.models.common import Money
    from app.models.sections import FigureBasis, FlightOption, FlightPicks, FlightSection

    req, brief = _req_brief()
    o = FlightOption(id="R1", stops=0, return_stops=None, carriers=["ME"], price_figure=Money(amount=Decimal(560), currency="USD"), figure_basis=FigureBasis.FLOOR)
    fl = FlightSection(options=[o], picks=FlightPicks(cheapest_id="R1"))
    hl = fallbacks.deterministic_highlights(req, brief, flights=fl)
    line = next(h for h in hl if h.startswith("Cheapest seen flight"))
    assert "Outbound non-stop (seen in search results, unverified); return not checked" in line and "distance-based estimate" in line
    assert "R1" not in " ".join(hl)


def test_checklist_adapter_line_follows_the_table(tmp_path):
    req, brief = _req_brief()
    lines = [i for c in fallbacks.deterministic_checklist(req, brief).packing_list for i in c.items]
    assert "Check whether you need a plug adapter" in lines  # no plug rows are shipped


def _floor_flights(low):
    from decimal import Decimal

    from app.models.common import Money
    from app.models.sections import FigureBasis, FlightOption, FlightPicks, FlightSection

    usd = lambda a: Money(amount=Decimal(a), currency="USD")  # noqa: E731
    o = FlightOption(
        id="R1", stops=1, carriers=["ME"], price_figure=usd("680"), figure_basis=FigureBasis.FLOOR,
        figure_low=usd("341.55") if low else None,
    )
    return FlightSection(options=[o], picks=FlightPicks(cheapest_id="R1"))


def test_flights_payload_has_price_low():
    req, _ = _req_brief()
    p = synthesizer.flights_summary_payload(req, _floor_flights(True))
    assert p["picks"]["cheapest"]["price_low"]["amount"] == "341.55"
    assert synthesizer.flights_summary_payload(req, _floor_flights(False))["picks"]["cheapest"]["price_low"] is None


def test_highlight_shows_floor_range():
    req, brief = _req_brief()
    line = next(h for h in fallbacks.deterministic_highlights(req, brief, flights=_floor_flights(True)) if h.startswith("Cheapest"))
    assert "341" in line and "to 680" in line


# ------------------------------------------------------------------ A12.2: a number is only used in its role

_LOW_FACTS = json.dumps({"flights": {"picks": {"cheapest": {
    "price": {"amount": "559.94", "currency": "USD"}, "price_low": {"amount": "263.35", "currency": "USD"},
    "figure_basis": "FLOOR", "outbound_stops": 0, "return_stops": None}}}})


def _ov(highlight, summary="A trip to Berlin with museums and long walks.", facts=_LOW_FACTS):
    return synthesizer.overview_check(
        json.dumps({"title": "Berlin trip", "summary": summary, "highlights": [highlight]}), facts
    )


def test_overview_low_end_alone_rejected():
    ov, why = _ov("Flight from BEY to BER with estimated price of USD 263.35 per person")
    assert ov is None and why == "LOW_END_ALONE"
    assert synthesizer.parse_overview_json(json.dumps(
        {"title": "Berlin trip", "summary": "A trip to Berlin with museums and long walks.",
         "highlights": ["Flight with estimated price of USD 263.35 per person"]}), _LOW_FACTS) is None


def test_overview_range_accepted():
    ov, why = _ov("Flights are an estimate of about USD 263.35 to 559.94 per person.")
    assert ov is not None and why == "OK"


def test_overview_figure_alone_accepted():
    ov, why = _ov("Flights are an estimate of about USD 559.94 per person.")
    assert ov is not None and why == "OK"


def test_overview_low_end_far_from_figure_rejected():
    ov, why = _ov("USD 263.35 is our flight estimate, and after many other words the trip total is 559.94.")
    assert ov is None and why == "LOW_END_ALONE"


def test_review_example_560_is_ungrounded():
    ov, why = _ov("USD 263 to 560")
    assert ov is None and why == "UNGROUNDED_NUMBER"


def test_low_end_rule_skipped_when_integer_shared():
    facts = json.loads(_LOW_FACTS)
    facts["budget"] = {"difference": {"amount": "263.00", "currency": "USD"}}
    ov, why = _ov("Flights are an estimate of about USD 263.35 per person.", facts=json.dumps(facts))
    assert ov is not None and why == "OK"


def test_flights_summary_low_end_alone_rejected():
    facts = json.dumps({"picks": json.loads(_LOW_FACTS)["flights"]["picks"]})
    text = "Flight from BEY to BER with estimated price of USD 263.35 per person."
    assert synthesizer.flights_summary_check(text, facts) == (None, "LOW_END_ALONE")
    assert synthesizer.validate_flights_summary(text, facts) is None
    ok, why = synthesizer.flights_summary_check("The estimate is about USD 263.35 to 559.94 per person.", facts)
    assert ok and why == "OK"
    assert synthesizer.flights_summary_check("   ", facts) == (None, "EMPTY")


def test_overview_check_reasons():
    assert synthesizer.overview_check("nope", _LOW_FACTS) == (None, "NOT_JSON")
    assert synthesizer.overview_check(json.dumps({"title": "x", "summary": "y", "highlights": []}), _LOW_FACTS) == (None, "TOO_SHORT")
