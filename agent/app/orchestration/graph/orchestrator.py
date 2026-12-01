"""GraphOrchestrator: runs the same steps as the classic Orchestrator, sequenced by a LangGraph StateGraph.

It subclasses `Orchestrator` so every step method (`_det_brief`, `_run_deterministic_specialist`, `_budget`,
`_publish_tab`, `_assemble_hybrid`, `_finish`, ...) is literally the classic one, and so `finalize_after_timeout`
is the classic implementation (it reads the `Job` workspace, not graph state). Only `run` differs.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import PipelineMode
from app.jobs.store import Job
from app.orchestration.graph.build import RECURSION_LIMIT, build_graph
from app.orchestration.graph.context import GraphContext
from app.orchestration.orchestrator import Orchestrator, Services

logger = logging.getLogger(__name__)


class GraphOrchestrator(Orchestrator):
    def __init__(self, svc: Services) -> None:
        super().__init__(svc)
        self.graph = build_graph()

    async def run(self, job: Job) -> None:
        req = job.request
        assert req is not None
        if self.settings.pipeline_mode == PipelineMode.AGENTIC:
            await super().run(job)  # replaced by the agentic branch of the graph in T37
            return
        gctx = GraphContext(job=job, req=req, ctx=self._ctx(job), svc=self.svc, orch=self)
        # No callbacks, no tags, no metadata: nothing user-derived goes into the LangGraph config.
        config: dict[str, Any] = {"callbacks": [], "recursion_limit": RECURSION_LIMIT}
        async for chunk in self.graph.astream({"outcomes": []}, config, context=gctx, stream_mode="updates"):
            self._log_transition(chunk)

    @staticmethod
    def _log_transition(chunk: dict[str, Any]) -> None:
        """One log line per finished node: its name, the enum outcome and the seconds. Never values."""
        for update in chunk.values():
            if not isinstance(update, dict):
                continue
            for o in update.get("outcomes", []):
                logger.info(
                    "graph_node",
                    extra={"event": "graph_node", "node": o["node"], "outcome": o["status"], "seconds": o["seconds"], "error_code": o["error_code"]},
                )
