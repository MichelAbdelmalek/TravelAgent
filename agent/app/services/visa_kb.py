"""Curated visa knowledge base (docs/process/PLAN_AMENDMENT_VISA.md A3.2): schema validation, fail-closed loader, staleness.

Five YAML files under `data/` (`visa_kb`, `visa_requirements`, `visa_centres`, `visa_sources`, `visa_guidance`) are
pinned in `data/CHECKSUMS`. All five are verified when the KB is first loaded. A missing file, a checksum mismatch or
a schema error raises `VisaKbError`; `get_kb()` then returns None and the caller adds the MEDIUM warning
`VISA_KB_UNAVAILABLE` and falls back to links only. No network, no LLM.

Rules enforced here ("do not invent facts"):
- every entry has a unique id (`^[a-z0-9_.-]{1,64}$`, unique across all files) and at least one source whose URL
  classifies GOVERNMENT or AUTHORIZED_PROVIDER;
- a numeric field (`amount`, `days`, `months`, `min_cover`, `max_stay_days`, ...) needs a non-empty `sources` list;
- text fields are plain text, 300 characters at most, with no URL or bare domain;
- `last_checked: null` is a draft (status VERIFY, confidence LOW); an entry older than `VISA_KB_STALE_DAYS` keeps
  its text but is downgraded to VERIFY (see `VisaKb.effective`).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.services.free_movement import free_movement_destinations, free_movement_nationals
from app.services.link_policy import Trust, classify, load_official_domains
from app.services.visa_scope import Scope, scope_of

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

WARNING_KB_UNAVAILABLE = "VISA_KB_UNAVAILABLE"
WARNING_KB_STALE = "VISA_KB_STALE"
KB_SCHEMA_VERSION = 1
DEFAULT_STALE_DAYS = 180

# file name -> collections it may hold
KB_FILES: dict[str, tuple[str, ...]] = {
    "visa_kb.yaml": ("documents", "rule_sets", "steps", "facts"),
    "visa_requirements.yaml": ("requirements",),
    "visa_centres.yaml": ("centres",),
    "visa_sources.yaml": ("sources",),
    "visa_guidance.yaml": ("tips",),
}

_ID_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")
_URL_KEYS = frozenset({"url", "form_url", "official_portal"})
_URL_LIST_KEYS = frozenset({"provider_urls"})
_TEXT_KEYS = frozenset({"name", "detail", "text", "note", "title", "label", "summary", "description", "prepare_tips"})
_NUMERIC_KEYS = frozenset({"amount", "days", "months", "min_cover", "max_stay_days", "max_stay", "years", "age_min", "age_max"})
_TEXT_URL_RE = re.compile(
    r"(?i)(https?:|\bwww\.|\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|org|net|gov|edu|int|eu|info|io|fr|de|it|es|uk|ca|us|ae|tr|jp|th|lb|co)\b)"
)
MAX_TEXT = 300
MAX_REF = 80


class VisaKbError(RuntimeError):
    """The curated KB is unusable (checksum, schema or policy violation). Callers fail closed."""


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DocStatus(StrEnum):
    REQUIRED = "REQUIRED"
    LIKELY = "LIKELY"
    OPTIONAL = "OPTIONAL"
    VERIFY = "VERIFY"


@dataclass(frozen=True)
class KbSource:
    url: str
    ref: str | None = None


@dataclass(frozen=True)
class KbEntry:
    """One validated entry. `data` is the raw mapping (read only by convention)."""

    id: str
    file: str
    collection: str
    sources: tuple[KbSource, ...]
    last_checked: date | None
    checked_by: str | None
    confidence: Confidence
    status_default: DocStatus
    data: Mapping[str, Any]


@dataclass(frozen=True)
class Effective:
    """Status and confidence after the draft and staleness rules."""

    status: DocStatus
    confidence: Confidence
    draft: bool
    stale: bool


@dataclass(frozen=True)
class VisaKb:
    entries: tuple[KbEntry, ...]
    version: str  # first 12 hex chars of the combined checksum, shown in the UI footer
    _by_id: dict[str, KbEntry] = field(default_factory=dict, repr=False, compare=False)

    def get(self, entry_id: str) -> KbEntry | None:
        return self._by_id.get(entry_id)

    def collection(self, name: str) -> list[KbEntry]:
        return [e for e in self.entries if e.collection == name]

    def centre(self, residence: str, destination: str) -> KbEntry | None:
        r, d = residence.upper(), destination.upper()
        for e in self.collection("centres"):
            if str(e.data.get("residence", "")).upper() == r and str(e.data.get("destination", "")).upper() == d:
                return e
        return None

    def effective(self, entry: KbEntry, today: date | None = None, stale_days: int | None = None) -> Effective:
        return effective_state(entry, today=today, stale_days=stale_days)

    def stale_counts(self, today: date | None = None, stale_days: int | None = None) -> dict[str, int]:
        """{'draft': n, 'stale': n} for the INFO warning VISA_KB_STALE."""
        eff = [self.effective(e, today, stale_days) for e in self.entries]
        return {"draft": sum(x.draft for x in eff), "stale": sum(x.stale for x in eff)}


def default_stale_days() -> int:
    try:
        from app.config import get_settings

        return int(get_settings().visa_kb_stale_days)
    except Exception:  # settings need env secrets; the KB must not depend on them
        return DEFAULT_STALE_DAYS


PERSON = "person"  # the only `checked_by` value that makes a row non-draft (A15.T1)
AGENT_ROLES = frozenset({"agent_curation", "ai_review"})  # these never confirm a row
QUOTE_REQUIRED_FROM = date(2026, 12, 5)  # agent_curation rows dated earlier are legacy (H14): warned, not failed


def kb_rule_problems(entries: Iterable[KbEntry]) -> tuple[list[str], list[str]]:
    """A15.2.4 rules. Returns (failures, warnings). HIGH confidence is not allowed for agent roles (needs `checked_by: person`; enforced for centres and for rows dated from 2026-12-05, older checklist rows are legacy); an `agent_curation`
    row needs a verbatim `quote` (legacy rows, undated or dated before 2026-12-05, only warn)."""
    fails: list[str] = []
    warns: list[str] = []
    entries = list(entries)
    fails.extend(_requirement_conflicts(entries))
    fails.extend(_free_movement_conflicts(entries))
    for e in entries:
        if (
            e.confidence is Confidence.HIGH and e.checked_by in AGENT_ROLES
            and (e.collection == "centres" or (e.last_checked is not None and e.last_checked >= QUOTE_REQUIRED_FROM))
        ):
            fails.append(f"{e.id}: confidence HIGH requires checked_by: person")
        if e.checked_by == "agent_curation":
            q = e.data.get("quote")
            if isinstance(q, str) and 0 < len(q) <= 240:
                continue
            if q is not None:
                fails.append(f"{e.id}: quote must be text of at most 240 characters")
            elif e.last_checked is None or e.last_checked < QUOTE_REQUIRED_FROM:
                warns.append(f"{e.id}: legacy agent_curation row without quote")
            else:
                fails.append(f"{e.id}: agent_curation row requires a verbatim quote")
    return fails, warns


def _req_destinations(e: KbEntry, schengen: frozenset[str]) -> set[str]:
    out: set[str] = set()
    for k in ("destination", "destinations", "destination_group"):
        v = e.data.get(k)
        for d in (v if isinstance(v, list) else [v]):
            if isinstance(d, str) and d.strip():
                out.add(d.strip().upper())
    if "SCHENGEN" in out:
        out |= set(schengen)
    return out


def _req_nationalities(e: KbEntry) -> set[str]:
    out: set[str] = set()
    for k in ("nationality", "nationalities"):
        v = e.data.get(k)
        for n in (v if isinstance(v, list) else [v]):
            if isinstance(n, str) and n.strip():
                out.add(n.strip().upper())
    return out


def _requirement_conflicts(entries: Iterable[KbEntry]) -> list[str]:
    """Two short-stay `requirements` rows that cover one destination and one nationality must give the same answer."""
    schengen = load_official_domains().schengen_members
    rows = [
        (e, _req_destinations(e, schengen), _req_nationalities(e), str(e.data.get("requirement", "")).upper())
        for e in entries
        if e.collection == "requirements" and str(e.data.get("purpose", "SHORT_STAY")).upper() == "SHORT_STAY"
    ]
    fails: list[str] = []
    for i, (a, dests_a, nats_a, req_a) in enumerate(rows):
        for b, dests_b, nats_b, req_b in rows[i + 1:]:
            if req_a == req_b or not (dests_a & dests_b):
                continue
            fails.extend(
                f"{a.id}: nationality {n} is also in {b.id} with a different requirement" for n in sorted(nats_a & nats_b)[:20]
            )
    return fails


def _free_movement_conflicts(entries: Iterable[KbEntry]) -> list[str]:
    """A short-stay list row that covers a free-movement destination (Schengen, IE, CY) may not contain a free-movement
    national: the rule answers it."""
    schengen = free_movement_destinations()
    nationals = free_movement_nationals()
    fails: list[str] = []
    for e in entries:
        if e.collection != "requirements" or str(e.data.get("purpose", "SHORT_STAY")).upper() != "SHORT_STAY":
            continue
        if not (_req_destinations(e, schengen) & schengen):
            continue
        fails.extend(
            f"{e.id}: nationality {n} has free movement in the EU/EEA/Swiss area; a list row cannot answer it"
            for n in sorted(_req_nationalities(e) & nationals)[:20]
        )
    return fails


def person_confirmed(entry: KbEntry) -> bool:
    """A15.T1. True unless an agent role (agent_curation / ai_review) is the only one that checked the row. Used for
    the application centre, where "confirmed" must never come from an agent. Other collections keep `effective_state`
    (marking every checklist row draft would turn all document statuses into VERIFY: not intended)."""
    return entry.checked_by not in AGENT_ROLES


def effective_state(entry: KbEntry, today: date | None = None, stale_days: int | None = None) -> Effective:
    # The entry requirement is the headline fact of the visa tab: a row that only an agent role checked is a draft
    # even when it carries a date (a printed `make curate-list` row must not read as reviewed). Checklist rows keep the
    # date rule only (see person_confirmed).
    if entry.last_checked is None or (entry.collection == "requirements" and entry.checked_by != PERSON):
        return Effective(DocStatus.VERIFY, Confidence.LOW, draft=True, stale=False)
    limit = stale_days if stale_days is not None else default_stale_days()
    age = ((today or date.today()) - entry.last_checked).days
    if age > limit:
        return Effective(DocStatus.VERIFY, entry.confidence, draft=False, stale=True)
    return Effective(entry.status_default, entry.confidence, draft=False, stale=False)


# ----------------------------------------------------------------------------- checksums


def pinned_checksums(base: Path) -> dict[str, str]:
    """Parse `data/CHECKSUMS` ('<sha256>  <name>' lines). Raises VisaKbError when unreadable or malformed."""
    try:
        lines = (base / "CHECKSUMS").read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise VisaKbError("CHECKSUMS file missing") from exc
    pinned: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 2:
            raise VisaKbError("malformed CHECKSUMS line")
        pinned[parts[1].lstrip("*")] = parts[0].lower()
    return pinned


def verified_bytes(base: Path, name: str, pinned: Mapping[str, str]) -> bytes:
    """File content, only if its SHA-256 equals the pinned one."""
    want = pinned.get(name)
    if not want:
        raise VisaKbError(f"no pinned checksum for {name}")
    try:
        raw = (base / name).read_bytes()
    except OSError as exc:
        raise VisaKbError(f"{name} unreadable") from exc
    if hashlib.sha256(raw).hexdigest() != want:
        raise VisaKbError(f"checksum mismatch for {name}")
    return raw


# ----------------------------------------------------------------------------- validation


def _walk_text(node: Any, key: str | None, where: str) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            _walk_text(v, str(k), where)
    elif isinstance(node, list):
        for v in node:
            _walk_text(v, key, where)
    elif isinstance(node, str) and key in _TEXT_KEYS:
        if len(node) > MAX_TEXT:
            raise VisaKbError(f"{where}: text field {key} longer than {MAX_TEXT} characters")
        if _TEXT_URL_RE.search(node):
            raise VisaKbError(f"{where}: text field {key} contains a URL or domain")


def _walk_numbers(node: Any, covered: bool, where: str) -> None:
    if isinstance(node, dict):
        covered = covered or bool(node.get("sources"))
        for k, v in node.items():
            if k in _NUMERIC_KEYS and v is not None and not isinstance(v, bool | dict | list):
                if not covered:
                    raise VisaKbError(f"{where}: numeric field {k} has no source")
            _walk_numbers(v, covered, where)
    elif isinstance(node, list):
        for v in node:
            _walk_numbers(v, covered, where)


def _check_url(url: Any, where: str, *, scope: tuple[str, str] | None = None) -> str:
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 500:
        raise VisaKbError(f"{where}: URL must be https")
    if classify(url) not in (Trust.GOVERNMENT, Trust.AUTHORIZED_PROVIDER):
        raise VisaKbError(f"{where}: URL is not on an official government or authorized provider domain")
    if scope is not None and scope_of(url, "", scope[1], scope[0]) is Scope.OTHER_COUNTRY:
        raise VisaKbError(f"{where}: URL belongs to another country pair")
    return url


def _as_date(v: Any, where: str) -> date | None:
    if v is None:
        return None
    if isinstance(v, date) and not hasattr(v, "hour"):
        return v
    raise VisaKbError(f"{where}: last_checked must be a date or null")


def _entry(file: str, coll: str, raw: Any, seen: set[str]) -> KbEntry:
    if not isinstance(raw, dict):
        raise VisaKbError(f"{file}/{coll}: entry is not a mapping")
    eid = raw.get("id")
    if not isinstance(eid, str) or not _ID_RE.fullmatch(eid):
        raise VisaKbError(f"{file}/{coll}: bad id")
    where = f"{file}:{eid}"
    if eid in seen:
        raise VisaKbError(f"{where}: duplicate id")
    seen.add(eid)

    own_url = raw.get("url") if coll == "sources" else None
    pair: tuple[str, str] | None = None
    if coll == "centres":
        res, dst = str(raw.get("residence", "")).upper(), str(raw.get("destination", "")).upper()
        if len(res) != 2 or len(dst) != 2:
            raise VisaKbError(f"{where}: residence and destination must be ISO2")
        pair = (res, dst)

    for k in _URL_KEYS:
        if raw.get(k) is not None:
            _check_url(raw[k], f"{where}.{k}")
    for k in _URL_LIST_KEYS:
        for u in raw.get(k) or []:
            _check_url(u, f"{where}.{k}", scope=pair)

    walk_in = raw.get("walk_in")
    if walk_in is not None:
        if coll != "centres" or not isinstance(walk_in, dict):
            raise VisaKbError(f"{where}: walk_in is only valid on a centre and must be a mapping")
        wtext = walk_in.get("text")
        if not isinstance(wtext, str) or not wtext.strip() or len(wtext) > 120:
            raise VisaKbError(f"{where}: walk_in.text must be 1 to 120 characters")
        _check_url(walk_in.get("source"), f"{where}.walk_in.source", scope=pair)

    srcs_raw = raw.get("sources")
    srcs: list[KbSource] = []
    if isinstance(srcs_raw, list):
        for s in srcs_raw:
            if not isinstance(s, dict):
                raise VisaKbError(f"{where}: bad source")
            url = _check_url(s.get("url"), f"{where}.sources")
            ref = s.get("ref")
            if ref is not None and (not isinstance(ref, str) or len(ref) > MAX_REF):
                raise VisaKbError(f"{where}: source ref too long")
            srcs.append(KbSource(url=url, ref=ref))
    elif srcs_raw is not None:
        raise VisaKbError(f"{where}: sources must be a list")
    if own_url is not None:
        srcs.append(KbSource(url=str(own_url)))  # a visa_sources entry is its own source
    if not srcs:
        raise VisaKbError(f"{where}: at least one source is required")

    try:
        conf = Confidence(str(raw.get("confidence", "LOW")))
        status = DocStatus(str(raw.get("status_default", "VERIFY")))
    except ValueError as exc:
        raise VisaKbError(f"{where}: bad confidence or status_default") from exc
    checked_by = raw.get("checked_by")
    if checked_by is not None and (not isinstance(checked_by, str) or len(checked_by) > 40):
        raise VisaKbError(f"{where}: checked_by must be a short role")

    _walk_text(raw, None, where)
    _walk_numbers(raw, bool(srcs_raw) or own_url is not None, where)
    return KbEntry(
        id=eid, file=file, collection=coll, sources=tuple(srcs), last_checked=_as_date(raw.get("last_checked"), where),
        checked_by=checked_by, confidence=conf, status_default=status, data=dict(raw),
    )


def load_kb(data_dir: Path | None = None) -> VisaKb:
    """Verify checksums, parse and validate all five files. Raises VisaKbError on any problem."""
    base = data_dir or _DATA_DIR
    pinned = pinned_checksums(base)
    entries: list[KbEntry] = []
    seen: set[str] = set()
    digest = hashlib.sha256()
    for file, colls in KB_FILES.items():
        raw = verified_bytes(base, file, pinned)
        digest.update(pinned[file].encode())
        try:
            doc = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise VisaKbError(f"{file}: invalid YAML") from exc
        if not isinstance(doc, dict) or doc.get("schema") != KB_SCHEMA_VERSION:
            raise VisaKbError(f"{file}: unsupported schema")
        unknown = set(doc) - {"schema", *colls}
        if unknown:
            raise VisaKbError(f"{file}: unknown top-level keys")
        for coll in colls:
            items = doc.get(coll)
            if items is None:
                items = []
            if not isinstance(items, list):
                raise VisaKbError(f"{file}: {coll} must be a list")
            entries.extend(_entry(file, coll, it, seen) for it in items)
    return VisaKb(entries=tuple(entries), version=digest.hexdigest()[:12], _by_id={e.id: e for e in entries})


@lru_cache
def _cached(data_dir: str | None) -> VisaKb | None:
    try:
        return load_kb(Path(data_dir) if data_dir else None)
    except VisaKbError:
        return None


def get_kb(data_dir: Path | None = None) -> VisaKb | None:
    """The verified KB, or None when it is disabled (fail closed). Cached per process and directory."""
    return _cached(str(data_dir) if data_dir else None)


def kb_unavailable_warning() -> tuple[str, str, str]:
    """(code, severity, message) for the MEDIUM warning the visa builder adds when `get_kb()` is None."""
    return (
        WARNING_KB_UNAVAILABLE,
        "MEDIUM",
        "The curated visa checklist data could not be loaded, so only official links are shown. Verify every requirement with the official source.",
    )

