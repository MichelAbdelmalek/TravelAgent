"""Shared plumbing for specialist agents: context, prompt rendering, user message, link post-processing."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from app.agents.runtime import AgentRuntime
from app.agents.trace import RunTrace
from app.config import Settings
from app.llm.routing import ModelRouter
from app.models.brief import TripBrief
from app.models.common import AgentName, Section, Warning_
from app.models.request import PlanRequest
from app.services.link_policy import OfficialDomains, process_links
from app.tools.amadeus import amadeus_tools
from app.tools.deeplinks import deeplink_tools
from app.tools.places import PlacesClient, places_tool
from app.tools.registry import ToolSpec
from app.tools.web import FetchPolicy, WebToolkit

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
_VERSION_RE = re.compile(r"^<!--\s*version:.*?-->\s*", re.MULTILINE)


@dataclass
class AgentContext:
    settings: Settings
    runtime: AgentRuntime
    web: WebToolkit
    official: OfficialDomains
    amadeus: Any | None = None  # AmadeusClient
    places: PlacesClient | None = None
    places_cache: dict = field(default_factory=dict)  # per job (Google terms: no long-term caching)
    entry_llm: Any | None = None  # EntryLlm for the entry-type research fallback (hybrid mode only)
    fares: Any | None = None  # FareService (contract 1.17); None = no fare sources
    pinned_choice: Any | None = None  # FlightChoice a re-plan keeps (contract 1.21); None = search fares as usual
    router: ModelRouter = None  # type: ignore[assignment]  # per-task model routing; set in __post_init__ when omitted

    def __post_init__(self) -> None:
        if self.router is None:
            self.router = ModelRouter(self.settings)


@dataclass
class SpecialistResult:
    section_model: BaseModel
    trace: RunTrace
    warnings: list[Warning_] = field(default_factory=list)
    fare_offer_refs: dict[str, str] = field(default_factory=dict)  # pick id -> offer id; stays in the job, never in the result


@lru_cache
def _load_prompt(name: str) -> str:
    return _VERSION_RE.sub("", (PROMPT_DIR / name).read_text(encoding="utf-8"), count=1).strip()


def render_prompt(prompt_file: str, values: dict[str, Any]) -> str:
    """Preamble + role prompt with {placeholder} substitution. Only safe, server-derived values go in."""
    text = _load_prompt("_preamble.md") + "\n\n" + _load_prompt(prompt_file)
    for key, value in values.items():
        text = text.replace("{" + key + "}", str(value))
    return text


def sanitize_note(text: str, limit: int = 300) -> str:
    text = re.sub(r"</?\s*user_notes\s*>", "", text, flags=re.IGNORECASE)
    return text.replace("\n", " ").strip()[:limit]


def build_user_content(payload: dict[str, Any], capabilities: dict[str, bool], notes: list[str]) -> str:
    clean = [sanitize_note(n) for n in notes if n and n.strip()]
    note_block = "\n".join(f"- {n}" for n in clean) if clean else "(none)"
    return (
        "<trip_brief>\n"
        + json.dumps(payload, ensure_ascii=False, default=str)
        + "\n</trip_brief>\n"
        + "<capabilities>"
        + json.dumps(capabilities)
        + "</capabilities>\n<user_notes>\n"
        + note_block
        + "\n</user_notes>\nProduce your section now."
    )


def traveler_payload(req: PlanRequest, *, visa: bool = False) -> list[dict[str, Any]]:
    out = []
    for t in req.travelers:
        d: dict[str, Any] = {"ref": t.ref, "age": t.age_at_departure, "age_group": t.age_group.value}
        if visa:
            d["nationalities"] = list(t.nationalities)
            d["passport_expiry"] = t.passport_expiry.isoformat()
            d["prior_visas"] = [pv.model_dump(mode="json") for pv in t.prior_visas]
        out.append(d)
    return out


def base_payload(req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
    return {
        "residence_country": req.residence.country,
        "origin": req.origin.model_dump(mode="json"),
        "destination_country": req.destination.country,
        "trip_purpose": req.trip_purpose.value,
        "resolved_dates": brief.resolved_dates.model_dump(mode="json", exclude={"alternatives", "rationale"}),
        "city_plan": [c.model_dump(mode="json", exclude={"reason"}) for c in brief.city_plan],
        "party": brief.party.model_dump(mode="json"),
        "budget": {"currency": req.budget.currency, "guidance": brief.budget_guidance.model_dump(mode="json")},
        "travelers": traveler_payload(req),
    }


class BaseSpecialist:
    section: ClassVar[Section]
    agent_name: ClassVar[AgentName]
    prompt_file: ClassVar[str]
    submit_tool_name: ClassVar[str]
    output_model: ClassVar[type[BaseModel]]
    role: ClassVar[str]
    prompt_version: ClassVar[str] = "1"
    max_searches: ClassVar[int] = 4
    max_fetches: ClassVar[int] = 0
    visa_context: ClassVar[bool] = False

    def __init__(self, ctx: AgentContext) -> None:
        self.ctx = ctx

    @property
    def task(self) -> str:
        """Routing task name (LLM_TASK_MODELS key) of this specialist in agentic mode."""
        return f"SPECIALIST_{self.section.value}"

    # ---- hooks -------------------------------------------------------------
    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        raise NotImplementedError

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        return base_payload(req, brief)

    def notes(self, req: PlanRequest) -> list[str]:
        return [*(req.preferences.interests), *([req.preferences.notes] if req.preferences.notes else [])]

    def prompt_values(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        return {}

    def cache_inputs(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any] | None:
        return None

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        return draft

    # ---- helpers -----------------------------------------------------------
    def capabilities(self) -> dict[str, bool]:
        return {"amadeus": self.ctx.amadeus is not None, "places": self.ctx.places is not None}

    def provider_tools(self, names: list[str]) -> list[ToolSpec]:
        out: list[ToolSpec] = []
        if self.ctx.amadeus is not None:
            specs = amadeus_tools(self.ctx.amadeus)
            out += [specs[n] for n in names if n in specs]
        return out

    def link_tools(self, names: list[str]) -> list[ToolSpec]:
        specs = deeplink_tools()
        return [specs[n] for n in names]

    def places_tools(self) -> list[ToolSpec]:
        if self.ctx.places is None:
            return []
        return [places_tool(self.ctx.places, self.ctx.places_cache)]

    def web_tools(self, fetch_policy: FetchPolicy | None = None) -> list[ToolSpec]:
        s = self.ctx.settings
        return self.ctx.web.tools(
            max_searches=min(self.max_searches, s.max_web_searches_per_agent),
            max_fetches=min(self.max_fetches, s.max_web_fetches_per_agent),
            fetch_policy=fetch_policy,
        )

    # ---- run ---------------------------------------------------------------
    async def run(
        self, req: PlanRequest, brief: TripBrief, progress: Callable[[str], None] | None = None
    ) -> SpecialistResult:
        s = self.ctx.settings
        values = {
            "role": self.role,
            "today": date.today().isoformat(),
            "output_language": req.preferences.output_language,
            "max_searches": min(self.max_searches, s.max_web_searches_per_agent),
            "max_fetches": min(self.max_fetches, s.max_web_fetches_per_agent),
            "max_iterations": s.max_tool_iterations,
            "submit_tool": self.submit_tool_name,
            **self.prompt_values(req, brief),
        }
        system = render_prompt(self.prompt_file, values)
        user = build_user_content(self.payload(req, brief), self.capabilities(), self.notes(req))
        tools = self.tools(req, brief)

        async def attempt(model: str):
            return await self.ctx.runtime.run(
                agent=self.agent_name,
                model=model,
                system=system,
                user_content=user,
                tools=tools,
                output_model=self.output_model,
                submit_tool_name=self.submit_tool_name,
                max_iterations=s.max_tool_iterations,
                max_tokens=s.llm_max_output_tokens,
                progress=progress,
            )

        draft, trace = await self.ctx.router.call(self.task, attempt)
        section = self.finalize(draft, trace, req, brief)
        warnings = process_links(section, trace.seen_urls, self.ctx.official, visa_context=self.visa_context)
        return SpecialistResult(section_model=section, trace=trace, warnings=warnings)


def assign_ids(items: list[Any], prefix: str) -> None:
    """Make ids unique and non-empty (small models often skip or duplicate them)."""
    seen: set[str] = set()
    for i, item in enumerate(items, start=1):
        cur = (getattr(item, "id", "") or "").strip()
        if not cur or cur in seen:
            cur = f"{prefix}{i}"
            while cur in seen:
                cur += "x"
        item.id = cur
        seen.add(cur)
