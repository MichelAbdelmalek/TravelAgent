"""Task 6: the offline eval harness (agent/eval/harness.py)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from eval.harness import NoNetwork, RuleOnlyLLM, RunRecord, ai_steps, build_settings, run_brief
from eval.schema import Brief, Expected

from .conftest import load_example

AGENT_DIR = Path(__file__).resolve().parents[1]


def beirut_to_berlin() -> dict:
    d = load_example("plan-request.json")
    d["residence"] = {"country": "LB", "status": "CITIZEN", "permit_type": None, "permit_expiry": None}
    d["origin"] = {"city": "Beirut", "airport_iata": "BEY"}
    d["destination"] = {"country": "DE", "cities": ["Berlin", "Munich"]}
    d["dates"] = {"mode": "EXACT", "start_date": "2027-06-14", "end_date": "2027-06-22"}
    d["budget"] = {"amount": 2500, "currency": "USD", "scope": "TOTAL", "covers": ["FLIGHTS", "ACCOMMODATION", "FOOD", "ACTIVITIES", "LOCAL_TRANSPORT"]}
    d["dietary"] = {"tags": ["VEGETARIAN"], "allergies": [], "notes": ""}
    d["travelers"] = [d["travelers"][0] | {"age_at_departure": 35, "prior_visas": []}]
    d["preferences"]["accommodation"] = {"min_stars": None, "max_stars": None, "types": ["HOTEL"], "rooms": 1, "must_have": []}
    d["preferences"]["flights"]["preferred_airlines"] = []
    return d


def brief() -> Brief:
    return Brief(id="t6-lb-de", title="Beirut to Berlin", request=beirut_to_berlin(), expected=Expected(basis="unconfirmed"))


async def test_run_brief_returns_result_offline():
    rec = await run_brief(brief(), llm=RuleOnlyLLM())
    assert rec.result.visa is not None
    assert rec.seconds >= 0
    assert isinstance(rec.provenance_urls, set) and rec.dropped_urls >= 0
    assert all(set(c) == {"task", "ok", "fallback_code"} for c in rec.llm_calls)
    assert any(c["ok"] is False for c in rec.llm_calls)  # the rule-only model never answers


def test_network_guard_raises():
    with NoNetwork() as guard:
        s = socket.socket()
        try:
            with pytest.raises(OSError):
                s.connect(("127.0.0.1", 9))
        finally:
            s.close()
        with pytest.raises(OSError):
            socket.getaddrinfo("example.com", 80)
    assert len(guard.attempts) == 2


def test_places_never_enabled(monkeypatch):
    monkeypatch.setenv("PLACES_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "should-be-ignored")
    s = build_settings()
    assert s.places_enabled is False
    assert s.google_places_api_key is None


async def test_run_brief_makes_no_network_call():
    with NoNetwork() as guard:
        rec = await run_brief(brief(), llm=RuleOnlyLLM())
    assert rec.result.visa is not None
    assert guard.attempts == []


def test_harness_is_offline_without_conftest_stubs():
    """A fresh interpreter (no pytest, so none of conftest's autouse stubs) runs the brief under NoNetwork."""
    code = (
        "import asyncio, json, os\n"
        "os.environ.pop('AGENT_HMAC_SECRET', None)\n"
        "from eval.harness import NoNetwork, RuleOnlyLLM, run_brief\n"
        "from eval.schema import Brief, Expected\n"
        "import tests.test_eval_harness as t\n"
        "async def main():\n"
        "    with NoNetwork() as g:\n"
        "        rec = await run_brief(t.brief(), llm=RuleOnlyLLM())\n"
        "    print(json.dumps({'visa': rec.result.visa is not None, 'attempts': len(g.attempts)}))\n"
        "asyncio.run(main())\n"
    )
    limit = float(os.environ.get("EVAL_SUBPROCESS_TIMEOUT_S", "900"))
    try:
        out = subprocess.run([sys.executable, "-c", code], cwd=AGENT_DIR, capture_output=True, text=True, timeout=limit, check=False)  # noqa: S603 - fixed argv, our own code
    except subprocess.TimeoutExpired:
        pytest.fail(f"the offline harness subprocess did not finish within the {limit:.0f} s timeout (EVAL_SUBPROCESS_TIMEOUT_S)")
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"visa": True, "attempts": 0}


def test_ai_steps_excludes_not_run_and_no_time():
    calls = [
        {"task": "A", "ok": True, "fallback_code": None},
        {"task": "B", "ok": False, "fallback_code": "NO_TIME"},
        {"task": "C", "ok": False, "fallback_code": "NOT_RUN"},
        {"task": "D", "ok": False, "fallback_code": "AI_UNAVAILABLE"},
    ]
    rec = RunRecord(result=None, provenance_urls=set(), dropped_urls=0, seconds=0.0, llm_calls=calls)  # type: ignore[arg-type]
    assert [c["task"] for c in ai_steps(rec)] == ["A", "D"]
