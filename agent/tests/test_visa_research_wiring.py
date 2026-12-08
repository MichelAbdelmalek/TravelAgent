"""A6.T11: RESEARCHED_OFFICIAL in the requirement ladder, draft flag, confirmed drafts, provenance summary,
entry-research outcomes in the section, centre candidate dedupe and the extra channel query."""

from __future__ import annotations

from datetime import date

from app.models.common import Confidence, DocStatus, FactMethod, FactOrigin, FactRef, FactSourceKind
from app.models.sections import EntryResearchInfo, EntryResearchOutcome, Requirement
from app.orchestration import hybrid
from app.services.passport_index import EntryType
from app.services.visa_requirements import classify_traveller
from app.tools.entry_research import EntryResearchResult, ResearchedEntry
from app.tools.visa_research import ConfirmedItem, VisaResearchResult

from .test_visa_checklist import build, codes
from .test_visa_requirements import KB_LB_SCHENGEN, TODAY, fetched, idx
from .visa_helpers import make_kb, req_entry
from .visa_v8_helpers import OFFICIAL, make_req

NL_URL = "https://netherlandsworldwide.nl/visa/egypt"


def researched(nat="EG", dest="NL", et=Requirement.VISA_REQUIRED, *, llm=False, kind=FactSourceKind.OFFICIAL, stay=90) -> ResearchedEntry:
    fact = FactRef(
        origin=FactOrigin.RESEARCHED, last_checked=TODAY, confidence=Confidence.LOW if llm else Confidence.MEDIUM, source_kind=kind,
        method=FactMethod.LLM if llm else FactMethod.TEXT_RULE, quote="Egyptian citizens need a visa for a short stay",
    )
    return ResearchedEntry(nationality=nat, destination=dest, entry_type=et, max_stay_days=stay, fact=fact, via_llm=llm)


def classify(nats, dest="NL", *, kb=None, index=None, rs=None, **kw):
    return classify_traveller(nats, dest, kb=kb, index=index, researched=rs, today=TODAY, stale_days=180, **kw)


def mapping(*entries: ResearchedEntry):
    return {(e.nationality, e.destination): e for e in entries}


def test_researched_official_text_rule_fills_unknown_without_cap():
    r = classify(["EG"], rs=mapping(researched()))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.RESEARCHED
    assert r.confidence is Confidence.MEDIUM and not r.verify_cap and not r.indicative and r.max_stay_days == 90
    assert r.fact.source_kind is FactSourceKind.OFFICIAL and r.fact.quote


def test_llm_read_value_keeps_the_cap_and_says_so():
    r = classify(["EG"], rs=mapping(researched(llm=True)))
    assert r.verify_cap and r.confidence is Confidence.LOW and "read automatically from an official page" in r.header
    assert TODAY.isoformat() in r.header


def test_secondary_is_never_used():
    assert classify(["EG"], rs=mapping(researched(kind=FactSourceKind.SECONDARY))).entry_type is EntryType.UNKNOWN


def test_researched_never_high_confidence():
    e = researched()
    e.fact.confidence = Confidence.HIGH
    assert classify(["EG"], rs=mapping(e)).confidence is Confidence.MEDIUM


def test_ladder_fetched_and_fresh_curated_beat_researched_but_researched_beats_stale_dataset_unknown():
    kb = make_kb(req_entry("req.eg.nl", "EG", "NL", "VISA_REQUIRED"))
    rs = mapping(researched(et=Requirement.VISA_FREE))
    r = classify(["EG"], kb=kb, rs=rs)
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.CURATED
    assert any(w.code == "VISA_DATA_CONFLICT" and w.severity == "MEDIUM" and "reviewed list applies" in w.message
               and "may have changed" in w.message for w in r.warnings)
    f = classify(["EG"], kb=kb, rs=rs, fetched=fetched("EG", "NL", EntryType.EVISA))
    assert f.entry_type is EntryType.EVISA and f.origin is FactOrigin.FETCHED
    stale = make_kb(req_entry("req.eg.nl", "EG", "NL", "VISA_REQUIRED", last_checked=date(2024, 1, 1)))
    s = classify(["EG"], kb=stale, rs=rs)
    assert s.entry_type is EntryType.VISA_FREE and s.origin is FactOrigin.RESEARCHED
    assert any(w.code == "VISA_DATA_CONFLICT" and "found by search applies" in w.message for w in s.warnings)
    d = classify(["EG"], index=idx(**{"EG>NL": "visa required"}), rs=mapping(researched(et=Requirement.EVISA)))
    assert d.origin is FactOrigin.RESEARCHED and d.entry_type is EntryType.EVISA


def test_confirmed_pair_that_agrees_with_the_page_gets_no_not_on_our_list_warning():
    from app.config import get_settings
    from tests.visa_v8_helpers import brief_for, real_kb

    rs = EntryResearchResult(
        entries={"LB>FR": researched("LB", "FR", Requirement.VISA_REQUIRED)},
        outcomes=[EntryResearchInfo(nationality="LB", destination="FR", outcome=EntryResearchOutcome.FOUND_OFFICIAL)],
    )
    req = make_req(nats=("LB",))
    s, w = hybrid.build_kb_section(req, brief_for(req), OFFICIAL, __import__("app.agents.trace", fromlist=["RunTrace"]).RunTrace(),
                                   kb=real_kb(), index=None, settings=get_settings(), today=TODAY, researched=rs)
    assert s.per_traveler[0].fact.origin is FactOrigin.CURATED and "ENTRY_RESEARCHED" not in codes(w)


def test_confirmed_row_stays_the_answer_when_live_page_differs():
    kb = make_kb(req_entry("req.eg.nl", "EG", "NL", "VISA_REQUIRED"))
    r = classify(["EG"], kb=kb, rs=mapping(researched(et=Requirement.VISA_FREE)))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.CURATED
    assert [w.severity for w in r.warnings if w.code == "VISA_DATA_CONFLICT"] == ["MEDIUM"]


def test_stale_confirmed_row_agreeing_with_live_page_is_answered_from_the_page():
    stale = make_kb(req_entry("req.eg.nl", "EG", "NL", "VISA_REQUIRED", last_checked=date(2024, 1, 1)))
    r = classify(["EG"], kb=stale, rs=mapping(researched(et=Requirement.VISA_REQUIRED)))
    assert r.entry_type is EntryType.VISA_REQUIRED and r.origin is FactOrigin.RESEARCHED
    assert not [w for w in r.warnings if w.code == "VISA_DATA_CONFLICT"]


def test_stale_row_conflict_stays_info():
    stale = make_kb(req_entry("req.eg.nl", "EG", "NL", "VISA_REQUIRED", last_checked=date(2024, 1, 1)))
    r = classify(["EG"], kb=stale, rs=mapping(researched(et=Requirement.VISA_FREE)))
    assert [w.severity for w in r.warnings if w.code == "VISA_DATA_CONFLICT"] == ["INFO"]


def test_draft_flag_is_set_on_curated_facts():
    kb = make_kb(req_entry("req.lb.draft", "LB", "FR", "VISA_REQUIRED", last_checked=None))
    r = classify(["LB"], dest="FR", kb=kb)
    assert r.fact.draft is True and r.verify_cap
    fresh = classify(["LB"], dest="FR", kb=KB_LB_SCHENGEN)
    assert fresh.fact.draft is False


def test_table_missing_wording_depends_on_research_having_run():
    a = classify(["EG"], rs={})
    b = classify(["EG"], rs=None)
    wa = [w.message for w in a.warnings if w.code == "ENTRY_DATA_UNAVAILABLE"]
    wb = [w.message for w in b.warnings if w.code == "ENTRY_DATA_UNAVAILABLE"]
    assert wa == ["This installation does not include a passport-index table, so we searched official pages for this rule."]
    assert wb and "searched" not in wb[0] and "Not determined" not in wb[0]


def test_table_missing_wording_not_a_fault():
    from app.services import visa_requirements as vr

    assert "missing" not in vr.TEXT_TABLE_MISSING and "missing" not in vr.TEXT_TABLE_MISSING_NO_SEARCH
    assert all("missing" not in w.message for w in classify(["EG"], rs=None).warnings if w.code == "ENTRY_DATA_UNAVAILABLE")


def test_section_uses_researched_type_status_default_and_reports_outcomes():
    rs = EntryResearchResult(
        entries={"BR>FR": researched("BR", "FR")},
        outcomes=[EntryResearchInfo(nationality="BR", destination="FR", outcome=EntryResearchOutcome.FOUND_OFFICIAL)],
    )
    from app.config import get_settings

    req = make_req(nats=("BR",))
    s, w = hybrid.build_kb_section(req, hybrid.brief_for(req) if hasattr(hybrid, "brief_for") else __import__("tests.visa_v8_helpers", fromlist=["brief_for"]).brief_for(req),
                                   OFFICIAL, __import__("app.agents.trace", fromlist=["RunTrace"]).RunTrace(), kb=__import__("tests.visa_v8_helpers", fromlist=["real_kb"]).real_kb(),
                                   index=None, settings=get_settings(), today=TODAY, researched=rs)
    assert s.per_traveler[0].requirement is Requirement.VISA_REQUIRED and s.per_traveler[0].fact.origin is FactOrigin.RESEARCHED
    assert "ENTRY_RESEARCHED" in codes(w)
    assert s.entry_research[0].outcome is EntryResearchOutcome.FOUND_OFFICIAL
    assert any(d.status is not DocStatus.VERIFY for d in s.documents)  # not capped: KB status_default applies
    assert s.provenance_summary is not None


def test_unknown_entry_type_without_research_stays_capped_and_friendly():
    s, w = build(make_req(nats=("BR",)), index=None)
    assert {d.status for d in s.documents} == {DocStatus.VERIFY}
    assert "Not determined" not in (s.per_traveler[0].notes or "")


def test_confirmed_draft_gets_researched_label_status_default_and_stays_draft():
    s0, _ = build(make_req(nats=("BR",)), index=None)
    draft = next(d for d in s0.documents if d.fact.draft)
    fact = FactRef(origin=FactOrigin.RESEARCHED, source_id=draft.id, last_checked=TODAY, confidence=Confidence.MEDIUM,
                   source_kind=FactSourceKind.OFFICIAL, method=FactMethod.TEXT_RULE, quote="valid passport", draft=True)
    research = VisaResearchResult(confirmed_docs={draft.id: ConfirmedItem(text="valid passport", fact=fact)})
    s, _ = build(make_req(nats=("BR",)), index=None, research=research)
    d = next(x for x in s.documents if x.id == draft.id)
    assert d.fact.origin is FactOrigin.RESEARCHED and d.fact.draft and d.fact.source_kind is FactSourceKind.OFFICIAL
    assert d.status is not DocStatus.VERIFY  # the cap does not override the researched official match
    ps = s.provenance_summary
    assert ps.researched_official >= 1 and ps.draft == s0.provenance_summary.draft - 1


def test_provenance_summary_counts_by_level():
    s, _ = build(make_req(), index=None)
    ps = s.provenance_summary
    assert ps.official_today == 0 and ps.researched_secondary == 0
    assert ps.curated + ps.draft + ps.researched_official == len(s.documents)


def test_candidates_deduped_per_provider_family_shortest_url():
    from app.services.visa_centres import CentreCandidate, CentreResolution

    req = make_req()
    urls = ["https://visa.vfsglobal.com/lbn/en/fra/apply-visa-long", "https://visa.vfsglobal.com/lbn/en/fra", "https://visa.vfsglobal.com/lbn/en/fra/book",
            "https://fr.tlscontact.com/lb/BEY/home"]
    cands = tuple(CentreCandidate(u, "Page", "TLSCONTACT" if "tls" in u else "VFS_GLOBAL") for u in urls)
    c = CentreResolution("UNKNOWN", "LOW", "SEARCH", False, (), cands, (), None, None, None, None, False, None)
    app, _ = hybrid._centre_view(c, req, OFFICIAL)
    fams = [hybrid.provider_family(x.url) for x in app.candidates]
    assert sorted(fams) == ["TLSCONTACT", "VFS_GLOBAL"] and len(app.candidates) == 2
    vfs = next(x for x in app.candidates if hybrid.provider_family(x.url) == "VFS_GLOBAL")
    assert vfs.url == "https://visa.vfsglobal.com/lbn/en/fra"


async def test_extra_channel_query_is_search_only_and_never_fetches(settings):
    web = type("W", (), {})()
    web.fetched = []
    web.search_results = _search_counter(web)
    found = await hybrid._centre_search(web, make_req(), OFFICIAL)
    assert web.queries == ["France visa application centre Lebanon"] and web.fetched == []
    assert all("vfsglobal" in u or "tlscontact" in u or "blsinternational" in u for u, _ in found)


def _search_counter(web):
    web.queries = []

    async def search_results(query, *, site=None, max_results=8):
        web.queries.append(query)
        return [
            {"url": "https://visa.vfsglobal.com/lbn/en/fra", "title": "VFS Global France Lebanon", "snippet": ""},
            {"url": "https://www.tripadvisor.com/x", "title": "x", "snippet": ""},
        ]

    return search_results


async def test_eg_to_nl_end_to_end_shows_researched_entry_with_quote(settings, monkeypatch):
    from app.agents.trace import RunTrace
    from app.services.politeness import CircuitBreaker, HostPacer, HostState
    from app.tools import entry_research as er

    from .test_entry_research import GOV, HTML, PAGE
    from .test_entry_research import FakeWeb as EntryWeb
    from .visa_v8_helpers import brief_for, kb_without

    monkeypatch.setattr(hybrid, "research_entries", er.research_entries)
    monkeypatch.setattr(er, "shared_visa_state", lambda: HostState(CircuitBreaker(), HostPacer(0.0)))
    web = EntryWeb([{"url": PAGE, "title": "Short stay visa", "snippet": ""}], {PAGE: HTML})
    req = make_req(nats=("EG",), dest="NL", residence="LB")
    section, warnings = await hybrid.build_visa_hybrid_with_warnings(
        web, req, brief_for(req), OFFICIAL, RunTrace(), kb=kb_without("req.eg.schengen"), index=None, settings=settings, today=TODAY
    )
    t = section.per_traveler[0]
    assert t.requirement is Requirement.VISA_REQUIRED and t.fact.origin is FactOrigin.RESEARCHED
    assert t.fact.source_kind is FactSourceKind.OFFICIAL and "Egyptian citizens need a visa" in t.fact.quote
    assert t.fact.source.url == PAGE and t.fact.confidence is Confidence.MEDIUM and GOV in t.fact.source.url
    assert section.entry_research[0].outcome is EntryResearchOutcome.FOUND_OFFICIAL
    assert "ENTRY_RESEARCHED" in {w.code for w in warnings}
    assert all("Egypt" in q or "Netherlands" in q or "visa" in q for q, _ in web.queries)
    # a failed research falls back to the friendly wording, never to a crash
    web2 = EntryWeb([], {})
    s2, w2 = await hybrid.build_visa_hybrid_with_warnings(
        web2, req, brief_for(req), OFFICIAL, RunTrace(), kb=kb_without("req.eg.schengen"), index=None, settings=settings, today=TODAY
    )
    assert s2.per_traveler[0].requirement is Requirement.UNKNOWN and s2.entry_research[0].outcome is EntryResearchOutcome.NOT_FOUND


async def test_research_queries_and_logs_carry_no_traveller_data(settings, monkeypatch, caplog):
    import logging

    from app.agents.trace import RunTrace
    from app.services.politeness import CircuitBreaker, HostPacer, HostState
    from app.tools import entry_research as er

    from .test_entry_research import HTML, PAGE
    from .test_entry_research import FakeWeb as EntryWeb
    from .visa_v8_helpers import brief_for, kb_without

    monkeypatch.setattr(hybrid, "research_entries", er.research_entries)
    monkeypatch.setattr(er, "shared_visa_state", lambda: HostState(CircuitBreaker(), HostPacer(0.0)))
    web = EntryWeb([{"url": PAGE, "title": "Short stay visa", "snippet": ""}], {PAGE: HTML})
    req = make_req(nats=("EG",), dest="NL", residence="LB")  # permit type ZZPERMITXQ, passport expiry 2031-01-01
    with caplog.at_level(logging.DEBUG):
        await hybrid.build_visa_hybrid_with_warnings(web, req, brief_for(req), OFFICIAL, RunTrace(), kb=kb_without("req.eg.schengen"), index=None, settings=settings, today=TODAY)
    blob = " ".join(q for q, _ in web.queries) + " " + " ".join(web.fetched)
    logs = " ".join(r.getMessage() for r in caplog.records)
    for secret in ("ZZPERMITXQ", "2031", "t1", "Egyptian citizens need a visa"):
        assert secret not in blob
    assert "ZZPERMITXQ" not in logs and "Egyptian citizens need a visa" not in logs and "2031-01-01" not in logs
    assert "entry_research outcome=EG>NL:FOUND_OFFICIAL" in logs
