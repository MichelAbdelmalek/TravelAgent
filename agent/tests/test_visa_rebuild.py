"""Task 3 of the pasted entry rule: the visa build inputs are kept and the section is rebuilt offline."""

from __future__ import annotations

from app.agents.trace import RunTrace
from app.jobs.store import JobStore
from app.models.common import Confidence, FactMethod, FactOrigin, FactRef, FactSourceKind
from app.orchestration import hybrid
from app.orchestration.hybrid import VisaBuildInputs, build_kb_section, rebuild_visa_section
from app.models.sections import Requirement
from app.services.link_policy import make_source
from app.tools.entry_research import ResearchedEntry

from .test_orchestrator_hybrid import FakeLLM, down, req, run_job  # noqa: F401  (req is a fixture)
from .visa_v8_helpers import OFFICIAL, TODAY, brief_for, make_req, real_kb


def pasted_entry(nat: str, dest: str, entry_type: Requirement, days: int | None = None) -> ResearchedEntry:
    src = make_source("https://www.diplomatie.gouv.fr/en/x", "Official page", OFFICIAL)
    return ResearchedEntry(
        nationality=nat, destination=dest, entry_type=entry_type, max_stay_days=days,
        fact=FactRef(
            origin=FactOrigin.RESEARCHED, source=src, last_checked=TODAY, confidence=Confidence.MEDIUM,
            method=FactMethod.TEXT_RULE, source_kind=FactSourceKind.OFFICIAL, quote="Citizens of X need a visa.", via_paste=True,
        ),
    )


def empty_inputs() -> VisaBuildInputs:
    return VisaBuildInputs(found=[], research=None, researched=None, hit=None)


def two_party():
    r = make_req(residence="BR", nats=("BR",), ages=(35, 40), dest="FR")
    r.travelers[1].nationalities = ["LB"]
    return r


def build(r, inputs=None, pasted=None):
    b = brief_for(r)
    if pasted is None:
        return build_kb_section(r, b, OFFICIAL, RunTrace(), kb=real_kb(), index=None, today=TODAY)
    return rebuild_visa_section(r, b, OFFICIAL, inputs or empty_inputs(), pasted, kb=real_kb(), index=None, today=TODAY)


async def test_inputs_are_kept_after_a_plan_runs(settings, monkeypatch, req, orchestrator_cls):  # noqa: F811
    job, _ = await run_job(settings, monkeypatch, req, FakeLLM(error=down()))
    assert job.visa_inputs is not None and job.visa_context is not None
    assert all(w in job.warnings for w in job.visa_inputs.warnings)
    assert job.request is None  # the finished job still drops its request; only the visa copy stays


def test_rebuild_without_paste_equals_the_original_section():
    r = two_party()
    orig, _ = build(r)
    again, _ = build(r, pasted={})
    assert [t.traveler_ref for t in again.per_traveler] == [t.traveler_ref for t in orig.per_traveler]
    assert again.summary == orig.summary
    assert [t.requirement for t in again.per_traveler] == [t.requirement for t in orig.per_traveler]


def test_rebuild_with_a_pasted_entry_changes_only_that_pair():
    r = two_party()
    orig, _ = build(r)
    section, _ = build(r, pasted={"BR>FR": pasted_entry("BR", "FR", Requirement.VISA_REQUIRED)})
    first, other = section.per_traveler[0], section.per_traveler[1]
    assert first.requirement is Requirement.VISA_REQUIRED
    assert first.fact is not None and first.fact.origin is FactOrigin.RESEARCHED and first.fact.via_paste
    assert other.requirement == orig.per_traveler[1].requirement
    assert other.fact == orig.per_traveler[1].fact


async def test_rebuild_makes_no_network_call(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("the rebuild must not search, fetch or ask the model")

    monkeypatch.setattr(hybrid, "_official_search", boom)
    monkeypatch.setattr(hybrid, "_live_research", boom)
    monkeypatch.setattr(hybrid, "research_entry_types", boom)
    monkeypatch.setattr(hybrid, "official_channel_lookup", boom)
    r = two_party()
    section, _ = build(r, pasted={"BR>FR": pasted_entry("BR", "FR", Requirement.VISA_REQUIRED)})
    assert section.per_traveler


def test_scrub_clears_inputs_and_pasted():
    r = two_party()
    store = JobStore(3600, 1000)
    job = store.create(r)
    job.visa_inputs = empty_inputs()
    job.visa_context = (r, brief_for(r))
    job.pasted = {"BR>FR": pasted_entry("BR", "FR", Requirement.VISA_REQUIRED)}
    assert store.delete(job.job_id)
    assert job.visa_inputs is None and job.visa_context is None and job.pasted == {}
