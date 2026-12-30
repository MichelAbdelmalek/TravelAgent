"""Personalised visa checklist engine (docs/process/PLAN_AMENDMENT_VISA.md A3.4). Pure: no network, no LLM, no clock except `today`.

Inputs are server-side facts that are already in `PlanRequest` / `TripBrief` (no names, no dates of birth, no free
text), the per-traveller classification (`visa_requirements.classify_party`), the resolved application centre
(`visa_centres.resolve_centre`), the live-check result (`tools.visa_research`) and the curated KB (`visa_kb`).

Status rules (A3.4.2, "the code never sets REQUIRED from anything but a fresh curated entry or a fetched
confirmation"): the KB `status_default` when the entry is dated and fresh; VERIFY for a draft or stale entry, for an
entry backed by a source the live check found CHANGED, and for every item when the traveller's classification says
`verify_cap` (requirement UNKNOWN, draft or changed entry data) or the destination rule set is a link-only stub. A
live official page that lists the document (alias match) confirms it: the entry keeps its `status_default` unless
the classification caps it. A dataset (`DATASET`) entry type never raises a document status.

All numbers shown (fees, validity months, application window, decision time) come from sourced KB facts. Without a
KB there are no fees, no timeline and no documents: the section says so and points to the official source.
"""

from __future__ import annotations

import dataclasses
import logging
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pycountry

from app.models.brief import TripBrief
from app.models.common import (
    AmountKind,
    ChecklistKind,
    Confidence,
    DocGroup,
    DocStatus,
    FactOrigin,
    FactRef,
    FactSourceKind,
    FundsStatus,
    Link,
    LinkKind,
    Money,
    Severity,
    Source,
    TimelineKind,
    VisaStepKind,
    Warning_,
)
from app.models.request import PlanRequest
from app.models.sections import (
    BudgetSection,
    BudgetStatus,
    FeeUnit,
    FundsCheck,
    FundsDailyRule,
    NationalityEntry,
    OfficialItem,
    ProcessingTime,
    ProvenanceSummary,
    RequiredDocument,
    Requirement,
    TravelerVisa,
    VisaFee,
    VisaSection,
    VisaStep,
    VisaTimelineItem,
    VisaTip,
)
from app.services import country_facts, visa_deadlines
from app.services.free_movement import free_movement
from app.services.link_policy import (
    OfficialDomains,
    host_matches,
    host_of,
    load_official_domains,
    make_link,
    make_source,
    normalize_url,
)
from app.services.passport_index import add_months
from app.services.text_util import a_an
from app.services.visa_kb import KbEntry, KbSource, VisaKb, effective_state, kb_unavailable_warning
from app.services.visa_requirements import TravellerClassification
from app.tools.visa_extract import DocAliases, match_documents, reconcile_number
from app.tools.visa_research import LiveStatus, SourceResult, VisaResearchResult

logger = logging.getLogger(__name__)

W_PASSPORT = "PASSPORT_VALIDITY"
W_PERMIT = "PERMIT_EXPIRES_DURING_TRIP"
W_PERMIT_MARGIN = "PERMIT_EXPIRY_MARGIN"
W_TIME_SHORT = "VISA_TIME_SHORT"
W_FUNDS = "FUNDS_PLAN_MISMATCH"
W_KB_STALE = "VISA_KB_STALE"
W_MAIN_DEST = "SCHENGEN_MAIN_DESTINATION"
W_SOURCE_CHANGED = "VISA_SOURCE_CHANGED"
# same wording as orchestration.postprocess.passport_warnings, so assemble() de-duplicates the two
PASSPORT_MESSAGE = (
    "Passport expires less than 3 months after the trip ends. Many destinations (including Schengen) require more validity."
)

LATEST_FALLBACK_NOTE = "Apply earlier than this date."
MAX_DOCUMENTS = 40
MAX_TIPS = 12
MAX_EXTRA_ITEMS = 40
MAX_TIP_LINKS = 8

# Engine knowledge until the KB says it with `applies_when` (reported to the KB maintainer): not for children.
_ADULT_ONLY_DOCS = frozenset({"schengen.employment"})
_DOC_CHECKLIST_KINDS = (ChecklistKind.CONSULAR_VISA, ChecklistKind.UNKNOWN)
_KIND_ROUTES: dict[ChecklistKind, str] = {
    ChecklistKind.VISA_FREE_ENTRY: "visa_free_entry",
    ChecklistKind.ETA_EVISA_PORTAL: "eta_evisa_portal",
    ChecklistKind.ARRIVAL_VISA: "arrival_visa",
}
_SEED_PAREN = re.compile(r"\s*\(SEED[^)]*\)")
_SEED_LEAD = re.compile(r"^\s*SEED[^.]*\.\s*")
_URLISH = re.compile(r"(?i)https?://\S+|\bwww\.\S+")

_TIP_TITLES = {
    "g.consistency": "Keep your file consistent",
    "g.plan_dates": "Match your bookings to your plan",
    "g.refundable": "Use refundable bookings first",
    "g.insurance": "Check your insurance cover",
    "g.ties": "Show ties to your country of residence",
    "g.history": "Include your travel history",
    "g.refusal": "Previous refusals",
    "g.minors": "Travelling with children",
    "g.translation": "Translations and legalisation",
    "g.funds": "Proof of funds",
    "g.official_only": "Use official channels only",
}
_CHANNELS = {"VFS_GLOBAL", "TLSCONTACT", "BLS_INTERNATIONAL", "EMBASSY", "EVISA_PORTAL"}


# ----------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Traveller:
    """What the engine may know about one traveller: no name, no date of birth, only the age at departure."""

    ref: str
    age: int
    passport_expiry: date
    prior_visas: tuple[tuple[str, bool], ...] = ()  # (country, refused)


@dataclass(frozen=True)
class TripFacts:
    destination: str
    residence_country: str
    residence_status: str
    permit_expiry: date | None
    purpose: str
    start: date
    end: date
    cities: tuple[str, ...]
    schengen_main: str | None
    travellers: tuple[Traveller, ...]
    budget_amount: Decimal
    budget_currency: str
    budget_scope: str
    today: date
    stay_arranged: bool = False  # contract 1.9: the traveller says the stay is arranged

    @property
    def nights(self) -> int:
        return max(1, (self.end - self.start).days)


def trip_facts(req: PlanRequest, brief: TripBrief, today: date | None = None) -> TripFacts:
    rd = brief.resolved_dates
    return TripFacts(
        destination=req.destination.country,
        residence_country=req.residence.country,
        residence_status=req.residence.status.value,
        permit_expiry=req.residence.permit_expiry,
        purpose=req.trip_purpose.value,
        start=rd.start_date,
        end=rd.end_date,
        cities=tuple(c.city for c in brief.city_plan),
        schengen_main=brief.schengen_main_destination,
        travellers=tuple(
            Traveller(t.ref, t.age_at_departure, t.passport_expiry, tuple((pv.country, bool(pv.refused)) for pv in t.prior_visas))
            for t in req.travelers
        ),
        budget_amount=req.budget.amount,
        budget_currency=req.budget.currency,
        budget_scope=req.budget.scope.value,
        today=today or date.today(),
        stay_arranged=req.preferences.accommodation.arranged,
    )


@dataclass(frozen=True)
class ChecklistOutput:
    per_traveler: list[TravelerVisa]
    documents: list[RequiredDocument]
    fees: list[VisaFee]
    processing_time: ProcessingTime | None
    timeline: list[VisaTimelineItem]
    funds_check: FundsCheck | None
    tips: list[VisaTip]
    steps: list[VisaStep]
    extra_official_items: list[OfficialItem]
    summary: str
    warnings: list[Warning_]
    confidence: Confidence
    sources: list[Source] = field(default_factory=list)  # curated official pages behind the shown facts
    kb_version: str | None = None
    rule_set_stub: bool = False
    explanation: str | None = None  # rule-based 'your document pack' text (VISA_EXPLAIN may replace it)


def provenance_summary(documents: Sequence[RequiredDocument]) -> ProvenanceSummary | None:
    """Counts of checklist items per provenance level (A6.3c). Server-built; None when there are no documents."""
    if not documents:
        return None
    c = ProvenanceSummary()
    for d in documents:
        f = d.fact
        if f is None:
            continue
        if f.origin is FactOrigin.FETCHED:
            c.official_today += 1
        elif f.origin is FactOrigin.RESEARCHED:
            if f.source_kind is FactSourceKind.OFFICIAL:
                c.researched_official += 1
            else:
                c.researched_secondary += 1
        elif f.origin is FactOrigin.CURATED:
            if f.draft:
                c.draft += 1
            else:
                c.curated += 1
    return c


# ----------------------------------------------------------------------------- small helpers


def _country_name(iso2: str) -> str:
    c = pycountry.countries.get(alpha_2=iso2.strip().upper())
    return str(getattr(c, "common_name", None) or getattr(c, "name", None) or iso2) if c is not None else iso2


EC_GENERAL_URL = "https://home-affairs.ec.europa.eu/policies/schengen/visa-policy/applying-schengen-visa_en"
_CORE_PREFIXES = ("schengen.", "g.")


def scrub_core_sources(kb: VisaKb | None, destination: str, official: OfficialDomains) -> VisaKb | None:
    """A7.7a. Core rule-set items must not cite another country's official domain (france-visas.gouv.fr for a Dutch
    trip). Such a source is dropped; if none is left the item cites the European Commission page."""
    if kb is None:
        return None
    dest = destination.upper()
    own = set(official.by_country.get(dest, ()))
    foreign = {d for cc, doms in official.by_country.items() if cc.upper() != dest for d in doms if d not in own}

    def is_foreign(url: str) -> bool:
        host = host_of(url)
        return any(host_matches(host, d) for d in foreign) and not any(host_matches(host, d) for d in own)

    changed = False
    entries: list[KbEntry] = []
    for e in kb.entries:
        if e.id.startswith(_CORE_PREFIXES) and any(is_foreign(src.url) for src in e.sources):
            kept = tuple(src for src in e.sources if not is_foreign(src.url))
            if not kept:
                kept = (KbSource(EC_GENERAL_URL, "General guidance (draft, to confirm)"),)
            e = dataclasses.replace(e, sources=kept)
            changed = True
        entries.append(e)
    if not changed:
        return kb
    return VisaKb(entries=tuple(entries), version=kb.version, _by_id={e.id: e for e in entries})


def _article(word: str) -> str:
    """'a' or 'an' by the first letter (Egypt -> an, Lebanon -> a, Ukraine -> a). Shared helper: services/text_util."""
    return a_an(word)


def _clean(text: str) -> str:
    return _SEED_LEAD.sub("", _SEED_PAREN.sub("", text)).strip()


def _num(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _sev(s: str) -> Severity:
    try:
        return Severity(s)
    except ValueError:
        return Severity.INFO


def _conf(v: Any) -> Confidence:
    return Confidence(getattr(v, "value", v))


def _kb_source(entry: KbEntry, title: str | None = None) -> Source | None:
    """First curated source of `entry` as a Source without an access time (it was not accessed by this request)."""
    if not entry.sources:
        return None
    s = entry.sources[0]
    label = title or str(entry.data.get("name") or "Official source")
    if s.ref:
        label = f"{label}: {s.ref}"
    src = make_source(s.url, label)
    return src.model_copy(update={"accessed_at": None}) if src is not None else None


def _changed(entry: KbEntry, changed: Collection[str]) -> bool:
    if not changed:
        return False
    ids = {str(i) for i in (entry.data.get("source_ids") or [])}
    urls = {normalize_url(s.url) for s in entry.sources}
    return bool((ids | urls) & set(changed))


def _curated_fact(entry: KbEntry, today: date, stale_days: int | None, changed: Collection[str]) -> tuple[FactRef, bool]:
    """(FactRef, trusted). Not trusted = draft, stale, or backed by a changed source: LOW confidence, VERIFY status."""
    eff = effective_state(entry, today=today, stale_days=stale_days)
    ch = _changed(entry, changed)
    trusted = not eff.draft and not eff.stale and not ch
    return (
        FactRef(
            origin=FactOrigin.CURATED, source_id=entry.id, source=_kb_source(entry), last_checked=entry.last_checked,
            confidence=_conf(eff.confidence) if trusted else Confidence.LOW, stale=eff.stale or ch,
            draft=eff.draft,
        ),
        trusted,
    )


# ----------------------------------------------------------------------------- rule sets


@dataclass
class RuleView:
    name: str
    doc_ids: list[str]
    facts: list[KbEntry]
    steps: list[KbEntry]
    stub: bool
    portal: str | None
    rule_set_ids: list[str]

    def fact(self, suffix: str) -> KbEntry | None:
        return next((f for f in self.facts if f.id.endswith(suffix)), None)


def _ids(v: Any) -> list[str]:
    return [str(x) for x in v] if isinstance(v, list) else []


def resolve_rules(
    kb: VisaKb, destination: str, schengen: frozenset[str], kind: ChecklistKind = ChecklistKind.CONSULAR_VISA,
    residence: str | None = None,
) -> RuleView | None:
    """Document ids, facts and step templates for one destination (core + delta, A3.2.5). None when there is nothing.

    A delta may carry `residence: <ISO2 or list>` (a list an embassy publishes for residents of that country). It is used only when the trip's residence matches; otherwise the destination's generic delta or stub applies."""
    dest = destination.upper()
    sets = kb.collection("rule_sets")
    route = _KIND_ROUTES.get(kind)
    if route is not None:  # curated visa-free / eTA / arrival rule sets, if the KB has them (the seed has none)
        for rs in sets:
            if str(rs.data.get("checklist_kind", "")).lower() == route and str(rs.data.get("destination", dest)).upper() == dest:
                return RuleView(
                    str(rs.data.get("name", "")), _ids(rs.data.get("documents")),
                    [f for i in _ids(rs.data.get("facts")) if (f := kb.get(i)) is not None],
                    [s for i in _ids(rs.data.get("steps")) if (s := kb.get(i)) is not None],
                    bool(rs.data.get("stub")), rs.data.get("official_portal"), [rs.id],
                )
        return None
    res = (residence or "").upper()

    def _residence_ok(rs: KbEntry) -> bool:
        want = rs.data.get("residence")
        if want is None:
            return True
        return res in {str(x).upper() for x in (want if isinstance(want, list) else [want])}

    cands = [rs for rs in sets if str(rs.data.get("destination", "")).upper() == dest and not rs.data.get("checklist_kind") and _residence_ok(rs)]
    cands.sort(key=lambda c: 0 if c.data.get("residence") is not None and not c.data.get("stub") else 1)
    delta = next((c for c in cands if not c.data.get("stub")), None) or next(iter(cands), None)
    base_id = delta.data.get("base") if delta is not None else None
    if base_id is None and delta is None and dest in schengen:
        base_id = "rules.schengen.core"
    core = kb.get(str(base_id)) if base_id else None
    if delta is None and core is None:
        return None
    docs = _ids(core.data.get("documents")) if core is not None else []
    facts = [f for i in (_ids(core.data.get("facts")) if core is not None else []) if (f := kb.get(i)) is not None]
    ids = [core.id] if core is not None else []
    stub = delta is None or bool(delta.data.get("stub"))
    portal = None
    name = str(core.data.get("name", "")) if core is not None else ""
    step_entries: list[KbEntry] = []
    if delta is not None:
        ids.append(delta.id)
        name = str(delta.data.get("name", name))
        portal = delta.data.get("official_portal")
        removes = set(_ids(delta.data.get("removes")))
        docs = [d for d in docs if d not in removes]
        over = delta.data.get("overrides") or {}
        if isinstance(over, dict):
            docs = [str(over.get(d, d)) for d in docs]
        for a in _ids(delta.data.get("adds")):
            if a not in docs:
                docs.append(a)
        facts += [f for i in _ids(delta.data.get("facts")) if (f := kb.get(i)) is not None]
        step_entries = [s for i in _ids(delta.data.get("steps")) if (s := kb.get(i)) is not None]
    if not step_entries:
        step_entries = sorted(
            (s for s in kb.collection("steps") if str(s.data.get("destination", "")).upper() == dest),
            key=lambda s: _num(s.data.get("order")) or 99,
        )
    docs = list(dict.fromkeys(docs))
    return RuleView(name, docs, facts, step_entries, stub, str(portal) if portal else None, ids)


# ----------------------------------------------------------------------------- applicability


def _cond(cond: Mapping[str, Any], t: Traveller, trip: TripFacts) -> bool:
    """The provisional `applies_when` vocabulary of the seed KB: age_min, age_max, purpose_in, residence_status_not,
    prior_visas_present, destination_in, any. An unknown key (for example `permit`, the free-text permit type is not used) is False."""
    for key, val in cond.items():
        if key == "age_min":
            ok = isinstance(val, int) and t.age >= val
        elif key == "age_max":
            ok = isinstance(val, int) and t.age <= val
        elif key == "purpose_in":
            ok = trip.purpose in {str(x) for x in (val or [])}
        elif key == "residence_status_not":
            ok = trip.residence_status != str(val)
        elif key == "destination_in":
            ok = trip.destination.upper() in {str(x).upper() for x in (val or [])}
        elif key == "prior_visas_present":
            ok = bool(t.prior_visas) == bool(val)
        elif key == "any":
            ok = any(_cond(c, t, trip) for c in (val or []) if isinstance(c, Mapping))
        else:
            ok = False
        if not ok:
            return False
    return True


def applies(entry: KbEntry, t: Traveller, trip: TripFacts) -> bool:
    if entry.id in _ADULT_ONLY_DOCS and t.age < 18:
        return False
    cond = entry.data.get("applies_when")
    return True if not isinstance(cond, Mapping) else _cond(cond, t, trip)


# ----------------------------------------------------------------------------- documents


@dataclass
class _Item:
    doc_id: str
    group: DocGroup
    name: str
    detail: str | None
    status: DocStatus
    tips: tuple[str, ...]
    fact: FactRef
    order: int
    untrusted: bool


@dataclass
class _Live:
    """Live confirmation of one document by an official page (alias match)."""

    item_text: str
    fact: FactRef


def _exemption(kb: VisaKb, doc: KbEntry, age: int) -> KbEntry | None:
    for rid in _ids(doc.data.get("related")):
        f = kb.get(rid)
        if f is not None and rid.endswith("_exempt"):
            age_max = _num(f.data.get("age_max"))
            if age_max is not None and age <= age_max:
                return f
    return None


def _group_of(raw: Any) -> DocGroup:
    try:
        return DocGroup(str(raw))
    except ValueError:
        return DocGroup.OTHER


def _live_matches(
    research: VisaResearchResult | None, docs: Iterable[KbEntry]
) -> tuple[dict[str, _Live], list[OfficialItem]]:
    """Alias-match the items of live-read DOC_LIST pages; unmatched items become 'also listed on the official page'."""
    live: dict[str, _Live] = {}
    extras: list[OfficialItem] = []
    if research is None:
        return live, extras
    catalogue = [
        DocAliases(d.id, tuple(str(a) for a in _ids(d.data.get("aliases"))) + (str(d.data.get("name", "")),)) for d in docs
    ]
    seen: set[str] = set()
    for src in research.usable():
        if src.kind != "DOC_LIST" or src.facts is None or src.fact is None:
            continue
        m = match_documents(src.facts.items, catalogue)
        for doc_id, text in m.matched.items():
            live.setdefault(doc_id, _Live(text, src.fact.model_copy(update={"source_id": doc_id})))
        for text in m.unmatched:
            clean = _URLISH.sub("", text).strip()
            if clean and clean.lower() not in seen and len(extras) < MAX_EXTRA_ITEMS:
                seen.add(clean.lower())
                extras.append(OfficialItem(text=clean[:300], fact=src.fact))
    # A6.3b: draft documents confirmed on an official page found by search (researched, still drafts)
    for doc_id, c in research.confirmed_docs.items():
        live.setdefault(doc_id, _Live(c.text, c.fact))
    for c in research.confirmed_extras:
        clean = _URLISH.sub("", c.text).strip()
        if clean and clean.lower() not in seen and len(extras) < MAX_EXTRA_ITEMS:
            seen.add(clean.lower())
            extras.append(OfficialItem(text=clean[:300], fact=c.fact))
    return live, extras


def _passport_months(rules: RuleView | None, kb: VisaKb | None, trip: TripFacts, schengen: frozenset[str]) -> tuple[int | None, KbEntry | None]:
    if rules is None or kb is None or trip.destination.upper() not in schengen:
        return None, None
    f = rules.fact("passport_validity")
    return (_num(f.data.get("months")), f) if f is not None else (None, None)


# ----------------------------------------------------------------------------- the engine


def build_checklist(
    trip: TripFacts,
    classes: Mapping[str, TravellerClassification],
    *,
    kb: VisaKb | None,
    research: VisaResearchResult | None = None,
    centre_candidates: Sequence[Link] = (),
    step_links: Mapping[str, Link | None] | None = None,
    checker_link: Link | None = None,
    official: OfficialDomains | None = None,
    stale_days: int | None = None,
    appointment_lead_days: int = visa_deadlines.DEFAULT_LEAD_DAYS,
) -> ChecklistOutput:
    official = official or load_official_domains()
    schengen = official.schengen_members
    kb = scrub_core_sources(kb, trip.destination, official)
    today = trip.today
    warnings: list[Warning_] = []
    changed: frozenset[str] = research.changed_refs() if research is not None else frozenset()
    refs_all = [t.ref for t in trip.travellers]

    # ---- rule sets (per distinct checklist kind)
    rules_by_kind: dict[ChecklistKind, RuleView | None] = {}
    if kb is not None:
        for kind in {classes[t.ref].checklist_kind for t in trip.travellers}:
            if kind in _DOC_CHECKLIST_KINDS:
                rules_by_kind[kind] = resolve_rules(kb, trip.destination, schengen, residence=trip.residence_country)
            elif kind in _KIND_ROUTES:
                rules_by_kind[kind] = resolve_rules(kb, trip.destination, schengen, kind, residence=trip.residence_country)
    main_rules = rules_by_kind.get(ChecklistKind.CONSULAR_VISA) or rules_by_kind.get(ChecklistKind.UNKNOWN)
    passport_rules = main_rules or (resolve_rules(kb, trip.destination, schengen, residence=trip.residence_country) if kb is not None else None)
    months, _pv_fact = _passport_months(passport_rules, kb, trip, schengen)

    # ---- documents per traveller
    docs_needed: dict[str, KbEntry] = {}
    plan: list[tuple[Traveller, TravellerClassification, RuleView | None, list[KbEntry]]] = []
    for t in trip.travellers:
        cls = classes[t.ref]
        rules = rules_by_kind.get(cls.checklist_kind)
        entries: list[KbEntry] = []
        if kb is not None and rules is not None:
            for did in rules.doc_ids:
                e = kb.get(did)
                if e is not None and e.collection == "documents" and applies(e, t, trip):
                    entries.append(e)
                    docs_needed[e.id] = e
        plan.append((t, cls, rules, entries))
    live, extras = _live_matches(research, docs_needed.values())

    items_by_traveller: dict[str, list[_Item]] = {t.ref: [] for t in trip.travellers}
    stale_items = 0
    for t, cls, rules, entries in plan:
        cap = cls.verify_cap or (rules is not None and rules.stub)
        for order, e in enumerate(entries):
            fact, trusted = _curated_fact(e, today, stale_days, changed)
            status = DocStatus(effective_state(e, today=today, stale_days=stale_days).status.value)
            lv = live.get(e.id)
            if lv is not None:  # a live official page lists it: confirmed now (status_default), shown as FETCHED
                fact, status, trusted = lv.fact, DocStatus(e.status_default.value), True
            elif not trusted:
                status = DocStatus.VERIFY
            ptips = [str(x) for x in _ids(e.data.get("prepare_tips"))]
            if trip.stay_arranged and str(e.data.get("group", "")).upper() == "ACCOMMODATION":
                ptips.insert(0, STAY_ARRANGED_TIP)
            ex = _exemption(kb, e, t.age) if kb is not None else None
            if ex is not None:
                status = DocStatus.VERIFY
                ptips.insert(0, f"{_clean(str(ex.data.get('text', 'May be exempt for your age.')))[:150]} Confirm with the centre."[:200])
            if e.id.endswith(".passport") and months is not None and t.passport_expiry < add_months(trip.end, months):
                ptips.insert(0, "Your passport does not meet this rule: renew it before you apply.")
            if e.id.endswith("residence_permit") and trip.permit_expiry is not None and trip.residence_status != "CITIZEN":
                if trip.permit_expiry < trip.end:
                    ptips.insert(0, "Your residence permit expires before your trip ends: renew it first.")
                elif trip.permit_expiry < add_months(trip.end, 3):
                    ptips.insert(0, "Your permit expires within 3 months after your return: many consulates ask for a margin. Verify.")
            if cap and lv is None:  # A6.3a: a live or researched official match is not overridden by the cap
                status = DocStatus.VERIFY
            if not trusted and lv is None:
                stale_items += 1
            detail = _clean(str(e.data.get("detail", ""))) or None
            items_by_traveller[t.ref].append(
                _Item(e.id, _group_of(e.data.get("group")), _clean(str(e.data.get("name", e.id))), detail, status,
                      tuple(ptips[:3]), fact, order, not trusted)
            )
        if cls.checklist_kind is ChecklistKind.CITIZEN:
            items_by_traveller[t.ref].append(
                _Item("rule.carry_id", DocGroup.IDENTITY, "Carry your passport or national ID", None, DocStatus.LIKELY, (),
                      FactRef(origin=FactOrigin.RULE, confidence=Confidence.MEDIUM), 0, False)
            )

    documents = _group_documents(items_by_traveller, refs_all)

    # ---- fees, processing time, timeline
    needs_visa = [t for t in trip.travellers if classes[t.ref].checklist_kind in _DOC_CHECKLIST_KINDS]
    fees = _fees(trip, classes, needs_visa, main_rules, research, today, stale_days, changed, warnings)
    timeline, processing, short = _timeline(trip, needs_visa, classes, main_rules, today, stale_days, changed, appointment_lead_days)
    if needs_visa and main_rules is not None and processing is not None:
        processing = _confirm_processing(processing, main_rules, research)

    # ---- computed warnings
    warnings.extend(_computed_warnings(trip, classes, months, short, needs_visa))
    if kb is None:
        code, sev, msg = kb_unavailable_warning()
        warnings.append(Warning_(severity=_sev(sev), code=code, message=msg))
    elif stale_items:
        warnings.append(Warning_(
            severity=Severity.INFO, code=W_KB_STALE,
            message=f"{stale_items} checklist item(s) come from draft or out-of-date curated entries, or from a source that "
            "changed, and are shown as VERIFY. Confirm them on the official source.",
        ))
    warnings.extend(_classification_warnings(classes))

    # ---- tips, funds, steps, per traveller
    tips = _tips(kb, trip, classes, today, stale_days)
    ins_tip = _insurance_min_tip(main_rules, today, stale_days)
    if ins_tip is not None and any(c.checklist_kind in _DOC_CHECKLIST_KINDS for c in classes.values()):
        tips = [ins_tip, *tips]
    funds = _funds(trip, kb, main_rules, today, stale_days)
    steps = _steps(main_rules, step_links or {}, kb, today, stale_days, changed)
    per_traveler = [
        _traveler_visa(t, classes[t.ref], rules_by_kind.get(classes[t.ref].checklist_kind), months, trip, checker_link)
        for t in trip.travellers
    ]
    if trip.schengen_main and trip.schengen_main.upper() != trip.destination.upper() and trip.destination.upper() in schengen:
        warnings.append(Warning_(
            severity=Severity.INFO, code=W_MAIN_DEST,
            message=f"Apply at the consulate of {_country_name(trip.schengen_main)}, the main Schengen destination of your plan.",
        ))
    if research is not None:
        warnings.extend(_research_warnings(research))

    sources = _doc_sources(documents, fees, main_rules, kb)
    summary = _summary(trip, classes, steps, timeline, main_rules, kb is not None)
    confidence = Confidence.LOW if all(classes[t.ref].verify_cap for t in trip.travellers) else Confidence.MEDIUM
    logger.info(
        "visa checklist built travellers=%d documents=%d fees=%d timeline=%d tips=%d warnings=%d kb=%s",
        len(trip.travellers), len(documents), len(fees), len(timeline), len(tips), len(warnings), kb is not None,
    )
    return ChecklistOutput(
        per_traveler=per_traveler, documents=documents[:MAX_DOCUMENTS], fees=fees, processing_time=processing, timeline=timeline,
        funds_check=funds, tips=tips[:MAX_TIPS], steps=steps[:15], extra_official_items=extras, summary=summary,
        warnings=_merge_warnings(warnings), confidence=confidence, sources=sources, kb_version=kb.version if kb else None,
        rule_set_stub=bool(main_rules and main_rules.stub), explanation=document_pack_summary(documents, timeline, trip),
    )


def _group_documents(items: Mapping[str, list[_Item]], refs_all: Sequence[str]) -> list[RequiredDocument]:
    """One entry per (document, identical content), `applies_to` holding the traveller refs (or ALL)."""
    buckets: dict[tuple[Any, ...], tuple[_Item, list[str]]] = {}
    for ref, lst in items.items():
        for it in lst:
            key = (it.doc_id, it.status, it.tips, it.detail, it.name, it.fact.origin, it.fact.last_checked, it.fact.stale)
            if key in buckets:
                buckets[key][1].append(ref)
            else:
                buckets[key] = (it, [ref])
    order = list(DocGroup)
    ranked = sorted(buckets.values(), key=lambda b: (order.index(b[0].group), b[0].order, b[0].doc_id))
    out: list[RequiredDocument] = []
    for it, refs in ranked:
        out.append(RequiredDocument(
            name=it.name, required=it.status is DocStatus.REQUIRED,
            applies_to=["ALL"] if set(refs) == set(refs_all) else sorted(refs), detail=it.detail, id=it.doc_id,
            group=it.group, status=it.status, prepare_tips=list(it.tips), fact=it.fact,
        ))
    return out


# ----------------------------------------------------------------------------- fees


def _fee_facts(rules: RuleView | None) -> list[KbEntry]:
    if rules is None:
        return []
    return [f for f in rules.facts if f.data.get("amount") is not None and f.data.get("currency") and "fee" in f.id]


def _band(f: KbEntry) -> tuple[int, int] | None:
    lo, hi = _num(f.data.get("age_min")), _num(f.data.get("age_max"))
    return None if lo is None and hi is None else (lo if lo is not None else 0, hi if hi is not None else 200)


def _fees(
    trip: TripFacts, classes: Mapping[str, TravellerClassification], needs_visa: Sequence[Traveller], rules: RuleView | None,
    research: VisaResearchResult | None, today: date, stale_days: int | None, changed: Collection[str], warnings: list[Warning_],
) -> list[VisaFee]:
    facts = _fee_facts(rules)
    if not needs_visa or not facts:
        return []
    banded = [f for f in facts if _band(f) is not None]
    default = next((f for f in facts if _band(f) is None), None)
    groups: dict[str, tuple[KbEntry, list[str]]] = {}
    for t in needs_visa:
        pick = next((f for f in banded if (b := _band(f)) is not None and b[0] <= t.age <= b[1]), default)
        if pick is not None:
            groups.setdefault(pick.id, (pick, []))[1].append(t.ref)
    fetched_amounts = [
        (fee.amount, fee.currency) for s in (research.usable() if research else []) for fee in (s.facts.fees if s.facts else [])
    ]
    refs_needing = {t.ref for t in needs_visa}
    out: list[VisaFee] = []
    for f, refs in groups.values():
        fact, trusted = _curated_fact(f, today, stale_days, changed)
        cur = Decimal(str(f.data["amount"]))
        ccy = str(f.data["currency"]).upper()
        note = "Draft figure: confirm it on the official source." if not trusted else None
        same = [a for a, c in fetched_amounts if c.upper() == ccy]
        if same and f is default:
            _, conflict = reconcile_number(same, cur)
            if conflict:
                note = "The official page read live shows other amounts: confirm the current fee before you pay."
                fact = fact.model_copy(update={"confidence": Confidence.LOW})
                warnings.append(Warning_(
                    severity=Severity.MEDIUM, code=W_SOURCE_CHANGED,
                    message="The visa fee read live from the official page does not match our curated figure. Verify the fee on the official page.",
                ))
        if any(classes[r].verify_cap for r in refs):
            note = ((note + " ") if note else "") + "Applies only if a visa is required."
        out.append(VisaFee(
            label=_clean(str(f.data.get("name", "Visa fee"))), fee=Money(amount=cur, currency=ccy), per=FeeUnit.PERSON,
            applies_to=["ALL"] if set(refs) == refs_needing and len(refs_needing) == len(trip.travellers) else sorted(refs),
            note=note, source=fact.source, fact=fact, amount_kind=AmountKind.OFFICIAL,
        ))
    svc = rules.fact("fee_service_note") if rules is not None else None
    sfact = _curated_fact(svc, today, stale_days, changed)[0] if svc is not None else FactRef(origin=FactOrigin.RULE, confidence=Confidence.MEDIUM)
    out.append(VisaFee(
        label="Provider service fee: see the provider page", fee=None, per=FeeUnit.PERSON,
        applies_to=["ALL"] if len(refs_needing) == len(trip.travellers) else sorted(refs_needing),
        note=_clean(str(svc.data.get("text", ""))) if svc is not None else "Visa centres may add a service fee. See the provider page.",
        source=sfact.source, fact=sfact, amount_kind=AmountKind.PROVIDER_SEE_LINK,
    ))
    return out


# ----------------------------------------------------------------------------- timeline and processing time


def _timeline(
    trip: TripFacts, needs_visa: Sequence[Traveller], classes: Mapping[str, TravellerClassification], rules: RuleView | None,
    today: date, stale_days: int | None, changed: Collection[str], lead_days: int = visa_deadlines.DEFAULT_LEAD_DAYS,
) -> tuple[list[VisaTimelineItem], ProcessingTime | None, bool]:
    win = rules.fact("apply_window") if rules is not None else None
    if not needs_visa or win is None:
        return [], None, False
    earliest_m = _num((win.data.get("earliest") or {}).get("months")) if isinstance(win.data.get("earliest"), Mapping) else None
    latest_d = _num((win.data.get("latest") or {}).get("days")) if isinstance(win.data.get("latest"), Mapping) else None
    dec = rules.fact("decision_time") if rules is not None else None
    ext = _num(dec.data.get("days_extended")) if dec is not None else None
    fact, _ = _curated_fact(win, today, stale_days, changed)
    plan_fact = FactRef(origin=FactOrigin.PLAN, confidence=Confidence.HIGH)
    rule_fact = FactRef(origin=FactOrigin.RULE, confidence=Confidence.LOW)
    out: list[VisaTimelineItem] = []
    earliest = add_months(trip.start, -earliest_m) if earliest_m is not None else None
    if earliest is not None:
        out.append(VisaTimelineItem(
            id="visa.earliest", date=earliest, label=f"Earliest you can apply: {earliest_m} months before travel",
            kind=TimelineKind.EARLIEST, overdue=False, fact=fact,
        ))
    days_to_start = (trip.start - today).days
    dl = visa_deadlines.compute(
        trip.start, _num(dec.data.get("days")) if dec is not None else None, ext, today, lead_days=lead_days
    )
    book = max(dl.book_by, today)
    if dl.book_by_passed:
        label = (
            f"Book your appointment now: the recommended date ({dl.book_by.isoformat()}) has already passed. "
            f"Aim to submit by {dl.submit_by.isoformat()} if you still can; slots can be scarce, check availability early"
        )
    else:
        label = (
            f"Book your appointment (recommended; submit your file by {dl.submit_by.isoformat()}, which leaves room for the "
            f"longest decision time of {dl.decision_days_used} days plus 7 days; a planning margin, not a rule; slots can be scarce)"
        )
    out.append(VisaTimelineItem(
        id="visa.book_appointment", date=book, label=label, kind=TimelineKind.BOOK_APPOINTMENT,
        overdue=False, fact=rule_fact,
    ))
    latest = trip.start - timedelta(days=latest_d) if latest_d is not None else None
    if latest is not None:
        tail = f" The decision can take up to {ext} days." if ext is not None else ""
        out.append(VisaTimelineItem(
            id="visa.latest", date=latest, label=f"Latest safe application date: {latest_d} days before travel. Apply earlier.{tail}",
            kind=TimelineKind.LATEST, overdue=latest < today, fact=fact,
        ))
    out.append(VisaTimelineItem(id="visa.travel", date=trip.start, label="Travel starts", kind=TimelineKind.TRAVEL, overdue=False, fact=plan_fact))
    out.sort(key=lambda i: (i.date, i.id))
    processing = ProcessingTime(
        typical_days_min=_num(dec.data.get("days")) if dec is not None else None,
        typical_days_max=(ext or _num(dec.data.get("days"))) if dec is not None else None,
        apply_earliest_days_before=(trip.start - earliest).days if earliest is not None else None, apply_latest_days_before=latest_d,
        note=(f"Normal decision time {_num(dec.data.get('days'))} days, up to {ext} days in some cases." if dec is not None and ext is not None else None),
        fact=_curated_fact(dec, today, stale_days, changed)[0] if dec is not None else fact,
    )
    short = latest_d is not None and days_to_start < latest_d
    return out, processing, short


def _confirm_processing(pt: ProcessingTime, rules: RuleView, research: VisaResearchResult | None) -> ProcessingTime:
    """A live official page that states the same number of days confirms the curated figure (origin FETCHED)."""
    if research is None or pt.typical_days_max is None:
        return pt
    for s in research.usable():
        if s.facts is None or s.fact is None or not s.facts.delays:
            continue
        _, conflict = reconcile_number([d.days for d in s.facts.delays], pt.typical_days_max)
        if not conflict:
            return pt.model_copy(update={"fact": s.fact.model_copy(update={"source_id": pt.fact.source_id if pt.fact else None})})
    return pt


# ----------------------------------------------------------------------------- warnings


def _computed_warnings(
    trip: TripFacts, classes: Mapping[str, TravellerClassification], months: int | None, short: bool, needs_visa: Sequence[Traveller]
) -> list[Warning_]:
    out: list[Warning_] = []
    if months is not None:
        bad = [t.ref for t in trip.travellers if t.passport_expiry < add_months(trip.end, months)
               and classes[t.ref].checklist_kind in (*_DOC_CHECKLIST_KINDS, ChecklistKind.VISA_FREE_ENTRY)]
        for ref in bad:
            out.append(Warning_(severity=Severity.HIGH, code=W_PASSPORT, message=PASSPORT_MESSAGE, traveler_refs=[ref]))
    if trip.permit_expiry is not None and trip.residence_status != "CITIZEN" and needs_visa:
        refs = [t.ref for t in needs_visa]
        if trip.permit_expiry < trip.end:
            out.append(Warning_(
                severity=Severity.HIGH, code=W_PERMIT, traveler_refs=refs,
                message="Your residence permit expires before your trip ends. Renew it before you apply; the consulate will check it.",
            ))
        elif trip.permit_expiry < add_months(trip.end, 3):
            out.append(Warning_(
                severity=Severity.MEDIUM, code=W_PERMIT_MARGIN, traveler_refs=refs,
                message="Your residence permit expires within 3 months after you return. Many consulates ask for a margin: verify.",
            ))
    if short and needs_visa:
        unknown = [t.ref for t in needs_visa if classes[t.ref].checklist_kind is ChecklistKind.UNKNOWN]
        sure = [t.ref for t in needs_visa if t.ref not in unknown]
        days = (trip.start - trip.today).days
        text = f"Your trip starts in {max(days, 0)} days. A Schengen visa application is accepted at the latest 15 days before travel, and decisions can take longer: apply now."
        if sure:
            out.append(Warning_(severity=Severity.HIGH, code=W_TIME_SHORT, message=text, traveler_refs=sure))
        if unknown:
            out.append(Warning_(severity=Severity.MEDIUM, code=W_TIME_SHORT, message=text.replace("A Schengen visa application", "If you need a visa, an application"), traveler_refs=unknown))
    return out


def _classification_warnings(classes: Mapping[str, TravellerClassification]) -> list[Warning_]:
    out: list[Warning_] = []
    for ref, cls in classes.items():
        for w in cls.warnings:
            out.append(Warning_(severity=_sev(w.severity), code=w.code, message=w.message, traveler_refs=[ref]))
    return out


def _research_warnings(research: VisaResearchResult) -> list[Warning_]:
    return [Warning_(severity=_sev(w.severity), code=w.code, message=w.message) for w in research.warnings]


def _merge_warnings(ws: Sequence[Warning_]) -> list[Warning_]:
    """Same code and message: one warning that lists every traveller it concerns."""
    merged: dict[tuple[str, str, Severity], Warning_] = {}
    for w in ws:
        k = (w.code, w.message, w.severity)
        if k in merged:
            refs = merged[k].traveler_refs
            merged[k] = merged[k].model_copy(update={"traveler_refs": sorted(set(refs) | set(w.traveler_refs))})
        else:
            merged[k] = w.model_copy(update={"traveler_refs": sorted(set(w.traveler_refs))})
    return list(merged.values())


# ----------------------------------------------------------------------------- tips and funds


STAY_ARRANGED_TIP = (
    "You told us your stay is arranged: ask the consulate which proof of hosting it accepts "
    "(for example an invitation from your host)."
)
TRIGGER_SCHENGEN_VISA_FREE = "schengen_visa_free"  # A14.1: shown to visa-free travellers only, even when nobody needs a visa


def _tip_applies(
    trigger: str, trip: TripFacts, schengen: frozenset[str], classes: Mapping[str, TravellerClassification] | None = None
) -> list[str] | None:
    """None = does not apply; a list = the traveller refs it concerns (empty list = everyone)."""
    if trigger == TRIGGER_SCHENGEN_VISA_FREE:
        if trip.destination.upper() not in schengen or not classes:
            return None
        refs = [t.ref for t in trip.travellers if t.ref in classes and classes[t.ref].checklist_kind is ChecklistKind.VISA_FREE_ENTRY]
        return refs or None
    if trigger == "always":
        return []
    if trigger == "schengen":
        return [] if trip.destination.upper() in schengen else None
    if trigger == "prior_visas":
        refs = [t.ref for t in trip.travellers if t.prior_visas]
        return refs or None
    if trigger == "refusal":
        refs = [t.ref for t in trip.travellers if any(r for _, r in t.prior_visas)]
        return refs or None
    if trigger == "minor":
        refs = [t.ref for t in trip.travellers if t.age < 18]
        return refs or None
    return None


def _tips(kb: VisaKb | None, trip: TripFacts, classes: Mapping[str, TravellerClassification], today: date, stale_days: int | None) -> list[VisaTip]:
    if kb is None:
        return []
    anyone_needs_visa = any(c.checklist_kind in _DOC_CHECKLIST_KINDS for c in classes.values())
    schengen = load_official_domains().schengen_members
    out: list[VisaTip] = []
    for e in kb.collection("tips"):
        trigger = str(e.data.get("trigger", ""))
        if not anyone_needs_visa and trigger != TRIGGER_SCHENGEN_VISA_FREE:
            continue  # every other tip needs a visa applicant (as before)
        refs = _tip_applies(trigger, trip, schengen, classes)
        if refs is None:
            continue
        fact, _ = _curated_fact(e, today, stale_days, ())
        text = _clean(str(e.data.get("text", "")))
        if e.id == "g.plan_dates":
            text = f"Your bookings should cover {trip.nights} nights, {trip.start.isoformat()} to {trip.end.isoformat()}, in {', '.join(trip.cities)}."
            fact = FactRef(origin=FactOrigin.PLAN, confidence=Confidence.HIGH)
        links: list[Link] = []
        if fact.source is not None and fact.origin is FactOrigin.CURATED:
            ln = make_link(fact.source.url, fact.source.title or "Source", LinkKind.INFO)
            if ln is not None:
                links.append(ln)
        out.append(VisaTip(id=e.id, title=_TIP_TITLES.get(e.id, "Tip"), text=text, traveler_refs=refs, links=links, fact=fact))
    return out


def _insurance_min_tip(rules: RuleView | None, today: date, stale_days: int | None) -> VisaTip | None:
    """A7.7c. The minimum insurance cover is shown even while its entry is a draft: the fact carries `draft=True`, so
    the page renders it with the amber 'Draft, awaiting review' badge instead of hiding it."""
    e = rules.fact("insurance_min") if rules is not None else None
    cover = e.data.get("min_cover") if e is not None else None
    if e is None or not isinstance(cover, int) or isinstance(cover, bool):
        return None
    fact, _ = _curated_fact(e, today, stale_days, ())
    links: list[Link] = []
    if fact.source is not None:
        ln = make_link(fact.source.url, fact.source.title or "Source", LinkKind.INFO)
        if ln is not None:
            links.append(ln)
    return VisaTip(
        id="g.insurance_min", title="Minimum insurance cover",
        text=f"Travel medical insurance must cover at least {e.data.get('currency', 'EUR')} {cover:,} and be valid in the whole Schengen area for the whole stay.",
        links=links, fact=fact,
    )


def notices_tip(research: VisaResearchResult | None) -> VisaTip | None:
    """'Latest official notices': links only (never fetched), found by an official-domain search."""
    if research is None or not research.notices:
        return None
    links = [
        ln for n in research.notices[:MAX_TIP_LINKS]
        if (ln := make_link(n.url, n.title or n.domain, LinkKind.OFFICIAL)) is not None
    ]
    if not links:
        return None
    return VisaTip(
        id="notices", title="Latest official notices",
        text="Official pages that may announce changes to the rules or the procedure. Open them before you apply.",
        links=links, fact=FactRef(origin=FactOrigin.SEARCH, confidence=Confidence.LOW),
    )


def _funds(trip: TripFacts, kb: VisaKb | None, rules: RuleView | None, today: date, stale_days: int | None) -> FundsCheck:
    n = len(trip.travellers)
    total = trip.budget_amount * n if trip.budget_scope == "PER_PERSON" else trip.budget_amount
    per = (total / n / trip.nights).quantize(Decimal("0.01"), ROUND_HALF_UP)
    ref_money: Money | None = None
    status = FundsStatus.VERIFY
    fact = FactRef(origin=FactOrigin.PLAN, confidence=Confidence.HIGH)
    if kb is not None:
        ref = next((e for e in kb.collection("facts") if e.data.get("funds_reference") and str(e.data.get("destination", "")).upper() == trip.destination.upper()), None)
        if ref is not None and ref.data.get("amount") is not None and ref.data.get("currency"):
            f, trusted = _curated_fact(ref, today, stale_days, ())
            if trusted:
                ref_money = Money(amount=Decimal(str(ref.data["amount"])), currency=str(ref.data["currency"]))
                fact = f
                if ref_money.currency == trip.budget_currency.upper():
                    status = FundsStatus.MEETS if per >= ref_money.amount else FundsStatus.BELOW
    daily: FundsDailyRule | None = None
    if kb is not None:
        rule = next((e for e in kb.collection("facts") if isinstance(e.data.get("funds_daily"), Mapping)
                     and str(e.data.get("destination", "")).upper() == trip.destination.upper()), None)
        if rule is not None:
            fd_ = rule.data["funds_daily"]
            f2, trusted2 = _curated_fact(rule, today, stale_days, ())
            if trusted2 and fd_.get("amount") is not None and fd_.get("currency"):
                amt = Money(amount=Decimal(str(fd_["amount"])), currency=str(fd_["currency"]))
                daily = FundsDailyRule(amount=amt, per=str(fd_.get("per", "PERSON_DAY")), source=f2.source, last_checked=rule.last_checked)
                if amt.currency == trip.budget_currency.upper() and ref_money is None:
                    status = FundsStatus.MEETS if per >= amt.amount else FundsStatus.BELOW
                    fact = f2
    return FundsCheck(
        plan_budget=Money(amount=total, currency=trip.budget_currency), per_person_per_day=Money(amount=per, currency=trip.budget_currency),
        plan_estimate=None, reference=ref_money, status=status, fact=fact, daily_rule=daily,
    )


def apply_budget(section: VisaSection, budget: BudgetSection | None) -> tuple[VisaSection, list[Warning_]]:
    """After the budget step: add the plan's own estimate to the funds check and the MEDIUM `FUNDS_PLAN_MISMATCH` tip
    when the plan is over budget. Information only: the funds check stays VERIFY unless a sourced figure exists."""
    if budget is None or section.funds_check is None or budget.total_in_scope is None:
        return section, []
    fc = section.funds_check.model_copy(update={"plan_estimate": budget.total_in_scope})
    out = section.model_copy(update={"funds_check": fc})
    if budget.status is not BudgetStatus.OVER or not section.documents:
        return out, []
    tip = VisaTip(
        id="g.funds_plan_mismatch", title="Your means should match your plan",
        text="Your declared means should cover the trip you describe. The plan's own cost estimate is above your budget.",
        fact=FactRef(origin=FactOrigin.PLAN, confidence=Confidence.HIGH),
    )
    tips = [t for t in out.tips if t.id != tip.id]
    if len(tips) >= MAX_TIPS:  # keep the notices and the anti-phishing tip; drop the least specific one
        drop = next((t for t in tips if t.id == "g.plan_dates"), None) or next((t for t in reversed(tips) if t.id not in ("notices", "g.official_only")), None)
        if drop is not None:
            tips.remove(drop)
    out = out.model_copy(update={"tips": [tip, *tips]})
    return out, [Warning_(
        severity=Severity.MEDIUM, code=W_FUNDS,
        message="The plan's estimated cost is above your budget. Your declared means for the visa should cover the trip you describe.",
    )]


# ----------------------------------------------------------------------------- steps


_HINT_LINK = {"france_visas": "form", "form": "form", "portal": "portal", "centre": "centre", "check": "check"}


def _steps(
    rules: RuleView | None, links: Mapping[str, Link | None], kb: VisaKb | None, today: date, stale_days: int | None, changed: Collection[str]
) -> list[VisaStep]:
    """Template step titles (never search titles) from `visa_kb.yaml: steps`, linked by `link_hint`."""
    if rules is None or not rules.steps:
        return []
    out: list[VisaStep] = []
    for i, e in enumerate(rules.steps, start=1):
        fact, _ = _curated_fact(e, today, stale_days, changed)
        try:
            kind = VisaStepKind(str(e.data.get("kind", "OTHER")))
        except ValueError:
            kind = VisaStepKind.OTHER
        key = _HINT_LINK.get(str(e.data.get("link_hint", "")))
        out.append(VisaStep(
            order=i, title=_clean(str(e.data.get("title", "Step"))), detail=_clean(str(e.data.get("text", ""))) or None,
            link=links.get(key) if key else None, kind=kind, fact=fact,
        ))
    return out


# ----------------------------------------------------------------------------- per traveller and summary


def _traveler_visa(
    t: Traveller, cls: TravellerClassification, rules: RuleView | None, months: int | None, trip: TripFacts, checker: Link | None
) -> TravelerVisa:
    notes: list[str] = []
    if cls.header:
        notes.append(cls.header)
    if cls.entry_type.value == "UNKNOWN":
        notes.append(cls.label + ".")
    if rules is not None and rules.stub:
        if cls.entry_type.value == "UNKNOWN":  # A10.9b: the open question is the entry rule, not the list
            notes.append("Entry rule not confirmed: these items apply only if a visa is required. Verify them on the official portal.")
        else:
            notes.append("The document list for this destination is not curated yet: verify it on the official portal.")
    notes.extend(cls.notes)
    ok: bool | None = None
    rule_text: str | None = None
    if months is not None and cls.checklist_kind in (*_DOC_CHECKLIST_KINDS, ChecklistKind.VISA_FREE_ENTRY):
        ok = t.passport_expiry >= add_months(trip.end, months)
        rule_text = (
            f"The passport must be valid at least {months} months after you leave the Schengen area. "
            "The 10-year issue rule and the blank pages cannot be checked here: check them yourself."
        )
    elif cls.checklist_kind is not ChecklistKind.CITIZEN:
        rule_text = "Check the passport validity rule of the destination on the official source."
    return TravelerVisa(
        traveler_ref=t.ref, requirement=Requirement(cls.entry_type.value), visa_type=cls.visa_type,
        max_stay=f"{cls.max_stay_days} days" if cls.max_stay_days else None,
        basis=f"Based on the nationalities you entered (the most favourable known one is used) and your residence in {_country_name(trip.residence_country)}.",
        passport_validity_rule=rule_text, passport_validity_ok=ok, notes=" ".join(notes) or None, confidence=cls.confidence,
        fact=cls.fact,
        by_nationality=[
            NationalityEntry(
                nationality=n.nationality, requirement=Requirement(n.entry_type.value), max_stay_days=n.max_stay_days,
                fact=cls.fact if n.nationality == cls.best_nationality else None,
            )
            for n in cls.by_nationality[:3]
        ],
        best_nationality=cls.best_nationality, max_stay_days=cls.max_stay_days, checklist_kind=cls.checklist_kind, checker_link=checker,
    )


def _doc_sources(documents: Sequence[RequiredDocument], fees: Sequence[VisaFee], rules: RuleView | None, kb: VisaKb | None) -> list[Source]:
    """Distinct official pages behind the shown items (curated or read live)."""
    seen: dict[str, Source] = {}
    for fact in [d.fact for d in documents] + [f.fact for f in fees]:
        if fact is not None and fact.source is not None and fact.source.url not in seen and len(seen) < 10:
            seen[fact.source.url] = fact.source
    return list(seen.values())


def _group_names(classes: Mapping[str, TravellerClassification], kind_filter: Collection[ChecklistKind]) -> str:
    names: list[str] = []
    for c in classes.values():
        if c.checklist_kind in kind_filter and c.best_nationality:
            n = _country_name(c.best_nationality)
            if n not in names:
                names.append(n)
    return ", ".join(names)


def _summary(
    trip: TripFacts, classes: Mapping[str, TravellerClassification], steps: Sequence[VisaStep], timeline: Sequence[VisaTimelineItem],
    rules: RuleView | None, has_kb: bool,
) -> str:
    dest = _country_name(trip.destination)
    distinct: dict[tuple[str, str | None], TravellerClassification] = {}
    for c in classes.values():
        distinct.setdefault((c.entry_type.value, c.best_nationality), c)
    parts: list[str] = []
    verify = False
    for (etype, nat), c in distinct.items():
        if not nat:
            who = "Some travellers"
        elif (dem := country_facts.demonym(nat)) is not None:
            who = f"Holders of {_article(dem)} {dem} passport"  # 'a Lebanese passport', not 'a Lebanon passport'
        else:
            who = f"Holders of a passport from {_country_name(nat)}"
        if etype == "VISA_REQUIRED":
            vt = f" {c.visa_type}" if c.visa_type else ""
            parts.append(f"{who} need a{vt} visa for {dest}.".replace(" a Schengen C visa", " a Schengen short-stay (type C) visa"))
        elif etype == "VISA_FREE":
            parts.append(f"{who} can enter {dest} without a visa" + (f" for up to {c.max_stay_days} days." if c.max_stay_days else "; verify the allowed length of stay."))
        elif etype == "ETA_REQUIRED":
            parts.append(f"{who} need an electronic travel authorisation for {dest}.")
        elif etype == "EVISA":
            parts.append(f"{who} need an e-visa for {dest}.")
        elif etype == "VISA_ON_ARRIVAL":
            parts.append(f"{who} can get a visa on arrival in {dest}.")
        elif etype == "NO_ADMISSION":
            parts.append(f"Entry to {dest} appears not to be possible for {who.lower()}.")
        elif etype == "NOT_REQUIRED_RESIDENT" and nat and nat != trip.destination and free_movement(nat, trip.destination):
            parts.append(
                f"Citizens of {_country_name(nat)} can enter {dest} without a visa under EU/EEA/Swiss free movement: "
                "carry your passport or national ID."
            )
        elif etype == "NOT_REQUIRED_RESIDENT":
            parts.append(f"{who} are entering their own country: carry your passport or national ID.")
        else:
            parts.append(f"We could not confirm whether you need a visa for {dest}. Use the official check below.")
        if etype != "UNKNOWN":
            if c.indicative:
                parts.append("This is indicative data only; confirm it on the official source.")
            elif c.verify_cap:
                parts.append("This comes from a draft or out-of-date entry of our knowledge base: verify it on the official source.")
            elif c.fact is not None and c.fact.source is not None and c.fact.last_checked is not None:
                parts.append(f"(Source: {c.fact.source.title or host_of(c.fact.source.url)}, checked {c.fact.last_checked.isoformat()}.)")
        verify = verify or c.verify_cap
    needs = [c for c in classes.values() if c.checklist_kind in _DOC_CHECKLIST_KINDS]
    if needs and has_kb and rules is not None:
        form = next((s for s in steps if s.kind is VisaStepKind.FORM), None)
        if form is not None:
            parts.append(f"Next: {form.title[:1].lower()}{form.title[1:].rstrip('.')}, then book your appointment at the centre it names.")
        book = next((i for i in timeline if i.kind is TimelineKind.BOOK_APPOINTMENT), None)
        if book is not None:
            parts.append("Start now." if book.date <= trip.today else f"Start by {book.date.isoformat()}.")
        if all(c.checklist_kind is ChecklistKind.UNKNOWN for c in needs):
            parts.append("If a visa is required, the checklist shows what to prepare.")
    elif needs and not has_kb:
        parts.append("The curated checklist data is not available here: use the official links and verify every requirement.")
    elif needs and all(c.entry_type.value == "UNKNOWN" for c in needs):
        parts.append("Entry rule not confirmed: the items below apply only if a visa is required. Verify them on the official portal.")
    elif needs:
        parts.append("The document list for this destination is not curated yet: use the official portal and verify every requirement.")
    if not verify and not parts:
        parts.append("Verify the entry rules at the official source.")
    parts.append("The app gives guidance, not legal advice, and cannot promise a visa.")
    return " ".join(parts)


def document_pack_summary(documents: Sequence[RequiredDocument], timeline: Sequence[VisaTimelineItem], trip: TripFacts) -> str | None:
    """Rule-based 'Your document pack' text, built only from the checklist itself (no model, no new facts)."""
    if not documents:
        return None
    by_id: dict[str, DocStatus] = {}
    names: dict[str, str] = {}
    for d in documents:
        if d.id and d.status is not None:
            names.setdefault(d.id, d.name)
            old = by_id.get(d.id)
            by_id[d.id] = d.status if old is None or d.status is DocStatus.VERIFY else old
    n = Counter(by_id.values())
    first = [names[i] for i, st in by_id.items() if st is DocStatus.REQUIRED][:3]
    parts = [
        f"Your document pack has {len(by_id)} items for {len(trip.travellers)} traveller(s): {n[DocStatus.REQUIRED]} required, "
        f"{n[DocStatus.LIKELY]} likely, {n[DocStatus.OPTIONAL]} optional and {n[DocStatus.VERIFY]} to be verified."
    ]
    if len(by_id) and n[DocStatus.VERIFY] == len(by_id):
        parts.append("Every item is shown as to be verified because the entry rule or the curated data could not be confirmed.")
    elif first:
        parts.append(f"Start with: {', '.join(first)}.")
    book = next((i for i in timeline if i.kind is TimelineKind.BOOK_APPOINTMENT), None)
    if book is not None:
        parts.append("Book your appointment now." if book.date <= trip.today else f"Book your appointment by {book.date.isoformat()}.")
    parts.append("Confirm every item on the official source. The consulate decides and the app cannot promise a visa.")
    return " ".join(parts)


# ----------------------------------------------------------------------------- live-check labels (used by the builder)


def live_source_title(src: SourceResult, title: str) -> str:
    """'Title - Checked live at 2026-12-01 14:03 UTC' or the honest reason it was not read."""
    if src.checked_live_label and src.status in (LiveStatus.OK_UNCHANGED, LiveStatus.OK_CHANGED):
        extra = " (changed since our last check: verify)" if src.status is LiveStatus.OK_CHANGED else ""
        return f"{title} - {src.checked_live_label}{extra}"[:200]
    reason = {
        LiveStatus.BLOCKED: "the site did not allow an automatic read",
        LiveStatus.UNREACHABLE: "the site could not be reached",
        LiveStatus.SKIPPED: "link only, not read automatically",
    }.get(src.status, "not read")
    return f"{title} - not checked live: {reason}"[:200]
