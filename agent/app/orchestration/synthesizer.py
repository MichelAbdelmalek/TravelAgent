"""SynthesizerAgent: compact JSON of all sections in, overview/checklist/assignments out (no tools)."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from app.agents.base import AgentContext, _load_prompt, render_prompt
from app.agents.runtime import extract_json
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, Confidence, FactOrigin, Money, Warning_
from app.models.request import PlanRequest
from app.models.result import SynthesisDraft, SynthOverview
from app.models.sections import (
    BudgetSection,
    ChannelOrigin,
    DiningSection,
    FigureBasis,
    FlightSection,
    HotelSection,
    ItinerarySection,
    VisaSection,
)
from app.orchestration.deadline import estimate_tokens
from app.orchestration.fallbacks import country_name, is_search_row
from app.services.budget import flight_figure
from app.services.flight_figure import best_balance_pick_text

FLIGHTS_SUMMARY_MAX_CHARS = 600
OVERVIEW_SUMMARY_MAX_CHARS = 900
_MIN_TEXT_CHARS = 20

_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL_RE = re.compile(r"(?i)\b(?:https?|ftp)://\S+|\bwww\.\S+")
_TLDS = "com|org|net|gov|edu|info|io|co|uk|fr|de|ae|it|es|nl|ch|us|ca|au|jp|tr|in|eu|app|travel|aero"
_DOMAIN_RE = re.compile(rf"(?i)\b(?:[a-z0-9-]+\.)+(?:{_TLDS})\b(?:/\S*)?")
_TAG_RE = re.compile(r"<[^>]{0,200}>")
_MD_CHARS_RE = re.compile(r"[*_`#>|~]+")
_SPACE_RE = re.compile(r"\s+")
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


# A12.4a: CJK and related blocks (Hangul, kana, ideographs, CJK punctuation, full-width forms). Arabic, Cyrillic,
# Devanagari and other scripts are not in this set.
_CJK_RE = re.compile(
    "[\u1100-\u11ff\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3100-\u318f\u31a0-\u31ff\u3200-\u32ff"
    "\u3400-\u4dbf\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef"
    "\U00020000-\U0002fa1f]"
)
_CJK_LANGS = frozenset({"zh", "ja", "ko"})


def cjk_output(lang: str) -> bool:
    """True when the plan's output language is written in CJK script (then CJK text is kept)."""
    return (lang or "").split("-")[0].lower() in _CJK_LANGS


def has_foreign_script(text: str, keep_cjk: bool) -> bool:
    return not keep_cjk and bool(_CJK_RE.search(text or ""))


def clean_llm_text(text: str | None, limit: int, *, keep_cjk: bool = False) -> str:
    """Strip URLs, domains, HTML and markdown from model text and cap its length (output is rendered escaped).
    CJK characters are removed unless `keep_cjk` (the plan language is zh, ja or ko)."""
    if not text:
        return ""
    out = _MD_LINK_RE.sub(r"\1", text)
    out = _URL_RE.sub("", out)
    out = _DOMAIN_RE.sub("", out)
    out = _TAG_RE.sub("", out)
    out = _MD_CHARS_RE.sub("", out)
    if not keep_cjk:
        out = _CJK_RE.sub("", out)
    out = _SPACE_RE.sub(" ", out).strip().strip("\"'")
    if len(out) > limit:
        cut = out[:limit]
        end = max(cut.rfind(". "), cut.rfind("."))
        out = cut[: end + 1] if end >= limit // 2 else cut.rstrip()
    return out


def _int_parts(text: str) -> set[str]:
    out = set()
    for tok in _NUM_RE.findall(text):
        whole = tok.replace(",", "").split(".")[0].lstrip("0") or "0"
        out.add(whole)
    return out


def numbers_grounded(text: str, facts_json: str) -> bool:
    """True if every number in `text` also appears (integer part) in the facts the model was given."""
    return _int_parts(text) <= _int_parts(facts_json)


def _safe(text: Any, limit: int = 160) -> str:
    return clean_llm_text(str(text), limit)


def _figure_money(o: Any) -> Money | None:
    """The flight figure of a web option (A7.3f). With fare picks the Best balance pick is the one figure (I1), and
    `flights_summary_payload` then carries no web price."""
    fig = flight_figure(o)
    return Money(amount=fig[0], currency=fig[1]) if fig else None


def _money(m: Any) -> dict[str, Any] | None:
    return {"amount": str(m.amount), "currency": m.currency} if m is not None else None


def flights_summary_payload(req: PlanRequest, flights: FlightSection) -> dict[str, Any]:
    """Facts only (numbers, IATA/airline codes, enum values, server reason strings). No URLs, no page text."""
    by_id = {o.id: o for o in flights.options}
    picks = flights.picks
    lead = best_balance_pick_text(flights, req.budget.currency)  # I1: with fare picks, THE flight figure

    def facts(pid: str | None) -> dict[str, Any] | None:
        o = by_id.get(pid) if pid else None
        if o is None:
            return None
        return {
            "carriers": list(o.carriers)[:4],
            "price": _money(_figure_money(o)) if lead is None else None,
            "price_low": _money(o.figure_low) if o.figure_basis == FigureBasis.FLOOR and lead is None else None,  # A11.5c
            "price_scope": o.price_scope.value,
            "figure_basis": o.figure_basis.value if o.figure_basis else None,
            "outbound_stops": o.stops,
            "return_stops": o.return_stops,
            "stops": o.stops,
            "duration_minutes": o.total_duration_minutes,
            "value_score": o.value_score,
            "comfort_score": o.comfort_score,
            "price_score": o.price_score,
            "duration_score": o.duration_score,
            "comfort_confidence": o.comfort_confidence.value,
            "red_eye": o.red_eye,
            "overnight_layover": o.overnight_layover,
            "self_transfer": o.self_transfer,
            "reasons": [r for r in (_safe(x) for x in o.reasons[:3]) if r],
        }

    sp = flights.search_params
    rf = flights.route_facts
    return {
        "currency": req.budget.currency,
        "route": {"from": sp.origin_iata if sp else None, "to": sp.destination_iata if sp else None},
        "price_status": "unverified research estimates, not quotes",
        **({"fare_pick": lead} if lead else {}),
        **({"no_airport": True} if sp is not None and sp.destination_iata is None else {}),
        "picks": {
            "cheapest": facts(picks.cheapest_id if picks else None),
            "best_value": facts(picks.best_value_id if picks else None),
            "most_comfortable": facts(picks.most_comfortable_id if picks else None),
        },
        "route_facts": {"distance_km": rf.distance_km, "nonstop_estimate_minutes": rf.nonstop_estimate_minutes} if rf else None,
    }


def visa_note(visa: VisaSection) -> str:
    """A8.3e. 'Entry rule from the curated official source, checked <date>' only when every traveller's fact is reviewed
    (not draft, not stale, confidence at least MEDIUM); otherwise the honest 'not confirmed'. Then the channel."""
    facts = [t.fact for t in visa.per_traveler]
    reviewed = bool(facts) and all(
        f is not None and (
            f.origin is FactOrigin.RULE  # a rule (own country, free movement) has no source date and needs none
            or (not f.draft and not f.stale and f.confidence in (Confidence.HIGH, Confidence.MEDIUM) and f.last_checked)
        )
        for f in facts
    )
    dated = [f.last_checked for f in facts if f is not None and f.origin is not FactOrigin.RULE and f.last_checked is not None]
    if reviewed and dated:
        note = f"Entry rule from the curated official source, checked {max(dated).isoformat()}."
    elif reviewed:
        note = "Entry by rule: own country or EU/EEA/Swiss free movement."
    else:
        note = "Entry rule not confirmed; point the traveller to the official portal."
    app = visa.application
    if app is not None and app.provider_name:
        if app.channel_origin == ChannelOrigin.CURATED:
            note += f" Apply through {app.provider_name} (named by the embassy)."
        elif app.channel_origin == ChannelOrigin.OFFICIAL_PAGE:
            note += f" {app.provider_name} is named on the official page (unconfirmed)."
    return note


_NONSTOP_CLAIM = re.compile(r"(?i)non[\s-]?stop|direct flight")
_PRICE_WORD = re.compile(r"(?i)\b(price|prices|fare|fares|costs?)\b")


RANGE_WINDOW_CHARS = 40


def _int_of(tok: str) -> str:
    return tok.replace(",", "").split(".")[0].lstrip("0") or "0"


def _amount_int(m: Any) -> str | None:
    if isinstance(m, dict) and m.get("amount") not in (None, ""):
        ints = _int_parts(str(m["amount"]))
        return next(iter(ints)) if ints else None
    return None


def low_end_alone(text: str, picks: list[dict[str, Any]], other_amounts: Any = frozenset()) -> bool:
    """A12.2: a pick's `price_low` (the lower end of a range) may only be written next to the figure (`price`) of that
    pick, within RANGE_WINDOW_CHARS. Skipped when the two integer parts are equal or the low end's integer part is
    also another amount of the facts (then its role cannot be told from the text)."""
    tokens = [(m.start(), _int_of(m.group(0))) for m in _NUM_RE.finditer(text)]
    for p in picks:
        low, fig = _amount_int(p.get("price_low")), _amount_int(p.get("price"))
        if low is None or fig is None or low == fig or low in other_amounts:
            continue
        figs = [pos for pos, v in tokens if v == fig]
        for pos, v in tokens:
            if v == low and not any(abs(pos - f) <= RANGE_WINDOW_CHARS for f in figs):
                return True
    return False


def _other_amount_ints(facts: Any) -> set[str]:
    """Integer parts of every money amount in the facts except those under a key named `price_low`."""
    out: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "price_low":
                    continue
                if k == "amount" and isinstance(v, str):
                    out.update(_int_parts(v))
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(facts)
    return out


def claims_reason(text: str, picks: list[dict[str, Any]], other_amounts: Any = frozenset()) -> str | None:
    """A8.2d / A9.10c / A12.2, shared by the overview and the flights summary: non-stop (or direct) only when some pick
    is non-stop both ways; a price or fare word only when no pick's figure is a distance-based FLOOR, or the text says
    'estimate'; the low end of a range never alone. Returns the reason code of the first rule broken, else None."""
    if _NONSTOP_CLAIM.search(text) and not any(p.get("outbound_stops") == 0 and p.get("return_stops") == 0 for p in picks):
        return "NONSTOP_CLAIM"
    if any(p.get("figure_basis") == "FLOOR" for p in picks) and _PRICE_WORD.search(text) and "estimate" not in text.lower():
        return "FLOOR_CALLED_PRICE"
    if low_end_alone(text, picks, other_amounts):
        return "LOW_END_ALONE"
    return None


def claims_consistent(text: str, picks: list[dict[str, Any]]) -> bool:
    return claims_reason(text, picks) is None


def overview_consistent(text: str, facts_json: str) -> bool:
    """A8.2d: the overview goes through `claims_reason` with the picks of the plan facts."""
    return _facts_claims_reason(text, facts_json, ("flights", "picks")) is None


def _facts_claims_reason(text: str, facts_json: str, path: tuple[str, ...]) -> str | None:
    try:
        facts = json.loads(facts_json)
    except ValueError:
        return None
    node: Any = facts
    for key in path:
        node = (node or {}).get(key) if isinstance(node, dict) else None
    picks = [p for p in (node or {}).values() if p] if isinstance(node, dict) else []
    return claims_reason(text, picks, _other_amount_ints(facts))


def synth_payload_compact(
    req: PlanRequest,
    brief: TripBrief,
    *,
    visa: VisaSection | None,
    flights: FlightSection | None,
    hotels: HotelSection | None,
    itinerary: ItinerarySection | None,
    dining: DiningSection | None,
    budget: BudgetSection | None,
    warnings: list[Warning_],
    max_tokens: int,
) -> dict[str, Any]:
    """Numbers, codes and server-generated reason strings only. Never fetched page text or URLs.

    The result is capped to `max_tokens` (chars/3.5 heuristic) by dropping the least important parts.
    """
    rd = brief.resolved_dates
    out: dict[str, Any] = {
        "today": date.today().isoformat(),
        "destination": _safe(country_name(req.destination.country), 60),
        "dates": {"start": rd.start_date.isoformat(), "end": rd.end_date.isoformat(), "nights": rd.nights},
        "cities": [{"city": _safe(c.city, 40), "nights": c.nights} for c in brief.city_plan][:8],
        "party": brief.party.model_dump(mode="json", exclude={"children_ages"}),
        "currency": req.budget.currency,
    }
    out["origin"] = {"city": _safe(req.origin.city or "", 60) or None, "country": _safe(country_name(req.residence.country), 60)}
    if visa:
        out["visa"] = {
            "requirements": sorted({t.requirement.value for t in visa.per_traveler}),
            "note": visa_note(visa),
        }
    if flights:
        out["flights"] = flights_summary_payload(req, flights)
    if budget:
        out["budget"] = {
            "status": budget.status.value if budget.status else None,
        }
        if budget.intercity_at_risk:
            out["budget"]["intercity_at_risk"] = True
    if hotels:
        out["hotel_cities"] = [_safe(s.city, 40) for s in hotels.city_stays][:8]
    if itinerary:
        out["itinerary_days"] = [{"day": d.day_number, "city": _safe(d.city, 40)} for d in itinerary.days][:14]
    if dining:
        out["restaurant_count"] = len([r for r in dining.restaurants if not is_search_row(r)])
    out["warnings"] = [
        {"code": _safe(w.code, 40), "severity": w.severity.value, "message": _safe(w.message, 140)} for w in warnings
    ][:8]

    def too_big() -> bool:
        return estimate_tokens(json.dumps(out, ensure_ascii=False, default=str)) > max_tokens

    for key in ("warnings", "itinerary_days", "restaurant_count", "hotel_cities", "cities"):
        if not too_big():
            break
        out.pop(key, None)
    if too_big() and "flights" in out:
        for pick in out["flights"]["picks"].values():
            if pick:
                pick.pop("reasons", None)
    if too_big() and "flights" in out:
        out.pop("flights")
    return out


def json_unparseable(text: str) -> bool:
    """A10.3: True when the model output holds no JSON object at all (a parse failure, not a content rejection)."""
    return extract_json(text) is None


def overview_check(text: str, facts_json: str, *, keep_cjk: bool = False) -> tuple[SynthOverview | None, str]:
    """Validate the SYNTH reply (JSON object) against SynthOverview. (overview, "OK") or (None, reason) with the
    closed reasons NOT_JSON, TOO_SHORT, UNGROUNDED_NUMBER, NONSTOP_CLAIM, FLOOR_CALLED_PRICE, LOW_END_ALONE."""
    data = extract_json(text)
    if not isinstance(data, dict):
        return None, "NOT_JSON"
    title = clean_llm_text(str(data.get("title") or ""), 80, keep_cjk=keep_cjk)
    summary = clean_llm_text(str(data.get("summary") or ""), OVERVIEW_SUMMARY_MAX_CHARS, keep_cjk=keep_cjk)
    raw_h = data.get("highlights")
    highlights = [
        h for h in (clean_llm_text(str(x), 120, keep_cjk=keep_cjk) for x in (raw_h if isinstance(raw_h, list) else [])[:6]) if h
    ]
    if len(title) < 3 or len(summary) < _MIN_TEXT_CHARS:
        return None, "TOO_SHORT"
    joined = f"{title} {summary} {' '.join(highlights)}"
    if not numbers_grounded(joined, facts_json):
        return None, "UNGROUNDED_NUMBER"
    reason = _facts_claims_reason(joined, facts_json, ("flights", "picks"))
    if reason:
        return None, reason
    return SynthOverview(title=title, summary=summary, highlights=highlights[:5]), "OK"


def parse_overview_json(text: str, facts_json: str, *, keep_cjk: bool = False) -> SynthOverview | None:
    return overview_check(text, facts_json, keep_cjk=keep_cjk)[0]


def flights_summary_check(text: str, facts_json: str, *, keep_cjk: bool = False) -> tuple[str | None, str]:
    clean = clean_llm_text(text, FLIGHTS_SUMMARY_MAX_CHARS, keep_cjk=keep_cjk)
    if not clean:
        return None, "EMPTY"
    if len(clean) < _MIN_TEXT_CHARS:
        return None, "TOO_SHORT"
    if not numbers_grounded(clean, facts_json):
        return None, "UNGROUNDED_NUMBER"
    reason = _facts_claims_reason(clean, facts_json, ("picks",))
    if reason:
        return None, reason
    return clean, "OK"


def validate_flights_summary(text: str, facts_json: str, *, keep_cjk: bool = False) -> str | None:
    return flights_summary_check(text, facts_json, keep_cjk=keep_cjk)[0]


def build_flights_summary_prompt(req: PlanRequest, payload: dict[str, Any]) -> tuple[str, str, str]:
    """(system, user, facts_json). Standalone prompt: no tools, plain-text answer."""
    system = _fill(_load_prompt("flights_summary.md"), req)
    facts = json.dumps(payload, ensure_ascii=False, default=str)
    return system, f"<flight_facts>\n{facts}\n</flight_facts>\nWrite the explanation now.", facts


def build_overview_prompt(req: PlanRequest, payload: dict[str, Any]) -> tuple[str, str, str]:
    system = _fill(_load_prompt("synth_overview.md"), req)
    facts = json.dumps(payload, ensure_ascii=False, default=str)
    return system, f"<plan_facts>\n{facts}\n</plan_facts>\nWrite the overview now.", facts


def _fill(text: str, req: PlanRequest) -> str:
    return text.replace("{today}", date.today().isoformat()).replace("{output_language}", req.preferences.output_language)


def synth_payload(
    req: PlanRequest,
    brief: TripBrief,
    *,
    visa: VisaSection | None,
    flights: FlightSection | None,
    hotels: HotelSection | None,
    itinerary: ItinerarySection | None,
    dining: DiningSection | None,
    budget: BudgetSection | None,
    warnings: list[Warning_],
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "today": date.today().isoformat(),
        "brief": {
            "dates": brief.resolved_dates.model_dump(mode="json", exclude={"alternatives"}),
            "city_plan": [c.model_dump(mode="json", exclude={"reason"}) for c in brief.city_plan],
            "party": brief.party.model_dump(mode="json"),
            "assumptions": brief.assumptions,
        },
        "traveler_refs": [t.ref for t in req.travelers],
        "warnings": [{"code": w.code, "severity": w.severity.value, "message": w.message} for w in warnings],
    }
    if visa:
        app = visa.application
        out["visa"] = {
            "per_traveler": [
                {"ref": t.traveler_ref, "requirement": t.requirement.value, "visa_type": t.visa_type, "confidence": t.confidence.value}
                for t in visa.per_traveler
            ],
            "processing_time": visa.processing_time.model_dump(mode="json") if visa.processing_time else None,
            "channel": app.channel.value if app else None,
            "appointment_link": app.appointment_link.url if app and app.appointment_link else None,
            "info_link": app.official_info_link.url if app and app.official_info_link else None,
        }
    if flights:
        out["flights"] = [
            {"id": o.id, "label": o.label.value, "price": o.price.model_dump(mode="json") if o.price else None, "stops": o.stops, "minutes": o.total_duration_minutes}
            for o in flights.options
        ]
    if hotels:
        out["hotels"] = [
            {"city": s.city, "options": [{"name": r.name, "total": r.total_price.model_dump(mode="json") if r.total_price else None, "area": r.neighborhood} for r in s.recommendations]}
            for s in hotels.city_stays
        ]
    if itinerary:
        out["itinerary_days"] = [
            {"day_number": d.day_number, "date": d.date.isoformat(), "city": d.city, "theme": d.theme,
             "places": [i.place.name for i in d.items if i.place][:6]}
            for d in itinerary.days
        ]
    if dining:
        out["restaurants"] = [{"id": r.id, "name": r.name, "city": r.city, "area": r.neighborhood} for r in dining.restaurants]
    if budget:
        out["budget"] = {
            "status": budget.status.value if budget.status else None,
        }  # A14.4: status only, no amounts (the model must not state budget figures)
        if budget.intercity_at_risk:
            out["budget"]["intercity_at_risk"] = True
    return out


class SynthesizerAgent:
    agent_name = AgentName.SYNTHESIZER
    submit_tool_name = "submit_synthesis"
    role = "the Lead Travel Planner"

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx

    async def run(self, req: PlanRequest, payload: dict[str, Any]) -> tuple[SynthesisDraft, RunTrace]:
        s = self.ctx.settings
        system = render_prompt(
            "synthesizer.md",
            {
                "role": self.role,
                "today": date.today().isoformat(),
                "output_language": req.preferences.output_language,
                "max_searches": 0,
                "max_fetches": 0,
                "max_iterations": 3,
                "submit_tool": self.submit_tool_name,
            },
        )
        user = "<plan_inputs>\n" + json.dumps(payload, ensure_ascii=False, default=str) + "\n</plan_inputs>\nProduce the synthesis now."
        trace = RunTrace()
        async def attempt(model: str):
            return await self.ctx.runtime.run_json(
                model=model,
                system=system,
                user_content=user,
                output_model=SynthesisDraft,
                name=self.submit_tool_name,
                max_tokens=s.llm_max_output_tokens,
                trace=trace,
            )

        draft = await self.ctx.router.call("SYNTH_AGENTIC", attempt)
        assert isinstance(draft, SynthesisDraft)
        return draft, trace
