"""VISA_EXPLAIN (PLAN_AMENDMENT_VISA A3.5, on by default by user decision): the 'Your document pack' text.

The model only turns server-built facts into 3 to 5 plain sentences. It never sees a URL, a name, a nationality, a
fetched page or free text from the user. Its output is accepted only if ALL of these hold, otherwise the rule-based
text (built by `visa_checklist.document_pack_summary`) stays and the INFO warning VISA_EXPLAIN_RULE_BASED is added:

1. no URL or domain in the raw text, and `clean_llm_text` leaves at least 20 characters;
2. every number appears in the facts (`numbers_grounded`);
3. no new requirement: no document or requirement term (EN and FR, from the catalogue aliases plus a list of
   requirement words) that is absent from the document names of the facts;
4. no promise wording (guarantee, 100%, will be approved, chances of approval, bribe, ... and French forms);
5. `priority_ids` is cut to the ids that were sent (at most 5; unknown ids are dropped).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from app.agents.base import _load_prompt
from app.agents.runtime import extract_json
from app.models.common import ContentOrigin, DocGroup, DocStatus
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


@dataclass(frozen=True)
class ExplainFacts:
    payload: dict[str, Any]
    json_text: str
    doc_ids: frozenset[str]
    names_text: str  # folded document names and visa type: the only document vocabulary the text may use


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
        "dates": {t.kind.value.lower(): t.date.isoformat() for t in section.timeline},
        "warnings": sorted(set(warning_codes))[:6],
    }
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    names = fold(" ".join([d.name for d in docs] + vtypes))
    return ExplainFacts(payload, text, frozenset(d.id for d in docs if d.id), names)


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


def validate(raw: str, facts: ExplainFacts, kb: VisaKb | None | Any = "auto") -> ExplainResult:
    """Accept the model reply only if every check of A3.5 passes."""
    data = extract_json(raw)
    if not isinstance(data, dict):
        return ExplainResult(False, "NOT_JSON")
    text_raw = str(data.get("summary") or "")
    if _URL_RE.search(text_raw) or _DOMAIN_RE.search(text_raw):
        return ExplainResult(False, "URL")
    clean = clean_llm_text(text_raw, MAX_SUMMARY_CHARS)
    if len(clean) < _MIN_CHARS:
        return ExplainResult(False, "TOO_SHORT")
    folded = fold(clean)
    if _DENY_RE.search(folded) or re.search(r"100\s?%", clean):
        return ExplainResult(False, "PROMISE_WORDING")
    if not numbers_grounded(clean, facts.json_text):
        return ExplainResult(False, "UNGROUNDED_NUMBER")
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
