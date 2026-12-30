#!/usr/bin/env python3
"""Per-task model benchmark (docs/process/PLAN_AMENDMENT_LANGGRAPH.md A3.5 / T40).

    make bench-tasks MODELS="qwen3:4b-instruct-2507-q4_K_M other:tag" TASKS="ITINERARY DINING HOTELS SYNTH FLIGHTS_SUMMARY VISA_EXPLAIN LEAN_TEXT"

Runs inside a one-off agent container against the internal Ollama and uses ONLY models that are already present there.
It never pulls: if a requested model is missing it exits with code 2 and names the tag. Pulling is a separate, deliberate
step (add the tag to LLM_APPROVED_MODELS, then `make pull-models`, after `make probe-llm MODEL=<tag>` passes).

Inputs are synthetic (5 trip shapes built from contracts/examples/plan-request.json), no real user data. Every cell runs
through the production path: the Enricher step with its prompt, JSON schema, `AgentRuntime.complete_text` and the
production validators (validate_itinerary / validate_dining / validate_hotels, parse_overview_json,
validate_flights_summary). Temperature 0 and 0.2, `--repeats` repeats per shape.

Output is a Markdown table on stdout: per (model, task) the validity rate, the distribution of reject reasons, completion
tokens, wall time, tokens/s and finish_reason. No prompt or output text is printed unless --show-samples N is given
(local use only, for the manual 5-point rubric: usefulness, diet compliance, no invented prices).

The swap time is measured by alternating the first two models with a tiny prompt and timing the first call after a
switch against a warm call of the same model; the result is the value to put into LLM_MODEL_SWAP_S.

Decision rule (A3.5): a second model for a task is worth it only if it passes P1-P3, improves validity on that task by
>= 15 points absolute (or the rubric by >= 1.0 of 5), the end-to-end p95 with the swap is <= 600 s, and the extra ~2.5 GB
of disk is acceptable. If the single model meets the targets, keep one model.
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import datetime as dt
import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

# MENU_READ, REVIEW_SUMMARY and ENTRY_EXTRACT are routing tasks too, but they read fetched page text, which cannot be
# synthesised faithfully offline: they are not benchmarkable here (and are not offered as choices).
TASKS_ALL = ["ITINERARY", "DINING", "HOTELS", "SYNTH", "FLIGHTS_SUMMARY", "VISA_EXPLAIN", "LEAN_TEXT"]
DEFAULT_MODEL = "qwen3:4b-instruct-2507-q4_K_M"

# (name, country, cities, nights, diet tags, pace)
SHAPES: list[tuple[str, str, list[str], int, list[str], str]] = [
    ("paris_4n_vegetarian_relaxed", "FR", ["Paris"], 4, ["VEGETARIAN"], "RELAXED"),
    ("paris_nice_10n_halal_gf_balanced", "FR", ["Paris", "Nice"], 10, ["HALAL", "GLUTEN_FREE"], "BALANCED"),
    ("rome_florence_venice_7n_gf_balanced", "IT", ["Rome", "Florence", "Venice"], 7, ["GLUTEN_FREE"], "BALANCED"),
    ("madrid_14n_vegan_packed", "ES", ["Madrid"], 14, ["VEGAN"], "PACKED"),
    ("lisbon_porto_5n_no_diet_relaxed", "PT", ["Lisbon", "Porto"], 5, [], "RELAXED"),
]


@dataclass
class Call:
    model: str
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    seconds: float
    text: str = field(repr=False, default="")


class RecordingClient:
    """Wraps an LLMClient: records finish_reason, usage, wall time and text per call. Nothing is logged or printed."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[Call] = []

    async def chat(self, model, messages, **kw):
        started = time.monotonic()
        res = await self.inner.chat(model, messages, **kw)
        self.calls.append(
            Call(model, res.finish_reason, res.usage.input_tokens, res.usage.output_tokens, time.monotonic() - started, res.content)
        )
        return res

    async def list_models(self) -> set[str]:
        return await self.inner.list_models()

    async def aclose(self) -> None:
        await self.inner.aclose()


@dataclass
class Run:
    valid: bool
    reason: str
    completion_tokens: int
    seconds: float
    finish_reasons: list[str]
    samples: list[str]


@dataclass
class Cell:
    runs: list[Run] = field(default_factory=list)


# ------------------------------------------------------------------ fixtures


def contracts_dir() -> Path:
    env = os.environ.get("BENCH_CONTRACTS")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1] / "contracts" / "examples"


def build_request(shape: tuple[str, str, list[str], int, list[str], str]):
    from app.models.request import PlanRequest

    _name, country, cities, nights, tags, pace = shape
    d = json.loads((contracts_dir() / "plan-request.json").read_text(encoding="utf-8"))
    start = dt.date.today() + dt.timedelta(days=120)
    d["dates"] = {"mode": "EXACT", "start_date": start.isoformat(), "end_date": (start + dt.timedelta(days=nights)).isoformat()}
    d["destination"] = {"country": country, "cities": cities}
    d["dietary"] = {"tags": tags, "allergies": [], "notes": ""}
    d["preferences"]["pace"] = pace
    d["preferences"]["interests"] = []
    d["preferences"]["notes"] = ""
    return PlanRequest.model_validate(d)


def default_settings(model: str, task: str, temperature: float):
    """Settings that force every call of `task` onto `model` (task map + role variables), one step only."""
    from app.config import Settings

    return Settings(  # type: ignore[call-arg]
        llm_task_models=json.dumps({task: [model]}),
        llm_approved_models=model,
        llm_model_planner=model,
        llm_model_specialist=model,
        llm_model_synth=model,
        llm_enrich_steps=task,
        llm_temperature=temperature,
        link_check_enabled=False,
    )


def default_client(settings):
    from app.llm.client import LLMClient

    return LLMClient(settings)


# ------------------------------------------------------------------ inputs for the visa and lean-plan steps (offline)


async def _visa_section(req: Any, brief: Any, official: Any, settings: Any) -> Any:
    """The checklist the visa step explains: the bundled knowledge base only (no network), the same builder production uses."""
    import datetime as dt

    from app.agents.trace import RunTrace
    from app.orchestration import hybrid

    section, _ = hybrid.build_kb_section(
        req, brief, official, RunTrace(), kb=hybrid.get_kb(), index=None, settings=settings, today=dt.date.today()
    )
    return section


async def _lean_budget(req: Any, brief: Any, settings: Any, sections: dict[Any, Any]) -> Any:
    """A budget far below the cost of the trip, so the calculator attaches a lean plan; identity FX, no network."""
    from app.models.common import Section
    from app.models.sections import FxRate
    from app.services.budget import BudgetCalculator
    from app.services.lean_plan import LeanParams

    class _IdentityFx:
        async def rate(self, f: str, t: str) -> Any:
            return FxRate(**{"from": f}, to=t, rate=1.0, as_of=None, source="bench")

    tight = req.model_copy(update={"budget": req.budget.model_copy(update={"amount": Decimal(200), "currency": "USD"})})
    calc = BudgetCalculator(_IdentityFx(), lean=LeanParams.from_settings(settings))  # type: ignore[arg-type]
    return await calc.compute(tight, brief, itinerary=sections.get(Section.ITINERARY))


# ------------------------------------------------------------------ one run through the production step


async def run_one(settings_factory, client_factory, model: str, task: str, shape, temperature: float) -> Run:
    from app.agents.base import AgentContext
    from app.agents.runtime import AgentRuntime
    from app.llm.routing import ModelRouter
    from app.models.common import Section
    from app.models.sections import FlightSection
    from app.orchestration import fallbacks
    from app.orchestration.deadline import DeadlineScheduler
    from app.orchestration.enrich import Enricher, Overview
    from app.services.link_policy import load_official_domains
    from app.services.usage import UsageTracker

    settings = settings_factory(model, task, temperature)
    official = load_official_domains()
    rec = RecordingClient(client_factory(settings))
    try:
        runtime = AgentRuntime(rec, settings, UsageTracker(10**9))  # type: ignore[arg-type]
        ctx = AgentContext(settings=settings, runtime=runtime, web=None, official=official, router=ModelRouter(settings))  # type: ignore[arg-type]
        sched = DeadlineScheduler(settings, deadline=time.monotonic() + 86_400, reserve_s=0.0)  # the bench measures; no deadline
        req = build_request(shape)
        brief = fallbacks.deterministic_brief(req, official)
        sections: dict[Any, Any] = {
            Section.ITINERARY: fallbacks.itinerary_fallback(req, brief, official),
            Section.DINING: fallbacks.dining_fallback(req, brief, official),
            Section.HOTELS: fallbacks.hotels_fallback(req, brief, official),
            Section.FLIGHTS: FlightSection(picks_summary="Rule based text."),
        }
        budget = None
        if task == "VISA_EXPLAIN":
            sections[Section.VISA] = await _visa_section(req, brief, official, settings)
        elif task == "LEAN_TEXT":
            budget = await _lean_budget(req, brief, settings, sections)
        res = await Enricher(ctx, sched).run(
            req, brief, sections, budget, Overview("T", "S", []), [], mode_allows_llm=True, usd_per_unit=None
        )
    finally:
        await rec.aclose()
    if task in ("ITINERARY", "DINING", "HOTELS"):
        valid = task in res.ai_tabs
    elif task == "SYNTH":
        valid = res.ai_overview
    elif task == "VISA_EXPLAIN":
        valid = res.ai_visa_explain
    elif task == "LEAN_TEXT":
        valid = res.ai_lean_text
    else:
        valid = res.ai_flights_summary
    if valid:
        reason = "OK"
    elif res.llm_unreachable:
        reason = "UNREACHABLE"
    else:
        reason = res.tab_reasons.get(task) or ("SKIPPED" if task in res.steps_skipped else "INVALID")
    return Run(
        valid=valid,
        reason=reason,
        completion_tokens=sum(c.output_tokens for c in rec.calls),
        seconds=sum(c.seconds for c in rec.calls),
        finish_reasons=[c.finish_reason or "none" for c in rec.calls],
        samples=[c.text for c in rec.calls],
    )


# ------------------------------------------------------------------ swap time


async def measure_swap(client, models: list[str], trials: int) -> float | None:
    """Median of (first call after switching to B) - (warm call of B). None when fewer than two models are present."""
    if len(models) < 2:
        return None
    a, b = models[0], models[1]
    msgs = [{"role": "system", "content": "Answer with one word."}, {"role": "user", "content": "Say ok."}]

    async def timed(model: str) -> float:
        started = time.monotonic()
        await client.chat(model, msgs, max_tokens=4, temperature=0)
        return time.monotonic() - started

    deltas: list[float] = []
    for _ in range(max(1, trials)):
        await timed(a)  # A loaded and warm
        cold_b = await timed(b)  # first call after the switch (unload A, load B)
        warm_b = await timed(b)
        deltas.append(max(0.0, cold_b - warm_b))
        await timed(a)  # switch back
    return statistics.median(deltas)


# ------------------------------------------------------------------ report


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "n/a"


def _dist(items: list[str], top: int = 4) -> str:
    c = collections.Counter(items)
    return ", ".join(f"{k}:{v}" for k, v in c.most_common(top)) or "-"


def render_table(results: dict[tuple[str, str], Cell]) -> str:
    lines = [
        "| model | task | runs | valid | reject reasons | completion tokens (avg) | wall s (p50) | tok/s (p50) | finish_reason |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for (model, task), cell in sorted(results.items()):
        runs = cell.runs
        if not runs:
            continue
        ok = sum(r.valid for r in runs)
        toks = [r.completion_tokens for r in runs]
        secs = [r.seconds for r in runs]
        tps = [r.completion_tokens / r.seconds for r in runs if r.seconds > 0 and r.completion_tokens > 0]
        lines.append(
            f"| {model} | {task} | {len(runs)} | {_pct(ok, len(runs))} | {_dist([r.reason for r in runs if not r.valid])} "
            f"| {statistics.mean(toks):.0f} | {statistics.median(secs):.1f} | {statistics.median(tps) if tps else 0:.1f} "
            f"| {_dist([f for r in runs for f in r.finish_reasons])} |"
        )
    return "\n".join(lines)


def render_deltas(results: dict[tuple[str, str], Cell], models: list[str], tasks: list[str]) -> str:
    if len(models) < 2:
        return ""
    base = models[0]
    out = [f"\nValidity delta against {base} (decision rule: at least +15 points absolute):"]
    for task in tasks:
        b = results.get((base, task))
        if not b or not b.runs:
            continue
        bv = 100 * sum(r.valid for r in b.runs) / len(b.runs)
        for m in models[1:]:
            c = results.get((m, task))
            if c and c.runs:
                cv = 100 * sum(r.valid for r in c.runs) / len(c.runs)
                out.append(f"- {task}: {m} {cv - bv:+.0f} points")
    return "\n".join(out)


def render_samples(results: dict[tuple[str, str], Cell], n: int) -> str:
    out = ["\n## Samples (local use only: do not paste into tickets or logs)"]
    for (model, task), cell in sorted(results.items()):
        out.append(f"\n### {model} / {task}")
        shown = 0
        for r in cell.runs:
            for text in r.samples:
                if shown >= n:
                    break
                out.append(f"\n[{'valid' if r.valid else r.reason}]\n{text}")
                shown += 1
    return "\n".join(out)


# ------------------------------------------------------------------ main


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Per-task model benchmark (uses installed models only, never pulls)")
    p.add_argument("--models", nargs="+", default=[os.environ.get("LLM_MODEL_SYNTH", DEFAULT_MODEL)])
    p.add_argument("--tasks", nargs="+", default=TASKS_ALL, choices=TASKS_ALL)
    p.add_argument("--repeats", type=int, default=4)
    p.add_argument("--temps", nargs="+", type=float, default=[0.0, 0.2])
    p.add_argument("--shapes", type=int, default=len(SHAPES), help="how many of the 5 trip shapes (first N)")
    p.add_argument("--swap-trials", type=int, default=3)
    p.add_argument("--show-samples", type=int, default=0, metavar="N", help="print N raw outputs per cell (local only)")
    return p.parse_args(argv)


def _present(tag: str, available: set[str]) -> bool:
    variants = {tag, tag + ":latest"} if ":" not in tag else {tag, tag.removesuffix(":latest")}
    return bool(variants & available)


async def main(argv: list[str] | None = None, *, settings_factory=default_settings, client_factory=default_client, out=sys.stdout) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    models = list(dict.fromkeys(args.models))
    probe_settings = settings_factory(models[0], args.tasks[0], 0.0)
    client = RecordingClient(client_factory(probe_settings))
    try:
        available = await client.list_models()
        for m in models:
            if not _present(m, available):
                print(
                    f"Refusing to pull: model '{m}' is not present in the local Ollama. Nothing was downloaded. "
                    f"Pull it deliberately first (add it to LLM_APPROVED_MODELS, then `make pull-models`, after "
                    f"`make probe-llm MODEL={m}` passes).",
                    file=sys.stderr,
                )
                return 2
        results: dict[tuple[str, str], Cell] = {}
        shapes = SHAPES[: max(1, min(args.shapes, len(SHAPES)))]
        for model in models:
            for task in args.tasks:
                cell = results.setdefault((model, task), Cell())
                for shape in shapes:
                    for temperature in args.temps:
                        for _ in range(max(1, args.repeats)):
                            cell.runs.append(await run_one(settings_factory, client_factory, model, task, shape, temperature))
        swap = await measure_swap(client, models, args.swap_trials)
    finally:
        await client.aclose()
    print(f"# Per-task benchmark ({len(models)} model(s), {len(args.tasks)} task(s), {len(shapes)} shapes, "
          f"repeats {args.repeats}, temperatures {args.temps})\n", file=out)
    print(render_table(results), file=out)
    print(render_deltas(results, models, args.tasks), file=out)
    if swap is None:
        print("\nSwap time: not measured (needs at least two installed models).", file=out)
    else:
        print(f"\nMeasured model swap time: {swap:.1f} s (median of {args.swap_trials}); set LLM_MODEL_SWAP_S={swap:.0f}.", file=out)
    if args.show_samples > 0:
        print(render_samples(results, args.show_samples), file=out)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
