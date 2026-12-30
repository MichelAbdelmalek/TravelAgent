"""Offline eval runner: `python -m eval.run --out docs/EVAL_RESULTS.md --commit <sha> --date <iso> --model <tag> [--ci] [--live]`."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from eval.ai_metrics import score_ai_text
from eval.harness import NoNetwork, RuleOnlyLLM, run_brief
from eval.llm_replay import load_fallbacks, load_recording, run_replayed
from eval.metrics import (
    Score,
    merge,
    score_budget,
    score_honesty,
    score_labels,
    score_provenance,
    score_visa,
)
from eval.report import METRICS, fmt, render_markdown
from eval.schema import Brief, load_briefs, load_thresholds

HERE = Path(__file__).resolve().parent


async def _run_all(briefs: list[Brief], use_recordings: bool) -> dict[str, Any]:
    scores: dict[str, Any] = {k: {} for k, _ in METRICS}
    scores.update(ai_text={}, dropped_urls=0, latency_seconds=None, latency_plans=0)
    for brief in briefs:
        recording = load_recording(brief.id) if use_recordings else None
        if recording is not None:
            rec = await run_replayed(brief, recording, load_fallbacks(brief.id))
            scores["ai_text"] = merge(scores["ai_text"], score_ai_text(rec))
            scores["latency_seconds"] = (scores["latency_seconds"] or 0.0) + sum(float(c["seconds"]) for c in recording)
            scores["latency_plans"] += 1
        else:
            rec = await run_brief(brief, llm=RuleOnlyLLM())
        v = score_visa(brief, rec)
        for key, part in (("visa_entry_rule", v["entry_rule"]), ("visa_deadline", v["deadline"]), ("visa_documents", v["documents"]),
                          ("labels", score_labels(brief, rec)), ("honesty", score_honesty(brief, rec)), ("budget", score_budget(brief, rec))):
            scores[key] = merge(scores[key], part)
        prov, dropped = score_provenance(brief, rec)
        scores["provenance"] = merge(scores["provenance"], prov)
        scores["dropped_urls"] += dropped
    return scores


def check_thresholds(scores: dict[str, Any], thresholds: dict[str, float]) -> tuple[list[str], bool]:
    """Pooled (confirmed + unconfirmed) per metric against its threshold. Returns table lines and ok."""
    unknown = sorted(set(thresholds) - {k for k, _ in METRICS})
    if unknown:
        raise ValueError(f"unknown threshold keys: {', '.join(unknown)}")
    lines, ok = [], True
    for key, _ in METRICS:
        pooled = sum(scores[key].values(), Score())
        want = thresholds.get(key, 0.0)
        good = (pooled.pct is not None and pooled.pct >= want) if want > 0 else (pooled.pct is None or pooled.pct >= want)
        ok = ok and good
        lines.append(f"{'ok  ' if good else 'FAIL'} {key:18} {fmt(pooled):22} min {want:.2f}")
    return lines, ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval.run")
    ap.add_argument("--out")
    ap.add_argument("--commit", default="unknown")
    ap.add_argument("--date", default="unknown")
    ap.add_argument("--model", default="unknown")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--briefs-dir", default=str(HERE / "briefs"))
    ap.add_argument("--thresholds", default=str(HERE / "thresholds.yaml"))
    a = ap.parse_args(argv)
    if a.live:
        if os.environ.get("EVAL_LIVE") != "1":
            print("live mode refused: set EVAL_LIVE=1 to ask for it", file=sys.stderr)
        else:
            print("live mode is not wired in this version", file=sys.stderr)
        return 2
    briefs = load_briefs(Path(a.briefs_dir))
    with NoNetwork():
        scores = asyncio.run(_run_all(briefs, use_recordings=not a.ci))
    meta = {"date": a.date, "model": a.model, "commit": a.commit, "briefs": len(briefs)}
    if a.ci:
        lines, ok = check_thresholds(scores, load_thresholds(Path(a.thresholds)))
        print("\n".join(lines))
        if a.out:
            Path(a.out).write_text(render_markdown(scores, meta), encoding="utf-8")
        return 0 if ok else 1
    text = render_markdown(scores, meta)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
