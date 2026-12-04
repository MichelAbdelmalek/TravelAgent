"""A13.P1.5: the two cycle-6 review briefs (variant A Cairo to Amsterdam, variant B Beirut to Berlin and Munich) run on
the classic orchestrator and then on the graph orchestrator with identical fixtures, and must agree on five points:

  1. the normalised PlanResult JSON (job_id and generated_at dropped, wall-clock timestamps masked)
  2. the ordered (code, message) warning list
  3. the ordered ai_fallback / veg_web / veg_osm / seasonal / model_unreliable / llm_step_skipped log lines
  4. the LLM call sequence (model, max_tokens, sha256 of system + user, schema name)
  5. the order of the _publish_tab calls

A difference is a bug in the graph, never a reason to change a fixture."""

from __future__ import annotations

import hashlib
import logging
from typing import Any

from app.orchestration import enrich as enrich_mod
from app.orchestration import hybrid
from app.orchestration import orchestrator as orch_mod
from app.services.cache import ResultCache

from .conftest import ORCHESTRATOR_UNDER_TEST
from .test_graph_parity import _LogCapture, mask_timestamps
from .test_plan_snapshot_cycle4 import (  # noqa: F401  (fixtures)
    Router4,
    flights_a,
    osm4,
    request_b1,
    request_b2_interests,
    run4,
)
from .test_plan_snapshot_cycle5 import NOMINATIM_A5
from .test_plan_snapshot_cycle6 import LLM6, NOMINATIM_B6, flights_b6, searx_6  # noqa: F401  (fixture)
from .visa_v8_helpers import kb_without


class RecordingLLM6(LLM6):
    """LLM6 that also records (model, max_tokens, sha256(system + user), schema name) of every call."""

    sequence: list[tuple]

    def __init__(self, variant: str) -> None:
        super().__init__(variant)
        self.sequence = []

    async def chat(self, model, messages, tools=None, response_format=None, temperature=None, max_tokens=None, tool_choice=None):
        blob = messages[0]["content"] + "\n" + messages[-1]["content"]
        fmt = None
        if response_format:
            fmt = (response_format.get("json_schema") or {}).get("name") or response_format.get("type")
        self.sequence.append((model, max_tokens, hashlib.sha256(blob.encode()).hexdigest(), fmt))
        return await super().chat(model, messages, tools, response_format, temperature, max_tokens, tool_choice)


async def run_both(settings, osm, monkeypatch, req_fn, router_fn, variant: str, *, after_kb: bool) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in ("classic", "graph"):
        monkeypatch.setitem(ORCHESTRATOR_UNDER_TEST, "name", name)
        monkeypatch.setattr(enrich_mod, "_PLACE_CACHE", ResultCache({}))  # nothing carried over from the first run
        if after_kb:
            monkeypatch.setattr(hybrid, "get_kb", lambda: kb_without("centre.eg.nl", "req.eg.schengen"))
        published: list[tuple] = []
        original = orch_mod.Orchestrator._publish_tab

        def record(self, job, section, model, urls, warning, _o=original, _p=published):
            _p.append((section.value, warning.code))
            _o(self, job, section, model, urls, warning)

        monkeypatch.setattr(orch_mod.Orchestrator, "_publish_tab", record)
        cap = _LogCapture()
        app_logger = logging.getLogger("app")
        old = app_logger.level
        app_logger.setLevel(logging.INFO)
        app_logger.addHandler(cap)
        try:
            r, llm, _cache = await run4(settings, osm, req_fn(), router_fn(), variant, searx=searx_6, llm_cls=RecordingLLM6)
        finally:
            app_logger.removeHandler(cap)
            app_logger.setLevel(old)
            monkeypatch.setattr(orch_mod.Orchestrator, "_publish_tab", original)
        norm = r.model_dump(mode="json")
        norm.pop("job_id", None)
        norm.pop("generated_at", None)
        out[name] = {
            "result": mask_timestamps(norm),
            "warnings": [(w.code, w.message) for w in r.overview.warnings],
            "logs": list(cap.rows),
            "llm": list(llm.sequence),
            "published": published,
        }
    return out


def assert_same(got: dict[str, dict[str, Any]], *, need_published: bool = True) -> None:
    c, g = got["classic"], got["graph"]
    assert c["llm"], "the scenario must have called the LLM"
    assert (c["published"] or not need_published) and c["logs"], "the scenario must have published tabs and logged fallback/research lines"
    assert g["result"] == c["result"], "1. normalised PlanResult"
    assert g["warnings"] == c["warnings"], "2. ordered warnings"
    assert g["logs"] == c["logs"], "3. ordered ai_fallback / veg / seasonal / model_unreliable / llm_step_skipped lines"
    assert g["llm"] == c["llm"], "4. LLM call sequence"
    assert g["published"] == c["published"], "5. _publish_tab order"


async def test_cycle6_variant_a_eg_to_nl_is_identical_on_both_orchestrators(settings, osm4, flights_a, monkeypatch):  # noqa: F811
    got = await run_both(settings, osm4, monkeypatch, request_b1, lambda: Router4(NOMINATIM_A5), "A", after_kb=True)
    assert_same(got)
    assert any(row[0].startswith("ai_fallback step=ITINERARY") for row in got["classic"]["logs"])


async def test_cycle6_variant_b_lb_to_de_is_identical_on_both_orchestrators(settings, osm4, flights_b6, monkeypatch):  # noqa: F811
    got = await run_both(settings, osm4, monkeypatch, request_b2_interests, lambda: Router4(NOMINATIM_B6), "B", after_kb=False)
    assert_same(got)
    assert any(row[0].startswith("ai_fallback step=SYNTH") for row in got["classic"]["logs"])


async def test_cycle8_arranged_stay_is_identical_on_both_orchestrators(settings, osm4, flights_a, monkeypatch):  # noqa: F811
    from .crete_c8 import crete_request

    got = await run_both(settings, osm4, monkeypatch, lambda: crete_request(extra_prefs={"arranged": True}),
                         lambda: Router4(NOMINATIM_A5), "A", after_kb=False)
    assert_same(got, need_published=False)  # no AI tab validates on the Crete fixtures (the scripted model writes Amsterdam)
    assert got["classic"]["result"]["hotels"]["city_stays"][0]["recommendations"] == []


async def test_cycle8_skip_dates_are_identical_on_both_orchestrators(settings, osm4, flights_a, monkeypatch):  # noqa: F811
    from .crete_c8 import crete_request

    got = await run_both(settings, osm4, monkeypatch,
                         lambda: crete_request(dates_extra={"skip_dates": ["2027-10-21", "2027-10-24", "2027-10-29"]}),
                         lambda: Router4(NOMINATIM_A5), "A", after_kb=False)
    assert_same(got, need_published=False)
    days = got["classic"]["result"]["itinerary"]["days"]
    assert [d["day_number"] for d in days if d["items"][0]["title"] == "Already planned by you"] == [2, 5, 10]
