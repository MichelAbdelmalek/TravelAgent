"""Fail-closed telemetry guard (docs/process/PLAN_AMENDMENT_LANGGRAPH.md A3.4).

`langchain-core` hard-depends on `langsmith`, so tracing code ships in the image even though it is never used. Tracing
must stay off: trip data must never leave the stack. `assert_no_tracing` refuses to start the service when any
LangSmith/LangChain tracing, key, endpoint or project variable is set. Values are never echoed (not in the exception,
not in the log): only the variable names are logged.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

logger = logging.getLogger(__name__)

TRACING_ERROR = "LangSmith/LangChain tracing must stay disabled"

# Boolean switches: only an explicit false value is accepted (empty, 0, false, no, off).
FLAG_VARS = (
    "LANGSMITH_TRACING",
    "LANGCHAIN_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGSMITH_OTEL_ENABLED",
)
# Credentials, endpoints and projects: any non-empty value is refused.
NON_EMPTY_VARS = (
    "LANGSMITH_API_KEY",
    "LANGCHAIN_API_KEY",
    "LANGSMITH_ENDPOINT",
    "LANGCHAIN_ENDPOINT",
    "LANGSMITH_PROJECT",
    "LANGCHAIN_PROJECT",
)
_FALSE_VALUES = {"", "0", "false", "no", "off", "n", "f"}
# Defence in depth: any other LANGSMITH_* / LANGCHAIN_* variable (workspace id, runs endpoints, hub key, ...) that is
# set to a non-false value also refuses to start.
_PREFIXES = ("LANGSMITH_", "LANGCHAIN_")


def offending_variables(env: Mapping[str, str]) -> list[str]:
    bad: list[str] = []
    for name in FLAG_VARS:
        if env.get(name, "").strip().lower() not in _FALSE_VALUES:
            bad.append(name)
    for name in NON_EMPTY_VARS:
        if env.get(name, "").strip() != "":
            bad.append(name)
    for name, value in env.items():
        upper = name.upper()
        if upper in FLAG_VARS or upper in NON_EMPTY_VARS or not upper.startswith(_PREFIXES):
            continue
        if value.strip().lower() not in _FALSE_VALUES:
            bad.append(upper)
    return sorted(set(bad))


def assert_no_tracing(env: Mapping[str, str]) -> None:
    bad = offending_variables(env)
    if bad:
        logger.error("tracing_variable_set", extra={"event": "tracing_variable_set", "variables": bad})
        raise RuntimeError(TRACING_ERROR)
