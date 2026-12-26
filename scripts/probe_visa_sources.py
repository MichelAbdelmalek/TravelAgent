"""Visa knowledge-base source tooling (docs/process/PLAN_AMENDMENT_VISA.md A3.3.3, tasks V2/V3). Dev tool, run inside the agent image:

    make check-visa-kb                         # offline: checksums, schema, every URL on an official domain (no network)
    make probe-visa-sources                    # polite probe of official pages; prints statuses and hashes only
    make probe-visa-sources PROBE_ARGS="--update-hashes"   # also rewrites content_hash / hash_checked / CHECKSUMS

Rules this script follows (and never relaxes):
* only URLs that classify GOVERNMENT are ever requested; provider (VFS, TLScontact, BLS) and commercial
  (passportindex.org, ...) hosts are NEVER fetched, they are link-only;
* honest User-Agent, robots.txt honoured (fail closed, same RobotsCache as production), at least 2 s between
  requests to one host, a 12 s timeout, 2 MB body cap, text/html only, https only;
* every request goes through netguard.safe_request (SSRF guard, redirects re-validated);
* a 401/403/429/503, a Retry-After header or a challenge marker is recorded and NEVER retried or worked around;
* nothing but statuses, counts and hashes is printed. Page text is never printed or stored (``--headings`` prints
  only the heading count, not the headings, unless ``--show-headings`` is given, for a maintainer choosing an anchor).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

from app.services.link_policy import Trust, classify
from app.services.netguard import BlockedURL, safe_request
from app.services.robots import RobotsCache
from app.services.visa_kb import (
    KB_FILES,
    VisaKbError,
    effective_state,
    kb_rule_problems,
    load_kb,
)
from app.tools.visa_extract import SourceProfile, block_hash, extract_items, scan_html

UA = "TravelAgentBot/1.0 (+self-hosted trip planner)"
DATA = Path(__file__).resolve().parent.parent / "agent" / "app" / "data"
MIN_GAP_S = 2.0
TIMEOUT_S = 12.0
MAX_BYTES = 2_000_000
MARKERS = ("cf-chl", "captcha", "challenge-platform", "datadome", "px-captcha", "just a moment")
BLOCK_STATUSES = frozenset({401, 403, 429, 503})
TODAY = date.today().isoformat()


# ----------------------------------------------------------------------------- offline check


def _urls_in(node: Any, key: str | None = None) -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            out += _urls_in(v, str(k))
    elif isinstance(node, list):
        for v in node:
            out += _urls_in(v, key)
    elif isinstance(node, str) and key in {"url", "form_url", "official_portal", "provider_urls"}:
        out.append(node)
    return out


def check_kb() -> int:
    """Offline. Exit code 0 only when the KB loads (checksums, schema) and every URL is GOVERNMENT or AUTHORIZED_PROVIDER."""
    try:
        kb = load_kb(DATA)
    except VisaKbError as exc:
        print(f"FAIL kb: {exc}")
        return 1
    bad = 0
    n_urls = 0
    for fname in KB_FILES:
        doc = yaml.safe_load((DATA / fname).read_text(encoding="utf-8"))
        for url in _urls_in(doc):
            n_urls += 1
            trust = classify(url)
            if trust not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER) or not url.startswith("https://"):
                bad += 1
                print(f"FAIL url not official: {fname} {urlsplit(url).hostname} ({trust.value})")
    rule_fails, rule_warns = kb_rule_problems(kb.entries)
    for msg in rule_fails:
        print(f"FAIL rule: {msg}")
    if rule_warns:
        print(f"WARN {len(rule_warns)} legacy agent_curation row(s) without a verbatim quote (first: {rule_warns[0]})")
    bad += len(rule_fails)
    eff = [effective_state(e) for e in kb.entries]
    drafts = sum(x.draft for x in eff)
    print(f"entries={len(kb.entries)} drafts={drafts} dated={len(kb.entries) - drafts} urls={n_urls} version={kb.version}")
    print("OK" if not bad else f"FAIL {bad} url(s)")
    return 1 if bad else 0


# ----------------------------------------------------------------------------- probe


class Pacer:
    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    async def wait(self, host: str) -> None:
        gap = MIN_GAP_S - (time.monotonic() - self._last.get(host, -1e9))
        if gap > 0:
            await asyncio.sleep(gap)
        self._last[host] = time.monotonic()


def _decode(body: bytes, ctype_hdr: str) -> str:
    m = re.search(r"charset=([\w-]+)", ctype_hdr or "", re.I)
    for enc in (m.group(1) if m else "utf-8", "utf-8", "latin-1"):
        try:
            return body.decode(enc, errors="replace")
        except LookupError:
            continue
    return ""


async def probe_one(client: httpx.AsyncClient, robots: RobotsCache, pacer: Pacer, entry: dict[str, Any], show_headings: bool) -> dict[str, Any]:
    url = str(entry["url"])
    res: dict[str, Any] = {"id": entry["id"], "host": urlsplit(url).hostname, "outcome": "?", "status": None, "items": 0, "hash": None, "headings": 0}
    if classify(url) is not Trust.GOVERNMENT or not url.startswith("https://"):
        res["outcome"] = "skipped_not_government_link_only"
        return res
    verdict = await robots.check(url)
    if not verdict.allowed:
        res["outcome"] = f"robots_denied({verdict.reason})"
        return res
    await pacer.wait(res["host"])
    try:
        r = await safe_request(
            client, "GET", url, headers={"User-Agent": UA}, timeout=TIMEOUT_S, max_bytes=MAX_BYTES,
            allowed_content_types={"text/html", "text/plain"},
        )
    except BlockedURL as exc:
        res["outcome"] = f"blocked_or_error({type(exc).__name__})"
        return res
    res["status"] = r.status
    if r.status in BLOCK_STATUSES or "retry-after" in r.headers:
        res["outcome"] = "blocked_not_retried"
        return res
    if not 200 <= r.status < 300:
        res["outcome"] = f"http_{r.status}"
        return res
    text = _decode(r.body, r.headers.get("content-type", ""))
    low = text[:200_000].lower()
    if any(m in low for m in MARKERS):
        res["outcome"] = "challenge_marker_not_retried"
        return res
    if len(r.body) < 500:
        res["outcome"] = "empty_or_tiny_body"
        return res
    nodes = scan_html(text)
    heads = [n for n in nodes if n.kind == "h"]
    res["headings"] = len(heads)
    if show_headings:
        res["heading_texts"] = [f"h{n.level}:{n.text[:70]}" for n in heads[:25]]
    res["outcome"] = "readable"
    res["bytes"] = len(r.body)
    res["final_host"] = urlsplit(r.url).hostname
    anchor = str(entry.get("anchor") or "")
    if anchor:
        try:
            prof = SourceProfile(id=entry["id"], url=url, kind=str(entry.get("kind", "DOC_LIST")), anchor=anchor,
                                 container=str(entry.get("container", "list_after_heading")),
                                 max_items=int(entry.get("max_items", 40)))
            items = extract_items(nodes, prof)
            res["items"] = len(items)
            res["hash"] = block_hash(items)
        except Exception as exc:  # noqa: BLE001
            res["outcome"] = f"profile_error({type(exc).__name__})"
    return res


async def probe(args: argparse.Namespace) -> int:
    doc = yaml.safe_load((DATA / "visa_sources.yaml").read_text(encoding="utf-8"))
    entries = [e for e in doc.get("sources", []) if not args.only or e["id"] in args.only]
    results: list[dict[str, Any]] = []
    pacer = Pacer()
    async with httpx.AsyncClient(follow_redirects=False) as client:
        async def fetch_robots(u: str):
            await pacer.wait(urlsplit(u).hostname or "")
            return await safe_request(client, "GET", u, headers={"User-Agent": UA}, timeout=TIMEOUT_S,
                                      max_bytes=500_000, allowed_content_types={"text/plain"})
        robots = RobotsCache(fetch_robots)
        for e in entries:
            results.append(await probe_one(client, robots, pacer, e, args.show_headings))
    print(f"probe {TODAY}  UA={UA}")
    for r in results:
        print(f"{r['id']:28} {str(r['host']):34} status={r['status']} outcome={r['outcome']} headings={r['headings']} items={r['items']} hash={(r['hash'] or '-')[:16]}")
        for h in r.get("heading_texts", []):
            print("      ", h)
    if args.update_hashes:
        update_yaml(results)
    return 0


# ----------------------------------------------------------------------------- --update-hashes


def update_yaml(results: list[dict[str, Any]]) -> None:
    """Rewrite `content_hash:` and `hash_checked:` lines (one key per line) of entries that have a hash, then CHECKSUMS."""
    path = DATA / "visa_sources.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    by_id = {r["id"]: r for r in results if r["hash"] and r["outcome"] == "readable"}
    cur: str | None = None
    out: list[str] = []
    for ln in lines:
        m = re.match(r"\s*- id: (\S+)\s*$", ln)
        if m:
            cur = m.group(1)
        if cur in by_id and re.match(r"\s+content_hash:", ln):
            ln = re.sub(r"content_hash:.*", f"content_hash: {by_id[cur]['hash']}", ln)
        elif cur in by_id and re.match(r"\s+hash_checked:", ln):
            ln = re.sub(r"hash_checked:.*", f"hash_checked: {TODAY}", ln)
        out.append(ln)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    cs = DATA / "CHECKSUMS"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    new = [re.sub(r"^[0-9a-f]{64}(\s+visa_sources\.yaml)$", rf"{digest}\1", ln) for ln in cs.read_text(encoding="utf-8").splitlines()]
    cs.write_text("\n".join(new) + "\n", encoding="utf-8")
    print(f"updated {len(by_id)} hash(es); CHECKSUMS line for visa_sources.yaml regenerated")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="offline KB check only (no network)")
    ap.add_argument("--only", nargs="*", default=[], help="probe only these source ids")
    ap.add_argument("--update-hashes", action="store_true", help="rewrite content_hash/hash_checked and the CHECKSUMS line")
    ap.add_argument("--show-headings", action="store_true", help="print up to 25 heading texts (to choose an anchor)")
    args = ap.parse_args()
    if args.check:
        return check_kb()
    return asyncio.run(probe(args))


if __name__ == "__main__":
    sys.exit(main())
