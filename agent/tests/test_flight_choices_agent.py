"""Flight multi-airport, task 4: wiring in the flights agent (flag, always-on notices, ids, refs)."""

from __future__ import annotations

import httpx

from app.agents.base import AgentContext
from app.agents.flights import FlightAgent
from app.models.sections import FlightNoticeCode
from app.orchestration.fallbacks import deterministic_brief
from app.services import flight_data as fd
from app.services.link_policy import load_official_domains
from app.services.usage import UsageTracker
from app.tools.flight_research import FlightResearchResult
from app.tools.web import WebToolkit

from .crete_c8 import crete_request
from .test_flight_choices import make_pick, outcome
from .test_flights_agent_hybrid import DummyRuntime, patch_research


class HubFares:
    """Main pair gets fp_1..fp_3; each hub gets one distinct pick. Records the arrival airports asked."""

    def __init__(self) -> None:
        self.arrivals: list[str] = []

    async def picks_for(self, req, brief, **kw):
        self.arrivals.append(brief.arrival_airport_iata)
        n = len(self.arrivals)
        if n == 1:
            return outcome([make_pick(1, 300), make_pick(2, 310, out_t="m2"), make_pick(3, 320, out_t="m3")])
        return outcome([make_pick(1, 200 + n, out_t=f"t{n}", in_t=f"r{n}")])


def _req(cities=(), origin_city=None, origin_iata="CAI"):
    req = crete_request()
    upd = {"destination": req.destination.model_copy(update={"cities": list(cities)})}
    if origin_city is not None or origin_iata is None:
        upd["origin"] = req.origin.model_copy(update={"city": origin_city or "Atlantis", "airport_iata": origin_iata})
    return req.model_copy(update=upd)


async def _run(settings, monkeypatch, req, fares=None, pin=None, **flags):
    settings = settings.model_copy(update=flags)
    official = load_official_domains()
    brief = deterministic_brief(req, official)
    patch_research(monkeypatch, FlightResearchResult(missing=["no_data"]))
    async with httpx.AsyncClient() as http:
        web = WebToolkit(settings, http, UsageTracker(10**9), official)
        ctx = AgentContext(settings=settings, runtime=DummyRuntime(), web=web, official=official, fares=fares, pinned_choice=pin)
        return await FlightAgent(ctx).build_deterministic(req, brief)


async def test_flag_off_no_choices(settings, monkeypatch):
    fares = HubFares()
    res = await _run(settings, monkeypatch, _req(cities=("Chania",)), fares)
    s = res.section_model
    assert len(fares.arrivals) == 1 and s.flight_choices == [] and s.flight_notice is None
    assert [p.id for p in s.fare_picks] == ["fp_1", "fp_2", "fp_3"]
    # no cities and the flag off: still one call and no hub search (only the always-on destination notice)
    fares2 = HubFares()
    s2 = (await _run(settings, monkeypatch, _req(), fares2)).section_model
    assert len(fares2.arrivals) == 1 and s2.flight_choices == []
    assert s2.flight_notice.code == FlightNoticeCode.NO_DEST_AIRPORT


async def test_flag_on_searches_hubs_and_ids_are_unique(settings, monkeypatch):
    fares = HubFares()
    hubs = fd.country_hubs("GR")[:4]  # FLIGHT_HUB_MAX defaults to 4
    assert hubs
    res = await _run(settings, monkeypatch, _req(), fares, flight_hubs_enabled=True)
    s = res.section_model
    assert len(fares.arrivals) == 1 + len(hubs)
    assert s.flight_choices and s.flight_notice is None
    ids = [p.id for p in s.fare_picks] + [c.pick.id for c in s.flight_choices]
    assert len(ids) == len(set(ids)) and all(i not in ("fp_1", "fp_2", "fp_3") for i in ids[3:])
    assert ids[3:] == [f"fp_{n}" for n in range(4, 4 + len(s.flight_choices))]
    # no contradictory "no airport" text once choices exist; the summary names the count and the airports searched
    assert not any(w.code == "FLIGHT_NO_AIRPORT" for w in res.warnings)
    assert "No airport is known" not in (s.picks_summary or "")
    assert str(len(s.flight_choices)) in s.picks_summary and all(h.iata in s.picks_summary for h in hubs)


async def test_hub_max_limits_hubs(settings, monkeypatch):
    fares = HubFares()
    await _run(settings, monkeypatch, _req(), fares, flight_hubs_enabled=True, flight_hub_max=2)
    assert len(fares.arrivals) == 3


async def test_destination_with_cities_keeps_single_airport(settings, monkeypatch):
    fares = HubFares()
    res = await _run(settings, monkeypatch, _req(cities=("Chania",)), fares, flight_hubs_enabled=True)
    assert len(fares.arrivals) == 1 and res.section_model.flight_choices == []


async def test_choice_offer_refs_reach_the_result(settings, monkeypatch):
    class DuffelHubs(HubFares):
        async def picks_for(self, req, brief, **kw):
            out = await super().picks_for(req, brief)
            if len(self.arrivals) == 2:
                out.offer_refs = {"fp_1": "off_HUB"}
            return out

    res = await _run(settings, monkeypatch, _req(), DuffelHubs(), flight_hubs_enabled=True)
    s = res.section_model
    ref_ids = [k for k, v in res.fare_offer_refs.items() if v == "off_HUB"]
    assert len(ref_ids) == 1 and any(c.pick.id == ref_ids[0] for c in s.flight_choices)


async def test_unknown_origin_notice_is_always_on(settings, monkeypatch):
    fares = HubFares()
    res = await _run(settings, monkeypatch, _req(origin_city="Atlantis", origin_iata=None), fares)
    assert res.section_model.flight_notice.code == FlightNoticeCode.NO_ORIGIN_AIRPORT


async def test_unknown_destination_sets_notice_and_keeps_warning(settings, monkeypatch):
    req = _req(cities=("Zzyzx Village",))
    res = await _run(settings, monkeypatch, req)
    assert res.section_model.flight_notice.code == FlightNoticeCode.NO_DEST_AIRPORT
    assert any(w.code == "FLIGHT_NO_AIRPORT" for w in res.warnings)


async def test_hub_notice_when_no_fares(settings, monkeypatch):
    class NoFares:
        async def picks_for(self, req, brief, **kw):
            return None

    res = await _run(settings, monkeypatch, _req(), NoFares(), flight_hubs_enabled=True)
    s = res.section_model
    assert s.flight_choices == [] and s.flight_notice.code == FlightNoticeCode.NO_FARES


async def test_hubs_searched_but_empty_does_not_say_no_airport(settings, monkeypatch):
    class NoFares:
        async def picks_for(self, req, brief, **kw):
            return None

    res = await _run(settings, monkeypatch, _req(), NoFares(), flight_hubs_enabled=True)
    s = res.section_model
    assert not s.picks_summary.startswith("No airport is known")
    assert "flights were not searched" not in s.picks_summary
    assert s.picks_summary.startswith("Fares to the main airports of the destination country were checked (")
    assert not any(w.code == "FLIGHT_NO_AIRPORT" for w in res.warnings)
    assert [w.code for w in res.warnings].count("FLIGHT_HUBS_NO_FARES") == 1


async def test_choice_book_links_follow_the_fare_pick_safety_path(settings, monkeypatch):
    good = "https://www.aviasales.com/search/CAIATH1?marker=1"

    class Linked(HubFares):
        async def picks_for(self, req, brief, **kw):
            out = await super().picks_for(req, brief)
            from app.models.common import Link, LinkKind
            url = good if len(self.arrivals) == 2 else "https://evil.example/x"
            out.picks = [p.model_copy(update={"book_link": Link(url=url, label="Book", kind=LinkKind.BOOKING)}) for p in out.picks]
            return out

    res = await _run(settings, monkeypatch, _req(), Linked(), flight_hubs_enabled=True)
    links = [c.pick.book_link for c in res.section_model.flight_choices]
    assert [ln.url for ln in links if ln] == [good]  # off-site links dropped, the fare host kept through process_links


async def test_hub_deadline_setting_is_used(settings, monkeypatch):
    class SlowFares(HubFares):
        t = 0.0

        def now(self):
            return self.t

        async def picks_for(self, req, brief, **kw):
            self.t += 100.0
            return await super().picks_for(req, brief)

    fares = SlowFares()
    res = await _run(settings, monkeypatch, _req(), fares, flight_hubs_enabled=True, flight_hub_deadline_s=45.0)
    assert len(fares.arrivals) == 2  # main pair, then one hub; the deadline stops the rest
    assert res.section_model.flight_notice.code == FlightNoticeCode.BUDGET_CUT_SHORT


async def test_summary_lists_only_hubs_asked(settings, monkeypatch):
    class SlowFares(HubFares):
        t = 0.0

        def now(self):
            return self.t

        async def picks_for(self, req, brief, **kw):
            self.t += 100.0
            return await super().picks_for(req, brief)

    fares = SlowFares()
    res = await _run(settings, monkeypatch, _req(), fares, flight_hubs_enabled=True, flight_hub_deadline_s=45.0)
    hubs = fd.country_hubs("GR")
    asked = fares.arrivals[1:]
    summary = res.section_model.picks_summary
    assert asked and all(a in summary for a in asked)
    assert all(h.iata not in summary for h in hubs if h.iata not in asked)


async def test_hub_equal_to_main_pair_is_skipped_when_picks_exist(settings, monkeypatch):
    fares = HubFares()
    req = _req()
    req = req.model_copy(update={"destination": req.destination.model_copy(update={"country": "LU", "cities": []})})
    res = await _run(settings, monkeypatch, req, fares, flight_hubs_enabled=True)
    assert fares.arrivals == ["LUX"]  # the only hub is the main pair: not asked a second time
    assert res.section_model.fare_picks and res.section_model.flight_choices == []


def test_notice_texts_are_neutral():
    from app.agents.flights import NO_ORIGIN_TEXT
    assert "compared" in NO_ORIGIN_TEXT and "other airports" not in NO_ORIGIN_TEXT


async def test_hubs_flag_without_fare_sources_says_so(settings, monkeypatch):
    """Hubs on, country-only destination, but no fare service: the notice, summary and warning name the real
    cause (fare sources off) instead of claiming that no airport is known."""
    res = await _run(settings, monkeypatch, _req(), None, flight_hubs_enabled=True)
    s = res.section_model
    assert s.flight_choices == []
    assert s.flight_notice.code == FlightNoticeCode.NO_DEST_AIRPORT
    for text in (s.flight_notice.text, s.picks_summary):
        assert "fare sources" in text and "No airport" not in text
    warn = [w for w in res.warnings if w.code == "FLIGHT_NO_AIRPORT"]
    assert warn and all("fare sources" in w.message and "No airport" not in w.message for w in warn)


async def test_hubs_flag_off_keeps_the_airport_wording(settings, monkeypatch):
    res = await _run(settings, monkeypatch, _req(), None)
    assert "fare sources" not in res.section_model.flight_notice.text
    assert res.section_model.picks_summary.startswith("No airport is known for")


class NearbyHubs(HubFares):
    """Hubs answer with nearby-dates rows; `exact_hub` (1-based call number) answers with an exact row."""

    def __init__(self, exact_hub=None) -> None:
        super().__init__()
        self.exact_hub, self.kws = exact_hub, []

    async def picks_for(self, req, brief, **kw):
        out = await super().picks_for(req, brief)
        self.kws.append(kw)
        if len(self.arrivals) > 1 and len(self.arrivals) != self.exact_hub:
            out.nearby_ids = frozenset(p.id for p in out.picks)
        return out


def _summary(s, clause):
    codes = ", ".join(h.iata for h in fd.country_hubs("GR")[:4])
    return (f"Compared fares to the main airports of the destination country ({codes}); "
            f"{len(s.flight_choices)} options are listed. Prices are unverified.{clause}")


async def test_nearby_only_adds_one_info_warning(settings, monkeypatch):
    from app.models.common import Severity
    from app.services.flight_choices import NEARBY_ONLY_TEXT

    res = await _run(settings, monkeypatch, _req(), NearbyHubs(), flight_hubs_enabled=True)
    s = res.section_model
    assert s.flight_choices and all(c.dates_differ for c in s.flight_choices)
    ws = [w for w in res.warnings if w.code == "FLIGHT_NEARBY_DATES"]
    assert len(ws) == 1 and ws[0].severity == Severity.INFO and ws[0].message == NEARBY_ONLY_TEXT
    assert s.picks_summary == _summary(s, " They are for nearby dates.")
    res2 = await _run(settings, monkeypatch, _req(), NearbyHubs(exact_hub=2), flight_hubs_enabled=True)
    assert any(c.dates_differ for c in res2.section_model.flight_choices)
    assert not any(c.dates_differ for c in res2.section_model.flight_choices[:1])
    assert not any(w.code == "FLIGHT_NEARBY_DATES" for w in res2.warnings)
    assert res2.section_model.picks_summary == _summary(res2.section_model, " Some are for nearby dates.")


async def test_main_pair_call_has_no_nearby(settings, monkeypatch):
    fares = NearbyHubs()
    await _run(settings, monkeypatch, _req(), fares, flight_hubs_enabled=True)
    assert not fares.kws[0].get("nearby")
    assert all(k.get("nearby") is True for k in fares.kws[1:]) and len(fares.kws) > 1


def _pin(book_url=None):
    from app.models.common import Link, LinkKind
    from app.models.sections import FlightChoice

    pick = make_pick(5, 250, out_t="2027-05-01T08:00:00", in_t="2027-05-08T18:00:00")
    if book_url:
        pick = pick.model_copy(update={"book_link": Link(url=book_url, label="Book", kind=LinkKind.BOOKING)})
    return FlightChoice(airport_iata="ATH", pick=pick, rank_reasons=["CHEAPEST"], dates_differ=True)


async def test_pinned_skips_every_fare_call(settings, monkeypatch):
    from app.services.flight_pin import CHOSEN_NEW_DATES_TEXT, FLIGHT_CHOSEN, pinned

    fares = HubFares()
    res = await _run(settings, monkeypatch, _req(), fares, pin=pinned(_pin()), flight_hubs_enabled=True)
    s = res.section_model
    assert fares.arrivals == []
    assert s.fare_picks == []
    assert [c.pick.id for c in s.flight_choices] == ["fp_5"]
    assert s.chosen_flight_id == "fp_5" and s.flight_notice is None
    assert s.flight_choices[0].dates_differ is False and s.flight_choices[0].rank_reasons == []
    assert s.picks_summary.startswith("Your chosen flight:")
    chosen = [w for w in res.warnings if w.code == FLIGHT_CHOSEN]
    assert len(chosen) == 1 and chosen[0].message == CHOSEN_NEW_DATES_TEXT
    assert not [w for w in res.warnings if w.code == "FLIGHT_NO_AIRPORT"]


async def test_pinned_book_link_keeps_host_check(settings, monkeypatch):
    good = "https://www.aviasales.com/search/CAIATH1?marker=1"
    res = await _run(settings, monkeypatch, _req(), HubFares(), pin=_pin(good))
    assert res.section_model.flight_choices[0].pick.book_link.url == good
    res = await _run(settings, monkeypatch, _req(), HubFares(), pin=_pin("https://evil.example/x"))
    assert res.section_model.flight_choices[0].pick.book_link is None


def test_ctx_carries_pin(settings):
    from app.jobs.store import JobStore
    from app.orchestration.orchestrator import Orchestrator, Services
    from app.services.fx import FxService
    from app.services.link_checker import LinkChecker

    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    svc = Services(settings=settings, store=JobStore(3600, 10_000), llm=None, http=http, official=load_official_domains(),  # type: ignore[arg-type]
                   cache=None, fx=FxService(http, "http://fx.test"), link_checker=LinkChecker(http, settings))  # type: ignore[arg-type]
    job = svc.store.create(_req())
    job.pinned_choice = _pin()
    assert Orchestrator(svc)._ctx(job).pinned_choice is job.pinned_choice  # noqa: SLF001
