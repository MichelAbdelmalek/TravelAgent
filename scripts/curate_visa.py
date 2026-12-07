"""Maintainer lane for human-pasted official sources (visa). Dev tool, run inside the agent image:

    make curate-visa ARGS="--url <official page> --residence LB --destination NL" < page.txt

Reads the text of an official page that a person copied (stdin or --file), runs the same deterministic extractor the
traveller paste uses, and PRINTS a draft `centres` row. It never writes a data file, never fetches anything and never
sets the reviewer role: the maintainer reads the page, sets `checked_by` and `confidence`, regenerates CHECKSUMS and
commits. Exit 0 on a draft, 2 on a rejection or a failed data rule.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import yaml

from app.services.paste_extract import PastedFacts, PasteRejected, compare_with_reviewed, extract_pasted
from app.services.visa_kb import KbEntry, VisaKbError, _entry, get_kb, kb_rule_problems

MAX_FILE_BYTES = 200_000


def _row(facts: PastedFacts, res: str, dst: str, url: str, today: date) -> dict[str, object]:
    kb = get_kb()
    existing = kb.centre(res, dst) if kb is not None else None
    row: dict[str, object] = {
        "id": f"centre.{res.lower()}.{dst.lower()}",
        "residence": res.upper(),
        "destination": dst.upper(),
        "channel": facts.channel,
    }
    if existing is not None and existing.data.get("provider_urls"):
        row["provider_urls"] = list(existing.data["provider_urls"])  # our own reviewed data, never pasted text
    row["note"] = facts.quote
    row["quote"] = facts.quote
    row["checked_by"] = "agent_curation"  # a printed draft never reads as person-confirmed; the maintainer replaces it
    row["sources"] = [{"url": url, "ref": f"Pasted by a person, {today.isoformat()}"}]
    row["last_checked"] = today
    row["confidence"] = "LOW"
    row["status_default"] = "REQUIRED"
    return row


def main(argv: list[str], stdin: str | None = None) -> int:
    ap = argparse.ArgumentParser(prog="curate-visa", description=__doc__)
    ap.add_argument("--url", required=True)
    ap.add_argument("--residence", required=True)
    ap.add_argument("--destination", required=True)
    ap.add_argument("--file")
    a = ap.parse_args(argv)
    if a.file:
        p = Path(a.file)
        if p.stat().st_size > MAX_FILE_BYTES:
            print("REJECTED: the file is too large.")
            return 2
        text = p.read_text(encoding="utf-8", errors="replace")
    else:
        text = stdin if stdin is not None else sys.stdin.read(MAX_FILE_BYTES)
    res, dst, today = a.residence.upper(), a.destination.upper(), date.today()
    r = extract_pasted(text, a.url, res, dst, today=today)
    if isinstance(r, PasteRejected):
        print(f"REJECTED: {r.reason}")
        return 2
    row = _row(r, res, dst, a.url.strip(), today)
    try:
        entry: KbEntry = _entry("visa_centres.yaml", "centres", row, set())
    except VisaKbError as exc:
        print(f"RULE FAILURE: {exc}")
        return 2
    fails, _warns = kb_rule_problems([entry])
    if fails:
        print("RULE FAILURE: " + "; ".join(fails))
        return 2
    print(f"# DRAFT for {res} -> {dst}. Reviewed data comparison: {compare_with_reviewed(r, res, dst, get_kb())}.")
    if r.reason:
        print(f"# NOTE: {r.reason}")
    print("# Read the official page yourself, then set the reviewer role and confidence by hand and regenerate CHECKSUMS.")
    print("# Requirement rows (who needs a visa) are not produced here: a person still reads them from the regulation.")
    print(yaml.safe_dump([row], sort_keys=False, allow_unicode=True, width=120).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
