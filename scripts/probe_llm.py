"""Non-thinking probe (docs/process/PLAN_AMENDMENT_FLIGHTS.md A2.11.1). Run inside the agent container:

    make probe-llm MODEL=qwen3:4b-instruct-2507-q4_K_M
    docker compose exec -T agent python - <model> [--quick] < scripts/probe_llm.py

Uses the production request shape (/v1/chat/completions, think=false, /no_think suffix, temperature 0).
Prints only pass/fail and numbers, never model output. --quick runs P1 only.

P2/P3 use the production tab prompts, JSON schemas and validators (app.orchestration.tabs) when the app package is
importable (inside the agent container). Elsewhere they fall back to the small built-in checks below.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

import httpx

BASE = os.environ.get("LLM_BASE_URL", "http://ollama:11434/v1").rstrip("/")
KEY = os.environ.get("LLM_API_KEY", "ollama")
NO_THINK = os.environ.get("LLM_NO_THINK", "true").lower() == "true"
PROMPT_TPS = float(os.environ.get("LLM_EXPECTED_PROMPT_TPS", "25"))
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
MODEL = ARGS[0] if ARGS else os.environ.get("LLM_MODEL_SYNTH", "qwen3:4b-instruct-2507-q4_K_M")
QUICK = "--quick" in sys.argv


def call(system: str, user: str, max_tokens: int, schema: dict | None = None):
    if NO_THINK:
        system += "\n/no_think"
    body: dict = {
        "model": MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    if NO_THINK:
        body["think"] = False
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "probe", "schema": schema, "strict": True}}
    t0 = time.monotonic()
    r = httpx.post(f"{BASE}/chat/completions", json=body, headers={"Authorization": f"Bearer {KEY}"}, timeout=300)
    wall = time.monotonic() - t0
    r.raise_for_status()
    d = r.json()
    ch = d["choices"][0]
    msg = ch["message"]
    reasoning = bool((msg.get("reasoning") or msg.get("reasoning_content") or "").strip())
    return (msg.get("content") or ""), ch.get("finish_reason"), d.get("usage", {}), wall, reasoning


def clean(content: str, reasoning: bool) -> bool:
    return not reasoning and "think>" not in content.lower()


def p1() -> bool:
    ok_all = True
    for _ in range(3):
        c, fin, u, _, rs = call("Reply with JSON only.", 'Return exactly {"ok": true}', 64)
        s = c.strip()
        try:
            good = s.startswith("{") and json.loads(s) == {"ok": True}
        except json.JSONDecodeError:
            good = False
        ok_all &= bool(good and fin == "stop" and u.get("completion_tokens", 99) <= 16 and clean(c, rs))
    return ok_all


ITIN_SCHEMA = {
    "type": "object",
    "properties": {"days": {"type": "array", "items": {"type": "object", "properties": {
        "day": {"type": "integer"}, "title": {"type": "string"}, "ideas": {"type": "array", "items": {"type": "string"}}},
        "required": ["day", "title", "ideas"]}}},
    "required": ["days"],
}


def valid_itin(content: str) -> bool:
    try:
        d = json.loads(content.strip())
        days = d["days"]
        return len(days) == 7 and all(isinstance(x["title"], str) and x["title"] and 1 <= len(x["ideas"]) <= 4 for x in days)
    except (ValueError, KeyError, TypeError):
        return False


ITIN_USER = ("Plan a 7-day trip to Lisbon, Portugal for 2 adults, mid-range budget, vegetarian. "
             'Return {"days":[{"day":1,"title":"...","ideas":["generic idea", "..."]}]} with exactly 7 days, 2-3 short generic ideas per day, no named venues.')


def _real():
    """Production prompts, schemas and validators on 3 tab fixtures (7-night Paris trip) plus SYNTH, or None."""
    try:
        import datetime as dt

        from app.config import Settings
        from app.models.request import PlanRequest
        from app.orchestration import fallbacks, tabs
        from app.orchestration.synthesizer import build_overview_prompt, parse_overview_json, synth_payload_compact
        from app.services.link_policy import load_official_domains
    except Exception:  # noqa: BLE001 - app package not importable here: use the built-in checks
        return None
    start = dt.date.today() + dt.timedelta(days=60)
    req = PlanRequest.model_validate(
        {
            "residence": {"country": "AE", "status": "CITIZEN"},
            "origin": {"city": "Dubai", "airport_iata": "DXB"},
            "destination": {"country": "FR", "cities": ["Paris"]},
            "dates": {"mode": "EXACT", "start_date": start.isoformat(), "end_date": (start + dt.timedelta(days=7)).isoformat()},
            "travelers": [
                {"ref": "t1", "age_at_departure": 35, "age_group": "ADULT", "nationalities": ["LB"], "passport_expiry": (start + dt.timedelta(days=900)).isoformat()},
                {"ref": "t2", "age_at_departure": 8, "age_group": "CHILD", "nationalities": ["LB"], "passport_expiry": (start + dt.timedelta(days=900)).isoformat()},
            ],
            "budget": {"amount": 5000, "currency": "USD"},
            "dietary": {"tags": ["VEGETARIAN"]},
            "preferences": {"pace": "BALANCED", "travel_styles": ["CULTURE", "FOOD"]},
        }
    )
    settings = Settings()  # type: ignore[call-arg]  # env only (AGENT_HMAC_SECRET is set in the agent container)
    official = load_official_domains()
    brief = fallbacks.deterministic_brief(req, official)
    plans = {
        tabs.STEP_ITINERARY: tabs.itinerary_plan(req, brief, settings),
        tabs.STEP_DINING: tabs.dining_plan(req, brief, settings),
        tabs.STEP_HOTELS: tabs.hotels_plan(req, brief, settings),
    }
    bases = {
        tabs.STEP_ITINERARY: fallbacks.itinerary_fallback(req, brief, official),
        tabs.STEP_DINING: fallbacks.dining_fallback(req, brief, official),
        tabs.STEP_HOTELS: fallbacks.hotels_fallback(req, brief, official),
    }
    validators = {
        tabs.STEP_ITINERARY: tabs.validate_itinerary,
        tabs.STEP_DINING: tabs.validate_dining,
        tabs.STEP_HOTELS: tabs.validate_hotels,
    }
    fixtures = []
    for step, plan in plans.items():
        system, user = tabs.build_prompt(step, plan)
        schema = tabs.schema_for(step, bool(getattr(plan, "named", False)))
        fixtures.append((step, system, user, plan.max_tokens, schema, lambda text, st=step, pl=plan: validators[st](text, pl, official, bases[st]).ok))
    payload = synth_payload_compact(
        req, brief, visa=None, flights=None, hotels=None, itinerary=None, dining=None, budget=None, warnings=[],
        max_tokens=settings.synth_max_prompt_tokens,
    )
    system, user, facts = build_overview_prompt(req, payload)
    fixtures.append(("SYNTH", system, user, settings.synth_max_tokens, tabs.synth_schema(), lambda text: parse_overview_json(text, facts) is not None))
    return fixtures


def p2() -> tuple[bool, float]:
    real = _real()
    if real:
        _, system, user, max_tokens, schema, valid = real[0]  # ITINERARY, 7 nights
        c, fin, u, wall, rs = call(system, user, max_tokens, schema)
        valid_ok = valid(c)
    else:
        max_tokens = 900
        c, fin, u, wall, rs = call("You write concise travel itineraries. Reply with JSON only.", ITIN_USER, max_tokens, ITIN_SCHEMA)
        valid_ok = valid_itin(c)
    ct, pt = u.get("completion_tokens", 0), u.get("prompt_tokens", 0)
    tps = ct / max(0.1, wall - pt / PROMPT_TPS)
    ok = fin == "stop" and ct <= 0.9 * max_tokens and valid_ok and wall <= 150 and clean(c, rs)
    return ok, tps


def p3() -> int:
    real = _real()
    if real:  # 10 runs over the 3 tab fixtures plus SYNTH, validated by the production validators
        ok = 0
        for i in range(10):
            _, system, user, max_tokens, schema, valid = real[i % len(real)]
            c, fin, _, _, rs = call(system, user, max_tokens, schema)
            ok += int(fin == "stop" and clean(c, rs) and valid(c))
        return ok
    ok = 0
    cities = ["Paris", "Tokyo", "Lima", "Cairo", "Oslo", "Rome", "Hanoi", "Cape Town", "Vienna", "Quito"]
    schema = {"type": "object", "properties": {"title": {"type": "string"}, "summary": {"type": "string"}}, "required": ["title", "summary"]}
    for city in cities:
        c, fin, _, _, rs = call("Reply with JSON only.", f'Write {{"title":..., "summary":...}} for a short trip to {city}; summary under 25 words.', 120, schema)
        try:
            d = json.loads(c.strip())
            ok += int(fin == "stop" and clean(c, rs) and bool(d["title"]) and bool(d["summary"]) and len(re.findall(r"\w+", d["summary"])) <= 40)
        except (ValueError, KeyError, TypeError):
            pass
    return ok


def main() -> int:
    try:
        r1 = p1()
        print(f"P1 {'PASS' if r1 else 'FAIL'}")
        if QUICK:
            return 0 if r1 else 1
        r2, tps = p2()
        print(f"P2 {'PASS' if r2 else 'FAIL'} gen_tps={tps:.1f}")
        n = p3()
        r3 = n >= 9
        print(f"P3 {'PASS' if r3 else 'FAIL'} {n}/10")
        return 0 if (r1 and r2 and r3) else 1
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        print(f"ERROR {type(exc).__name__}")
        return 2


sys.exit(main())
