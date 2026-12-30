"""Requirement classifier (docs/process/PLAN_AMENDMENT_VISA.md A3.2.6, A3.4.7). Pure: no network, no LLM.

Per traveller (nationalities, destination, residence), returns the entry type, where it came from and the
`checklist_kind` it selects. Source order for one (nationality, destination) pair:

1. live fetched official text supplied by the caller (origin FETCHED): visa rules change daily, so a live read wins
   over any curated entry it contradicts (the conflict is reported);
2. a fresh curated official entry in `visa_requirements.yaml` (origin CURATED);
3. a stale or draft curated entry, or one backed by a source the live check found CHANGED (origin CURATED,
   confidence LOW, statuses capped at VERIFY);
3b. (A6) RESEARCHED_OFFICIAL: found this job on a government page by `tools.entry_research`; it ranks above 3, is never
   HIGH, never sets a channel; an LLM-read value keeps `verify_cap`, a rule-extracted one does not;
4. the bundled indicative dataset through `passport_index.resolve_entry` (origin DATASET, MEDIUM at most, never HIGH,
   never raises a document to REQUIRED on its own);
5. nothing: UNKNOWN, "Not found, verify at the official source".

When an official value (1 to 3) disagrees with the dataset the official value wins and `VISA_DATA_CONFLICT` is added
(by `resolve_entry`). Several nationalities: the most favourable known type wins (A3.2.6 order).

Curated `requirements` entry shape (in `visa_requirements.yaml`; common KB fields apply):

    id: req.lb.schengen
    nationality: LB                  # or nationalities: [LB, ...]
    destination: SCHENGEN            # ISO2, or SCHENGEN for every Schengen member, or destinations: [FR, DE]
    purpose: SHORT_STAY              # optional, only SHORT_STAY is used
    requirement: VISA_REQUIRED       # an EntryType value
    visa_type: "Schengen C"          # optional text
    max_stay_days: 90                # optional number (the entry's sources cover it)
    residence_deltas: [{text: "..."}]  # optional notes, shown as notes only; they never change the type
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.models.common import ChecklistKind, Confidence, FactOrigin, FactRef, FactSourceKind
from app.services.free_movement import free_movement
from app.services.link_policy import load_official_domains, make_source, normalize_url
from app.services.passport_index import (
    EntryResolution,
    EntryType,
    EntryValue,
    EntryWarning,
    NationalityResult,
    PassportIndex,
    get_passport_index,
    resolve_entry,
)
from app.services.visa_kb import PERSON, KbEntry, VisaKb, effective_state, get_kb

SCHENGEN = "SCHENGEN"
W_NOT_ADMITTED = "ENTRY_NOT_ADMITTED"
HEADER_UNKNOWN = "If a visa is required, prepare the following"
LABEL_UNKNOWN = "Entry rule not confirmed, check the official source"
HEADER_RESEARCHED_LLM = (
    "Entry type read automatically from an official page on {date}, please confirm. "
    "If a visa is required, this is the usual document pack."
)
TEXT_TABLE_MISSING = "This installation does not include a passport-index table, so we searched official pages for this rule."
TEXT_TABLE_MISSING_NO_SEARCH = "This installation does not include a passport-index table. Confirm the entry rule on the official source."

CHECKLIST_KIND: dict[EntryType, ChecklistKind] = {
    EntryType.VISA_FREE: ChecklistKind.VISA_FREE_ENTRY,
    EntryType.ETA_REQUIRED: ChecklistKind.ETA_EVISA_PORTAL,
    EntryType.EVISA: ChecklistKind.ETA_EVISA_PORTAL,
    EntryType.VISA_ON_ARRIVAL: ChecklistKind.ARRIVAL_VISA,
    EntryType.VISA_REQUIRED: ChecklistKind.CONSULAR_VISA,
    EntryType.NO_ADMISSION: ChecklistKind.NO_ADMISSION,
    EntryType.NOT_REQUIRED_RESIDENT: ChecklistKind.CITIZEN,
    EntryType.UNKNOWN: ChecklistKind.UNKNOWN,
}

_FRESH, _FETCHED, _STALE, _RULE, _RESEARCHED = "fresh", "fetched", "stale", "rule", "researched"


def checklist_kind_for(entry_type: EntryType) -> ChecklistKind:
    return CHECKLIST_KIND[entry_type]


_CONF_RANK = {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}


@dataclass(frozen=True)
class FetchedEntry:
    """A fetched official confirmation of one (nationality, destination) entry type, built by the caller."""

    value: EntryValue
    fact: FactRef


@dataclass(frozen=True)
class TravellerClassification:
    entry_type: EntryType
    checklist_kind: ChecklistKind
    max_stay_days: int | None
    visa_type: str | None
    best_nationality: str | None
    origin: FactOrigin | None  # None only for UNKNOWN
    confidence: Confidence
    fact: FactRef | None  # provenance of the entry type (CURATED, FETCHED, DATASET or RULE); None for UNKNOWN
    indicative: bool  # the type comes from the dataset: never labelled official
    verify_cap: bool  # every checklist status must be capped at VERIFY
    header: str | None  # checklist header text for the dataset and UNKNOWN cases
    label: str  # short "Entry at a glance" label for UNKNOWN ("Not found, verify at the official source")
    stale: bool
    data_date: date | None  # dataset date when the type is indicative
    entry_id: str | None  # KB entry id of the curated winner
    by_nationality: tuple[NationalityResult, ...]
    incomplete: bool  # at least one nationality is UNKNOWN
    warnings: tuple[EntryWarning, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)  # curated residence_delta texts, notes only


# ----------------------------------------------------------------------------- curated lookup


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    items = v if isinstance(v, list) else [v]
    return [str(x).strip().upper() for x in items if str(x).strip()]


def _covers_destination(entry: KbEntry, destination: str, schengen: frozenset[str]) -> bool:
    dests = (
        _as_list(entry.data.get("destination"))
        + _as_list(entry.data.get("destinations"))
        + _as_list(entry.data.get("destination_group"))  # the seed uses `destination_group: SCHENGEN`
    )
    if destination in dests:
        return True
    return SCHENGEN in dests and destination in schengen


def _entry_value(entry: KbEntry) -> EntryValue | None:
    try:
        et = EntryType(str(entry.data.get("requirement", "")).strip().upper())
    except ValueError:
        return None
    days = entry.data.get("max_stay_days", entry.data.get("max_stay"))
    if isinstance(days, dict):  # seed shape: max_stay: {days: 90, period_days: 180}
        days = days.get("days")
    stay = days if isinstance(days, int) and not isinstance(days, bool) and 0 < days <= 3650 else None
    return EntryValue(et, stay)


def curated_entries(kb: VisaKb | None, destination: str) -> dict[str, list[KbEntry]]:
    """nationality ISO2 -> curated SHORT_STAY `requirements` entries that cover `destination`."""
    out: dict[str, list[KbEntry]] = {}
    if kb is None:
        return out
    dest = destination.strip().upper()
    schengen = load_official_domains().schengen_members
    for e in kb.collection("requirements"):
        if str(e.data.get("purpose", "SHORT_STAY")).upper() != "SHORT_STAY":
            continue
        if _entry_value(e) is None or not _covers_destination(e, dest, schengen):
            continue
        for nat in _as_list(e.data.get("nationality")) + _as_list(e.data.get("nationalities")):
            out.setdefault(nat, []).append(e)
    return out


def _curated_fact(entry: KbEntry, today: date, stale_days: int | None) -> tuple[FactRef, bool]:
    """(FactRef, fresh). Draft or stale entries are LOW confidence and flagged stale."""
    eff = effective_state(entry, today=today, stale_days=stale_days)
    fresh = not eff.draft and not eff.stale
    src = entry.sources[0] if entry.sources else None
    source = make_source(src.url, str(entry.data.get("title") or "Official source")) if src is not None else None
    fact = FactRef(
        origin=FactOrigin.CURATED,
        source_id=entry.id,
        source=source,
        last_checked=entry.last_checked,
        confidence=Confidence(entry.confidence.value) if fresh else Confidence.LOW,
        stale=eff.stale,
        draft=eff.draft,
    )
    return fact, fresh


def _best_curated(entries: Sequence[KbEntry], today: date, stale_days: int | None) -> KbEntry:
    """Fresh first, then the most recently checked."""
    def rank(e: KbEntry) -> tuple[int, int]:
        eff = effective_state(e, today=today, stale_days=stale_days)
        return (0 if not eff.draft and not eff.stale else 1, -(e.last_checked or date.min).toordinal())

    return min(entries, key=rank)


# ----------------------------------------------------------------------------- classification

_AUTO: Any = object()


def classify_traveller(
    nationalities: Iterable[str],
    destination: str,
    *,
    kb: VisaKb | None | Any = _AUTO,
    index: PassportIndex | None | Any = _AUTO,
    fetched: Mapping[tuple[str, str], FetchedEntry] | None = None,
    researched: Mapping[tuple[str, str], Any] | None = None,
    residence_country: str | None = None,
    residence_status: Any = None,
    prior_visas: Iterable[Any] = (),
    today: date | None = None,
    stale_days: int | None = None,
    stale_months: int | None = None,
    changed: Collection[str] | None = None,
) -> TravellerClassification:
    """Entry type, provenance and checklist kind for one traveller. `kb`/`index` default to the verified bundled data."""
    kb_ = get_kb() if kb is _AUTO else kb
    idx = get_passport_index() if index is _AUTO else index
    day = today or date.today()
    dest = destination.strip().upper()
    nats = list(dict.fromkeys(n.strip().upper() for n in nationalities if n and n.strip()))

    cur_map = curated_entries(kb_, dest)
    changed_set = frozenset(changed or ())
    curated: dict[tuple[str, str], EntryValue] = {}
    meta: dict[str, tuple[str, KbEntry | FetchedEntry | None]] = {}
    for n in nats:
        if n == dest:  # own country: a rule, not a sourced fact
            curated[(n, dest)] = EntryValue(EntryType.NOT_REQUIRED_RESIDENT)
            meta[n] = (_RULE, None)
            continue
        if free_movement(n, dest):  # EU/EEA/Swiss citizen inside Schengen: a rule, like the own country
            curated[(n, dest)] = EntryValue(EntryType.NOT_REQUIRED_RESIDENT)
            meta[n] = (_RULE, None)
            continue
        entries = cur_map.get(n, [])
        best = _best_curated(entries, day, stale_days) if entries else None
        eff = effective_state(best, today=day, stale_days=stale_days) if best is not None else None
        fresh = eff is not None and not eff.draft and not eff.stale and not _is_changed(best, changed_set)
        fe = (fetched or {}).get((n, dest))
        re_ = _official_researched((researched or {}).get((n, dest)))
        if fe is not None:
            curated[(n, dest)] = fe.value
            meta[n] = (_FETCHED, fe)
        elif best is not None and fresh:
            value = _entry_value(best)
            if value is not None:
                curated[(n, dest)] = value
                meta[n] = (_FRESH, best)
        elif re_ is not None:  # A6.1 ladder: RESEARCHED_OFFICIAL beats stale/draft curated, the dataset and UNKNOWN
            curated[(n, dest)] = re_.value
            meta[n] = (_RESEARCHED, re_)
        elif best is not None:
            value = _entry_value(best)
            if value is not None:
                curated[(n, dest)] = value
                meta[n] = (_STALE, best)

    res: EntryResolution = resolve_entry(
        nats, dest, index=idx, curated=curated, residence_country=residence_country, residence_status=residence_status,
        prior_visas=prior_visas, today=day, stale_months=stale_months,
    )
    warnings = [_table_text(w, researched is not None) for w in res.warnings]
    if any(m[0] == _RULE for m in meta.values()):  # a rule answers: a missing passport-index table is beside the point
        warnings = [w for w in warnings if w.code != "ENTRY_DATA_UNAVAILABLE"]
    if not any(m[0] == _RULE for m in meta.values()):  # a rule answers for this traveller: no list row to contradict
        warnings.extend(_official_conflicts(nats, meta, fetched, dest, cur_map, day, stale_days))
        warnings.extend(_researched_conflicts(nats, meta, researched, dest, cur_map, day, stale_days))

    return _build(res, meta, idx, warnings, day, stale_days)


def _official_researched(entry: Any) -> Any:
    """Only a RESEARCHED fact found on an official page is usable here (never SECONDARY)."""
    if entry is None:
        return None
    fact = getattr(entry, "fact", None)
    if fact is None or fact.origin is not FactOrigin.RESEARCHED or fact.source_kind is not FactSourceKind.OFFICIAL:
        return None
    return entry


def _table_text(w: EntryWarning, searched: bool) -> EntryWarning:
    if w.code != "ENTRY_DATA_UNAVAILABLE":
        return w
    return EntryWarning(w.code, w.severity, TEXT_TABLE_MISSING if searched else TEXT_TABLE_MISSING_NO_SEARCH)


def _researched_conflicts(
    nats: Sequence[str], meta: Mapping[str, tuple[str, Any]], researched: Mapping[tuple[str, str], Any] | None, dest: str,
    cur_map: Mapping[str, list[KbEntry]], day: date, stale_days: int | None,
) -> list[EntryWarning]:
    """A researched value that disagrees with a curated entry loses (curated wins, or the stale entry is outranked): INFO,
    or MEDIUM when the winner is a row a person confirmed (the live page may show a rule change)."""
    out: list[EntryWarning] = []
    for n in nats:
        re_ = _official_researched((researched or {}).get((n, dest)))
        entries = cur_map.get(n)
        if re_ is None or not entries:
            continue
        cur = _entry_value(_best_curated(entries, day, stale_days))
        if cur is not None and cur.entry_type is not re_.value.entry_type:
            kind, row = meta.get(n, ("", None))
            src = "The page you pasted" if getattr(re_.fact, "via_paste", False) else "An official page found by search"
            head = (f"{src} says {re_.value.entry_type.value}; our reviewed list says "
                    f"{cur.entry_type.value}. The conflict was kept visible and ")
            if kind == _FRESH and getattr(row, "checked_by", None) == PERSON:  # a person confirmed it: it stays, the traveller is warned
                out.append(EntryWarning(
                    "VISA_DATA_CONFLICT", "MEDIUM",
                    head + "our reviewed list applies; the rule may have changed, so check the official source before you travel.",
                ))
                continue
            winner = "our reviewed list applies" if kind == _FRESH else (
                "the page you pasted applies" if getattr(re_.fact, "via_paste", False) else "the official page found by search applies")
            out.append(EntryWarning("VISA_DATA_CONFLICT", "INFO", head + f"{winner}; verify on the official source."))
    return out


def _official_conflicts(
    nats: Sequence[str],
    meta: Mapping[str, tuple[str, KbEntry | FetchedEntry | None]],
    fetched: Mapping[tuple[str, str], FetchedEntry] | None,
    dest: str,
    cur_map: Mapping[str, list[KbEntry]],
    day: date,
    stale_days: int | None,
) -> list[EntryWarning]:
    """Live fetched text that disagrees with a curated entry: the live value wins and the user is told."""
    out: list[EntryWarning] = []
    for n in nats:
        fe = (fetched or {}).get((n, dest))
        entries = cur_map.get(n)
        if fe is None or not entries or meta.get(n, ("", None))[0] != _FETCHED:
            continue
        cur = _entry_value(_best_curated(entries, day, stale_days))
        if cur is not None and cur.entry_type is not fe.value.entry_type:
            out.append(EntryWarning(
                "VISA_DATA_CONFLICT", "MEDIUM",
                f"The official page read live says {fe.value.entry_type.value}; our curated entry says "
                f"{cur.entry_type.value}. The live official page applies; verify on the official source.",
            ))
    return out


def _is_changed(entry: KbEntry | None, changed: frozenset[str]) -> bool:
    """True when the entry is backed by a source the live check found OK_CHANGED (by source id or normalised URL)."""
    if entry is None or not changed:
        return False
    ids = {str(i) for i in (entry.data.get("source_ids") or [])}
    urls = {normalize_url(s.url) for s in entry.sources}
    return bool(ids & changed) or bool(urls & changed)


def _build(
    res: EntryResolution,
    meta: Mapping[str, tuple[str, KbEntry | FetchedEntry | None]],
    idx: PassportIndex | None,
    warnings: list[EntryWarning],
    day: date,
    stale_days: int | None,
) -> TravellerClassification:
    et = res.entry_type
    kind = checklist_kind_for(et)
    best = res.best_nationality
    entry_id: str | None = None
    notes: tuple[str, ...] = ()
    fact: FactRef | None = None
    origin: FactOrigin | None = None
    confidence = Confidence.LOW
    verify_cap = False
    indicative = False
    header: str | None = None
    visa_type: str | None = None

    if et is EntryType.UNKNOWN or best is None:
        verify_cap, header = True, HEADER_UNKNOWN
    elif res.origin == "DATASET":
        indicative, origin, confidence = True, FactOrigin.DATASET, Confidence.MEDIUM
        header = f"Based on indicative data: {et.value}. Confirm on the official source."
        fact = FactRef(
            origin=FactOrigin.DATASET, source_id="passport_index", source=None,
            last_checked=res.data_date, confidence=Confidence.MEDIUM, stale=res.stale,
        )
    else:
        how, ref = meta.get(best, (_STALE, None))
        if how == _RULE:
            origin, confidence = FactOrigin.RULE, Confidence.HIGH
            fact = FactRef(origin=FactOrigin.RULE, source_id=None, source=None, last_checked=None, confidence=Confidence.HIGH)
        elif how == _RESEARCHED and ref is not None:
            rfact: FactRef = ref.fact  # type: ignore[union-attr]  # a ResearchedEntry (duck-typed, see _official_researched)
            origin, fact, confidence = FactOrigin.RESEARCHED, rfact, min(rfact.confidence, Confidence.MEDIUM, key=_CONF_RANK.__getitem__)
            if getattr(ref, "via_llm", False):  # read by the LLM fallback: every status stays capped at VERIFY
                verify_cap = True
                header = HEADER_RESEARCHED_LLM.format(date=(rfact.last_checked or day).isoformat())
        elif how == _FETCHED and isinstance(ref, FetchedEntry):
            origin, fact, confidence = FactOrigin.FETCHED, ref.fact, ref.fact.confidence
        elif isinstance(ref, KbEntry):
            fact, fresh = _curated_fact(ref, day, stale_days)
            if how == _STALE and fresh:  # fresh by date, but its source changed on the live check: downgrade
                fresh = False
                fact = fact.model_copy(update={"confidence": Confidence.LOW, "stale": True})
            origin, confidence, verify_cap = FactOrigin.CURATED, fact.confidence, not fresh
            entry_id = ref.id
            vt = ref.data.get("visa_type")
            visa_type = str(vt)[:80] if vt else None
            notes = tuple(
                str(d["text"])[:300] for d in (ref.data.get("residence_deltas") or []) if isinstance(d, dict) and d.get("text")
            )
        if verify_cap and header is None:
            header = "Official data for this entry type is a draft, out of date or its source page changed. Verify every item on the official source."

    if et is EntryType.NO_ADMISSION:
        who = "the indicative Passport Index dataset" if indicative else "the official source"
        warnings.append(EntryWarning(
            W_NOT_ADMITTED, "HIGH",
            f"Entry appears not to be possible with this passport according to {who}. Verify with the official source before planning.",
        ))

    return TravellerClassification(
        entry_type=et, checklist_kind=kind, max_stay_days=res.max_stay_days, visa_type=visa_type, best_nationality=best,
        origin=origin, confidence=confidence, fact=fact, indicative=indicative, verify_cap=verify_cap, header=header,
        label=LABEL_UNKNOWN if et is EntryType.UNKNOWN else et.value, stale=res.stale or bool(fact and fact.stale),
        data_date=res.data_date if indicative else None, entry_id=entry_id, by_nationality=res.by_nationality,
        incomplete=res.incomplete, warnings=tuple(warnings), notes=notes,
    )


@dataclass(frozen=True)
class TravellerInput:
    """Only what classification may know: no names, no dates of birth."""

    ref: str
    nationalities: tuple[str, ...]
    residence_country: str | None = None
    residence_status: Any = None
    prior_visas: tuple[Any, ...] = ()


def classify_party(
    travellers: Sequence[TravellerInput],
    destination: str,
    *,
    kb: VisaKb | None | Any = _AUTO,
    index: PassportIndex | None | Any = _AUTO,
    fetched: Mapping[tuple[str, str], FetchedEntry] | None = None,
    researched: Mapping[tuple[str, str], Any] | None = None,
    today: date | None = None,
    stale_days: int | None = None,
    stale_months: int | None = None,
    changed: Collection[str] | None = None,
) -> dict[str, TravellerClassification]:
    """One classification per traveller ref. Identical inputs are computed once."""
    kb_ = get_kb() if kb is _AUTO else kb
    idx = get_passport_index() if index is _AUTO else index
    memo: dict[tuple[Any, ...], TravellerClassification] = {}
    out: dict[str, TravellerClassification] = {}
    for t in travellers:
        key = (t.nationalities, t.residence_country, str(t.residence_status), tuple((str(v.country), bool(v.refused)) for v in t.prior_visas))
        if key not in memo:
            memo[key] = classify_traveller(
                t.nationalities, destination, kb=kb_, index=idx, fetched=fetched, researched=researched,
                residence_country=t.residence_country,
                residence_status=t.residence_status, prior_visas=t.prior_visas, today=today, stale_days=stale_days,
                stale_months=stale_months, changed=changed,
            )
        out[t.ref] = memo[key]
    return out
