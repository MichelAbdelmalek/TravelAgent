"""A15 T3/T4: per-pair budgets, always-check order, specific failure reasons, start link, bounded retry."""

from __future__ import annotations

import asyncio
import logging
from datetime import date

import pytest

from app.models.common import LinkKind
from app.models.sections import EntryResearchOutcome as O
from app.models.sections import EntryResearchReason as ER
from app.models.sections import Requirement as R
from app.services.link_policy import load_official_domains
from app.services.netguard import BlockedURL, SafeResponse
from app.services.politeness import CircuitBreaker, HostPacer, HostState
from app.tools import entry_research as er

OFF = load_official_domains()
GOV = sorted(OFF.by_country["NL"])[0]
GOV2 = sorted(OFF.by_country["NL"])[1] if len(OFF.by_country["NL"]) > 1 else None
PAGE = f"https://{GOV}/visa/egypt"
PAGE_LB = f"https://{GOV}/visa/lebanon"
HTML = "<html><body><main><p>Egyptian citizens need a visa for a short stay of up to 90 days within any 180-day period.</p></main></body></html>"
HTML_LB = "<html><body><main><p>Lebanese citizens need a visa for a short stay of up to 90 days within any 180-day period.</p></main></body></html>"
ROBOTS_OK = "User-agent: *\nAllow: /\n"
TODAY = date(2026, 12, 5)


class Web:
    def __init__(self, results_by_query=None, pages=None, robots=ROBOTS_OK, status=None):
        self.rbq = results_by_query or {}
        self.pages, self.robots, self.status = pages or {}, robots, status or {}
        self.queries: list[tuple[str, str | None]] = []
        self.fetched: list[str] = []

    async def search_results(self, query, *, site=None, max_results=8):
        self.queries.append((query, site))
        for key, res in self.rbq.items():
            if key in query:
                return list(res)
        return []

    async def fetch_raw(self, url, policy, *, headers=None, max_bytes=0, timeout=0, allowed_content_types=None):
        self.fetched.append(url)
        if url.endswith("/robots.txt"):
            return SafeResponse(200, url, "text/plain", self.robots.encode(), {})
        code = self.status.get(url)
        if isinstance(code, list):
            code = code.pop(0) if code else None
        if code:
            return SafeResponse(code, url, "text/html", b"error", {})
        if url not in self.pages:
            raise BlockedURL("nope")
        return SafeResponse(200, url, "text/html", self.pages[url].encode(), {})


def hit(url, title="Short stay visa"):
    return {"url": url, "title": title, "snippet": ""}


@pytest.fixture
def state():
    return HostState(CircuitBreaker(), HostPacer(0.0))


def run(web, settings, state, pairs=(("EG", "NL"),), confirmed=(), **over):
    s = settings.model_copy(update=over)
    return asyncio.run(er.research_entries(list(pairs), web=web, settings=s, official=OFF, residence="LB", host_state=state,
                                           today=TODAY, confirmed=confirmed))


def test_second_pair_gets_its_own_searches(settings, state):
    web = Web({"Egypt": [hit(PAGE)], "Lebanon": [hit(PAGE_LB)]}, {PAGE: HTML, PAGE_LB: HTML_LB})
    res = run(web, settings, state, pairs=(("EG", "NL"), ("LB", "NL")))
    assert [o.outcome for o in res.outcomes] == [O.FOUND_OFFICIAL, O.FOUND_OFFICIAL]
    assert any("Lebanon" in q for q, _ in web.queries) and len(web.queries) <= 4
    assert res.get("LB", "NL").entry_type is R.VISA_REQUIRED


def test_per_pair_search_cap(settings, state):
    web = Web()
    run(web, settings, state, pairs=(("EG", "NL"),), entry_research_max_searches_per_pair=1)
    assert len(web.queries) == 1


def _settings_obj():
    from types import SimpleNamespace

    return SimpleNamespace(visa_kb_stale_days=180, passport_index_stale_months=12)


def test_draft_pair_is_researched():
    """EG->GR has a draft curated row: it is still checked (A15), and listed before the plain pairs."""
    from app.orchestration.hybrid import pairs_to_check
    from tests.visa_v8_helpers import draft_real_kb, make_req

    req = make_req(residence="EG", nats=("EG",), dest="GR")
    pairs, confirmed = pairs_to_check(req, draft_real_kb("req.eg.schengen"), None, _settings_obj(), TODAY)
    assert ("EG", "GR") in pairs and confirmed == []


def test_pairs_to_check_person_row_confirmed_others_rest():
    import dataclasses

    from app.orchestration.hybrid import pairs_to_check
    from app.services.visa_kb import VisaKb
    from tests.visa_helpers import req_entry
    from tests.visa_v8_helpers import kb_without, make_req

    base = kb_without("req.us.schengen")  # the shipped US row is person-confirmed since H13; this test needs US unconfirmed
    e = dataclasses.replace(req_entry("req.test.person", "EG", "SCHENGEN", "VISA_REQUIRED", stay=90), checked_by="person")
    kb = VisaKb(entries=(*base.entries, e), version=base.version, _by_id={x.id: x for x in (*base.entries, e)})
    req = make_req(residence="EG", nats=("EG", "US"), dest="GR")
    pairs, confirmed = pairs_to_check(req, kb, None, _settings_obj(), TODAY)
    assert confirmed == [("EG", "GR")] and pairs[-1] == ("EG", "GR") and ("US", "GR") in pairs[:-1]


def test_confirmed_pairs_come_last_after_unknown_draft_rest():
    from app.orchestration.hybrid import pairs_to_check
    from tests.visa_v8_helpers import draft_real_kb, make_req

    req = make_req(residence="LB", nats=("LB", "EG", "JP"), dest="GR")
    pairs, confirmed = pairs_to_check(req, draft_real_kb("req.eg.schengen"), None, _settings_obj(), TODAY)
    assert pairs == [("JP", "GR"), ("EG", "GR"), ("LB", "GR")] and confirmed == [("LB", "GR")]


def test_confirmed_pairs_never_displace_unknown_under_the_cap():
    from app.orchestration.hybrid import pairs_to_check
    from tests.visa_v8_helpers import make_req, real_kb

    req = make_req(residence="LB", nats=("LB", "JP", "KR"), dest="GR")
    pairs, confirmed = pairs_to_check(req, real_kb(), None, _settings_obj(), TODAY)  # type: ignore[arg-type]
    assert pairs[:2] == [("JP", "GR"), ("KR", "GR")] and confirmed == [("LB", "GR")]


def test_multi_nationality_unknown_never_best():
    from app.services.passport_index import EntryType
    from app.services.visa_requirements import classify_traveller
    from tests.visa_helpers import make_kb, req_entry

    kb = make_kb(req_entry("req.test.lb", "LB", "SCHENGEN", "VISA_REQUIRED", stay=90))
    c = classify_traveller(["JP", "LB"], "FR", kb=kb, index=None, today=TODAY)
    assert c.entry_type is EntryType.VISA_REQUIRED and c.best_nationality == "LB"
    c2 = classify_traveller(["JP"], "FR", kb=kb, index=None, today=TODAY)
    assert c2.entry_type is EntryType.UNKNOWN


def test_person_confirmed_pair_is_skipped_with_reason(settings, state):
    web = Web()
    res = run(web, settings, state, pairs=(), confirmed=(("EG", "NL"),))
    assert res.outcomes[0].outcome is O.SKIPPED and res.outcomes[0].reason is ER.CONFIRMED_CURATED and web.queries == []


def _is_quiet_confirmed(row):
    return (row.outcome is O.SKIPPED and row.reason is ER.CONFIRMED_CURATED and row.start_link is None
            and row.checked_on is None and row.source is None)


def test_confirmed_pair_found_officially_is_reported_found(settings, state):
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML})
    res = run(web, settings, state, pairs=(("EG", "NL"),), confirmed=(("EG", "NL"),))
    assert res.outcomes[0].outcome is O.FOUND_OFFICIAL and res.outcomes[0].source is not None
    assert res.get("EG", "NL").entry_type is R.VISA_REQUIRED


def test_confirmed_pair_not_found_is_reported_confirmed_curated(settings, state):
    nothing = run(Web(), settings, state, pairs=(("EG", "NL"),), confirmed=(("EG", "NL"),))
    assert _is_quiet_confirmed(nothing.outcomes[0]) and nothing.get("EG", "NL") is None
    robots = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, robots="User-agent: *\nDisallow: /\n")
    blocked = run(robots, settings, state, pairs=(("EG", "NL"),), confirmed=(("EG", "NL"),))
    assert _is_quiet_confirmed(blocked.outcomes[0])


def test_confirmed_pair_cut_by_cap_or_deadline_is_confirmed_curated(settings, state):
    web = Web({"Lebanon": [hit(PAGE_LB)]}, {PAGE_LB: HTML_LB})
    res = run(web, settings, state, pairs=(("LB", "NL"), ("EG", "NL")), confirmed=(("EG", "NL"),), entry_research_max_pairs=1)
    assert res.outcomes[0].outcome is O.FOUND_OFFICIAL and _is_quiet_confirmed(res.outcomes[1])

    class Slow(Web):
        async def search_results(self, query, *, site=None, max_results=8):
            await asyncio.sleep(0.5)
            return []

    late = run(Slow(), settings, state, pairs=(("EG", "NL"),), confirmed=(("EG", "NL"),), entry_research_deadline_s=0.05)
    assert _is_quiet_confirmed(late.outcomes[0])


def test_confirmed_pair_ignores_a_diplomatic_passport_sentence_but_an_unknown_pair_reads_it(settings, state):
    html = "<html><body><main><p>Holders of Egyptian diplomatic and service passports do not need a visa for a short stay.</p></main></body></html>"
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: html})
    sure = run(web, settings, state, pairs=(("EG", "NL"),), confirmed=(("EG", "NL"),))
    assert _is_quiet_confirmed(sure.outcomes[0]) and sure.get("EG", "NL") is None
    plain = run(Web({"Egypt": [hit(PAGE)]}, {PAGE: html}), settings, state, pairs=(("EG", "NL"),))
    assert plain.outcomes[0].outcome is O.FOUND_OFFICIAL


def test_six_outcome_rows_cap(settings, state):
    nats = ["EG", "LB", "JO", "SY", "TN", "MA", "DZ", "IQ"]
    res = run(Web(), settings, state, pairs=tuple((n, "NL") for n in nats))
    assert len(res.outcomes) == 6


def test_robots_disallow_reason_and_start_link(settings, state):
    res = run(Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, robots="User-agent: *\nDisallow: /\n"), settings, state)
    o = res.outcomes[0]
    assert o.reason is ER.ROBOTS_DISALLOWED and o.checked_on == TODAY
    assert o.start_link is not None and o.start_link.kind is LinkKind.OFFICIAL
    assert "vfs" not in o.start_link.url.lower() and "tls" not in o.start_link.url.lower()


def test_breaker_open_no_retry(settings, state):
    state.breaker.trip(GOV, "test")
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML})
    o = run(web, settings, state).outcomes[0]
    assert o.reason is ER.SOURCE_PAUSED and PAGE not in web.fetched


def test_challenge_no_retry(settings, state):
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, status={PAGE: 403})
    o = run(web, settings, state).outcomes[0]
    assert o.reason is ER.BLOCKED and web.fetched.count(PAGE) == 1


def test_502_retried_once_when_time_left(settings, state, monkeypatch):
    async def fast(_):
        return None

    monkeypatch.setattr(er.asyncio, "sleep", fast)
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, status={PAGE: [502]})
    res = run(web, settings, state)
    assert web.fetched.count(PAGE) == 2 and res.outcomes[0].outcome is O.FOUND_OFFICIAL
    web2 = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, status={PAGE: [504, 504, 504]})
    o = run(web2, settings, HostState(CircuitBreaker(), HostPacer(0.0))).outcomes[0]
    assert web2.fetched.count(PAGE) == 2 and o.reason is ER.FETCH_FAILED  # one retry only


def test_502_not_retried_without_time(settings, state, monkeypatch):
    async def fast(_):
        return None

    monkeypatch.setattr(er.asyncio, "sleep", fast)
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, status={PAGE: [502]})
    run(web, settings, state, entry_research_deadline_s=7.0)
    assert web.fetched.count(PAGE) == 1


def test_503_not_retried(settings, state):
    web = Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, status={PAGE: [503]})
    o = run(web, settings, state).outcomes[0]
    assert web.fetched.count(PAGE) == 1 and o.reason is ER.BLOCKED and state.breaker.is_open(GOV)


@pytest.mark.skipif(GOV2 is None, reason="needs two NL hosts")
def test_next_host_tried_after_refusal(settings, state):
    other = f"https://{GOV2}/visa/egypt"
    state.breaker.trip(GOV, "test")
    web = Web({"Egypt": [hit(PAGE), hit(other)]}, {other: HTML})
    res = run(web, settings, state)
    assert PAGE not in web.fetched and other in web.fetched and res.outcomes[0].outcome is O.FOUND_OFFICIAL


def test_log_has_hosts_and_no_query_text(settings, state, caplog):
    caplog.set_level(logging.INFO)
    run(Web({"Egypt": [hit(PAGE)]}, {PAGE: HTML}, robots="User-agent: *\nDisallow: /\n"), settings, state)
    line = next(r.getMessage() for r in caplog.records if "entry_research outcome" in r.getMessage())
    assert f"fail_hosts={GOV}:robots_disallow" in line
    assert "Egypt" not in line and "Netherlands" not in line and "citizens" not in line


def test_no_official_site_reason(settings, state):
    res = run(Web(), settings, state, pairs=(("EG", "BS"),))  # no by_country row, not Schengen
    assert res.outcomes[0].reason in (ER.NO_OFFICIAL_SITE, ER.NO_RESULTS)
