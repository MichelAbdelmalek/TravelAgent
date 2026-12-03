"""LangGraph orchestration (A3). Imported lazily, only when ORCHESTRATOR=graph, so a LangGraph import-time problem
cannot affect the classic orchestrator."""

from app.orchestration.graph.orchestrator import GraphOrchestrator

__all__ = ["GraphOrchestrator"]
