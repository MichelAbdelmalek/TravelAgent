"""Deterministic application-centre resolver (docs/process/PLAN_AMENDMENT_VISA.md A3.3.1). Pure: no network, no LLM.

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
from urllib.parse import urlsplit

from app.models.common import Link, LinkKind, VisaStepKind
from app.models.sections import VisaStep
from app.services.link_policy import (
    OfficialDomains,
    Trust,
    classify,
    host_matches,
    host_of,
    load_official_domains,
    make_link,
    normalize_url,
)
from app.services.visa_kb import KbEntry, effective_state, person_confirmed
from app.services.visa_scope import _TLS_PAIR, Scope, _iso3_to_iso2, scope_of
from app.tools.deeplinks import vfs_country_page_candidate

MAX_CANDIDATES = 4
# Provider names as an official page writes them (A7.6): the channel extractor compiles its patterns from this table.
PROVIDER_NAMES: dict[str, tuple[str, ...]] = {
    "VFS_GLOBAL": ("VFS Global", "VFS"),
    "TLSCONTACT": ("TLScontact", "TLS contact"),
    "BLS_INTERNATIONAL": ("BLS International", "BLS"),
}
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
    origin: str  # CURATED | SEARCH | OFFICIAL_PAGE | NONE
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
    # A8.3 (curated entries only)
    walk_in: tuple[str, str] | None = None  # (text, source url) as stated by the embassy
    source_urls: tuple[str, ...] = ()
    checked_on: date | None = None
    curated_facts: tuple[tuple[str, str, str], ...] = ()  # A15.T6: (kind, text, source url), each with its own source


def _walk_in(entry: KbEntry) -> tuple[str, str] | None:
    w = entry.data.get("walk_in")
    if isinstance(w, dict) and w.get("text") and w.get("source"):
        return str(w["text"]), str(w["source"])
    return None


_CURATED_FACT_KEYS = {"centres": "CENTRE", "lead_time": "LEAD_TIME", "service_fee": "SERVICE_FEE", "biometrics": "BIOMETRICS"}


def _curated_facts(entry: KbEntry) -> tuple[tuple[str, str, str], ...]:
    """Optional `centres`, `lead_time`, `service_fee`, `biometrics` ({text, source}) and `walk_in`. An item without a
    source URL is dropped: a fact never appears without its source."""
    out: list[tuple[str, str, str]] = []
    w = _walk_in(entry)
    if w is not None:
        out.append(("WALK_IN", w[0][:240], w[1]))
    for key, kind in _CURATED_FACT_KEYS.items():
        v = entry.data.get(key)
        if isinstance(v, dict) and v.get("text") and v.get("source"):
            out.append((kind, str(v["text"])[:240], str(v["source"])))
    return tuple(out)


def provider_family(url: str) -> str | None:
    host = host_of(url)
    if host_matches(host, "vfsglobal.com"):
        return "VFS_GLOBAL"
    if host_matches(host, "tlscontact.com"):
        return "TLSCONTACT"
    if host_matches(host, "blsinternational.com") or _BLS_HOST.fullmatch(host):
        return "BLS_INTERNATIONAL"
    return None


def scoped_to_pair(url: str, residence: str, destination: str) -> bool:
    """A10.2 (R1d). True only when a VFS or TLScontact URL names BOTH the residence and the destination in its path
    (VFS `/egy/en/nld`, TLS `eg2nl`). BLS has no structured path, so it never qualifies; anything else is False."""
    res, dst = residence.lower(), destination.lower()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    segs = [s for s in parts.path.lower().split("/") if s]
    if host == "visa.vfsglobal.com":
        if not segs or len(segs[0]) != 3 or _iso3_to_iso2(segs[0]) != res.upper():
            return False
        return any(len(s) == 3 and s.isalpha() and _iso3_to_iso2(s) == dst.upper() for s in segs[1:3])
    if provider_family(url) == "TLSCONTACT":
        for seg in segs:
            m = _TLS_PAIR.match(seg)
            if m and (m.group(1), m.group(2)) == (res, dst):
                return True
    return False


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
    official_page_channel: str | None = None,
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
        agent_only = not person_confirmed(entry)  # A15.T1: an agent-read row is never confirmed
        verify = verify or agent_only
        curated_conf = "LOW" if verify else eff.confidence.value
        if channel != "UNKNOWN":
            if verify:
                note = ((note + " ") if note else "") + "Verify: this entry may be out of date."
            return CentreResolution(
                channel=channel, confidence=curated_conf, origin="CURATED", channel_confirmed=not verify,
                provider_urls=curated_urls, candidates=(), official_pages=(), form_url=form_url,
                official_portal=portal, note=note, entry_id=entry_id, verify=verify, pattern_candidate_url=None,
                walk_in=_walk_in(entry), source_urls=tuple(x.url for x in entry.sources), checked_on=entry.last_checked,
                curated_facts=_curated_facts(entry),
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

    if official_page_channel in PROVIDER_NAMES:
        # A7.6: an official government page named the provider for this residence country. Only that family's pages
        # stay (the others are dropped, never shown as candidates); the channel is MEDIUM and still not confirmed.
        fam = str(official_page_channel)
        cands = families.get(fam, [])
        return CentreResolution(
            channel=fam, confidence="MEDIUM", origin="OFFICIAL_PAGE", channel_confirmed=False,
            provider_urls=tuple(c.url for c in cands[:MAX_CANDIDATES]) or curated_urls, candidates=(),
            official_pages=tuple(pages), form_url=form_url, official_portal=portal, note=note, entry_id=entry_id,
            verify=verify, pattern_candidate_url=None,
        )
    if official_page_channel == "EMBASSY":
        # A15.T5: an official page says to apply at the embassy or consulate itself. No provider is named or shown.
        return CentreResolution(
            channel="EMBASSY", confidence="MEDIUM", origin="OFFICIAL_PAGE", channel_confirmed=False, provider_urls=(),
            candidates=(), official_pages=tuple(pages), form_url=form_url, official_portal=portal, note=note,
            entry_id=entry_id, verify=verify, pattern_candidate_url=None,
        )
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


def filter_family(urls: Iterable[str], channel: str | None) -> list[str]:
    """Keep URLs that are not provider pages, or belong to the known channel's family. channel None keeps all."""
    if channel not in PROVIDER_NAMES:
        return list(urls)
    return [u for u in urls if provider_family(u) in (None, channel)]


def centre_steps(centre: CentreResolution, official: OfficialDomains) -> list[VisaStep]:
    """Plain, linked steps from a curated centre (A8.3b). Used when the checklist engine has no template steps and the
    channel is known. Links are built by `make_link` (server classification); nothing is fetched."""
    name = PROVIDER_NAMES[centre.channel][0] if centre.channel in PROVIDER_NAMES else "the application centre"
    steps: list[VisaStep] = []

    def link(url: str | None, label: str, kind: LinkKind) -> Link | None:
        return make_link(url, label, kind, official) if url else None

    if centre.form_url:
        steps.append(VisaStep(
            order=0, title="Fill in the application form", detail="Use the official application portal.",
            link=link(centre.form_url, "Official application portal", LinkKind.APPLICATION_FORM), kind=VisaStepKind.FORM,
        ))
    detail = f"Booking runs through {name}."
    if centre.walk_in is not None:
        when = f", as stated by the embassy on {centre.checked_on.isoformat()}" if centre.checked_on else ", as stated by the embassy"
        detail = f"Or walk in ({centre.walk_in[0]}{when})."
    steps.append(VisaStep(
        order=0, title=f"Book an appointment with {name}", detail=detail,
        link=link(centre.provider_urls[0] if centre.provider_urls else None, f"{name} page for your application", LinkKind.APPOINTMENT),
        kind=VisaStepKind.APPOINTMENT,
    ))
    steps.append(VisaStep(order=0, title="Prepare the documents in the checklist below", detail="", kind=VisaStepKind.DOCUMENTS))
    steps.append(VisaStep(
        order=0, title="Pay the visa fee as stated by the embassy", detail="",
        link=link(centre.source_urls[0] if centre.source_urls else None, "Embassy page", LinkKind.OFFICIAL), kind=VisaStepKind.PAYMENT,
    ))
    return steps
