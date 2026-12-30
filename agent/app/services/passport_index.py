"""Indicative entry-type lookup (docs/process/PLAN_AMENDMENT_VISA.md A3.2.8). Nationality only, never official.

Reads an optional bundled tidy CSV (`passport,destination,requirement`, ISO2 codes) plus its licence and meta files from
`data/`, all three pinned in `data/CHECKSUMS`. The files are NOT shipped until the user approves the dataset; with the
files absent, unpinned, mismatching or invalid the lookup is disabled (`get_passport_index()` returns None) and the
caller adds the INFO warning `ENTRY_DATA_UNAVAILABLE`. Nothing here touches the network and nothing fetches the
upstream site.

`EntryType` mirrors `models.sections.Requirement` string values plus `NO_ADMISSION` (the contract 1.3 addition), so a
caller can convert with `Requirement(entry_type.value)` once that enum has the value.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.services.link_policy import load_official_domains
from app.services.visa_kb import VisaKbError, pinned_checksums, verified_bytes

_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
CSV_FILE = "passport_index.csv"
LICENCE_FILE = "passport_index.LICENSE"
META_FILE = "passport_index.meta.yaml"
DATA_FILES = (CSV_FILE, LICENCE_FILE, META_FILE)
MAX_ROWS = 100_000
_ISO2 = re.compile(r"^[A-Z]{2}$")
_META_KEYS = ("source_repo", "commit_sha", "file_url", "data_date", "downloaded_on", "rows", "licence", "upstream", "upstream_terms_verified")

W_UNAVAILABLE = "ENTRY_DATA_UNAVAILABLE"
W_STALE = "ENTRY_DATA_STALE"
W_RESIDENCE = "RESIDENCE_MAY_CHANGE_RULE"
W_CONFLICT = "VISA_DATA_CONFLICT"

# Residence countries (and prior-visa countries) that can change the nationality-based rule.
RESIDENCE_RULE_COUNTRIES = frozenset({"GB", "US", "CA", "AE", "SA", "QA", "KW", "BH", "OM"})


class PassportIndexError(RuntimeError):
    pass


class EntryType(StrEnum):
    VISA_FREE = "VISA_FREE"
    VISA_ON_ARRIVAL = "VISA_ON_ARRIVAL"
    EVISA = "EVISA"
    ETA_REQUIRED = "ETA_REQUIRED"
    VISA_REQUIRED = "VISA_REQUIRED"
    NO_ADMISSION = "NO_ADMISSION"
    NOT_REQUIRED_RESIDENT = "NOT_REQUIRED_RESIDENT"
    UNKNOWN = "UNKNOWN"


# Most favourable first (A3.2.6). NO_ADMISSION is the least favourable. UNKNOWN is never "favourable".
FAVOURABLE_ORDER: tuple[EntryType, ...] = (
    EntryType.NOT_REQUIRED_RESIDENT, EntryType.VISA_FREE, EntryType.ETA_REQUIRED,
    EntryType.VISA_ON_ARRIVAL, EntryType.EVISA, EntryType.VISA_REQUIRED, EntryType.NO_ADMISSION,
)
_RANK = {t: i for i, t in enumerate(FAVOURABLE_ORDER)}

_WORDS: dict[str, EntryType] = {
    "visa free": EntryType.VISA_FREE,
    "visa on arrival": EntryType.VISA_ON_ARRIVAL,
    "e-visa": EntryType.EVISA,
    "evisa": EntryType.EVISA,
    "eta": EntryType.ETA_REQUIRED,
    "visa required": EntryType.VISA_REQUIRED,
    "no admission": EntryType.NO_ADMISSION,
}


@dataclass(frozen=True)
class EntryValue:
    entry_type: EntryType
    max_stay_days: int | None = None


def map_value(raw: str, passport: str, destination: str) -> EntryValue:
    """A3.2.8 mapping. Anything unrecognised (for example 'covid ban') is UNKNOWN."""
    v = raw.strip().lower()
    if v == "-1":  # own-country convention: only valid when passport == destination
        return EntryValue(EntryType.NOT_REQUIRED_RESIDENT) if passport == destination else EntryValue(EntryType.UNKNOWN)
    if v.isascii() and v.isdigit():
        n = int(v)
        return EntryValue(EntryType.VISA_FREE, n) if 0 < n <= 3650 else EntryValue(EntryType.UNKNOWN)
    return EntryValue(_WORDS.get(v, EntryType.UNKNOWN))


@dataclass(frozen=True)
class PassportIndexMeta:
    source_repo: str
    commit_sha: str
    file_url: str
    data_date: date
    downloaded_on: date
    rows: int
    licence: str
    upstream: str
    upstream_terms_verified: bool


@dataclass(frozen=True)
class EntryLookup:
    nationality: str
    destination: str
    entry_type: EntryType
    max_stay_days: int | None
    raw: str


@dataclass(frozen=True)
class PassportIndex:
    meta: PassportIndexMeta
    _rows: dict[tuple[str, str], str] = field(repr=False, compare=False)

    def lookup(self, nationality: str, destination: str) -> EntryLookup | None:
        """The mapped row, or None when the pair is not in the dataset."""
        n, d = nationality.strip().upper(), destination.strip().upper()
        raw = self._rows.get((n, d))
        if raw is None:
            return None
        val = map_value(raw, n, d)
        return EntryLookup(n, d, val.entry_type, val.max_stay_days, raw)

    def __len__(self) -> int:
        return len(self._rows)


# ----------------------------------------------------------------------------- loading


def _meta(raw: bytes) -> PassportIndexMeta:
    try:
        doc = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise PassportIndexError("meta file is not valid YAML") from exc
    if not isinstance(doc, dict) or any(k not in doc for k in _META_KEYS):
        raise PassportIndexError("meta file is missing required keys")
    try:
        data_date, downloaded = doc["data_date"], doc["downloaded_on"]
        if not isinstance(data_date, date) or not isinstance(downloaded, date):
            raise ValueError
        if not isinstance(doc["upstream_terms_verified"], bool) or not isinstance(doc["rows"], int):
            raise ValueError
        return PassportIndexMeta(
            source_repo=str(doc["source_repo"]), commit_sha=str(doc["commit_sha"]), file_url=str(doc["file_url"]),
            data_date=data_date, downloaded_on=downloaded, rows=doc["rows"], licence=str(doc["licence"]),
            upstream=str(doc["upstream"]), upstream_terms_verified=doc["upstream_terms_verified"],
        )
    except ValueError as exc:
        raise PassportIndexError("meta file has bad values") from exc


def _rows(raw: bytes) -> dict[tuple[str, str], str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PassportIndexError("csv is not UTF-8") from exc
    reader = csv.reader(io.StringIO(text))
    header = next(reader, None)
    if header is None or [h.strip().lower() for h in header] != ["passport", "destination", "requirement"]:
        raise PassportIndexError("unexpected csv header")
    out: dict[tuple[str, str], str] = {}
    for i, row in enumerate(reader, start=2):
        if not row:
            continue
        if i > MAX_ROWS + 1 or len(row) != 3:
            raise PassportIndexError("csv too large or malformed row")
        p, d, v = row[0].strip().upper(), row[1].strip().upper(), row[2].strip()
        if not _ISO2.fullmatch(p) or not _ISO2.fullmatch(d) or not v or len(v) > 40:
            raise PassportIndexError("csv row failed validation")
        if (p, d) in out:
            raise PassportIndexError("duplicate csv pair")
        out[(p, d)] = v
    return out


def load_passport_index(data_dir: Path | None = None) -> PassportIndex:
    """Verify checksums, parse and validate. Raises PassportIndexError (also for missing files)."""
    base = data_dir or _DATA_DIR
    try:
        pinned = pinned_checksums(base)
        blobs = {name: verified_bytes(base, name, pinned) for name in DATA_FILES}
    except VisaKbError as exc:
        raise PassportIndexError(str(exc)) from exc
    if not blobs[LICENCE_FILE].strip():
        raise PassportIndexError("licence file is empty")
    meta = _meta(blobs[META_FILE])
    rows = _rows(blobs[CSV_FILE])
    if meta.rows != len(rows):
        raise PassportIndexError("meta row count does not match the csv")
    return PassportIndex(meta=meta, _rows=rows)


@lru_cache
def _cached(data_dir: str | None) -> PassportIndex | None:
    try:
        return load_passport_index(Path(data_dir) if data_dir else None)
    except PassportIndexError:
        return None


def entry_table_status(data_dir: Path | None = None) -> str:
    """ok when the verified offline entry-type table loaded, else missing (reported by /healthz, A7.9)."""
    return "ok" if get_passport_index(data_dir) is not None else "missing"


def get_passport_index(data_dir: Path | None = None) -> PassportIndex | None:
    """The verified dataset, or None when it is disabled (absent, unpinned, mismatching or invalid)."""
    return _cached(str(data_dir) if data_dir else None)


# ----------------------------------------------------------------------------- staleness


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + (d.month - 1) + months, 12)
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError("unreachable")  # pragma: no cover


def is_stale(data_date: date, today: date | None = None, stale_months: int | None = None) -> bool:
    months = stale_months if stale_months is not None else _default_stale_months()
    return (today or date.today()) > add_months(data_date, months)


def _default_stale_months() -> int:
    try:
        from app.config import get_settings

        return int(get_settings().passport_index_stale_months)
    except Exception:  # settings need env secrets
        return 6


# ----------------------------------------------------------------------------- residence warning


def residence_may_change_rule(
    residence_country: str, residence_status: Any, prior_visas: Iterable[Any] = (), schengen_members: Iterable[str] | None = None
) -> bool:
    """True when residence or held visas may change a nationality-based rule (A3.2.8).

    `residence_status` is a ResidenceStatus or its string; `prior_visas` items need `.country` and `.refused`.
    """
    members = frozenset(schengen_members) if schengen_members is not None else load_official_domains().schengen_members
    special = members | RESIDENCE_RULE_COUNTRIES
    status = str(getattr(residence_status, "value", residence_status)).upper()
    if status != "CITIZEN" or residence_country.upper() in special:
        return True
    return any(not getattr(v, "refused", False) and str(v.country).upper() in special for v in prior_visas)


# ----------------------------------------------------------------------------- per traveller resolution


@dataclass(frozen=True)
class NationalityResult:
    nationality: str
    entry_type: EntryType
    max_stay_days: int | None
    origin: str  # "CURATED" | "DATASET" | "NONE"


@dataclass(frozen=True)
class EntryWarning:
    code: str
    severity: str  # "INFO" | "MEDIUM" | "HIGH"
    message: str


@dataclass(frozen=True)
class EntryResolution:
    entry_type: EntryType
    max_stay_days: int | None
    best_nationality: str | None
    origin: str  # "CURATED" | "DATASET" | "NONE"
    by_nationality: tuple[NationalityResult, ...]
    incomplete: bool  # at least one nationality is UNKNOWN
    stale: bool
    data_date: date | None
    warnings: tuple[EntryWarning, ...]


def _better(a: NationalityResult, b: NationalityResult) -> bool:
    """True when `a` is more favourable than `b` (ties: curated first, then the longer stay)."""
    ra, rb = _RANK[a.entry_type], _RANK[b.entry_type]
    if ra != rb:
        return ra < rb
    if (a.origin == "CURATED") != (b.origin == "CURATED"):
        return a.origin == "CURATED"
    return (a.max_stay_days or 0) > (b.max_stay_days or 0)


def resolve_entry(
    nationalities: Iterable[str],
    destination: str,
    *,
    index: PassportIndex | None,
    curated: Mapping[tuple[str, str], EntryValue] | None = None,
    residence_country: str | None = None,
    residence_status: Any = None,
    prior_visas: Iterable[Any] = (),
    today: date | None = None,
    stale_months: int | None = None,
) -> EntryResolution:
    """Entry type for one traveller: curated entry first, then the dataset, else UNKNOWN. Pure, no network.

    `curated` maps (nationality, destination) to a fresh official value (V5 supplies it); a conflicting dataset row
    adds `VISA_DATA_CONFLICT` and the curated value wins.
    """
    dest = destination.strip().upper()
    nats = list(dict.fromkeys(n.strip().upper() for n in nationalities))
    warnings: list[EntryWarning] = []
    results: list[NationalityResult] = []
    used_dataset = False
    for n in nats:
        cur = (curated or {}).get((n, dest))
        row = index.lookup(n, dest) if index is not None else None
        if cur is not None:
            results.append(NationalityResult(n, cur.entry_type, cur.max_stay_days, "CURATED"))
            if row is not None and row.entry_type is not EntryType.UNKNOWN and row.entry_type is not cur.entry_type:
                warnings.append(EntryWarning(
                    W_CONFLICT, "INFO",
                    f"The indicative dataset says {row.entry_type.value}; the official source says {cur.entry_type.value}. The official source applies.",
                ))
        elif row is not None and row.entry_type is not EntryType.UNKNOWN:
            used_dataset = True
            results.append(NationalityResult(n, row.entry_type, row.max_stay_days, "DATASET"))
        else:
            results.append(NationalityResult(n, EntryType.UNKNOWN, None, "NONE"))

    if index is None:
        warnings.append(EntryWarning(W_UNAVAILABLE, "INFO", "This installation does not include a passport-index table. Confirm the entry rule on the official source."))
    stale = False
    data_date = index.meta.data_date if index is not None else None
    if used_dataset and index is not None and is_stale(index.meta.data_date, today, stale_months):
        stale = True
        warnings.append(EntryWarning(W_STALE, "INFO", "The indicative entry-type data may be out of date. Confirm on the official source."))
    if residence_country is not None and residence_status is not None and residence_may_change_rule(residence_country, residence_status, prior_visas):
        warnings.append(EntryWarning(
            W_RESIDENCE, "MEDIUM",
            "Your residence permit or the visas you hold may change this rule; check the official source.",
        ))

    best: NationalityResult | None = None
    for r in results:
        if r.entry_type is EntryType.UNKNOWN:
            continue
        if best is None or _better(r, best):
            best = r
    unknown_any = any(r.entry_type is EntryType.UNKNOWN for r in results)
    if best is None:
        return EntryResolution(EntryType.UNKNOWN, None, None, "NONE", tuple(results), unknown_any, False, data_date, tuple(warnings))
    return EntryResolution(
        best.entry_type, best.max_stay_days, best.nationality, best.origin, tuple(results), unknown_any,
        stale and best.origin == "DATASET", data_date, tuple(warnings),
    )
