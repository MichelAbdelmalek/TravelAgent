"""URL normalisation, official-domain classification and the provenance check.

Provenance rule (amendment A1.2): every URL in a model's output must come from
(a) a web_search/web_fetch result seen in that agent's run, (b) a deep-link builder, or
(c) an Amadeus/Places response. Unknown URLs are dropped and logged by domain only.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import yaml
from pydantic import BaseModel

from app.models.common import Link, LinkKind, Severity, Source, Trust, Warning_

logger = logging.getLogger(__name__)

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_DEFAULT_PORTS = {"http": 80, "https": 443}
_GOV_CC_PREFIXES = {"gov", "gouv", "gob", "go", "govt"}
_DIPLOMATIC_RE = re.compile(
    r"(embassy|consulate|ambassade|ambafrance|embajada|botschaft|consolato|ambasciata|ministry|ministere|"
    r"mofa|esteri|diplomatie|exteriores|diplo)"
)


# ----------------------------------------------------------------------------- normalisation


def normalize_url(url: str | None) -> str | None:
    """Lowercase scheme+host, IDNA-encode host, drop fragment and default port.

    Returns None for non-http(s), userinfo, IP-literal hosts, missing host or overlong URLs.
    """
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > 2048 or any(ord(c) < 32 for c in url):
        return None
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            return None
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            return None
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if not host:
        return None
    if _is_ip_like(host):
        return None
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    netloc = host if port is None or port == _DEFAULT_PORTS[scheme] else f"{host}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def _is_ip_like(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        pass
    return bool(re.fullmatch(r"[0-9.]+", host) or host.lower().startswith("0x"))


def strip_query(url: str) -> str:
    return url.split("?", 1)[0]


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def host_matches(host: str, domain: str) -> bool:
    host, domain = host.lower().rstrip("."), domain.lower().lstrip(".")
    return host == domain or host.endswith("." + domain)


def official_sites_by_role(dest: str, official: OfficialDomains) -> list[str]:
    """A10.1. The destination's government domains, the official application portal's host first, then the rest in
    sorted order. Only hosts from `by_country[dest]`; a missing portal means plain sorted order."""
    domains = sorted(official.by_country.get(dest.upper(), ()))
    portal_host = host_of(official.portals.get(dest.upper(), "") or "")
    first = [d for d in domains if portal_host and host_matches(portal_host, d)][:1]
    return [*first, *[d for d in domains if d not in first]]


# ----------------------------------------------------------------------------- classification


@dataclass(frozen=True)
class OfficialDomains:
    government_global: frozenset[str]
    by_country: dict[str, frozenset[str]]
    providers: frozenset[str]
    commercial: frozenset[str]
    fetch_extra: frozenset[str]
    schengen_members: frozenset[str] = frozenset()
    portals: dict[str, str] = field(default_factory=dict)
    embassy_subdomain_domains: frozenset[str] = frozenset()
    # Contract 1.4 / A6: hosts fetched only by fixed pipelines with their own allowlist policy. They grant no
    # trust (classify() keeps them UNKNOWN) and no visa-fetch rights.
    secondary: frozenset[str] = frozenset()
    # Review platforms: deep links only, rejected by every fetch path.
    never_fetch: frozenset[str] = frozenset()
    # A8.4/A8.8: airline sites and national rail operators are link-only (never fetched, never link-checked).
    airlines: frozenset[str] = frozenset()
    rail_operators: dict[str, dict[str, str]] = field(default_factory=dict)  # ISO2 -> {name, domain, url}

    @property
    def all_government(self) -> frozenset[str]:
        out = set(self.government_global)
        for v in self.by_country.values():
            out |= v
        return frozenset(out)

    def hints_for(self, *country_codes: str) -> list[str]:
        hints: set[str] = set(self.government_global) | set(self.providers)
        for cc in country_codes:
            hints |= self.by_country.get(cc.upper(), frozenset())
        return sorted(hints)


@lru_cache
def load_official_domains() -> OfficialDomains:
    raw = yaml.safe_load((_DATA_DIR / "official_domains.yaml").read_text(encoding="utf-8"))
    hints = yaml.safe_load((_DATA_DIR / "visa_hints.yaml").read_text(encoding="utf-8"))
    return OfficialDomains(
        government_global=frozenset(raw.get("government_global", [])),
        by_country={k: frozenset(v) for k, v in raw.get("by_country", {}).items()},
        providers=frozenset(raw.get("providers", [])),
        commercial=frozenset(raw.get("commercial", [])) | frozenset(raw.get("airlines", []))
        | frozenset(str(v["domain"]).lower() for v in (raw.get("rail_operators") or {}).values()),
        airlines=frozenset(str(d).lower() for d in raw.get("airlines", [])),
        rail_operators={
            str(k).upper(): {kk: str(vv) for kk, vv in v.items()} for k, v in (raw.get("rail_operators") or {}).items()
        },
        fetch_extra=frozenset(raw.get("fetch_extra", [])),
        embassy_subdomain_domains=frozenset(raw.get("embassy_subdomain_domains", [])),
        secondary=frozenset(str(k).lower() for k in (raw.get("secondary_sources") or {})),
        never_fetch=frozenset(str(d).lower() for d in (raw.get("review_platforms_never_fetch") or [])),
        schengen_members=frozenset(hints.get("schengen_members", [])),
        portals={k: v.get("official_portal", "") for k, v in hints.get("countries", {}).items()},
    )


def _gov_pattern(host: str) -> bool:
    labels = host.split(".")
    if len(labels) < 2 or any(label.startswith("xn--") for label in labels):
        return False
    last, prev = labels[-1], labels[-2]
    if last == "gov":
        return True
    if len(last) == 2 and prev in _GOV_CC_PREFIXES:
        return True
    tail = ".".join(labels[-2:])
    return tail in {"gc.ca", "admin.ch", "europa.eu"} or tail == "diplo.de"


def classify(url: str, official: OfficialDomains | None = None) -> Trust:
    official = official or load_official_domains()
    host = host_of(url)
    if not host:
        return Trust.UNKNOWN
    if any(host_matches(host, d) for d in official.all_government) or _gov_pattern(host):
        return Trust.GOVERNMENT
    if any(host_matches(host, d) for d in official.providers):
        return Trust.AUTHORIZED_PROVIDER
    if any(host_matches(host, d) for d in official.commercial):
        return Trust.COMMERCIAL
    return Trust.UNKNOWN


def is_never_fetch(url_or_host: str, official: OfficialDomains | None = None) -> bool:
    """True for review platforms (Google Maps, TripAdvisor, Yelp, ...): deep links only, never fetched."""
    official = official or load_official_domains()
    host = host_of(url_or_host) if "://" in url_or_host else url_or_host.lower()
    return any(host_matches(host, d) for d in official.never_fetch)


def is_link_check_excluded(url_or_host: str, official: OfficialDomains | None = None) -> bool:
    """Never contacted by the link checker (A8.4): review platforms, authorized providers, airline sites and rail
    operators. They stay NOT_CHECKED."""
    official = official or load_official_domains()
    if is_never_fetch(url_or_host, official):
        return True
    host = host_of(url_or_host) if "://" in url_or_host else url_or_host.lower()
    rail = {v.get("domain", "").lower() for v in official.rail_operators.values()}
    return any(host_matches(host, d) for d in (*official.providers, *official.airlines, *rail) if d)


def looks_diplomatic(host: str) -> bool:
    return bool(_DIPLOMATIC_RE.search(host.lower()))


# ----------------------------------------------------------------------------- provenance


class Provenance:
    """Set of URLs that legitimately appeared in tool results / builders (normalised)."""

    def __init__(self, urls: set[str] | None = None) -> None:
        self._full: set[str] = set()
        self._noquery: set[str] = set()
        for u in urls or ():
            self.add(u)

    def add(self, url: str | None) -> None:
        norm = normalize_url(url)
        if norm:
            self._full.add(norm)
            self._noquery.add(strip_query(norm))

    def update(self, urls: Any) -> None:
        for u in urls:
            self.add(u)

    def merge(self, other: Provenance) -> None:
        self._full |= other._full
        self._noquery |= other._noquery

    def __contains__(self, url: str) -> bool:
        norm = normalize_url(url)
        return bool(norm and (norm in self._full or strip_query(norm) in self._noquery))

    def __len__(self) -> int:
        return len(self._full)


def make_link(
    url: str,
    label: str,
    kind: LinkKind,
    official: OfficialDomains | None = None,
    *,
    from_tool: bool = True,
) -> Link | None:
    """Build a server-trusted Link (used for deterministic deep links)."""
    norm = normalize_url(url)
    if norm is None:
        return None
    return Link(
        url=norm,
        label=label[:200],
        kind=kind,
        domain=host_of(norm),
        trust=classify(norm, official),
        from_tool=from_tool,
        verified=False,
    )


def make_source(url: str, title: str, official: OfficialDomains | None = None) -> Source | None:
    norm = normalize_url(url)
    if norm is None:
        return None
    return Source(
        url=norm,
        title=title[:200],
        domain=host_of(norm),
        trust=classify(norm, official),
        accessed_at=datetime.now(UTC).replace(microsecond=0),
    )


# ----------------------------------------------------------------------------- model walking


@dataclass
class LinkContext:
    prov: Provenance
    official: OfficialDomains
    visa_context: bool = False
    warnings: list[Warning_] = field(default_factory=list)
    dropped: int = 0
    _warned_unofficial: bool = False


def _fix_link(link: Link, ctx: LinkContext) -> Link | None:
    norm = normalize_url(link.url)
    if norm is None or norm not in ctx.prov:
        ctx.dropped += 1
        logger.info(
            "link_dropped",
            extra={"event": "link_dropped", "reason": (host_of(norm) if norm else "invalid_url")[:80]},
        )
        return None
    trust = classify(norm, ctx.official)
    out = Link(
        url=norm,
        label=link.label or host_of(norm),
        kind=link.kind,
        domain=host_of(norm),
        trust=trust,
        from_tool=True,
        verified=False,
    )
    if (
        ctx.visa_context
        and link.kind in (LinkKind.APPLICATION_FORM, LinkKind.APPOINTMENT)
        and trust in (Trust.UNKNOWN, Trust.COMMERCIAL)
        and not ctx._warned_unofficial
    ):
        ctx._warned_unofficial = True
        ctx.warnings.append(
            Warning_(
                severity=Severity.HIGH,
                code="UNOFFICIAL_VISA_LINK",
                message="A visa application or appointment link points to a site that is not a government "
                "or authorized provider site. Verify it on the official portal before entering any data.",
            )
        )
    return out


def _fix_source(src: Source, ctx: LinkContext) -> Source | None:
    norm = normalize_url(src.url)
    if norm is None or norm not in ctx.prov:
        ctx.dropped += 1
        return None
    return Source(
        url=norm,
        title=src.title or host_of(norm),
        domain=host_of(norm),
        trust=classify(norm, ctx.official),
        accessed_at=datetime.now(UTC).replace(microsecond=0),
    )


def _walk(value: Any, ctx: LinkContext) -> Any:
    if isinstance(value, Link):
        return _fix_link(value, ctx)
    if isinstance(value, Source):
        return _fix_source(value, ctx)
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            setattr(value, name, _walk(getattr(value, name), ctx))
        return value
    if isinstance(value, list):
        return [v for v in (_walk(i, ctx) for i in value) if v is not None]
    return value


def process_links(
    model: BaseModel,
    prov: Provenance,
    official: OfficialDomains | None = None,
    *,
    visa_context: bool = False,
) -> list[Warning_]:
    """Replace every Link/Source in `model` (in place) by a server-classified one.

    URLs that fail the provenance check are removed (optional fields become None, list items are
    dropped). Returns warnings that should be surfaced in the overview.
    """
    ctx = LinkContext(prov=prov, official=official or load_official_domains(), visa_context=visa_context)
    _walk(model, ctx)
    return ctx.warnings


def iter_links(value: Any):
    """Yield every Link in a model tree."""
    if isinstance(value, Link):
        yield value
    elif isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from iter_links(getattr(value, name))
    elif isinstance(value, list):
        for item in value:
            yield from iter_links(item)
