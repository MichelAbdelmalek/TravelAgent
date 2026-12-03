"""T33': `next_enrich_step`, the enrichment gate as a pure function of control data (every rule, and main's order)."""

from __future__ import annotations

import copy

from app.orchestration.enrich import (
    STEP_DINING,
    STEP_FLIGHTS_SUMMARY,
    STEP_HOTELS,
    STEP_ITINERARY,
    STEP_LEAN_TEXT,
    STEP_MENU_READ,
    STEP_REVIEW_SUMMARY,
    STEP_SYNTH,
    STEP_VISA_EXPLAIN,
    next_enrich_step,
)

ALL = [STEP_ITINERARY, STEP_DINING, STEP_SYNTH, STEP_FLIGHTS_SUMMARY, STEP_HOTELS]
TABS = [STEP_ITINERARY, STEP_DINING, STEP_HOTELS]


def state(queue=None, **kw) -> dict:
    base = {
        "enrich_queue": list(ALL if queue is None else queue),
        "llm_unreachable": False,
        "model_unreliable": False,
        "steps_skipped": [],
        "tab_reasons": {},
        "fallback": {},
        "deep_done": False,
        "has_lean_plan": False,
    }
    base.update(kw)
    return base


def never() -> bool:
    return False


def always() -> bool:
    return True


def gate(st, *, cutoff=never, tabs=TABS, flights_text=True, visa_docs=True):
    return next_enrich_step(st, cutoff, enabled_tabs=tabs, has_flights_text=flights_text, has_visa_docs=visa_docs)


def test_default_order_returns_the_head_and_the_rest_stays_queued():
    d = gate(state())
    assert d.step == STEP_ITINERARY
    assert d.queue == [STEP_DINING, STEP_SYNTH, STEP_FLIGHTS_SUMMARY, STEP_HOTELS]
    assert d.steps_skipped == [] and d.tab_reasons == {}


def test_walks_the_queue_in_order_until_empty():
    st = state()
    seen = []
    while (d := gate(st)).step is not None:
        seen.append(d.step)
        st["enrich_queue"] = d.queue
    assert seen == ALL
    assert gate(st).step is None


def test_unknown_step_is_dropped():
    d = gate(state(["BOGUS", STEP_SYNTH]))
    assert d.step == STEP_SYNTH
    assert d.steps_skipped == []


def test_tab_not_requested_by_the_user_is_dropped_silently():
    d = gate(state([STEP_ITINERARY, STEP_DINING, STEP_SYNTH]), tabs=[STEP_DINING])
    assert d.step == STEP_DINING
    assert d.steps_skipped == [] and d.tab_reasons == {}


def test_non_tab_steps_do_not_need_to_be_enabled():
    d = gate(state([STEP_SYNTH]), tabs=[])
    assert d.step == STEP_SYNTH


def test_unreachable_marks_every_remaining_known_requested_step_skipped():
    d = gate(state(llm_unreachable=True), tabs=[STEP_ITINERARY, STEP_HOTELS])
    assert d.step is None
    assert d.steps_skipped == [STEP_ITINERARY, STEP_SYNTH, STEP_FLIGHTS_SUMMARY, STEP_HOTELS]


def test_unreachable_does_not_skip_what_an_earlier_rule_drops():
    # unknown and not-requested drop first (no skip entry); flights summary is still "skipped" because unreachable wins
    d = gate(state(["BOGUS", STEP_DINING, STEP_FLIGHTS_SUMMARY], llm_unreachable=True), tabs=[])
    assert d.steps_skipped == [STEP_FLIGHTS_SUMMARY]


def test_flights_summary_without_flights_text_is_dropped_silently():
    d = gate(state([STEP_FLIGHTS_SUMMARY, STEP_HOTELS]), flights_text=False)
    assert d.step == STEP_HOTELS
    assert d.steps_skipped == []


def test_model_unreliable_records_reason_for_tabs_but_lets_non_tabs_run():
    d = gate(state(model_unreliable=True))
    assert d.step == STEP_SYNTH  # ITINERARY and DINING are tabs
    assert d.tab_reasons == {STEP_ITINERARY: "MODEL_UNRELIABLE", STEP_DINING: "MODEL_UNRELIABLE"}
    assert d.queue == [STEP_FLIGHTS_SUMMARY, STEP_HOTELS]


def test_cutoff_marks_skipped_and_consumes_the_whole_queue():
    d = gate(state(), cutoff=always)
    assert d.step is None
    assert d.steps_skipped == ALL


def test_order_of_checks_flights_text_before_unreliable_before_cutoff():
    # flights summary with no text is dropped even past the cutoff (no skip entry)
    d = gate(state([STEP_FLIGHTS_SUMMARY]), cutoff=always, flights_text=False)
    assert d.steps_skipped == []
    # an unreliable tab records its reason even past the cutoff, and is not listed as skipped
    d = gate(state([STEP_DINING], model_unreliable=True), cutoff=always)
    assert d.tab_reasons == {STEP_DINING: "MODEL_UNRELIABLE"}
    assert d.steps_skipped == []
    # unreachable beats unreliable
    d = gate(state([STEP_DINING], llm_unreachable=True, model_unreliable=True))
    assert d.steps_skipped == [STEP_DINING] and d.tab_reasons == {}


def test_cutoff_is_checked_per_step_with_the_live_clock():
    calls = []

    def cutoff() -> bool:
        calls.append(1)
        return len(calls) >= 2  # the second step to reach the check is past the cutoff

    d = gate(state([STEP_ITINERARY, STEP_DINING, STEP_SYNTH]), cutoff=cutoff)
    assert d.step == STEP_ITINERARY and len(calls) == 1
    d2 = gate(state(d.queue), cutoff=cutoff)
    assert d2.step is None and d2.steps_skipped == [STEP_DINING, STEP_SYNTH]


def test_existing_skips_and_reasons_are_carried_over():
    d = gate(state([STEP_SYNTH], steps_skipped=[STEP_ITINERARY], tab_reasons={STEP_DINING: "TIMEOUT"}))
    assert d.steps_skipped == [STEP_ITINERARY]
    assert d.tab_reasons == {STEP_DINING: "TIMEOUT"}


def test_the_function_is_pure_it_never_mutates_its_input():
    st = state(model_unreliable=True, steps_skipped=["X"], tab_reasons={"A": "B"})
    before = copy.deepcopy(st)
    gate(st, cutoff=always)
    assert st == before


# ---------------------------------------------------------------- main's eleven rules (A13.P1.3)
def test_gate_order_matches_main_loop():
    """One queue that hits rules 1, 2, 3, 5, 6 and 8 in main's order (4, 7, 9, 10 have their own tests below)."""
    queue = ["BOGUS", STEP_MENU_READ, STEP_ITINERARY, STEP_DINING, STEP_FLIGHTS_SUMMARY, STEP_VISA_EXPLAIN,
             STEP_LEAN_TEXT, STEP_HOTELS, STEP_SYNTH]
    # rule 1 (unknown) dropped; rule 2 returns the deep stage first
    st = state(queue)
    d = gate(st, tabs=[STEP_DINING, STEP_HOTELS], flights_text=False, visa_docs=False)
    assert (d.kind, d.step, d.deep_done) == ("deep", STEP_MENU_READ, True)
    st.update(enrich_queue=d.queue, deep_done=d.deep_done)
    # rule 3 drops ITINERARY (not requested); DINING runs
    d = gate(st, tabs=[STEP_DINING, STEP_HOTELS], flights_text=False, visa_docs=False)
    assert (d.kind, d.step) == ("llm", STEP_DINING)
    st["enrich_queue"] = d.queue
    # rules 5, 6, 8 drop FLIGHTS_SUMMARY (no text), VISA_EXPLAIN (no docs), LEAN_TEXT (no lean plan); HOTELS runs
    d = gate(st, tabs=[STEP_DINING, STEP_HOTELS], flights_text=False, visa_docs=False)
    assert (d.kind, d.step) == ("llm", STEP_HOTELS)
    st["enrich_queue"] = d.queue
    d = gate(st, tabs=[STEP_DINING, STEP_HOTELS], flights_text=False, visa_docs=False)
    assert (d.kind, d.step) == ("llm", STEP_SYNTH)
    st["enrich_queue"] = d.queue
    d = gate(st)
    assert d.kind == "done" and d.step is None
    assert d.steps_skipped == [] and d.tab_reasons == {} and d.fallback == {}


def test_gate_rule_4_unreachable_records_skip_and_fallback_for_fallback_steps_only():
    d = gate(state([STEP_ITINERARY, STEP_FLIGHTS_SUMMARY, STEP_SYNTH], llm_unreachable=True))
    assert d.kind == "done"
    assert d.steps_skipped == [STEP_ITINERARY, STEP_FLIGHTS_SUMMARY, STEP_SYNTH]
    assert d.fallback == {STEP_ITINERARY: ("AI_UNAVAILABLE", "UNREACHABLE"), STEP_SYNTH: ("AI_UNAVAILABLE", "UNREACHABLE")}


def test_gate_rule_9_unreliable_tab_records_reason_and_fallback():
    d = gate(state([STEP_DINING, STEP_SYNTH], model_unreliable=True))
    assert d.step == STEP_SYNTH
    assert d.tab_reasons == {STEP_DINING: "MODEL_UNRELIABLE"}
    assert d.fallback == {STEP_DINING: ("MODEL_UNRELIABLE", "MODEL_UNRELIABLE")}


def test_gate_rule_10_cutoff_records_no_time():
    d = gate(state([STEP_HOTELS, STEP_SYNTH]), cutoff=always)
    assert d.steps_skipped == [STEP_HOTELS, STEP_SYNTH]
    assert d.fallback == {STEP_HOTELS: ("NO_TIME", "PHASE_CUTOFF"), STEP_SYNTH: ("NO_TIME", "PHASE_CUTOFF")}


def test_gate_deep_stage_once():
    d = gate(state([STEP_MENU_READ, STEP_REVIEW_SUMMARY]))
    assert (d.kind, d.step, d.deep_done, d.queue) == ("deep", STEP_MENU_READ, True, [STEP_REVIEW_SUMMARY])
    again = gate(state(d.queue, deep_done=True))
    assert again.kind == "done" and again.step is None and again.deep_done is True


def test_gate_deep_stage_not_run_when_unreachable_or_unreliable_and_records_nothing():
    for flag in ("llm_unreachable", "model_unreliable"):
        d = gate(state([STEP_MENU_READ, STEP_REVIEW_SUMMARY], **{flag: True}))
        assert d.kind == "done" and d.deep_done is False
        assert d.steps_skipped == [] and d.tab_reasons == {} and d.fallback == {}


def test_gate_visa_explain_needs_docs_and_reliable_model():
    assert gate(state([STEP_VISA_EXPLAIN])).step == STEP_VISA_EXPLAIN
    d = gate(state([STEP_VISA_EXPLAIN]), visa_docs=False)
    assert d.kind == "done" and d.steps_skipped == []
    d = gate(state([STEP_VISA_EXPLAIN], model_unreliable=True))
    assert d.kind == "done" and d.steps_skipped == [] and d.tab_reasons == {} and d.fallback == {}


def test_gate_lean_text_needs_lean_plan():
    assert gate(state([STEP_LEAN_TEXT])).kind == "done"
    assert gate(state([STEP_LEAN_TEXT], has_lean_plan=True)).step == STEP_LEAN_TEXT
    assert gate(state([STEP_LEAN_TEXT], has_lean_plan=True, model_unreliable=True)).kind == "done"


def test_gate_fallback_first_record_wins():
    st = state([STEP_ITINERARY], llm_unreachable=True, fallback={STEP_ITINERARY: ("TIMEOUT", "TIMEOUT")})
    d = gate(st)
    assert d.fallback == {STEP_ITINERARY: ("TIMEOUT", "TIMEOUT")}


def test_gate_does_not_mutate_input():
    st = state(
        [STEP_MENU_READ, STEP_ITINERARY, STEP_SYNTH], llm_unreachable=True, steps_skipped=["X"], tab_reasons={"A": "B"},
        fallback={"S": ("C", "D")},
    )
    before = copy.deepcopy(st)
    gate(st, cutoff=always)
    gate(state([STEP_MENU_READ]), cutoff=always)
    assert st == before
