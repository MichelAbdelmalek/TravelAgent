"""Chunked ITINERARY step (A2.11): sequential short calls, partial AI itinerary, one outcome per step,
cutoff / scheduler between chunks, per-chunk payload and token cap. Mocked runtime only."""

from __future__ import annotations

import json

from app.agents.runtime import LLMUnreachable
from app.models.common import ContentOrigin, Section
from app.orchestration import tabs

from .tabs_fixtures import SENTINELS, itin_day, itin_json, make_brief, make_req
from .test_enrich_tabs import GARBAGE, FakeRuntime, chunk_days, codes, good_scripts, run_enrich, valid_itin

FAST = {"llm_expected_gen_tps": 500.0, "llm_expected_prompt_tps": 500.0}
TEN_DAYS = make_req(nights=9)  # 10 calendar days


def itin_calls(rt: FakeRuntime):
    return [c for c in rt.calls if c.step == "ITINERARY"]


def rule_day_numbers(section) -> list[int]:
    return [d.day_number for d in section.days if d.theme == "Things to do"]


async def test_ten_days_make_four_calls_with_the_right_day_numbers_and_one_publish(settings):
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    events: list = []
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", events=events, **FAST)
    assert [chunk_days(c) for c in itin_calls(rt)] == [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10]]
    assert events.count(("section", "ITINERARY")) == 1 and events[-2:] == [("section", "ITINERARY"), ("warning", "ITINERARY_AI_WRITTEN")]
    sec = sections[Section.ITINERARY]
    assert [d.day_number for d in sec.days] == list(range(1, 11)) and rule_day_numbers(sec) == []
    assert sec.content_origin == ContentOrigin.AI_DRAFT and res.ai_tabs == {"ITINERARY"}
    assert "ITINERARY_AI_WRITTEN" in codes(res) and "ITINERARY_PARTIAL_AI" not in codes(res)
    # later chunks tell the model what earlier chunks used
    assert "earlier_themes" not in rt.calls[0].user and "Theme 1" in rt.calls[1].user and "Theme 6" in rt.calls[3].user


async def test_one_failed_chunk_gives_a_partial_ai_itinerary_with_rule_based_filler(settings):
    rt = FakeRuntime({"ITINERARY": [valid_itin(), GARBAGE, valid_itin(), valid_itin()]})
    events: list = []
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", events=events, **FAST)
    assert len(rt.calls) == 4  # the invalid chunk did not abort the remaining ones
    sec = sections[Section.ITINERARY]
    assert sec is not originals[Section.ITINERARY] and sec.content_origin == ContentOrigin.AI_DRAFT
    assert rule_day_numbers(sec) == [4, 5, 6] and res.itinerary_rule_days == [4, 5, 6]
    assert all(d.items[0].ai_generated for d in sec.days if d.day_number not in (4, 5, 6))
    assert [e for e in events if e[0] != "warning"] == [("call", "ITINERARY")] * 4 + [("section", "ITINERARY")]
    by_code = {w.code: w for w in res.warnings}
    assert "ITINERARY_AI_WRITTEN" in by_code and "ITINERARY_RULE_BASED" not in by_code
    assert "rule-based" in by_code["ITINERARY_PARTIAL_AI"].message and "4, 5, 6" in by_code["ITINERARY_PARTIAL_AI"].message
    # the third chunk's earlier-theme line only holds the themes that were kept
    assert "Theme 3" in rt.calls[2].user and "Theme 4" not in rt.calls[2].user


async def test_below_the_70_percent_share_over_all_days_falls_back(settings):
    rt = FakeRuntime({"ITINERARY": [valid_itin(), GARBAGE, valid_itin(), GARBAGE]})  # 6 of 10 days
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY]
    assert "ITINERARY_RULE_BASED" in codes(res) and "ITINERARY_PARTIAL_AI" not in codes(res)
    assert res.tab_reasons["ITINERARY"] == tabs.R_INVALID_JSON


async def test_all_chunks_failing_is_one_invalid_outcome_and_falls_back_as_before(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE})
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, **FAST)
    assert len(itin_calls(rt)) == 4
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY] and "ITINERARY_RULE_BASED" in codes(res)
    # four bad chunks = one invalid step: not MODEL_UNRELIABLE, DINING and HOTELS still run
    assert not res.model_unreliable and "DINING" in rt.steps and "HOTELS" in rt.steps
    assert {"DINING", "HOTELS"} <= res.ai_tabs


async def test_a_second_invalid_step_after_the_itinerary_still_trips_model_unreliable(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": GARBAGE, "DINING": GARBAGE})
    res, *_ = await run_enrich(settings, rt, req=TEN_DAYS, **FAST)
    assert res.model_unreliable and "HOTELS" not in rt.steps


async def test_timeouts_on_every_chunk_do_not_count_as_invalid(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": TimeoutError()})
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, **FAST)
    assert len(itin_calls(rt)) == 4 and res.tab_reasons["ITINERARY"] == "TIMEOUT"
    assert not res.model_unreliable and sections[Section.ITINERARY] is originals[Section.ITINERARY]


async def test_unreachable_in_the_first_chunk_stops_everything(settings):
    rt = FakeRuntime({"ITINERARY": LLMUnreachable("down")})
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, **FAST)
    assert rt.steps == ["ITINERARY"] and len(rt.calls) == 1 and res.llm_unreachable
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY]
    assert {"AI_SUMMARY_UNAVAILABLE", "ITINERARY_RULE_BASED"} <= codes(res)


async def test_unreachable_after_valid_chunks_stops_but_keeps_an_acceptable_partial(settings):
    rt = FakeRuntime({**good_scripts(), "ITINERARY": [valid_itin(), valid_itin(), valid_itin(), LLMUnreachable("down")]})
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, **FAST)
    assert rt.steps == ["ITINERARY"] and len(rt.calls) == 4 and res.llm_unreachable  # no DINING / SYNTH / HOTELS
    sec = sections[Section.ITINERARY]
    assert sec is not originals[Section.ITINERARY] and rule_day_numbers(sec) == [10]
    assert "ITINERARY_PARTIAL_AI" in codes(res)


async def test_the_phase_cutoff_stops_further_chunks(settings):
    from .test_enrich_tabs import Clock

    clock = Clock()
    rt = FakeRuntime({"ITINERARY": valid_itin()}, clock=clock, advance={"ITINERARY": 100.0})
    # 100 s per chunk, cutoff at 290 s: chunks 1-3 start, the 4th does not (300 s used)
    res, sections, _, *_ = await run_enrich(
        settings, rt, req=TEN_DAYS, clock=clock, llm_enrich_steps="ITINERARY", llm_phase_cutoff_s=290.0, **FAST
    )
    assert len(rt.calls) == 3
    assert rule_day_numbers(sections[Section.ITINERARY]) == [10] and "ITINERARY_PARTIAL_AI" in codes(res)


async def test_the_scheduler_stops_new_chunks_and_never_exceeds_the_budget(settings):
    from .test_enrich_tabs import Clock

    clock = Clock()
    t0 = clock()
    rt = FakeRuntime({"ITINERARY": valid_itin()}, clock=clock, advance={"ITINERARY": 230.0})
    # 300 s of job time, 75 s reserve: after one 230 s chunk no new chunk may start
    res, sections, originals, *_ = await run_enrich(
        settings, rt, req=TEN_DAYS, clock=clock, remaining=300.0, llm_enrich_steps="ITINERARY", llm_phase_cutoff_s=1e9, **FAST
    )
    assert len(rt.calls) == 1 and clock() - t0 <= 300
    # A11.4: the scheduler stopped the step for time and no chunk was invalid, so the 3-day partial is published
    assert sections[Section.ITINERARY] is not originals[Section.ITINERARY]
    assert "ITINERARY_PARTIAL_AI" in codes(res) and rule_day_numbers(sections[Section.ITINERARY]) == list(range(4, 11))


async def test_chunk_payload_has_no_pii_or_free_text(settings):
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    allowed = {"destination", "return_days", "days", "pace", "styles", "party", "budget_level", "items_per_day", "output_language", "earlier_themes", "interest_tags", "nearby_candidates", "earlier_places"}
    for c in itin_calls(rt):
        blob = c.system + c.user
        for needle in [*SENTINELS.values(), "http", "passport", "nationality", "birth", "wheelchair", "VEGETARIAN", "allerg"]:
            assert needle not in blob, needle
        facts = json.loads(c.user.split("<trip_facts>\n", 1)[1].split("\n</trip_facts>", 1)[0])
        assert set(facts) <= allowed and set(facts["party"]) == {"adults", "children", "infants"}
        assert [d["day"] for d in facts["days"]] == facts["return_days"]
        assert all(set(d) == {"day", "city", "kind"} for d in facts["days"])
        assert len(json.dumps(facts, separators=(",", ":"))) / 3.5 <= tabs.PAYLOAD_MAX_TOKENS


async def test_per_chunk_token_cap_is_respected(settings):
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert [c.max_tokens for c in rt.calls] == [460, 460, 460, 180]  # BALANCED: 40 + days x (50 + 3 x 30)
    rt2 = FakeRuntime({"ITINERARY": valid_itin()})
    await run_enrich(settings, rt2, req=TEN_DAYS, llm_enrich_steps="ITINERARY", itinerary_chunk_days=2, itinerary_chunk_max_tokens=300, **FAST)
    assert len(rt2.calls) == 5 and all(c.max_tokens <= 300 for c in rt2.calls)
    assert [len(chunk_days(c)) for c in rt2.calls] == [2, 2, 2, 2, 2]
    assert all(c.schema["properties"]["days"]["maxItems"] == len(chunk_days(c)) for c in rt2.calls)  # compact schema, no tips


async def test_chunk_output_is_confined_to_its_days_and_three_items(settings):
    req = make_req(nights=9, pace="PACKED")

    def greedy(call):  # tries to write days of other chunks and 4 items per day
        return json.dumps({"days": [itin_day(d, 4) for d in range(1, 11)]})

    rt = FakeRuntime({"ITINERARY": greedy})
    _, sections, *_ = await run_enrich(settings, rt, req=req, llm_enrich_steps="ITINERARY", **FAST)
    sec = sections[Section.ITINERARY]
    assert [d.day_number for d in sec.days] == list(range(1, 11))
    assert all(len(d.items) <= 3 for d in sec.days) and rule_day_numbers(sec) == []


async def test_chunk_with_prices_or_urls_is_dropped_but_others_stay(settings):
    bad = json.dumps({"days": [{**itin_day(d), "items": [{"time": "MORNING", "title": "Dinner for 30 EUR", "place": "", "note": "See www.example.com"}]} for d in (4, 5, 6)]})
    rt = FakeRuntime({"ITINERARY": [valid_itin(), bad, valid_itin(), valid_itin()]})
    res, sections, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert rule_day_numbers(sections[Section.ITINERARY]) == [4, 5, 6] and "ITINERARY_PARTIAL_AI" in codes(res)


def test_chunk_helpers(settings):
    req = make_req(nights=9)
    from .tabs_fixtures import make_brief

    plan = tabs.itinerary_plan(req, make_brief(req), settings)
    assert tabs.itinerary_chunks(plan, settings) == [[1, 2, 3], [4, 5, 6], [7, 8, 9], [10]]
    assert tabs.chunk_max_tokens(plan, [1, 2, 3], settings.model_copy(update={"itinerary_chunk_max_tokens": 200})) == 200
    assert settings.itinerary_chunk_days == 3 and settings.itinerary_chunk_max_tokens == 520 and settings.llm_expected_gen_tps == 5
    assert itin_json  # fixture import sanity


# ------------------------------------------------------------------ A10.3 per-day fallback and the re-export


def test_itinerary_fallback_one_day_per_date():
    import datetime as dt

    from app.orchestration import fallbacks

    from .tabs_fixtures import OFFICIAL, make_brief

    req = make_req(nights=7)
    sec = fallbacks.itinerary_fallback(req, make_brief(req), OFFICIAL)
    assert [d.day_number for d in sec.days] == list(range(1, 9))
    assert [d.date for d in sec.days] == [dt.date(2027, 5, 1) + dt.timedelta(days=i) for i in range(8)]
    assert len(sec.days[0].items) == 1 and len(sec.days[-1].items) == 1
    assert all(len(d.items) >= 2 for d in sec.days[1:-1]) and {d.city for d in sec.days} == {"Paris"}


def test_itinerary_fallback_two_cities():
    from app.orchestration import fallbacks
    from app.services.day_plan import day_infos

    from .tabs_fixtures import OFFICIAL, make_brief

    req = make_req(cities=("Berlin", "Munich"), nights=8)
    brief = make_brief(req)
    sec = fallbacks.itinerary_fallback(req, brief, OFFICIAL)
    assert len(sec.days) == 9
    assert [d.city for d in sec.days] == [i.city for i in day_infos(brief)] and {"Berlin", "Munich"} <= {d.city for d in sec.days}


def test_rule_day_reexport():
    from app.orchestration import fallbacks

    assert tabs.rule_day is fallbacks.rule_day and tabs._maps_link is fallbacks._maps_link


# ---- A11.4: one retry with one-day chunks when the scheduler refuses a chunk
def _fake_decide(monkeypatch, settings_, rule):
    from app.orchestration import deadline

    seen = {"accepted": 0}

    def decide(self, prompt_tokens, max_tokens):
        ok = rule(max_tokens, seen)
        if ok:
            seen["accepted"] += 1
        return deadline.Decision(run=ok, estimate_s=1.0, remaining_s=999.0)

    monkeypatch.setattr(deadline.DeadlineScheduler, "decide", decide)


async def test_first_chunk_refused_retries_one_day_chunks(settings, monkeypatch):
    one = tabs.chunk_max_tokens(tabs.itinerary_plan(TEN_DAYS, make_brief(TEN_DAYS), settings), [1], settings)
    _fake_decide(monkeypatch, settings, lambda mt, seen: mt <= one)
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    res, sections, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert len(itin_calls(rt)) == 10
    assert "ITINERARY_PARTIAL_AI" not in codes(res) and "ITINERARY" in res.ai_tabs


async def test_one_day_chunks_until_time_runs_out(settings, monkeypatch):
    one = tabs.chunk_max_tokens(tabs.itinerary_plan(TEN_DAYS, make_brief(TEN_DAYS), settings), [1], settings)
    _fake_decide(monkeypatch, settings, lambda mt, seen: mt <= one and seen["accepted"] < 2)
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    res, sections, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert len(itin_calls(rt)) == 2
    assert "ITINERARY_PARTIAL_AI" in codes(res) and res.itinerary_rule_days == list(range(3, 11))


async def test_refuses_everything_as_today(settings, monkeypatch):
    _fake_decide(monkeypatch, settings, lambda mt, seen: False)
    rt = FakeRuntime({"ITINERARY": valid_itin()})
    res, sections, originals, *_ = await run_enrich(settings, rt, req=TEN_DAYS, llm_enrich_steps="ITINERARY", **FAST)
    assert sections[Section.ITINERARY] is originals[Section.ITINERARY] and "ITINERARY" in res.steps_skipped
