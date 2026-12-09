"""V8: checklist engine, hybrid visa builder, fallbacks, agentic merge (mocks only, no network, no LLM)."""

from __future__ import annotations

import datetime as dt
import logging
from datetime import UTC, datetime

from app.agents.trace import RunTrace
from app.models.common import ChecklistKind, DocGroup, DocStatus, FactOrigin, Severity, TimelineKind
from app.models.sections import BudgetStatus, Requirement, VisaSection
from app.orchestration import fallbacks, hybrid
from app.services import visa_checklist as vc
from app.services.passport_index import PassportIndex, PassportIndexMeta
from app.services.visa_requirements import TravellerInput, classify_party
from app.tools.visa_research import LiveStatus, ResearchWarning, VisaResearchResult

from .visa_v8_helpers import (
    EC_URL,
    OFFICIAL,
    TODAY,
    FakeWeb,
    brief_for,
    draft_real_kb,
    kb_with_fresh_requirement,
    live_source,
    make_req,
    notice,
    real_kb,
    unknown_lb_fr_kb,
    walk_urls,
)


def build(req, *, kb="real", research=None, index=None, today=TODAY, found=(), settings=None):
    """(section, warnings) through the synchronous builder core, with the bundled KB unless `kb` is given."""
    from app.config import get_settings

    kb_ = real_kb() if kb == "real" else kb
    return hybrid.build_kb_section(
        req, brief_for(req), OFFICIAL, RunTrace(), found=found, research=research, kb=kb_, index=index,
        settings=settings or get_settings(), today=today,
    )


def codes(ws) -> set[str]:
    return {w.code for w in ws}


def by_id(section: VisaSection, doc_id: str):
    return [d for d in section.documents if d.id == doc_id]


# ------------------------------------------------------------------ the LB -> FR example (bundled KB, draft requirement)


def _both_drafts():
    """LB requirement row as a draft and LB to FR centre as UNKNOWN: the shape the shipped rows had before H1 and H16."""
    from app.services.visa_kb import VisaKb

    base = unknown_lb_fr_kb()
    drafted = draft_real_kb("req.lb.schengen")
    by_id = {e.id: e for e in drafted.entries}
    entries = tuple(by_id["req.lb.schengen"] if e.id == "req.lb.schengen" else e for e in base.entries)
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def test_lb_to_fr_with_kb_fills_the_section():
    req = make_req()
    s, w = build(req, kb=_both_drafts())
    t = s.per_traveler[0]
    assert t.requirement is Requirement.VISA_REQUIRED and t.checklist_kind is ChecklistKind.CONSULAR_VISA
    assert t.best_nationality == "LB" and t.max_stay_days == 90 and t.fact is not None and t.fact.origin is FactOrigin.CURATED
    assert t.checker_link is not None and t.checker_link.url == "https://www.passportindex.org/travel-visa-checker/"
    assert t.checker_link.trust.value == "COMMERCIAL" and "?" not in t.checker_link.url
    assert t.passport_validity_ok is True
    # the seed requirement is a draft: every item is capped at VERIFY, never REQUIRED
    assert len(s.documents) >= 12 and {d.status for d in s.documents} == {DocStatus.VERIFY}
    assert all(d.fact is not None and d.id and d.group for d in s.documents)
    assert s.documents[0].group is DocGroup.IDENTITY and s.documents[0].applies_to == ["ALL"]
    assert "draft" in (t.notes or "").lower() and "verify" in s.summary.lower()
    # fees: Visa Code adult fee from the dated fact, then the provider line without an amount
    fee = s.fees[0]
    assert (fee.fee.amount, fee.fee.currency) == (90, "EUR") and fee.fact.source is not None
    assert s.fees[-1].fee is None and s.fees[-1].amount_kind.value == "PROVIDER_SEE_LINK"
    # timeline: earliest, appointment (planning margin), latest, travel
    kinds = [i.kind for i in s.timeline]
    assert kinds == [TimelineKind.EARLIEST, TimelineKind.BOOK_APPOINTMENT, TimelineKind.LATEST, TimelineKind.TRAVEL]
    d = {i.kind: i.date for i in s.timeline}
    assert d[TimelineKind.TRAVEL] == dt.date(2027, 5, 1) and d[TimelineKind.LATEST] == dt.date(2027, 4, 16)
    assert d[TimelineKind.EARLIEST] == dt.date(2026, 11, 1) and d[TimelineKind.BOOK_APPOINTMENT] == dt.date(2027, 2, 17)
    assert "planning margin" in next(i for i in s.timeline if i.kind is TimelineKind.BOOK_APPOINTMENT).label
    assert s.processing_time is not None and s.processing_time.typical_days_min == 15 and s.processing_time.typical_days_max == 45 and s.processing_time.apply_latest_days_before == 15
    # clean template step titles (never search titles), in order, with kinds
    titles = [st.title for st in s.steps]
    assert titles[0] == "Check that you need a visa" and len(s.steps) == 7
    assert not any(x.startswith(("Official source", "Search:")) for x in titles) and [x.order for x in s.steps] == list(range(1, 8))
    assert [st.kind.value for st in s.steps][:3] == ["CHECK", "FORM", "APPOINTMENT"]
    # centre: the LB -> FR channel ships UNKNOWN with both curated candidates, unconfirmed
    app = s.application
    assert app is not None and app.channel.value == "UNKNOWN" and app.channel_confirmed is False and app.appointment_link is None
    assert {c.domain for c in app.candidates} == {"visas-fr.tlscontact.com", "visa.vfsglobal.com"}
    assert app.application_form_link is not None and app.application_form_link.url.startswith("https://france-visas.gouv.fr")
    # tips (curated text and links, never LLM), funds check informational and VERIFY, KB version, rule explanation
    tip_ids = {t.id for t in s.tips}
    assert {"g.consistency", "g.plan_dates", "g.insurance", "g.official_only"} <= tip_ids and "g.refusal" not in tip_ids
    plan = next(t for t in s.tips if t.id == "g.plan_dates")
    assert "10 nights" in plan.text and "2027-05-01" in plan.text and "Paris" in plan.text
    assert s.funds_check is not None and s.funds_check.status.value == "VERIFY" and s.funds_check.reference is None
    assert s.funds_check.plan_budget.amount == 9000 and s.funds_check.per_person_per_day.amount == 900
    assert s.kb_version and s.explanation and "cannot promise a visa" in s.explanation and s.content_origin.value == "RULES"
    assert "not interpreted automatically" not in s.summary and "cannot promise a visa" in s.summary
    assert "ENTRY_DATA_UNAVAILABLE" in codes(w)  # the dataset is absent: degrade with the INFO warning, never fail
    assert s.entry_data is None


def test_lb_to_fr_without_kb_degrades_to_honest_links_only():
    req = make_req()
    s, w = build(req, kb=None)
    assert s.documents == [] and s.fees == [] and s.timeline == [] and s.tips == [] and s.kb_version is None
    assert "VISA_KB_UNAVAILABLE" in codes(w)
    assert s.per_traveler[0].requirement is Requirement.UNKNOWN and s.per_traveler[0].checklist_kind is ChecklistKind.UNKNOWN
    assert "verify" in s.summary.lower() and "not available" in s.summary.lower() and "cannot promise a visa" in s.summary
    assert s.funds_check is not None  # the plan numbers do not need the KB
    assert s.steps  # the plain labelled link steps of the fallback stay


def test_unknown_entry_type_lists_the_consular_documents_capped_at_verify():
    req = make_req(nats=("BR",))
    s, w = build(req, index=None)
    t = s.per_traveler[0]
    assert t.requirement is Requirement.UNKNOWN and t.checklist_kind is ChecklistKind.UNKNOWN
    assert "If a visa is required, prepare the following" in (t.notes or "")
    assert "Entry rule not confirmed, check the official source" in (t.notes or "")
    assert s.documents and {d.status for d in s.documents} == {DocStatus.VERIFY}
    assert "ENTRY_DATA_UNAVAILABLE" in codes(w)  # dataset absent: degrade, never fail
    assert "could not confirm" in s.summary.lower()
    assert s.fees and s.fees[0].note and "only if a visa is required" in s.fees[0].note.lower()


# ------------------------------------------------------------------ statuses (fresh curated requirement)


def test_fresh_requirement_keeps_curated_statuses_and_drafts_stay_verify():
    kb = kb_with_fresh_requirement()
    s, _ = build(make_req(), kb=kb)
    t = s.per_traveler[0]
    assert t.requirement is Requirement.VISA_REQUIRED and t.confidence.value in ("HIGH", "MEDIUM")
    passport = by_id(s, "schengen.passport")[0]
    assert passport.status is DocStatus.REQUIRED and passport.required is True and passport.fact.last_checked is not None
    photo = by_id(s, "schengen.photo")[0]  # draft in the KB: VERIFY whatever its status_default
    assert photo.status is DocStatus.VERIFY and photo.required is False and photo.fact.last_checked is None
    assert by_id(s, "fr.form")[0].status is DocStatus.REQUIRED  # France delta: override of the generic form
    assert not by_id(s, "schengen.form")
    assert "g.minors" not in {t.id for t in s.tips}


def test_stale_entries_are_downgraded_to_verify():
    kb = kb_with_fresh_requirement()
    s, w = build(make_req(), kb=kb, today=dt.date(2027, 8, 1))  # 8 months after the curation day: every dated entry is stale
    assert {d.status for d in s.documents} == {DocStatus.VERIFY}
    assert any(d.fact.stale for d in s.documents if d.fact.last_checked)
    assert "VISA_KB_STALE" in codes(w)


def test_changed_source_downgrades_curated_items_and_warns():
    kb = kb_with_fresh_requirement()
    changed = VisaResearchResult(
        sources=[live_source("src.fr.ec_apply", EC_URL, LiveStatus.OK_CHANGED, kind="PROCESSING", items=["x"])],
        warnings=[ResearchWarning(code="VISA_SOURCE_CHANGED", severity="MEDIUM", message="The official page has changed.", source_id="src.fr.ec_apply")],
    )
    s, w = build(make_req(), kb=kb, research=changed)
    passport = by_id(s, "schengen.passport")[0]  # backed by the changed EC page
    assert passport.status is DocStatus.VERIFY and passport.fact.stale and passport.fact.confidence.value == "LOW"
    assert "VISA_SOURCE_CHANGED" in codes(w)
    assert any(x.severity is Severity.MEDIUM for x in w if x.code == "VISA_SOURCE_CHANGED")
    # the classification entry is not backed by that page, so unrelated items keep their own rules
    assert s.per_traveler[0].requirement is Requirement.VISA_REQUIRED


def test_live_page_confirms_matched_documents_and_lists_the_rest():
    kb = kb_with_fresh_requirement()
    items = ["Photo d'identité récente", "Passeport valide", "Certificat de vaccination contre la fièvre jaune"]
    research = VisaResearchResult(sources=[live_source("src.fr.france_visas", "https://france-visas.gouv.fr/", LiveStatus.OK_UNCHANGED, items=items)])
    s, _ = build(make_req(), kb=kb, research=research)
    photo = by_id(s, "schengen.photo")[0]  # a draft, confirmed by the live page: it keeps its status_default
    assert photo.fact.origin is FactOrigin.FETCHED and photo.status is DocStatus.REQUIRED
    assert by_id(s, "schengen.passport")[0].fact.origin is FactOrigin.FETCHED
    assert [i.text for i in s.extra_official_items] == ["Certificat de vaccination contre la fièvre jaune"]
    assert s.extra_official_items[0].fact.origin is FactOrigin.FETCHED


def test_unknown_cap_caps_only_items_without_a_live_match():
    """A6.3a: a live official match is not overridden by the cap; every other item stays VERIFY."""
    research = VisaResearchResult(sources=[live_source("src.fr.france_visas", "https://france-visas.gouv.fr/", LiveStatus.OK_UNCHANGED, items=["Passeport valide"])])
    s, _ = build(make_req(nats=("BR",)), research=research)
    live = [d for d in s.documents if d.fact.origin is FactOrigin.FETCHED]
    assert live and all(d.status is not DocStatus.VERIFY for d in live)
    assert {d.status for d in s.documents if d.fact.origin is not FactOrigin.FETCHED} == {DocStatus.VERIFY}


def test_dataset_entry_type_never_raises_a_document_and_is_labelled_indicative():
    idx = PassportIndex(
        meta=PassportIndexMeta("repo", "sha", "file", dt.date(2026, 10, 1), dt.date(2026, 10, 2), 1, "MIT", "https://www.passportindex.org/", False),
        _rows={("BR", "FR"): "visa required"},
    )
    s, w = build(make_req(nats=("BR",)), index=idx)
    t = s.per_traveler[0]
    assert t.requirement is Requirement.VISA_REQUIRED and t.fact.origin is FactOrigin.DATASET
    assert "Based on indicative data" in (t.notes or "")
    assert s.entry_data is not None and s.entry_data.licence == "MIT" and s.entry_data.data_date == dt.date(2026, 10, 1)
    assert s.entry_data.upstream_terms_verified is False and "Passport Index" in s.entry_data.source_label
    assert by_id(s, "schengen.passport")[0].status is DocStatus.REQUIRED  # curated dated item keeps its own status
    assert by_id(s, "schengen.photo")[0].status is DocStatus.VERIFY and "indicative" in s.summary.lower()
    assert "ENTRY_DATA_UNAVAILABLE" not in codes(w)


# ------------------------------------------------------------------ minors, history, purpose


def test_children_get_minor_documents_the_right_fee_band_and_no_mandatory_biometrics():
    req = make_req(ages=(35, 8, 4))
    s, _ = build(req, kb=kb_with_fresh_requirement())
    for did in ("schengen.minor_birth", "schengen.minor_consent", "schengen.minor_custody"):
        docs = by_id(s, did)
        assert len(docs) == 1 and docs[0].applies_to == ["t2", "t3"] and docs[0].group is DocGroup.MINORS
    assert by_id(s, "schengen.minor_custody")[0].status is DocStatus.VERIFY
    assert not by_id(s, "schengen.employment")[0].applies_to == ["ALL"]  # adults only
    assert by_id(s, "schengen.employment")[0].applies_to == ["t1"]
    bio = {tuple(d.applies_to): d for d in by_id(s, "schengen.biometrics")}
    assert bio[("t1",)].status is DocStatus.REQUIRED
    kid = bio[("t2", "t3")]
    assert kid.status is DocStatus.VERIFY and kid.required is False and "exempt" in " ".join(kid.prepare_tips).lower()
    amounts = {tuple(f.applies_to): f for f in s.fees if f.fee is not None}
    assert amounts[("t1",)].fee.amount == 90 and amounts[("t2",)].fee.amount == 45
    assert amounts[("t3",)].fee.amount == 0 and "confirm" in (amounts[("t3",)].note or "").lower()  # the free band is a draft
    assert next(t for t in s.tips if t.id == "g.minors").traveler_refs == ["t2", "t3"]


def test_refused_prior_visa_family_visit_and_business_add_their_items():
    prior = [{"country": "FR", "visa_type": "Schengen C", "issued_year": 2023, "refused": True}]
    s, _ = build(make_req(prior=prior, purpose="FAMILY_VISIT"), kb=kb_with_fresh_requirement())
    tips = {t.id: t for t in s.tips}
    assert tips["g.refusal"].traveler_refs == ["t1"] and "truthfully" in tips["g.refusal"].text and "g.history" in tips
    assert by_id(s, "schengen.host_attestation") and by_id(s, "schengen.previous_visas")
    assert not by_id(s, "schengen.purpose_business")
    s2, _ = build(make_req(purpose="BUSINESS"), kb=kb_with_fresh_requirement())
    assert by_id(s2, "schengen.purpose_business") and not by_id(s2, "schengen.host_attestation")


def test_residence_permit_document_only_for_non_citizens():
    cit, _ = build(make_req(), kb=kb_with_fresh_requirement())
    res, _ = build(make_req(residence="AE", status="RESIDENCE_PERMIT", permit_expiry="2029-01-31"), kb=kb_with_fresh_requirement())
    assert not by_id(cit, "schengen.residence_permit") and by_id(res, "schengen.residence_permit")


# ------------------------------------------------------------------ computed checks


def test_expired_or_short_passport_is_flagged_per_traveller():
    ok = dt.date(2031, 1, 1)
    short = dt.date(2027, 6, 15)  # 4 days over the 3-month rule? end = 2027-05-11: needs >= 2027-08-11
    req = make_req(ages=(35, 35))
    d = req.model_dump(mode="json")
    d["travelers"][1]["passport_expiry"] = short.isoformat()
    d["travelers"][0]["passport_expiry"] = ok.isoformat()
    from app.models.request import PlanRequest

    req = PlanRequest.model_validate(d)
    s, w = build(req, kb=kb_with_fresh_requirement())
    t1, t2 = s.per_traveler
    assert t1.passport_validity_ok is True and t2.passport_validity_ok is False
    assert "3 months" in (t2.passport_validity_rule or "")
    bad = [x for x in w if x.code == "PASSPORT_VALIDITY"]
    assert len(bad) == 1 and bad[0].severity is Severity.HIGH and bad[0].traveler_refs == ["t2"]
    assert bad[0].message == vc.PASSPORT_MESSAGE
    passports = {tuple(d.applies_to): d for d in by_id(s, "schengen.passport")}
    assert "renew it" in " ".join(passports[("t2",)].prepare_tips) and "renew" not in " ".join(passports[("t1",)].prepare_tips)


def test_residence_permit_expiry_checks():
    kb = kb_with_fresh_requirement()
    _, ws = build(make_req(residence="AE", status="RESIDENCE_PERMIT", permit_expiry="2027-05-05"), kb=kb)
    hi = [x for x in ws if x.code == "PERMIT_EXPIRES_DURING_TRIP"]
    assert hi and hi[0].severity is Severity.HIGH
    _, ws2 = build(make_req(residence="AE", status="RESIDENCE_PERMIT", permit_expiry="2027-07-20"), kb=kb)
    assert any(x.code == "PERMIT_EXPIRY_MARGIN" and x.severity is Severity.MEDIUM for x in ws2) and "PERMIT_EXPIRES_DURING_TRIP" not in codes(ws2)
    _, ws3 = build(make_req(residence="AE", status="RESIDENCE_PERMIT", permit_expiry="2029-01-01"), kb=kb)
    assert not codes(ws3) & {"PERMIT_EXPIRES_DURING_TRIP", "PERMIT_EXPIRY_MARGIN"}
    _, ws4 = build(make_req(), kb=kb)  # a citizen has no permit
    assert not codes(ws4) & {"PERMIT_EXPIRES_DURING_TRIP", "PERMIT_EXPIRY_MARGIN"}


def test_short_notice_marks_the_timeline_overdue_and_warns():
    start = TODAY + dt.timedelta(days=10)
    s, w = build(make_req(start=start), kb=kb_with_fresh_requirement())
    by_kind = {i.kind: i for i in s.timeline}
    assert by_kind[TimelineKind.LATEST].overdue is True and by_kind[TimelineKind.LATEST].date == start - dt.timedelta(days=15)
    assert by_kind[TimelineKind.BOOK_APPOINTMENT].date == TODAY and by_kind[TimelineKind.BOOK_APPOINTMENT].overdue is False
    assert by_kind[TimelineKind.EARLIEST].overdue is False
    short = [x for x in w if x.code == "VISA_TIME_SHORT"]
    assert short and short[0].severity is Severity.HIGH and short[0].traveler_refs == ["t1"]
    assert "Start now." in s.summary
    # a trip far away: no warning, nothing overdue
    far, wf = build(make_req(), kb=kb_with_fresh_requirement())
    assert "VISA_TIME_SHORT" not in codes(wf) and not any(i.overdue for i in far.timeline)


def test_schengen_main_destination_info():
    req = make_req(dest="FR")
    brief = brief_for(req).model_copy(update={"schengen_main_destination": "DE"})
    trip = vc.trip_facts(req, brief, TODAY)
    classes = classify_party([TravellerInput("t1", ("LB",), "LB", "CITIZEN", ())], "FR", kb=real_kb(), index=None, today=TODAY)
    out = vc.build_checklist(trip, classes, kb=real_kb(), official=OFFICIAL)
    msg = next(w for w in out.warnings if w.code == "SCHENGEN_MAIN_DESTINATION")
    assert msg.severity is Severity.INFO and "Germany" in msg.message


def test_other_entry_kinds_have_no_invented_checklist():
    kb = kb_with_fresh_requirement(nat="LB", dest="SCHENGEN", requirement="VISA_FREE")
    s, _ = build(make_req(), kb=kb)
    t = s.per_traveler[0]
    assert t.checklist_kind is ChecklistKind.VISA_FREE_ENTRY and t.requirement is Requirement.VISA_FREE
    assert s.documents == [] and s.fees == [] and s.timeline == [] and "without a visa" in s.summary
    own = build(make_req(nats=("FR",)))[0]
    assert own.per_traveler[0].checklist_kind is ChecklistKind.CITIZEN
    assert [d.name for d in own.documents] == ["Carry your passport or national ID"] and own.documents[0].status is DocStatus.LIKELY
    na, wna = build(make_req(), kb=kb_with_fresh_requirement(requirement="NO_ADMISSION"))
    assert na.documents == [] and "ENTRY_NOT_ADMITTED" in codes(wna)
    assert next(x for x in wna if x.code == "ENTRY_NOT_ADMITTED").severity is Severity.HIGH


def test_stub_destinations_cap_everything_at_verify_and_say_so():
    kb = kb_with_fresh_requirement()
    s, _ = build(make_req(dest="IT"), kb=kb)
    assert s.documents and {d.status for d in s.documents} == {DocStatus.VERIFY}
    assert "not curated yet" in (s.per_traveler[0].notes or "")
    gb, _ = build(make_req(dest="GB"), kb=kb_with_fresh_requirement(dest="GB"))
    assert gb.documents == [] and gb.fees == []  # a link-only stub holds no document list


def test_embassy_lists_for_lebanon_apply_only_to_residents_of_lebanon():
    kb = real_kb()
    schengen = frozenset({"FR", "DE", "NL", "IT"})
    for dest, doc in (("DE", "de.insurance"), ("NL", "nl.insurance")):
        lb = vc.resolve_rules(kb, dest, schengen, residence="LB")
        assert lb is not None and not lb.stub and doc in lb.doc_ids and "schengen.insurance" not in lb.doc_ids
        other = vc.resolve_rules(kb, dest, schengen, residence="EG")
        assert other is not None and other.stub and doc not in other.doc_ids
        assert vc.resolve_rules(kb, dest, schengen) is not None and vc.resolve_rules(kb, dest, schengen).stub


def test_de_nl_lebanon_documents_are_dated_medium_and_carry_provenance():
    kb = real_kb()
    for e in kb.collection("documents"):
        if e.id.startswith(("de.", "nl.")):
            assert e.last_checked == dt.date(2026, 12, 2) and e.confidence.value == "MEDIUM", e.id
            assert e.data["retrieved"] == dt.date(2026, 12, 2) and e.data["source_version"], e.id
            assert all(("diplo.de" in x.url or "netherlandsworldwide.nl" in x.url) for x in e.sources), e.id


# ------------------------------------------------------------------ funds and budget


def test_funds_check_is_information_only_and_apply_budget_adds_the_estimate():
    from app.models.common import Money
    from app.models.sections import BudgetSection, UserBudget

    s, _ = build(make_req(budget=900, budget_scope="PER_PERSON", ages=(35, 35)), kb=kb_with_fresh_requirement())
    assert s.funds_check.plan_budget.amount == 1800 and s.funds_check.per_person_per_day.amount == 90
    m = lambda a: Money(amount=a, currency="USD")  # noqa: E731
    budget = BudgetSection.model_construct(
        currency="USD", user_budget=None, travelers_count=2, lines=[], total_estimated=m(2500), total_in_scope=m(2500),
        budget_total=m(1800), difference=m(-700), status=BudgetStatus.OVER, fx_rates_used=[], savings_tips=[], not_estimated=[],
    )
    s2, warns = vc.apply_budget(s, budget)
    assert s2.funds_check.plan_estimate.amount == 2500 and s2.funds_check.status.value == "VERIFY"
    assert [w.code for w in warns] == ["FUNDS_PLAN_MISMATCH"] and warns[0].severity is Severity.MEDIUM
    assert s2.tips[0].id == "g.funds_plan_mismatch" and len(s2.tips) <= 12
    ok = budget.model_copy(update={"status": BudgetStatus.WITHIN})
    s3, warns3 = vc.apply_budget(s, ok)
    assert warns3 == [] and s3.funds_check.plan_estimate is not None and "g.funds_plan_mismatch" not in {t.id for t in s3.tips}
    assert vc.apply_budget(s, None) == (s, [])
    assert UserBudget  # imported for the model


# ------------------------------------------------------------------ hybrid builder end to end (research patched)


async def run_builder(monkeypatch, req, research, *, web=None, kb="real", today=TODAY):
    async def fake_research(*a, **k):
        if isinstance(research, Exception):
            raise research
        return research

    monkeypatch.setattr(hybrid, "research_visa_sources", fake_research)
    tr = RunTrace()
    from app.config import get_settings

    s, w = await hybrid.build_visa_hybrid_with_warnings(
        web or FakeWeb(), req, brief_for(req), OFFICIAL, tr,
        kb=real_kb() if kb == "real" else kb, index=None, settings=get_settings(), today=today,
    )
    return s, w, tr


async def test_builder_live_status_candidates_notices_and_provenance(monkeypatch):
    at = datetime(2026, 11, 30, 12, 5, tzinfo=UTC)
    research = VisaResearchResult(
        sources=[
            live_source("src.fr.ec_apply", EC_URL, LiveStatus.OK_UNCHANGED, kind="PROCESSING", items=["x"], at=at),
            live_source("src.fr.lb_demander", "https://lb.diplomatie.gouv.fr/fr/demander-un-visa", LiveStatus.BLOCKED),
        ],
        notices=[notice()],
    )
    web = FakeWeb([
        {"url": "https://visa.vfsglobal.com/lbn/en/fra/apply-visa", "title": "France Visa Application | vfsglobal | vfsglobal"},
        {"url": "https://evil.example.com/visa", "title": "Official visa"},
        {"url": "https://bj.ambafrance.org/spip.php?x=1", "title": "Benin"},
    ])
    s, w, tr = await run_builder(monkeypatch, make_req(), research, web=web, kb=unknown_lb_fr_kb())
    titles = {x.url: x.title for x in s.sources}
    ec = next(t for u, t in titles.items() if u.startswith("https://home-affairs"))
    assert "Checked live at 2026-11-30 12:05 UTC" in ec
    blocked = next(t for u, t in titles.items() if "lb.diplomatie" in u)
    assert "not checked live" in blocked and "did not allow" in blocked
    assert not any("evil.example.com" in u or "bj.ambafrance" in u for u in titles)
    vfs = next(t for u, t in titles.items() if "vfsglobal" in u)
    assert vfs == "France Visa Application" and "|" not in vfs
    tip = next(t for t in s.tips if t.id == "notices")
    assert tip.title == "Latest official notices" and [ln.url for ln in tip.links] == ["https://lb.ambafrance.org/Notice-update"]
    # one provider family found by the official search: that channel at LOW, still unconfirmed, with every page as a candidate
    assert s.application.channel.value == "VFS_GLOBAL" and s.application.channel_confirmed is False and s.application.appointment_link is None
    assert {c.domain for c in s.application.candidates} == {"visa.vfsglobal.com", "visas-fr.tlscontact.com"}
    assert all("not confirmed" in c.label for c in s.application.candidates)
    # every URL shown is registered in the provenance trace
    shown = walk_urls(s)
    assert shown and all(u in tr.seen_urls for u in shown)
    assert len(web.queries) <= 3  # the official search is capped (notices are patched out here)


async def test_builder_survives_research_failure_with_an_info_warning(monkeypatch):
    s, w, _ = await run_builder(monkeypatch, make_req(), RuntimeError("boom"))
    assert "VISA_SOURCE_UNAVAILABLE" in codes(w) and s.documents
    assert next(x for x in w if x.code == "VISA_SOURCE_UNAVAILABLE").severity is Severity.INFO


async def test_builder_without_kb_uses_the_honest_fallback_summary(monkeypatch):
    s, w, _ = await run_builder(monkeypatch, make_req(), VisaResearchResult(), kb=None)
    assert s.summary == fallbacks.HYBRID_VISA_SUMMARY and "VISA_KB_UNAVAILABLE" in codes(w)
    assert "not interpreted automatically" not in fallbacks.HYBRID_VISA_SUMMARY and "verify" in fallbacks.HYBRID_VISA_SUMMARY.lower()


async def test_build_visa_hybrid_returns_the_section_only(monkeypatch):
    async def fake_research(*a, **k):
        return VisaResearchResult()

    monkeypatch.setattr(hybrid, "research_visa_sources", fake_research)
    req = make_req()
    s = await hybrid.build_visa_hybrid(FakeWeb(), req, brief_for(req), OFFICIAL, RunTrace(), index=None)
    assert isinstance(s, VisaSection) and s.documents


# ------------------------------------------------------------------ logs carry no personal data


def test_logs_carry_no_traveller_data(caplog):
    req = make_req(nats=("LB",), ages=(35, 8))
    with caplog.at_level(logging.DEBUG):
        build(req, kb=kb_with_fresh_requirement())
    text = " ".join(r.getMessage() + " " + str(getattr(r, "__dict__", {}).get("extra", "")) for r in caplog.records)
    assert "visa checklist built" in text
    for secret in ("Lebanon", "LB", "2031-01-01", "ZZPERMITXQ", "Paris", "t1", "t2"):
        assert secret not in text, secret


# ------------------------------------------------------------------ agentic merge


def test_agentic_finalize_merges_the_kb_and_caps_model_claims():
    from app.agents.base import AgentContext
    from app.agents.visa import VisaAgent
    from app.config import get_settings
    from app.models.common import Confidence
    from app.models.sections import RequiredDocument, TravelerVisa

    req = make_req(nats=("BR",), ages=(35, 8))  # no curated entry for BR: the KB cannot decide
    ctx = AgentContext(settings=get_settings(), runtime=None, web=None, official=OFFICIAL)  # type: ignore[arg-type]
    agent = VisaAgent(ctx)
    draft = VisaSection(
        destination_country="FR", residence_country="LB", summary="The AI says no visa is needed.",
        per_traveler=[TravelerVisa(traveler_ref="t1", requirement=Requirement.VISA_FREE, confidence=Confidence.HIGH)],
        documents=[RequiredDocument(name="Notarised property deed", required=True)],
    )
    tr = RunTrace()
    out = agent.finalize(draft, tr, req, brief_for(req))
    assert isinstance(out, VisaSection)
    t1, t2 = out.per_traveler
    assert t1.requirement is Requirement.VISA_FREE and t1.confidence is Confidence.LOW and "AI assistant" in (t1.notes or "")
    assert t2.requirement is Requirement.UNKNOWN
    deed = next(d for d in out.documents if d.name == "Notarised property deed")
    assert deed.status is DocStatus.VERIFY and deed.required is False
    assert out.timeline and out.tips and out.kb_version and out.documents[0].id  # KB output merged
    assert out.confidence is Confidence.LOW  # the KB could not decide; the model claim is not trusted
    assert agent._kb_warnings is not None


def _agentic(nats_by_traveller, dest="DE"):
    """The agentic finalize over a draft the model wrote as if a visa were needed (steps, fees, an extra document)."""
    from app.agents.base import AgentContext
    from app.agents.visa import VisaAgent
    from app.config import get_settings
    from app.models.common import Confidence, Money
    from app.models.sections import RequiredDocument, TravelerVisa, VisaFee, VisaStep

    req = make_req(nats=("FR",), dest=dest, ages=(35,) * len(nats_by_traveller))
    for tr, nats in zip(req.travelers, nats_by_traveller, strict=True):
        tr.nationalities = list(nats)
    agent = VisaAgent(AgentContext(settings=get_settings(), runtime=None, web=None, official=OFFICIAL))  # type: ignore[arg-type]
    draft = VisaSection(
        destination_country=dest, residence_country="LB", summary="The AI wrote a visa procedure.",
        per_traveler=[TravelerVisa(traveler_ref=t.ref, requirement=Requirement.VISA_REQUIRED, confidence=Confidence.HIGH) for t in req.travelers],
        documents=[RequiredDocument(name="Notarised property deed", required=True)],
        fees=[VisaFee(label="Visa fee", fee=Money(amount=90, currency="EUR"))],
        steps=[VisaStep(order=1, title="Book an appointment", kind="APPOINTMENT")],
    )
    return agent.finalize(draft, RunTrace(), req, brief_for(req))


def test_agentic_citizen_only_plan_has_no_application_card_steps_fees_or_ai_extras():
    out = _agentic([("FR",), ("DE",)])
    assert out.application is None
    assert out.steps == [] and out.fees == [] and out.processing_time is None
    assert [d.name for d in out.documents] == ["Carry your passport or national ID"]


def test_agentic_mixed_party_keeps_the_application_and_the_model_extras():
    out = _agentic([("FR",), ("LB",)])
    assert out.application is not None and out.steps and out.fees
    assert any(d.name == "Notarised property deed" for d in out.documents)


def test_demonym_lebanese():
    s, _ = build(make_req(nats=("LB",), dest="FR"))
    assert "Holders of a Lebanese passport" in s.summary and "Lebanon passport" not in s.summary
    s2, _ = build(make_req(nats=("EG",), dest="FR"))
    assert "Lebanese" not in s2.summary


def test_unknown_requirement_note_wording():
    from .visa_v8_helpers import kb_without

    s, _ = build(make_req(dest="IT", nats=("EG",)), kb=kb_without("req.eg.schengen"))  # A14: EG now has a draft row
    t = s.per_traveler[0]
    assert t.requirement is Requirement.UNKNOWN
    note = t.notes or ""
    assert "Entry rule not confirmed: these items apply only if a visa is required" in note and "not curated yet" not in note
    # a known requirement on a stub destination keeps the curated-missing wording (test_stub_destinations...)
