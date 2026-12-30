"""VISA_EXPLAIN (docs/process/PLAN_AMENDMENT_VISA.md A3.5, on by default by user decision): the 'Your document pack' text.

The model only turns server-built facts into 3 to 5 plain sentences. It never sees a URL, a name, a nationality, a
fetched page or free text from the user. Its output is accepted only if ALL of these hold, otherwise the rule-based
text (built by `visa_checklist.document_pack_summary`) stays and the INFO warning VISA_EXPLAIN_RULE_BASED is added:

0. no internal document id: a sent id is replaced by its name, any other id-shaped token rejects (A12.1);
1. no URL or domain in the text, and `clean_llm_text` leaves at least 20 characters;
2. every number appears in the facts (`numbers_grounded`);
3. no new requirement: no document or requirement term (EN and FR, from the catalogue aliases plus a list of
   requirement words) that is absent from the document names of the facts;
4. no promise wording (guarantee, 100%, will be approved, chances of approval, bribe, ... and French forms);
5. date roles: no written-month date, and a date is not described with a word that gives it another role (A9.10b);
6. `priority_ids` is cut to the ids that were sent (at most 5; unknown ids are dropped).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.agents.base import _load_prompt
from app.agents.runtime import extract_json
from app.models.common import ContentOrigin, DocGroup, DocStatus, TimelineKind
from app.models.request import PlanRequest
from app.models.sections import RequiredDocument, VisaSection
from app.orchestration.synthesizer import _DOMAIN_RE, _URL_RE, clean_llm_text, numbers_grounded
from app.services.visa_kb import VisaKb, get_kb
from app.tools.visa_extract import fold

STEP_NAME = "VISA_EXPLAIN"
MAX_SUMMARY_CHARS = 600
MAX_PRIORITY = 5
MAX_FACT_DOCS = 12
_MIN_CHARS = 20

# Requirement words that are a new requirement when they are not in the document names of the facts (EN and FR).
REQUIREMENT_WORDS = (
    "certificate", "letter", "statement", "insurance", "attestation", "permit", "invitation", "deed", "affidavit",
    "notarised", "notarized", "bond", "deposit", "ticket", "vaccination", "vaccine", "police", "sponsor", "transcript",
    "certificat", "lettre", "releve", "assurance", "titre de sejour", "invitation", "acte", "justificatif",
    "vaccin", "casier", "garant", "billet",
)
DENY = (
    r"guarantee", r"guaranteed", r"guarantees", r"100\s?%", r"certain approval", r"will be approved", r"chances? of approval",
    r"approval is certain", r"sure to be approved", r"bribe", r"agent who can", r"agents? (?:can|will) (?:get|secure)",
    r"garanti", r"garantie", r"garantis", r"approbation certaine", r"sera accepte", r"sera approuve", r"chances? d approbation",
    r"chances? d obtenir", r"pot de vin", r"agent qui peut",
)
_DENY_RE = re.compile(r"\b(?:" + "|".join(DENY) + r")", re.IGNORECASE)
_BANDS = (("under_6", 0, 5), ("age_6_11", 6, 11), ("age_12_17", 12, 17), ("age_18_25", 18, 25), ("age_26_plus", 26, 200))
_FIRM = {DocStatus.REQUIRED: 0, DocStatus.LIKELY: 1, DocStatus.OPTIONAL: 2, DocStatus.VERIFY: 3}


# A9.10a: the key says what the date means (a recommendation is not an opening date)
_DATE_KEYS = {
    TimelineKind.EARLIEST: "earliest_application_date",
    TimelineKind.BOOK_APPOINTMENT: "recommended_book_appointment_by",
    TimelineKind.LATEST: "latest_application_date",
    TimelineKind.TRAVEL: "travel_start_date",
}
_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_WRITTEN_DATE_RE = re.compile(
    rf"(?i)\b\d{{1,2}}\s+{_MONTHS}\s+\d{{4}}\b|\b{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}\b"
)
_ISO_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_BAD_BEFORE = {
    "recommended_book_appointment_by": re.compile(r"(?i)\b(from|after|opens?|opening|bookable|available|earliest|starting|start)\b"),
    "earliest_application_date": re.compile(r"(?i)\b(by|before|deadline|latest|until|no later)\b"),
    "latest_application_date": re.compile(r"(?i)\b(from|after|opens?|earliest|starting)\b"),
}


def date_roles_ok(text: str, payload: dict[str, Any]) -> bool:
    """A9.10b. No written-month dates; an ISO date with exactly one role may not follow a word that gives it another."""
    if _WRITTEN_DATE_RE.search(text):
        return False
    roles: dict[str, list[str]] = {}
    for key, value in (payload.get("dates") or {}).items():
        roles.setdefault(str(value), []).append(key)
    for m in _ISO_RE.finditer(text):
        keys = roles.get(m.group(0), [])
        if len(keys) != 1 or keys[0] not in _BAD_BEFORE:
            continue
        sentence_start = max(text.rfind(c, 0, m.start()) for c in ".!?;\n") + 1
        before = " ".join(text[sentence_start : m.start()].split()[-8:])
        if _BAD_BEFORE[keys[0]].search(before):
            return False
    return True


@dataclass(frozen=True)
class ExplainFacts:
    payload: dict[str, Any]
    json_text: str
    doc_ids: frozenset[str]
    names_text: str  # folded document names and visa type: the only document vocabulary the text may use
    id_names: dict[str, str] = field(default_factory=dict)  # sent document id -> its document name (A7.8-4)


@dataclass(frozen=True)
class ExplainResult:
    ok: bool
    reason: str  # enum-like string, safe to log
    summary: str = ""
    priority_ids: tuple[str, ...] = ()


def explain_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"summary": {"type": "string"}, "priority_ids": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_PRIORITY}},
        "required": ["summary", "priority_ids"],
        "additionalProperties": False,
    }


def _unique_docs(docs: list[RequiredDocument]) -> list[RequiredDocument]:
    """One entry per document id (the most cautious status), firmest first, capped for the prompt size."""
    best: dict[str, RequiredDocument] = {}
    for d in docs:
        if not d.id or d.status is None:
            continue
        old = best.get(d.id)
        if old is None or _FIRM[d.status] > _FIRM[old.status or DocStatus.VERIFY]:
            best[d.id] = d
    return sorted(best.values(), key=lambda d: _FIRM[d.status or DocStatus.VERIFY])[:MAX_FACT_DOCS]


def explain_facts(section: VisaSection, req: PlanRequest, warning_codes: list[str]) -> ExplainFacts | None:
    """Server-built facts (about 350 tokens or less). No URLs, names, nationalities, fetched text or user free text."""
    docs = _unique_docs(section.documents)
    if not docs:
        return None
    ages = [t.age_at_departure for t in req.travelers]
    counts = {name: sum(1 for a in ages if lo <= a <= hi) for name, lo, hi in _BANDS}
    status_counts: dict[str, int] = {}
    for d in docs:
        status_counts[d.status.value if d.status else "VERIFY"] = status_counts.get(d.status.value if d.status else "VERIFY", 0) + 1
    reqs = sorted({t.requirement.value for t in section.per_traveler})
    vtypes = sorted({t.visa_type for t in section.per_traveler if t.visa_type})
    payload: dict[str, Any] = {
        "requirement": reqs,
        "visa_type": vtypes[:1],
        "travellers": {k: v for k, v in counts.items() if v},
        "document_count": len(docs),
        "status_counts": status_counts,
        "documents": [[d.id, d.name[:45], d.status.value if d.status else "VERIFY"] for d in docs],  # [id, name, status]
        "dates": {_DATE_KEYS[t.kind]: t.date.isoformat() for t in section.timeline if t.kind in _DATE_KEYS},
        "book_by_passed": any(t.kind is TimelineKind.BOOK_APPOINTMENT and t.overdue for t in section.timeline),
        "warnings": sorted(set(warning_codes))[:6],
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    names = fold(" ".join([d.name for d in docs] + vtypes))
    return ExplainFacts(payload, text, frozenset(d.id for d in docs if d.id), names, {d.id: d.name for d in docs if d.id})


def build_prompt(req: PlanRequest, facts: ExplainFacts, today: str) -> tuple[str, str]:
    system = _load_prompt("visa_explain.md").replace("{today}", today).replace("{output_language}", req.preferences.output_language)
    return system, f"<visa_facts>\n{facts.json_text}\n</visa_facts>\nWrite the document pack text now."


def _catalogue_terms(kb: VisaKb | None) -> set[str]:
    terms: set[str] = set()
    if kb is not None:
        for e in kb.collection("documents"):
            for a in e.data.get("aliases") or []:
                f = fold(str(a)).strip()
                if len(f) >= 4:
                    terms.add(f)
    terms.update(fold(w) for w in REQUIREMENT_WORDS)
    return terms


def _has(term: str, text: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text) is not None


_ID_RE = re.compile(r"(?i)(?<![A-Za-z0-9_.])[a-z]{2,}\.[a-z0-9_]{2,}(?![A-Za-z0-9_])")


def _id_table(facts: ExplainFacts) -> dict[str, str]:
    table: dict[str, str] = {}
    for doc_id, name in facts.id_names.items():
        low = doc_id.lower()
        table[low] = name
        table[low.replace("_", "")] = name
    return table


def _collapse_echo(text: str, name: str) -> str:
    """"application form (Schengen visa application form (Germany))" -> the name once. Pure. The words before the
    parenthesis must be a suffix of the name (or of its core without the country), otherwise the text is unchanged."""
    core = re.sub(r"\s*\([^)]*\)\s*$", "", name)
    fcore, fname = fold(core), fold(name)
    pat = re.compile(r"\(\s*" + re.escape(name) + r"\s*\)")
    out = text
    pos = 0
    while True:
        m = pat.search(out, pos)
        if m is None:
            return out
        prefix = out[: m.start()].rstrip()
        words = prefix.split()
        done = False
        for j in range(min(6, len(words)), 0, -1):
            tail = " ".join(words[-j:])
            ft = fold(tail)
            if len(ft) >= 4 and (fcore.endswith(ft) or fname.endswith(ft)):
                if prefix.endswith(tail):
                    start = len(prefix) - len(tail)
                    out = out[:start] + name + out[m.end():]
                    pos = start + len(name)
                    done = True
                break
        if not done:
            pos = m.end()


def _replace_doc_ids(text: str, facts: ExplainFacts) -> str | None:
    """An internal document id ("schengen.passport", "de.form") must never reach the user: a sent id becomes its
    document name (also in the form the text cleaner leaves, without underscores); any other id-shaped token rejects
    the text. A name followed by its own id is not doubled."""
    table = _id_table(facts)
    bad = False

    def sub(m: re.Match[str]) -> str:
        nonlocal bad
        name = table.get(m.group(0).lower())
        if name is None:
            bad = True
            return m.group(0)
        return name

    out = _ID_RE.sub(sub, text)
    if bad:
        return None
    for name in dict.fromkeys(facts.id_names.values()):
        out = _collapse_echo(out, name)
    return out


def validate(raw: str, facts: ExplainFacts, kb: VisaKb | None | Any = "auto", *, keep_cjk: bool = False) -> ExplainResult:
    """Accept the model reply only if every check of A3.5 passes."""
    data = extract_json(raw)
    if not isinstance(data, dict):
        return ExplainResult(False, "NOT_JSON")
    text_raw = str(data.get("summary") or "")
    replaced = _replace_doc_ids(text_raw, facts)
    if replaced is None:  # an unknown id-shaped token; a real URL or domain keeps its own reason
        return ExplainResult(False, "URL" if _URL_RE.search(text_raw) or _DOMAIN_RE.search(text_raw) else "DOC_ID")
    if _URL_RE.search(replaced) or _DOMAIN_RE.search(replaced):
        return ExplainResult(False, "URL")
    clean = clean_llm_text(replaced, MAX_SUMMARY_CHARS, keep_cjk=keep_cjk)
    if len(clean) < _MIN_CHARS:
        return ExplainResult(False, "TOO_SHORT")
    if _ID_RE.search(clean):
        return ExplainResult(False, "DOC_ID")
    folded = fold(clean)
    if _DENY_RE.search(folded) or re.search(r"100\s?%", clean):
        return ExplainResult(False, "PROMISE_WORDING")
    if not numbers_grounded(clean, facts.json_text + " " + " ".join(facts.id_names.values())):
        return ExplainResult(False, "UNGROUNDED_NUMBER")
    if not date_roles_ok(clean, facts.payload):
        return ExplainResult(False, "DATE_ROLE")
    kb_ = get_kb() if kb == "auto" else kb
    for term in _catalogue_terms(kb_):
        if _has(term, folded) and not _has(term, facts.names_text):
            return ExplainResult(False, "NEW_REQUIREMENT")
    raw_ids = data.get("priority_ids")
    ids = [str(i) for i in (raw_ids if isinstance(raw_ids, list) else [])]
    keep = tuple(dict.fromkeys(i for i in ids if i in facts.doc_ids))[:MAX_PRIORITY]
    return ExplainResult(True, "OK", clean, keep)


def apply(section: VisaSection, result: ExplainResult) -> VisaSection:
    """The validated text becomes the explanation (AI_DRAFT); priority documents move first inside their group."""
    prio = {pid: i for i, pid in enumerate(result.priority_ids)}
    docs = sorted(
        enumerate(section.documents),
        key=lambda p: (list(DocGroup).index(p[1].group), prio.get(p[1].id or "", len(prio)), p[0]),
    )
    return section.model_copy(
        update={"explanation": result.summary, "content_origin": ContentOrigin.AI_DRAFT, "documents": [d for _, d in docs]}
    )
