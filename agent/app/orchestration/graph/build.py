"""Builds the compiled LangGraph (A3.2.3). No checkpointer, no cache, no store: `compile()` takes no arguments.

    START -> start --(mode)--> brief_det -> {spec_*} -> budget -> overview_rule -> [usd_rate] -> enrich
          -> assemble_hybrid -> finish -> END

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

RECURSION_LIMIT = 40

BRIEF_DET = "brief_det"
BUDGET = "budget"
OVERVIEW_RULE = "overview_rule"
USD_RATE = "usd_rate"
ENRICH = "enrich"
ASSEMBLE_HYBRID = "assemble_hybrid"
FINISH = "finish"
START_NODE = "start"


def route_mode(state: PlanGraphState) -> str:
    return BRIEF_DET  # agentic joins in T37


def fan_out(state: PlanGraphState) -> list[Send] | str:
    """One superstep with every selected specialist, started in the classic SPECIALISTS order (Send packets keep their
    order, whereas plain node names are scheduled alphabetically); straight to the budget join when there is none."""
    selected = set(state.get("selected", []))
    sends = [Send(name, state) for sec, name in N.SELECTED_SECTION_TO_NODE.items() if sec.value in selected]
    return sends or BUDGET


def route_after_overview(state: PlanGraphState) -> str:
    """The USD rate is fetched only when the LLM runs and a requested tab step is queued (same rule as classic)."""
    selected = set(state.get("selected", []))
    wants = bool(state.get("use_llm")) and any(
        step in TAB_STEPS and SECTION_FOR_STEP[step].value in selected for step in state.get("enrich_queue", [])
    )
    return USD_RATE if wants else ENRICH


def build_graph() -> Any:
    b: StateGraph[PlanGraphState, GraphContext, PlanGraphState, PlanGraphState] = StateGraph(PlanGraphState, context_schema=GraphContext)
    b.add_node(START_NODE, N.timed(START_NODE, N.start))
    b.add_node(BRIEF_DET, N.timed(BRIEF_DET, N.brief_det))
    spec_names: list[str] = []
    for name, cls in N.SPEC_NODES.items():
        b.add_node(name, N.timed(name, N.make_spec_node(cls)))
        spec_names.append(name)
    b.add_node(BUDGET, N.timed(BUDGET, N.budget), defer=True)
    b.add_node(OVERVIEW_RULE, N.timed(OVERVIEW_RULE, N.overview_rule))
    b.add_node(USD_RATE, N.timed(USD_RATE, N.usd_rate))
    b.add_node(ENRICH, N.timed(ENRICH, N.enrich))
    b.add_node(ASSEMBLE_HYBRID, N.timed(ASSEMBLE_HYBRID, N.assemble_hybrid))
    b.add_node(FINISH, N.timed(FINISH, N.finish))

    b.add_edge(START, START_NODE)
    b.add_conditional_edges(START_NODE, route_mode, [BRIEF_DET])
    b.add_conditional_edges(BRIEF_DET, fan_out, [*spec_names, BUDGET])
    for name in spec_names:
        b.add_edge(name, BUDGET)
    b.add_edge(BUDGET, OVERVIEW_RULE)
    b.add_conditional_edges(OVERVIEW_RULE, route_after_overview, [USD_RATE, ENRICH])
    b.add_edge(USD_RATE, ENRICH)
    b.add_edge(ENRICH, ASSEMBLE_HYBRID)
    b.add_edge(ASSEMBLE_HYBRID, FINISH)
    b.add_edge(FINISH, END)
    return b.compile()

