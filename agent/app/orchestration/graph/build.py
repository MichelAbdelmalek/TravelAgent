"""Builds the compiled LangGraph (A3.2.3). No checkpointer, no cache, no store: `compile()` takes no arguments.

    START -> start --(mode)--> brief_det (hybrid, deterministic) | brief_llm (agentic)
          -> {spec_*} -> budget --(mode)--> overview_rule -> [usd_rate] -> enrich_prepare
          enrich_prepare --(use_llm)--> enrich_gate <-> enrich_<step> (loop) | enrich_dining_deep
          enrich_prepare --(no LLM)--> enrich_finalize
          enrich_gate --(done)--> enrich_finalize -> assemble_hybrid -> finish -> END
          budget --(agentic)--> synth_llm -> assemble_agentic -> finish

`enrich_gate` is a router node over control-only state (`next_enrich_step`, main's eleven rules in main's order); with
the LLM off (deterministic mode or no steps) `enrich_prepare` goes straight to `enrich_finalize`, so no LLM call can
happen, while the pre stage (nearby, seasonal) and the post stage (placement, final budget, warnings) still run.

`budget` is a deferred join: it runs once, after every selected specialist (and straight after the brief when no
specialist section was requested). Conditional edges are plain functions of the control-only state.
"""

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.orchestration.enrich import TAB_STEPS
from app.orchestration.graph import nodes as N
from app.orchestration.graph.context import GraphContext
from app.orchestration.graph.state import PlanGraphState
from app.orchestration.tabs import SECTION_FOR_STEP

RECURSION_LIMIT = 60  # about 14 fixed nodes + at most 9 queued steps x 2 visits + one dining-depth visit

BRIEF_DET = "brief_det"
BRIEF_LLM = "brief_llm"
SYNTH_LLM = "synth_llm"
ASSEMBLE_AGENTIC = "assemble_agentic"
BUDGET = "budget"
OVERVIEW_RULE = "overview_rule"
USD_RATE = "usd_rate"
ENRICH_PREPARE = "enrich_prepare"
ENRICH_GATE = "enrich_gate"
ENRICH_DINING_DEEP = "enrich_dining_deep"
ENRICH_FINALIZE = "enrich_finalize"
ASSEMBLE_HYBRID = "assemble_hybrid"
FINISH = "finish"
START_NODE = "start"


def route_mode(state: PlanGraphState) -> str:
    return BRIEF_LLM if state.get("mode") == "agentic" else BRIEF_DET


def route_after_budget(state: PlanGraphState) -> str:
    return SYNTH_LLM if state.get("mode") == "agentic" else OVERVIEW_RULE


def fan_out(state: PlanGraphState) -> list[Send] | str:
    """One superstep with every selected specialist, started in the classic SPECIALISTS order (Send packets keep their
    order, whereas plain node names are scheduled alphabetically); straight to the budget join when there is none."""
    selected = set(state.get("selected", []))
    sends = [Send(name, state) for sec, name in N.SELECTED_SECTION_TO_NODE.items() if sec.value in selected]
    return sends or BUDGET


def route_after_overview(state: PlanGraphState) -> str:
    """The USD rate is fetched only with the LLM on and a requested tab step queued (same rule as classic)."""
    if not state.get("use_llm"):
        return ENRICH_PREPARE
    selected = set(state.get("selected", []))
    wants = any(step in TAB_STEPS and SECTION_FOR_STEP[step].value in selected for step in state.get("enrich_queue", []))
    return USD_RATE if wants else ENRICH_PREPARE


def route_after_prepare(state: PlanGraphState) -> str:
    """No LLM -> straight to the post stage (it still runs: placement, final budget, warnings)."""
    return ENRICH_GATE if state.get("use_llm") else ENRICH_FINALIZE


def route_gate(state: PlanGraphState) -> str:
    kind = state.get("enrich_kind")
    if kind == "deep":
        return ENRICH_DINING_DEEP
    step = state.get("enrich_current")
    return N.STEP_NODES[step] if kind == "llm" and step in N.STEP_NODES else ENRICH_FINALIZE


ASK_GATE = "ask_gate"
ASK_PAUSE = "ask_pause"


def build_graph(hitl: bool = False) -> Any:
    b: StateGraph[PlanGraphState, GraphContext, PlanGraphState, PlanGraphState] = StateGraph(PlanGraphState, context_schema=GraphContext)
    b.add_node(START_NODE, N.timed(START_NODE, N.start))
    b.add_node(BRIEF_DET, N.timed(BRIEF_DET, N.brief_det))
    b.add_node(BRIEF_LLM, N.timed(BRIEF_LLM, N.brief_llm))
    spec_names: list[str] = []
    for name, cls in N.SPEC_NODES.items():
        b.add_node(name, N.timed(name, N.make_spec_node(cls)))
        spec_names.append(name)
    b.add_node(BUDGET, N.timed(BUDGET, N.budget), defer=True)
    b.add_node(SYNTH_LLM, N.timed(SYNTH_LLM, N.synth_llm))
    b.add_node(ASSEMBLE_AGENTIC, N.timed(ASSEMBLE_AGENTIC, N.assemble_agentic))
    b.add_node(OVERVIEW_RULE, N.timed(OVERVIEW_RULE, N.overview_rule))
    b.add_node(USD_RATE, N.timed(USD_RATE, N.usd_rate))
    b.add_node(ENRICH_PREPARE, N.timed(ENRICH_PREPARE, N.enrich_prepare))
    b.add_node(ENRICH_GATE, N.timed(ENRICH_GATE, N.enrich_gate))
    for step, name in N.STEP_NODES.items():
        b.add_node(name, N.timed(name, N.make_enrich_step_node(step)))
    b.add_node(ENRICH_DINING_DEEP, N.timed(ENRICH_DINING_DEEP, N.enrich_dining_deep))
    b.add_node(ENRICH_FINALIZE, N.timed(ENRICH_FINALIZE, N.enrich_finalize))
    b.add_node(ASSEMBLE_HYBRID, N.timed(ASSEMBLE_HYBRID, N.assemble_hybrid))
    b.add_node(FINISH, N.timed(FINISH, N.finish))

    b.add_edge(START, START_NODE)
    b.add_conditional_edges(START_NODE, route_mode, [BRIEF_DET, BRIEF_LLM])
    if hitl:
        # A13 Part 2 (flag on only): brief_det -> ask_gate -> (ask_pause -> END | fan-out as before)
        b.add_node(ASK_GATE, N.timed(ASK_GATE, N.ask_gate))
        b.add_node(ASK_PAUSE, N.timed(ASK_PAUSE, N.ask_pause))
        b.add_edge(BRIEF_DET, ASK_GATE)
        b.add_conditional_edges(ASK_GATE, lambda st: ASK_PAUSE if st.get("hitl_code") else fan_out(st), [ASK_PAUSE, *spec_names, BUDGET])
        b.add_edge(ASK_PAUSE, END)
    else:
        b.add_conditional_edges(BRIEF_DET, fan_out, [*spec_names, BUDGET])
    b.add_conditional_edges(BRIEF_LLM, fan_out, [*spec_names, BUDGET])
    for name in spec_names:
        b.add_edge(name, BUDGET)
    b.add_conditional_edges(BUDGET, route_after_budget, [OVERVIEW_RULE, SYNTH_LLM])
    b.add_edge(SYNTH_LLM, ASSEMBLE_AGENTIC)
    b.add_edge(ASSEMBLE_AGENTIC, FINISH)
    b.add_conditional_edges(OVERVIEW_RULE, route_after_overview, [USD_RATE, ENRICH_PREPARE])
    b.add_edge(USD_RATE, ENRICH_PREPARE)
    b.add_conditional_edges(ENRICH_PREPARE, route_after_prepare, [ENRICH_GATE, ENRICH_FINALIZE])
    b.add_conditional_edges(ENRICH_GATE, route_gate, [*N.STEP_NODES.values(), ENRICH_DINING_DEEP, ENRICH_FINALIZE])
    for name in N.STEP_NODES.values():
        b.add_edge(name, ENRICH_GATE)
    b.add_edge(ENRICH_DINING_DEEP, ENRICH_GATE)
    b.add_edge(ENRICH_FINALIZE, ASSEMBLE_HYBRID)
    b.add_edge(ASSEMBLE_HYBRID, FINISH)
    b.add_edge(FINISH, END)
    return b.compile()

