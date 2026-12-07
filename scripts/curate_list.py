"""Maintainer lane for official country lists (entry requirement for any citizenship). Dev tool, run in the agent image:

    make curate-list CURATE_ARGS="--url <official page> --destination SCHENGEN --requirement VISA_REQUIRED --label 'Annex I'" < list.txt

Reads the text of an official list that a person copied (stdin or --file), maps the names to ISO2 codes and PRINTS a draft
`requirements` row with a `nationalities` list. It never writes a data file, never fetches anything and never sets the
person reviewer role: the maintainer reads the list, replaces the printed role and confidence, regenerates CHECKSUMS and
commits. Names the importer could not place are printed as `# UNMATCHED:` lines for the person to decide. Exit 0 on a
draft, 2 on a rejection or a failed data rule.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import yaml

import pycountry

from app.services.link_policy import host_matches, load_official_domains
from app.services.list_import import MAX_CHARS, parse_country_list
from app.services.paste_extract import normalize_paste, official_host_for
from app.services.visa_kb import VisaKbError, _entry, kb_rule_problems

MAX_FILE_BYTES = 200_000
REQUIREMENTS = ("VISA_REQUIRED", "VISA_FREE", "EVISA", "ETA_REQUIRED")


def main(argv: list[str], stdin: str | None = None) -> int:
    ap = argparse.ArgumentParser(prog="curate-list", description=__doc__)
    ap.add_argument("--url", required=True)
    ap.add_argument("--destination", required=True, help="SCHENGEN or an ISO2 code")
    ap.add_argument("--requirement", required=True, choices=REQUIREMENTS)
    ap.add_argument("--label", required=True, help='for example "Annex I"')
    ap.add_argument("--max-stay-days", type=int)
    ap.add_argument("--period-days", type=int, default=180)
    ap.add_argument("--note")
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
    dest, today = a.destination.strip().upper(), date.today()
    official = load_official_domains()
    if dest != "SCHENGEN" and (len(dest) != 2 or pycountry.countries.get(alpha_2=dest) is None):
        print("REJECTED: the destination must be SCHENGEN or a two-letter ISO country code.")
        return 2
    host = official_host_for(a.url, dest, official)
    own = {"europa.eu"} if dest == "SCHENGEN" else set(official.by_country.get(dest, ()))
    if host is None or not any(host_matches(host, d) for d in own):
        print("REJECTED: the source address is not an official government page we know for this destination.")
        return 2
    if len(text) > MAX_CHARS:
        print("REJECTED: the pasted list is longer than 20,000 characters; paste one list at a time.")
        return 2
    parsed = parse_country_list(text)
    if not parsed.iso2:
        print("REJECTED: no country names were found in the pasted list.")
        return 2
    norm = normalize_paste(text)
    row: dict[str, object] = {
        "id": f"req.list.{dest.lower()}.{a.requirement.lower()}",
        "nationalities": list(parsed.iso2),
    }
    row["destination_group" if dest == "SCHENGEN" else "destination"] = dest
    row["purpose"] = "SHORT_STAY"
    row["requirement"] = a.requirement
    if a.max_stay_days:
        row["max_stay"] = {"days": a.max_stay_days, "period_days": a.period_days}
    note = a.note or f"DRAFT from a pasted official list ({a.label}); a person has not confirmed it yet."
    if parsed.flagged:
        note += " Footnoted in the list (read the footnote): " + ", ".join(c for _n, c, _m in parsed.flagged) + "."
    row["note"] = note
    row["quote"] = norm[:200]
    row["sources"] = [{"url": a.url.strip(), "ref": f"{a.label}, pasted by a person {today.isoformat()}"}]
    row["last_checked"] = today
    row["checked_by"] = "agent_curation"  # a printed draft never reads as person-confirmed; the maintainer replaces it
    row["confidence"] = "LOW"
    row["status_default"] = "REQUIRED"
    try:
        entry = _entry("visa_requirements.yaml", "requirements", row, set())
    except VisaKbError as exc:
        print(f"RULE FAILURE: {exc}")
        return 2
    fails, _warns = kb_rule_problems([entry])
    if fails:
        print("RULE FAILURE: " + "; ".join(fails))
        return 2
    print(f"# DRAFT for {dest}: {len(parsed.iso2)} nationalities, {len(parsed.unmatched)} lines not placed.")
    print("# Read the official list yourself, decide every UNMATCHED line, then set the reviewer role and confidence by hand.")
    for name, code, mark in parsed.flagged:
        print(f"# FOOTNOTE: {name} -> {code} (mark {mark})")
    for name in parsed.unmatched:
        print(f"# UNMATCHED: {name}")
    print(yaml.safe_dump([row], sort_keys=False, allow_unicode=True, width=120).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
