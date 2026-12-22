"""Flight specialist.

Two paths:
* `FlightAgent.build_deterministic` (PIPELINE_MODE hybrid/deterministic): fixed research pipeline, server-side
  normalization, scoring, picks and labels. No LLM. Prices are always UNVERIFIED research, never quotes.
* `FlightAgent.run` (agentic): the LLM flow, plus the `research_flight_prices` tool; `finalize` still scores.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from app.agents.base import AgentContext, BaseSpecialist, SpecialistResult, assign_ids, base_payload
from app.agents.trace import RunTrace
from app.models.brief import TripBrief
from app.models.common import AgentName, DataSource, DatesMode, LinkKind, Section, Severity, Warning_
from app.models.request import PlanRequest
from app.models.sections import (
    AirportComparisonRow,
    FarePick,
    FlightNotice,
    FlightNoticeCode,
    FlightOption,
    FlightPicks,
    FlightResearch,
    FlightSection,
    PriceBasis,
)
from app.orchestration.fallbacks import flight_links, flight_search_params, is_iata
from app.services import flight_data as fd
from app.services.budget import flight_figure
from app.services.cache import ResultCache
from app.services.flight_choices import NEARBY_ONLY_TEXT, NO_ORIGIN_TEXT, build_flight_choices
from app.services.flight_figure import best_balance_pick_text
from app.services.flight_pin import CHOSEN_NEW_DATES_TEXT, FLIGHT_CHOSEN, apply_pin
from app.services.flight_scoring import WARN_COMFORT_NOT_DETERMINED, ScoringConfig, score_flights
from app.services.link_policy import make_link, process_links
from app.tools.flight_research import FlightResearchResult, ResearchRequest, research_flights
from app.tools.registry import ToolSpec, truncate, wrap_data

logger = logging.getLogger(__name__)

MAX_OPTIONS = 8
MAX_AIRLINE_LINKS = 6
PRICE_DISCLAIMER = (
    "Prices come from public web pages and search snippets. They are not live quotes and may be "
    "outdated or wrong. Confirm on the airline or booking site."
)
NO_DATA_NOTE = (
    "No flight prices or schedules could be found for this route. Compare fares on the search links below."
)
# LLM-reported prices must sit within this band around what research actually observed.
_PRICE_BAND = Decimal("0.25")


class ResearchPricesIn(BaseModel):
    """Arguments of `research_flight_prices`. Airports and month default to the trip; nothing personal."""

    origin_iata: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$", description="Origin airport IATA (default: trip origin)")
    dest_iata: str | None = Field(default=None, pattern=r"^[A-Za-z]{3}$", description="Destination airport IATA (default: trip arrival)")


def _airport_for_city(city: str | None, country: str | None) -> str | None:
    """Airport code of a stay city (A14.3: one resolver, folded match, then the nearest-airports map)."""
    ap = fd.airport_for_stay(city, country)
    return ap.iata if ap else None


def _with_airports(brief: TripBrief) -> TripBrief:
    """Fill missing arrival/departure IATA from the bundled airport list (deep links need IATA codes for all engines)."""
    upd: dict[str, str] = {}
    first, last = brief.city_plan[0], brief.city_plan[-1]
    if not brief.arrival_airport_iata and not first.airport_iata:
        a = _airport_for_city(first.city, first.country)
        if a:
            upd["arrival_airport_iata"] = a
    if not brief.departure_airport_iata and not last.airport_iata:
        a = _airport_for_city(last.city, last.country)
        if a:
            upd["departure_airport_iata"] = a
    return brief.model_copy(update=upd) if upd else brief


def _carrier_codes(options: list[FlightOption]) -> list[str]:
    seen: list[str] = []
    for o in options:
        codes = [*o.carriers, *(s.carrier_code for s in (*o.outbound, *o.inbound) if s.carrier_code)]
        for c in codes:
            c = c.strip().upper()
            if c and c not in seen:
                seen.append(c)
    return seen


class FlightAgent(BaseSpecialist):
    section = Section.FLIGHTS
    agent_name = AgentName.FLIGHTS
    prompt_file = "flights.md"
    prompt_version = "2"
    submit_tool_name = "submit_flights"
    output_model = FlightSection
    role = "the Flight Specialist"
    max_searches = 3  # only used when Amadeus is disabled
    max_fetches = 0

    def __init__(self, ctx: AgentContext) -> None:
        super().__init__(ctx)
        self._research_holder: list[FlightResearchResult] = []
        self._pref_warnings: list[Warning_] = []

    def tools(self, req: PlanRequest, brief: TripBrief) -> list[ToolSpec]:
        tools = self.provider_tools(["amadeus_location_search", "amadeus_flight_offers"])
        tools += self.link_tools(["build_flight_search_links"])
        if self.ctx.amadeus is None:
            tools += self.web_tools()
        if self.ctx.settings.flight_research_enabled:
            tools.append(self._research_tool(req, brief))
        return tools

    # ---- agentic: research tool -------------------------------------------------------------------
    def _research_request(self, req: PlanRequest, brief: TripBrief, origin: str | None = None, dest: str | None = None) -> ResearchRequest | None:
        """PII-free: IATA codes, month and cabin only. None when the airports are not usable."""
        o = (origin or brief.origin_iata or req.origin.airport_iata or "").upper()
        first = brief.city_plan[0]
        d = (dest or brief.arrival_airport_iata or first.airport_iata or _airport_for_city(first.city, first.country) or "").upper()
        if not (is_iata(o) and is_iata(d)) or o == d:
            return None
        ret = brief.departure_airport_iata or brief.city_plan[-1].airport_iata
        open_jaw = bool(ret and ret.upper() != d and is_iata(ret) and dest is None)
        alt: str | None = None
        if dest is None and origin is None:  # A16.2.6: one further airport of the first stay city, never for tool overrides
            further = fd.other_nearby_airports(first.city, first.country)
            alt = further[0].iata if further and further[0].iata != d else None
        return ResearchRequest(
            alt_dest_iata=alt,
            origin_iata=o,
            dest_iata=d,
            month=brief.resolved_dates.start_date.strftime("%Y-%m"),
            cabin=req.preferences.flights.cabin_class.value,
            return_origin_iata=ret.upper() if open_jaw and ret else None,
            round_trip=True,
            target_currency=req.budget.currency,
        )

    def scan_request(self, req: PlanRequest, brief: TripBrief) -> ResearchRequest | None:
        """Date scan: the plan's own research request (no alternative airport), to be re-dated by the caller."""
        rr = self._research_request(req, _with_airports(brief))
        return dataclasses.replace(rr, alt_dest_iata=None) if rr is not None else None

    def _research_tool(self, req: PlanRequest, brief: TripBrief) -> ToolSpec:
        holder = self._research_holder
        used = {"n": 0}

        async def handler(args: ResearchPricesIn) -> dict[str, Any]:
            if used["n"] >= 1:
                return {"error": "research_flight_prices may be called once per run"}
            used["n"] += 1
            rr = self._research_request(req, brief, args.origin_iata, args.dest_iata)
            if rr is None:
                return {"error": "unusable airports"}
            res = await self._research(rr)
            holder.append(res)
            obs = [
                {
                    "amount": str(o.amount.amount),
                    "currency": o.amount.currency,
                    "converted": f"{o.amount_converted.amount} {o.amount_converted.currency}" if o.amount_converted else None,
                    "trip_kind": o.trip_kind.value,
                    "scope": o.scope.value,
                    "url": o.source.url,
                    "title": o.source.title,
                    "outlier": o.outlier,
                    "context": truncate(o.context, 160),
                }
                for o in res.observations[:20]
            ]
            return wrap_data(
                {
                    "observations": obs,
                    "carriers_seen": _carrier_codes(res.options),
                    "nonstop_carriers": res.route_facts.nonstop_carriers,
                    "note": res.research.note,
                },
                caveat="Unverified research from public pages. Never present these as quotes or invent other prices.",
            )

        return ToolSpec(
            name="research_flight_prices",
            description=(
                "Research typical fares on official airline pages and search snippets for the trip route and month. "
                "Returns UNVERIFIED observed prices with their source URLs, or nothing. Call at most once."
            ),
            input_model=ResearchPricesIn,
            handler=handler,
            progress="Researching flight prices",
        )

    async def _research(self, rr: ResearchRequest, *, fx: Any = None, cache: ResultCache | None = None, trace: RunTrace | None = None) -> FlightResearchResult:
        try:
            return await research_flights(rr, web=self.ctx.web, settings=self.ctx.settings, cache=cache, fx=fx, trace=trace)
        except Exception:  # noqa: BLE001 - research must never fail the section
            logger.warning("flight_research_failed", extra={"event": "flight_research_failed", "agent": "FLIGHTS"})
            return FlightResearchResult(missing=["research_failed"])

    # ---- deterministic (hybrid / deterministic pipeline) ------------------------------------------
    async def build_deterministic(
        self,
        req: PlanRequest,
        brief: TripBrief,
        *,
        fx: Any = None,
        cache: ResultCache | None = None,
        progress: Any = None,
    ) -> SpecialistResult:
        """Research, normalize, score, pick and finalize without any LLM call."""
        trace = RunTrace()
        brief = _with_airports(brief)
        if progress:
            progress("Researching flight prices")
        rr = self._research_request(req, brief)
        res = await self._research(rr, fx=fx, cache=cache, trace=trace) if rr else FlightResearchResult(missing=["airport_unknown"])
        for u in res.urls:
            trace.add_url(u)
        trace.web_searches = res.research.searches_run
        trace.web_fetches = res.research.pages_checked
        draft = FlightSection(options=[o.model_copy(deep=True) for o in res.options[:MAX_OPTIONS]])
        draft.research = res.research
        draft.route_facts = res.route_facts
        draft.route_info = list(res.route_info)
        draft.airport_comparison = self._ranked_comparison(res, brief)
        section = self._finish(draft, trace, req, brief, price_observed=res.research.observations > 0)
        refs = await self._add_fare_picks(section, trace, req, brief)
        warnings = process_links(section, trace.seen_urls, self.ctx.official)
        warnings += self._pref_warnings
        return SpecialistResult(section_model=section, trace=trace, warnings=warnings, fare_offer_refs=refs)

    async def _add_fare_picks(self, section: FlightSection, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> dict[str, str]:
        """Main-pair fare picks (`fp_1` to `fp_3`), then the optional multi-airport choices (`fp_4` and up)."""
        pin = self.ctx.pinned_choice
        if pin is not None:  # contract 1.21: a re-plan keeps the chosen flight; no fare request is made
            safe = self._safe_book_links([pin.pick], trace)
            apply_pin(section, pin.model_copy(update={"pick": safe[0]}), req.budget.currency)
            self._pref_warnings = [w for w in self._pref_warnings if w.code != WARN_FLIGHT_NO_AIRPORT]
            self._pref_warnings.append(Warning_(severity=Severity.INFO, code=FLIGHT_CHOSEN, message=CHOSEN_NEW_DATES_TEXT))
            return {}
        refs = await self._add_main_fare_picks(section, trace, req, brief)
        refs.update(await self._add_hub_choices(section, trace, req, brief))
        if (
            req.dates.mode == DatesMode.FLEXIBLE
            and (section.fare_picks or any(not c.dates_differ for c in section.flight_choices))
            and not any(w.code == WARN_FLIGHT_FARES_FLEX_BASIS for w in self._pref_warnings)
        ):
            rd = brief.resolved_dates
            text = flex_basis_text(rd.start_date, rd.end_date)
            self._pref_warnings.append(Warning_(severity=Severity.INFO, code=WARN_FLIGHT_FARES_FLEX_BASIS, message=text))
        return refs

    def _safe_book_links(self, picks: list[FarePick], trace: RunTrace) -> list[FarePick]:
        """Book links are rebuilt as server-trusted booking links and kept only on the fare host; every other URL
        is dropped (and logged), so `process_links` can never keep an off-site Book link."""
        allowed = urlsplit(self.ctx.settings.aviasales_book_base_url).hostname
        out = []
        for p in picks:
            link = None
            if p.book_link is not None:
                host = urlsplit(p.book_link.url).hostname
                if host and host == allowed:
                    link = make_link(p.book_link.url, "Book", LinkKind.BOOKING, self.ctx.official)
                if link is None:
                    logger.info("link_dropped", extra={"event": "link_dropped", "reason": "fare_book_host"})
            if link is not None:
                trace.add_url(link.url)
            out.append(p.model_copy(update={"book_link": link}))
        return out

    async def _add_hub_choices(self, section: FlightSection, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> dict[str, str]:
        """Contract 1.19: with `FLIGHT_HUBS_ENABLED` and no destination cities, one fare search per main airport of the
        country. Any failure leaves the section as it was."""
        fares, s = self.ctx.fares, self.ctx.settings
        if fares is None and s.flight_hubs_enabled and not req.destination.cities:
            self._name_fare_sources_off(section)  # the hubs flag needs fare sources; say so instead of "no airport"
        if fares is None or not s.flight_hubs_enabled or req.destination.cities:
            return {}
        hubs = fd.country_hubs(req.destination.country)[: s.flight_hub_max]
        try:
            now = getattr(fares, "now", None)
            res = await build_flight_choices(
                req, brief, fares, hubs, deadline_s=s.flight_hub_deadline_s, call_cap_s=s.fare_deadline_s,
                skip_iata=brief.arrival_airport_iata if section.fare_picks else None, clock=now if callable(now) else time.monotonic
            )
        except Exception:  # noqa: BLE001 - fares must never fail the plan; CancelledError is not an Exception
            logger.warning("flight_choices_failed", extra={"event": "flight_choices_failed", "reason": "service_error"})
            return {}
        safe = self._safe_book_links([c.pick for c in res.choices], trace)
        section.flight_choices = [c.model_copy(update={"pick": p}) for c, p in zip(res.choices, safe, strict=True)]
        if section.flight_choices:  # the "no airport" text would now contradict the choices
            self._pref_warnings = [w for w in self._pref_warnings if w.code != WARN_FLIGHT_NO_AIRPORT]
            if section.picks_summary is not None and section.picks_summary.startswith("No airport is known for"):
                codes = ", ".join(res.asked)
                section.picks_summary = (
                    f"Compared fares to the main airports of the destination country ({codes}); "
                    f"{len(section.flight_choices)} options are listed. Prices are unverified."
                )
                if all(c.dates_differ for c in section.flight_choices):
                    section.picks_summary += " They are for nearby dates."
                elif any(c.dates_differ for c in section.flight_choices):
                    section.picks_summary += " Some are for nearby dates."
        elif res.asked and res.notice is not None:  # airports were searched and nothing came back: say so, not "no airport"
            self._pref_warnings = [w for w in self._pref_warnings if w.code != WARN_FLIGHT_NO_AIRPORT]
            text = hubs_empty_text(res.asked, res.notice.text) if res.notice.code == FlightNoticeCode.NO_FARES else res.notice.text
            if section.picks_summary is not None and section.picks_summary.startswith("No airport is known for"):
                section.picks_summary = text
            if not any(w.code == WARN_FLIGHT_HUBS_NO_FARES for w in self._pref_warnings):
                self._pref_warnings.append(Warning_(severity=Severity.INFO, code=WARN_FLIGHT_HUBS_NO_FARES, message=text))
        if section.flight_choices and all(c.dates_differ for c in section.flight_choices):
            self._pref_warnings.append(Warning_(severity=Severity.INFO, code=WARN_FLIGHT_NEARBY_DATES, message=NEARBY_ONLY_TEXT))
        cur = section.flight_notice
        if res.notice is not None:
            if cur is None or cur.code != FlightNoticeCode.NO_ORIGIN_AIRPORT:
                section.flight_notice = res.notice
        elif cur is not None and cur.code == FlightNoticeCode.NO_DEST_AIRPORT and section.flight_choices:
            section.flight_notice = None
        return {k: v for k, v in res.offer_refs.items() if any(p.id == k for p in safe)}

    def _name_fare_sources_off(self, section: FlightSection) -> None:
        """Hubs flag on, country-only destination, no fare service: the "no airport" texts would blame the
        destination, so they are replaced with the real cause. Codes are unchanged."""
        if section.flight_notice is None or section.flight_notice.code != FlightNoticeCode.NO_DEST_AIRPORT:
            return
        section.flight_notice = FlightNotice(code=FlightNoticeCode.NO_DEST_AIRPORT, text=NO_FARE_SOURCES_TEXT)
        section.picks_summary = NO_FARE_SOURCES_TEXT
        self._pref_warnings = [
            w.model_copy(update={"message": NO_FARE_SOURCES_TEXT}) if w.code == WARN_FLIGHT_NO_AIRPORT else w
            for w in self._pref_warnings
        ]

    async def _add_main_fare_picks(self, section: FlightSection, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> dict[str, str]:
        """Write `fare_picks`/`fare_search` from the fare service; any failure leaves the section exactly as it was.

        Book links are rebuilt as server-trusted booking links and kept only on the fare host; every other URL
        is dropped here (and logged), so `process_links` can never keep an off-site Book link.
        """
        fares = self.ctx.fares
        if fares is None:
            return {}
        try:
            outcome = await fares.picks_for(req, brief)
        except Exception:  # noqa: BLE001 - fares must never fail the plan; CancelledError is not an Exception
            logger.warning("fare_picks_failed", extra={"event": "fare_picks_failed", "reason": "service_error"})
            return {}
        if outcome is None or not outcome.picks:
            return {}
        picks = self._safe_book_links(outcome.picks, trace)
        section.fare_picks = picks
        section.fare_search = outcome.search
        # I1: with picks the Best balance pick is the one flight figure; the web sentences keep carriers, no price.
        if (lead := best_balance_pick_text(section, req.budget.currency)) is not None:
            web = _deterministic_summary(section, with_prices=False)
            section.picks_summary = f"{lead} {web}"[:600] if web else lead
        return {k: v for k, v in outcome.offer_refs.items() if any(p.id == k for p in picks)}

    @staticmethod
    def _ranked_comparison(res: FlightResearchResult, brief: TripBrief) -> list[AirportComparisonRow]:
        """Rows from research, ranked by their position in the stay city's airport list (data, never a guess)."""
        if not res.airport_comparison:
            return []
        from app.services import country_facts

        first = brief.city_plan[0]
        order = [c.upper() for c in country_facts.nearest_airports(first.country, first.city)] if first.country else []
        return [
            r.model_copy(update={"rank_in_list": order.index(r.iata) + 1 if r.iata in order else None})
            for r in res.airport_comparison
        ]

    def prompt_values(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        return {"max_searches": 0 if self.ctx.amadeus is not None else min(3, self.ctx.settings.max_web_searches_per_agent)}

    def payload(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any]:
        p = base_payload(req, brief)
        p["origin_iata"] = brief.origin_iata or req.origin.airport_iata
        p["arrival_airport_iata"] = brief.arrival_airport_iata
        p["departure_airport_iata"] = brief.departure_airport_iata
        p["flight_preferences"] = req.preferences.flights.model_dump(mode="json")
        return p

    def notes(self, req: PlanRequest) -> list[str]:
        return [req.preferences.notes] if req.preferences.notes else []

    def cache_inputs(self, req: PlanRequest, brief: TripBrief) -> dict[str, Any] | None:
        sp = flight_search_params(req, brief)
        return {"params": sp.model_dump(mode="json"), "prefs": req.preferences.flights.model_dump(mode="json"), "cur": req.budget.currency}

    def finalize(self, draft: BaseModel, trace: RunTrace, req: PlanRequest, brief: TripBrief) -> BaseModel:
        assert isinstance(draft, FlightSection)
        holder = getattr(self, "_research_holder", [])
        research = holder[0] if holder else None
        quoted = bool(trace.tool_counts.get("amadeus_flight_offers"))
        if research is not None:
            draft.research = research.research
            draft.route_facts = research.route_facts
            draft.route_info = list(research.route_info)
        if not quoted:
            self._guard_llm_prices(draft, research, req.budget.currency, max(1, brief.party.adults + brief.party.children))
        return self._finish(draft, trace, req, brief, price_observed=bool(research and research.research.observations), quoted=quoted)

    def _guard_llm_prices(self, draft: FlightSection, research: FlightResearchResult | None, currency: str, paying: int) -> None:
        """The LLM never invents prices: keep one only if research observed a figure near it."""
        seen: list[Decimal] = []
        if research is not None:
            for ob in research.observations:
                if ob.outlier:
                    continue
                m = ob.amount_converted or (ob.amount if ob.amount.currency == currency else None)
                if m is not None and m.amount > 0:
                    seen.append(Decimal(m.amount))
        for o in draft.options:
            o.price_observations = []  # server-only; never trust model-supplied observations
            o.price_figure = o.price_max_seen = None  # server-only (A7.3): recomputed from research, never from the model
            o.price_basis = PriceBasis.OBSERVED_UNVERIFIED
            if o.price is None:
                continue
            ok = False
            if seen and o.price.currency == currency:
                amt = Decimal(o.price.amount)
                if o.price_scope.value == "TOTAL_ALL_TRAVELERS":
                    amt = amt / max(1, paying)  # observed figures are per person
                lo, hi = min(seen), max(seen)
                ok = lo * (1 - _PRICE_BAND) <= amt <= hi * (1 + _PRICE_BAND)
            if not ok:
                o.price = None
                o.price_low = o.price_high = None

    def _finish(
        self,
        draft: FlightSection,
        trace: RunTrace,
        req: PlanRequest,
        brief: TripBrief,
        *,
        price_observed: bool,
        quoted: bool = False,
    ) -> FlightSection:
        self._pref_warnings = []
        brief = _with_airports(brief)
        s = self.ctx.settings
        if quoted:
            draft.data_source = DataSource.AMADEUS
        elif price_observed or trace.web_searches:
            draft.data_source = DataSource.WEB_SEARCH
        else:
            draft.data_source = DataSource.DEEP_LINKS_ONLY
        draft.search_params = flight_search_params(req, brief)  # deterministic, authoritative
        draft.options = draft.options[:MAX_OPTIONS]
        assign_ids(draft.options, "f")

        links = flight_links(req, brief, self.ctx.official)
        for link in links:
            trace.add_url(link.url)
        if not draft.search_links:
            draft.search_links = list(links)
        google = next((ln for ln in links if "google.com" in ln.url), None)
        for opt in draft.options:
            opt.price_is_indicative = True
            if google is not None and opt.booking_links and opt.kind.value == "ROUTE_STRATEGY":
                # A16.T10: the research link carried the month only; the section link is dated and open-jaw aware
                opt.booking_links = [ln for ln in opt.booking_links if "google.com" not in ln.url] + [google]
            if not opt.booking_links:
                opt.booking_links = list(links[:1])
            for ln in opt.booking_links:
                if ln.from_tool:  # server-built links only; model-supplied ones go through provenance
                    trace.add_url(ln.url)
            for ob in opt.price_observations:
                trace.add_url(ob.source.url)

        # --- server-side scoring, picks, labels
        paying = max(1, brief.party.adults + brief.party.children)
        facts = draft.route_facts
        dest = brief.arrival_airport_iata or brief.city_plan[0].airport_iata
        origin = brief.origin_iata or req.origin.airport_iata
        ao, ad = fd.get_airport(origin), fd.get_airport(dest)
        scored = score_flights(
            draft.options,
            req.preferences.flights,
            cfg=ScoringConfig.from_settings(s),
            paying_travelers=paying,
            nonstop_estimate=facts.nonstop_estimate_minutes if facts else None,
            domestic=bool(ao and ad and ao.country == ad.country),
        )
        draft.options = scored.options
        draft.picks = scored.picks
        draft.scoring = scored.scoring
        for w in scored.warnings:
            msg = (
                "Not enough flight details to pick the most comfortable option."
                if w == WARN_COMFORT_NOT_DETERMINED
                else "No flight option matches all flight preferences; showing all options."
            )
            self._pref_warnings.append(Warning_(severity=Severity.INFO, code=w, message=msg))

        # --- official airline sites (COMMERCIAL, builder links)
        codes = _carrier_codes(draft.options) or list(facts.nonstop_carriers if facts else [])
        draft.airline_links = []
        for code in codes:
            a = fd.get_airline(code)
            if a is None or not a.domains:
                continue
            alink = make_link(f"https://{a.domains[0]}/", f"{a.name} official site (check fare and bag rules)", LinkKind.OFFICIAL, self.ctx.official)
            if alink is not None and all(x.url != alink.url for x in draft.airline_links):
                draft.airline_links.append(alink)
                trace.add_url(alink.url)
            if len(draft.airline_links) >= MAX_AIRLINE_LINKS:
                break

        # --- honest labelling: unverified research, or a clear no-data note
        research = draft.research or FlightResearch()
        note = research.note.strip()
        has_price = any(o.price is not None for o in draft.options)
        if not draft.options:
            note = f"{note} {NO_DATA_NOTE}".strip()
        elif not has_price:
            note = f"{note} No prices were found; compare fares on the engines below.".strip()
        if has_price and not quoted:
            note = f"{note} {PRICE_DISCLAIMER}".strip()
        draft.research = research.model_copy(update={"note": note})
        tips = [t for t in draft.tips if t]
        first_stop = brief.city_plan[0]
        if draft.search_params is not None and draft.search_params.destination_iata is None:  # A14.3: fail loud
            self._pref_warnings.append(Warning_(severity=Severity.INFO, code=WARN_FLIGHT_NO_AIRPORT, message=no_airport_text(first_stop.city)))
            draft.picks_summary = no_airport_text(first_stop.city)
            draft.flight_notice = FlightNotice(code=FlightNoticeCode.NO_DEST_AIRPORT, text=NO_DEST_TEXT)
        if draft.search_params is not None and draft.search_params.origin_iata is None:  # contract 1.19, always on
            draft.flight_notice = FlightNotice(code=FlightNoticeCode.NO_ORIGIN_AIRPORT, text=NO_ORIGIN_TEXT)
        for other in fd.other_nearby_airports(first_stop.city, first_stop.country)[:2]:
            tips.append(f"Also compare flights to {other.name}.")
        if has_price and not quoted:
            tips.insert(0, "Prices shown are unverified research, not quotes.")
        elif not draft.options:
            tips.insert(0, NO_DATA_NOTE)
        tips += [t for t in _BASE_TIPS if t not in tips]
        draft.tips = tips[:8]
        if draft.picks_summary is None or WARN_FLIGHT_NO_AIRPORT not in {w.code for w in self._pref_warnings}:
            draft.picks_summary = _deterministic_summary(draft)
        return draft


WARN_FLIGHT_NO_AIRPORT = "FLIGHT_NO_AIRPORT"
WARN_FLIGHT_HUBS_NO_FARES = "FLIGHT_HUBS_NO_FARES"
WARN_FLIGHT_NEARBY_DATES = "FLIGHT_NEARBY_DATES"
WARN_FLIGHT_FARES_FLEX_BASIS = "FLIGHT_FARES_FLEX_BASIS"


def flex_basis_text(start: date, end: date) -> str:
    def f(d: date) -> str:
        return f"{d.day} {d:%b %Y}"

    return (f"Fares are for {f(start)} to {f(end)}, the dates this plan uses. "
            "Other dates in your flexible window may cost less.")
NO_FARE_SOURCES_TEXT = (
    "The airports of the destination country were not compared because fare sources are switched off. "
    "Compare fares on the search links."
)
NO_DEST_TEXT = "No airport could be found for the first stop, so fares were not compared. Compare fares on the search links."


def hubs_empty_text(asked: list[str], reason_text: str) -> str:
    """The airports were searched and returned nothing; says what was searched, then the notice's own reason."""
    return f"Fares to the main airports of the destination country were checked ({', '.join(asked)}). {reason_text}"


def no_airport_text(city: str) -> str:
    return f"No airport is known for {city}; flights were not searched. Compare fares on the search links."


_BASE_TIPS = [
    "Check checked-baggage rules on the airline site; fares often exclude bags.",
    "Fares usually move most 2 to 4 months before departure; compare several engines.",
]


def _deterministic_summary(draft: FlightSection, with_prices: bool = True) -> str | None:
    picks = draft.picks or FlightPicks()
    by_id = {o.id: o for o in draft.options}
    parts: list[str] = []
    for label, pid in (("Cheapest seen", picks.cheapest_id), ("Best value", picks.best_value_id), ("Most comfortable", picks.most_comfortable_id)):
        o = by_id.get(pid) if pid else None
        if o is None:
            continue
        who = ", ".join(o.carriers) or "carrier not stated"
        # without fare picks this is the figure the card and the budget show; with picks the Best balance pick
        # leads the summary (I1) and these sentences carry no price
        fig = flight_figure(o) if with_prices else None
        price = f" around {fig[0]} {fig[1]} (unverified)" if fig else ""
        parts.append(f"{label}: {who}{price}.")
    if not parts:
        return None
    return " ".join(parts)[:600]
