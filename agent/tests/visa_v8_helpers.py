"""Builders for the V8/V12 tests (mocks only; synthetic traveller data). Not a test module."""

from __future__ import annotations

import datetime as dt
from datetime import UTC, datetime
from typing import Any

from app.agents.trace import RunTrace
from app.models.common import Confidence, FactOrigin, FactRef, Trust
from app.models.request import PlanRequest
from app.orchestration import fallbacks
from app.services.link_policy import load_official_domains, make_source
from app.services.visa_kb import VisaKb, get_kb
from app.tools.visa_extract import ExtractedFacts
from app.tools.visa_research import LiveStatus, Notice, SourceResult

from .conftest import load_example
from .visa_helpers import req_entry

OFFICIAL = load_official_domains()
EC_URL = "https://home-affairs.ec.europa.eu/policies/schengen/visa-policy/applying-schengen-visa_en"
TODAY = dt.date(2026, 11, 30)  # frozen by conftest


def make_req(
    *,
    residence: str = "LB",
    status: str = "CITIZEN",
    permit_expiry: str | None = None,
    nats: tuple[str, ...] = ("LB",),
    ages: tuple[int, ...] = (35,),
    start: dt.date = dt.date(2027, 5, 1),
    nights: int = 10,
    dest: str = "FR",
    purpose: str = "TOURISM",
    passport_expiry: dt.date = dt.date(2031, 1, 1),
    prior: list[dict[str, Any]] | None = None,
    budget: int = 9000,
    budget_scope: str = "TOTAL",
) -> PlanRequest:
    d = load_example("plan-request.json")
    d["residence"] = {"country": residence, "status": status, "permit_type": "ZZPERMITXQ", "permit_expiry": permit_expiry}
    d["destination"] = {"country": dest, "cities": ["Paris", "Nice"]}
    d["dates"] = {"mode": "EXACT", "start_date": start.isoformat(), "end_date": (start + dt.timedelta(days=nights)).isoformat()}
    d["trip_purpose"] = purpose
    d["travelers"] = [
        {
            "ref": f"t{i}", "age_at_departure": a,
            "age_group": "INFANT" if a < 2 else "CHILD" if a < 12 else "TEEN" if a < 18 else "ADULT" if a < 65 else "SENIOR",
            "nationalities": list(nats), "passport_expiry": passport_expiry.isoformat(),
            "prior_visas": prior if (prior and i == 1) else [],
        }
        for i, a in enumerate(ages, start=1)
    ]
    d["budget"]["amount"] = budget
    d["budget"]["scope"] = budget_scope
    d["options"]["sections"] = ["VISA", "FLIGHTS", "HOTELS", "ITINERARY", "DINING", "ESSENTIALS", "BUDGET", "CHECKLIST"]
    return PlanRequest.model_validate(d)


def brief_for(req: PlanRequest):
    return fallbacks.deterministic_brief(req, OFFICIAL)


def real_kb() -> VisaKb:
    kb = get_kb()
    assert kb is not None, "the bundled KB must load (a half-written data file by another agent? rerun)"
    return kb


def draft_real_kb(*ids: str) -> VisaKb:
    """The bundled KB with the named rows put back to the DRAFT shape they had before a person confirmed them (H1, 2026-12-06).
    For tests of draft behaviour that used the shipped LB/EG Schengen rows as the draft stand-in."""
    import dataclasses

    base = real_kb()
    entries = tuple(
        dataclasses.replace(e, last_checked=None, checked_by=None, confidence=Confidence.LOW,
                            data={**e.data, "last_checked": None, "checked_by": None, "confidence": "LOW"})
        if e.id in ids else e
        for e in base.entries
    )
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def unknown_lb_fr_kb() -> VisaKb:
    """The bundled KB with centre.lb.fr put back to the UNKNOWN shape it had before H16 (2026-12-07): both provider candidates, a draft.
    For tests of the unknown-channel behaviour that used the shipped LB to FR row as the stand-in."""
    import dataclasses

    base = real_kb()
    entries = tuple(
        dataclasses.replace(e, last_checked=None, checked_by=None, confidence=Confidence.LOW,
                            data={**{k: v for k, v in e.data.items() if k not in ("lead_time", "service_fee")}, "channel": "UNKNOWN",
                                  "provider_urls": ["https://visas-fr.tlscontact.com/en-us/country/lb/vac/lbBEY2fr",
                                                    "https://visa.vfsglobal.com/lbn/en/fra"],
                                  "last_checked": None, "checked_by": None, "confidence": "LOW"})
        if e.id == "centre.lb.fr" else e
        for e in base.entries
    )
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def kb_with_fresh_requirement(nat: str = "LB", dest: str = "SCHENGEN", requirement: str = "VISA_REQUIRED") -> VisaKb:
    """The bundled KB plus one FRESH curated requirement entry (the seed entry is a draft)."""
    base = draft_real_kb("req.lb.schengen", "req.eg.schengen")  # the shipped rows are person-confirmed now: restore the draft stand-in
    extra = req_entry("req.test.fresh", nat, dest, requirement, stay=90)
    entries = (*base.entries, extra)
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def kb_without(*entry_ids: str) -> VisaKb:
    """The bundled KB minus the named entries (test-only; lets a test exercise the research/channel path for a pair)."""
    base = real_kb()
    entries = tuple(e for e in base.entries if e.id not in entry_ids)
    return VisaKb(entries=entries, version=base.version, _by_id={e.id: e for e in entries})


def live_source(
    source_id: str, url: str, status: LiveStatus, *, kind: str = "DOC_LIST", items: list[str] | None = None,
    at: datetime | None = None,
) -> SourceResult:
    at = at or datetime(2026, 11, 30, 12, 5, tzinfo=UTC)
    readable = status in (LiveStatus.OK_UNCHANGED, LiveStatus.OK_CHANGED)
    src = make_source(url, "Official page", OFFICIAL)
    fact = (
        FactRef(origin=FactOrigin.FETCHED, source_id=source_id, source=src, last_checked=at.date(), confidence=Confidence.MEDIUM)
        if readable else None
    )
    facts = (
        ExtractedFacts(source_id=source_id, final_url=url, kind=kind, items=items or [], content_hash="ab" * 32, checked=at.date(), fetched_at=at)
        if readable else None
    )
    return SourceResult(
        source_id=source_id, kind=kind, status=status, outcome="ok" if readable else "blocked", url=url, final_url=url if readable else None,
        fetched_at=at if readable else None, checked_live_label=f"Checked live at {at:%Y-%m-%d %H:%M} UTC" if readable else None,
        changed=status is LiveStatus.OK_CHANGED, facts=facts, fact=fact,
    )


def notice(url: str = "https://lb.ambafrance.org/Notice-update", title: str = "Notice") -> Notice:
    return Notice(url=url, title=title, domain="lb.ambafrance.org", trust=Trust.GOVERNMENT, scope="MATCH")


class FakeWeb:
    """Only what the builder touches: official search results (and no fetch_raw: research is patched)."""

    def __init__(self, results: list[dict[str, str]] | None = None) -> None:
        self.results = results or []
        self.settings = None
        self.queries: list[str] = []

    async def search_results(self, query, site=None, max_results=4):
        self.queries.append(query)
        return list(self.results)


def trace() -> RunTrace:
    return RunTrace()


def walk_urls(model: Any) -> set[str]:
    """Every Link/Source URL anywhere in a model tree (for the provenance assertions)."""
    from pydantic import BaseModel

    from app.models.common import Link, Source

    out: set[str] = set()
    if isinstance(model, Link | Source):
        out.add(model.url)
    elif isinstance(model, BaseModel):
        for n in type(model).model_fields:
            out |= walk_urls(getattr(model, n))
    elif isinstance(model, list):
        for i in model:
            out |= walk_urls(i)
    return out
