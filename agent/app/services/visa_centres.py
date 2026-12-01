"""Deterministic application-centre resolver (PLAN_AMENDMENT_VISA A3.3.1). Pure: no network, no LLM.

Inputs are the curated `visa_centres.yaml` entry (if any) and already-fetched search results (url, title). Results are
kept only if `classify` is GOVERNMENT or AUTHORIZED_PROVIDER and `visa_scope.scope_of` is MATCH. The resolver never
builds a TLScontact or BLS URL; the only pattern URL is the VFS country-page candidate (SEARCH kind), used when nothing
at all was found.

Order: (1) fresh curated entry with a known channel, (2) stale or draft curated entry (LOW, verify), (3) discovery from
search results (one provider family -> that channel at LOW, two or more -> UNKNOWN with candidates), (4) nothing.
A curated entry whose channel is UNKNOWN (LB -> FR ships that way) still keeps its form URL and note and goes on to
discovery so the candidates are shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from app.services.link_policy import (
    OfficialDomains,
    Trust,
    classify,
    host_matches,
    host_of,
    load_official_domains,
    normalize_url,
)
from app.services.visa_kb import KbEntry, effective_state
from app.services.visa_scope import Scope, scope_of
from app.tools.deeplinks import vfs_country_page_candidate

MAX_CANDIDATES = 4
CHANNELS = frozenset({"VFS_GLOBAL", "TLSCONTACT", "BLS_INTERNATIONAL", "EMBASSY", "EVISA_PORTAL", "UNKNOWN"})
_BLS_HOST = re.compile(r"^(www\.)?bls[a-z0-9-]*visa\.[a-z.]+$")


@dataclass(frozen=True)
class CentreCandidate:
    url: str
    title: str
    channel: str


@dataclass(frozen=True)
class CentreResolution:
    channel: str
    confidence: str  # HIGH | MEDIUM | LOW
    origin: str  # CURATED | SEARCH | NONE
    channel_confirmed: bool  # True only for a fresh curated entry with a known channel
    provider_urls: tuple[str, ...]
    candidates: tuple[CentreCandidate, ...]  # provider pages found on official sites but not confirmed
    official_pages: tuple[tuple[str, str], ...]  # government or GENERIC pages: sources only
    form_url: str | None
    official_portal: str | None
    note: str | None
    entry_id: str | None
    verify: bool  # curated entry stale or draft
    pattern_candidate_url: str | None  # VFS pattern URL, SEARCH kind, only when nothing was found


def provider_family(url: str) -> str | None:
    host = host_of(url)
    if host_matches(host, "vfsglobal.com"):
        return "VFS_GLOBAL"
    if host_matches(host, "tlscontact.com"):
        return "TLSCONTACT"
    if host_matches(host, "blsinternational.com") or _BLS_HOST.fullmatch(host):
        return "BLS_INTERNATIONAL"
    return None


def _clean_urls(urls: Iterable[object]) -> tuple[str, ...]:
    out: list[str] = []
    for u in urls:
        n = normalize_url(str(u))
        if n and n not in out:
            out.append(n)
    return tuple(out)


def resolve_centre(
    residence: str,
    destination: str,
    *,
    entry: KbEntry | None = None,
    results: Iterable[tuple[str, str]] = (),
    official: OfficialDomains | None = None,
    today: date | None = None,
    stale_days: int | None = None,
) -> CentreResolution:
    official = official or load_official_domains()
    res, dst = residence.upper(), destination.upper()
    portal = official.portals.get(dst) or None
    form_url = note = entry_id = None
    verify = False
    curated_urls: tuple[str, ...] = ()
    curated_conf = "LOW"

    if entry is not None:
        eff = effective_state(entry, today=today, stale_days=stale_days)
        entry_id = entry.id
        form_url = str(entry.data["form_url"]) if entry.data.get("form_url") else None
        note = str(entry.data["note"]) if entry.data.get("note") else None
        channel = str(entry.data.get("channel", "UNKNOWN")).upper()
        channel = channel if channel in CHANNELS else "UNKNOWN"
        curated_urls = _clean_urls(entry.data.get("provider_urls") or [])
        verify = eff.draft or eff.stale
        curated_conf = "LOW" if verify else eff.confidence.value
        if channel != "UNKNOWN":
            if verify:
                note = ((note + " ") if note else "") + "Verify: this entry may be out of date."
            return CentreResolution(
                channel=channel, confidence=curated_conf, origin="CURATED", channel_confirmed=not verify,
                provider_urls=curated_urls, candidates=(), official_pages=(), form_url=form_url,
                official_portal=portal, note=note, entry_id=entry_id, verify=verify, pattern_candidate_url=None,
            )

    # discovery from search results
    families: dict[str, list[CentreCandidate]] = {}
    pages: list[tuple[str, str]] = []
    seen: set[str] = set()
    for url, title in results:
        norm = normalize_url(url)
        if norm is None or norm in seen:
            continue
        seen.add(norm)
        if classify(norm, official) not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
            continue
        scope = scope_of(norm, title, dst, res, official=official)
        if scope is Scope.OTHER_COUNTRY:
            continue
        fam = provider_family(norm)
        if fam is not None and scope is Scope.MATCH:
            families.setdefault(fam, []).append(CentreCandidate(norm, title, fam))
        else:
            pages.append((norm, title))

    if len(families) == 1:
        fam, cands = next(iter(families.items()))
        return CentreResolution(
            channel=fam, confidence="LOW", origin="SEARCH", channel_confirmed=False,
            provider_urls=tuple(c.url for c in cands[:MAX_CANDIDATES]), candidates=(), official_pages=tuple(pages),
            form_url=form_url, official_portal=portal, note=note, entry_id=entry_id, verify=verify, pattern_candidate_url=None,
        )
    if len(families) >= 2:
        flat = [c for group in families.values() for c in group[:2]][:MAX_CANDIDATES]
        return CentreResolution(
            channel="UNKNOWN", confidence="LOW", origin="SEARCH", channel_confirmed=False, provider_urls=curated_urls,
            candidates=tuple(flat), official_pages=tuple(pages), form_url=form_url, official_portal=portal, note=note,
            entry_id=entry_id, verify=verify, pattern_candidate_url=None,
        )
    return CentreResolution(
        channel="UNKNOWN", confidence="LOW", origin="NONE", channel_confirmed=False, provider_urls=curated_urls,
        candidates=(), official_pages=tuple(pages), form_url=form_url, official_portal=portal, note=note,
        entry_id=entry_id, verify=verify, pattern_candidate_url=vfs_country_page_candidate(res, dst),
    )
