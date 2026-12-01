"""T33: `next_enrich_step`, the enrichment gate as a pure function of control data (every branch, and the order)."""

from __future__ import annotations

import copy

from app.orchestration.enrich import (
    STEP_DINING,
    STEP_FLIGHTS_SUMMARY,
    STEP_HOTELS,
    STEP_ITINERARY,
    STEP_SYNTH,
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
    }
    base.update(kw)
    return base


def never() -> bool:
    return False


def always() -> bool:
    return True


def gate(st, *, cutoff=never, tabs=TABS, flights_text=True):
    return next_enrich_step(st, cutoff, enabled_tabs=tabs, has_flights_text=flights_text)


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
