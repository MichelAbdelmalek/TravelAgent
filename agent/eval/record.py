"""Record real model outputs for briefs: `EVAL_RECORD=1 python -m eval.record --briefs b01 b09 --model <tag> --base-url <url>`.

Refuses to run unless EVAL_RECORD=1. Prints only brief ids and counts, never prompts or model text.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

BRIEFS = Path(__file__).resolve().parent / "briefs"


async def _record(ids: list[str], model: str, base_url: str) -> int:
    from app.llm.client import LLMClient
    from eval.harness import build_settings, run_brief
    from eval.llm_replay import RecordingLLM
    from eval.schema import load_briefs

    briefs = {b.id: b for b in load_briefs(BRIEFS)}
    settings = build_settings().model_copy(update={"llm_base_url": base_url, "llm_model_planner": model, "llm_model_specialist": model, "llm_model_synth": model, "llm_timeout_s": 600})
    status = 0
    for want in ids:
        brief = next((b for k, b in briefs.items() if k == want or k.startswith(want + "_")), None)
        if brief is None:
            print(f"{want}: unknown brief", file=sys.stderr)
            status = 2
            continue
        rec = RecordingLLM(LLMClient(settings), model=model)
        try:
            run = await run_brief(brief, llm=rec, settings_update={"llm_timeout_s": 600})
        finally:
            await rec.aclose()
        fallbacks = [{"step": c["task"], "code": c["fallback_code"]} for c in run.llm_calls if not c["ok"]]
        rec.save(brief.id, fallbacks=fallbacks)
        print(f"{brief.id}: recorded {len(rec.calls)} calls")
    return status


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("EVAL_RECORD") != "1":
        print("eval.record refuses to run: set EVAL_RECORD=1 (it calls a real model and takes minutes per brief)", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser()
    ap.add_argument("--briefs", nargs="+", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--base-url", required=True)
    a = ap.parse_args(argv)
    return asyncio.run(_record(a.briefs, a.model, a.base_url))


if __name__ == "__main__":
    raise SystemExit(main())
