"""Clean search-result titles for `sources[].title` (docs/process/PLAN_AMENDMENT_VISA.md A3.3.2).

Titles from search results often carry the site brand once or twice ("Schengen visa | vfsglobal | vfsglobal").
`clean_source_title` removes brand segments and duplicates. Pure, no network.
"""

from __future__ import annotations

import re
import unicodedata

MAX_TITLE = 90
_SPLIT = re.compile(r"\s+\|\s+|\s+-\s+|\s+–\s+|\s+—\s+|\s+·\s+|\s+::\s+|\s*\|\s*")
_BRANDS = frozenset({"vfsglobal", "tlscontact", "blsinternational", "francevisas"})
_PROVIDER_NAMES = (
    ("vfsglobal.com", "VFS Global"), ("tlscontact.com", "TLScontact"), ("blsinternational.com", "BLS International"),
)


def _key(text: str) -> str:
    folded = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", folded)


def _host_brand(host: str) -> str:
    labels = [x for x in host.lower().strip(".").split(".") if x]
    if len(labels) >= 2:
        sld = labels[-2]
        if sld in {"co", "com", "org", "gov", "gob", "gouv", "go"} and len(labels) >= 3:
            sld = labels[-3]
        return _key(sld)
    return _key(host)


def provider_name(host: str) -> str:
    h = host.lower()
    for domain, name in _PROVIDER_NAMES:
        if h == domain or h.endswith("." + domain):
            return name
    if re.fullmatch(r"(www\.)?bls[a-z0-9-]*visa\.[a-z.]+", h):
        return "BLS International"
    return host or "Official site"


def _cap(text: str, limit: int = MAX_TITLE) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if text[limit] != " " and " " in cut:
        cut = cut[: cut.rindex(" ")]
    return cut.rstrip(" ,;:-|")


def clean_source_title(title: str | None, host: str, destination_name: str | None = None) -> str:
    """Brand-free title of at most 90 characters; a provider fallback when nothing is left."""
    brand_keys = _BRANDS | {_host_brand(host)}
    kept: list[str] = []
    seen: set[str] = set()
    for seg in _SPLIT.split(title or ""):
        seg = " ".join(seg.split())
        k = _key(seg)
        if not k or k in brand_keys or k in seen:
            continue
        seen.add(k)
        kept.append(seg)
    if kept:
        return _cap(" - ".join(kept[:2]))
    name = provider_name(host)
    return _cap(f"{name}: {destination_name} visa information" if destination_name else f"{name}: visa information")
