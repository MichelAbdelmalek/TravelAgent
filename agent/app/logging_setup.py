"""JSON logging with an allowlist of `extra` keys. Never log bodies, tool I/O or LLM text."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

ALLOWED_EXTRA = (
    "job_id",
    "agent",
    "event",
    "duration_ms",
    "status",
    "error_code",
    "input_tokens",
    "output_tokens",
    "web_searches",
    "http_status",
    "reason",
    "iteration",
    "fare_dates",
    # per-step LLM telemetry (enums, counts and numbers only)
    "step",
    "ok",
    "items_kept",
    "items_dropped",
    "seconds",
    # names only (never values): environment variables that refused startup
    "variables",
    # graph node transitions (node name and enum outcome only)
    "node",
    "outcome",
    # model tags are configuration, not personal data
    "model",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ALLOWED_EXTRA:
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info and record.exc_info[0] is not None:
            # class name only: exception messages may contain user data
            payload["exc_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str, ensure_ascii=False)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "openai", "trafilatura", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
