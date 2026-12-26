"""Licence gate (docs/process/PLAN_AMENDMENT_LANGGRAPH.md A3.4 / T31).

Every installed distribution must carry a licence in the allowlist. The metadata is read with importlib.metadata, so
this test is authoritative for what is really in the image (not a hand-written list). An unknown or unrecognised
licence fails the test. Known pre-existing exceptions are pinned to the exact licence string, so a change fails too.
"""

from __future__ import annotations

import re
from importlib.metadata import distributions
from pathlib import Path

ALLOWED = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "PSF-2.0", "MPL-2.0"}

# Pre-existing (before LangGraph) distributions whose licence is outside the allowlist. Reviewed and accepted by the
# project owner implicitly by shipping them; recorded here so the gate stays strict for everything else.
KNOWN_EXCEPTIONS = {
    # LGPL-2.1: used unmodified as a normal dynamically imported library (country names/codes). No code is copied.
    "pycountry": "GNU Lesser General Public License v2 (LGPLv2)",  # metadata also says LGPL-2.1-only
    # Apache-2.0 plus CNRI-Python (a permissive, Python-style licence); pulled by trafilatura/dateparser.
    "regex": "Apache-2.0 AND CNRI-Python",
}

_ALIASES = {
    "mit license": "MIT",
    "mit": "MIT",
    "bsd license": "BSD-3-Clause",
    "bsd": "BSD-3-Clause",
    "the bsd 2-clause license": "BSD-2-Clause",
    "apache software license": "Apache-2.0",
    "apache 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
    "python software foundation license": "PSF-2.0",
    "psfl": "PSF-2.0",
    "isc license (iscl)": "ISC",
}


def _norm(token: str) -> str:
    t = token.strip()
    return _ALIASES.get(t.lower(), t)


def _tokenise(expr: str) -> list[str]:
    spaced = re.sub(r"\b(AND|OR)\b", r" \1 ", expr).replace("(", " ( ").replace(")", " ) ")
    parts: list[str] = []
    buf: list[str] = []
    for word in spaced.split():
        if word in {"(", ")", "AND", "OR"}:
            if buf:
                parts.append(" ".join(buf))
                buf = []
            parts.append(word)
        else:
            buf.append(word)
    if buf:
        parts.append(" ".join(buf))
    return parts


def _eval_expression(expr: str) -> bool:
    """True if the SPDX-style expression is satisfiable inside ALLOWED (AND needs all, OR needs one).
    Grammar: expr := term (OR term)* ; term := atom (AND atom)* ; atom := '(' expr ')' | id"""
    tokens = _tokenise(expr)
    pos = 0

    def peek() -> str:
        return tokens[pos] if pos < len(tokens) else ""

    def take() -> str:
        nonlocal pos
        pos += 1
        return tokens[pos - 1]

    def parse_or() -> bool:
        ok = parse_and()
        while peek() == "OR":
            take()
            rhs = parse_and()
            ok = ok or rhs
        return ok

    def parse_and() -> bool:
        ok = parse_atom()
        while peek() == "AND":
            take()
            rhs = parse_atom()
            ok = ok and rhs
        return ok

    def parse_atom() -> bool:
        tok = take()
        if tok == "(":
            ok = parse_or()
            if peek() == ")":
                take()
            return ok
        return _norm(tok) in ALLOWED

    return parse_or()


def licence_ok(meta) -> tuple[bool, str]:
    """Returns (allowed, human readable licence description used in the report)."""
    expr = meta.get("License-Expression")
    if expr:
        return _eval_expression(expr), expr
    classifiers = [
        c.split(" :: ")[-1] for c in (meta.get_all("Classifier") or []) if c.startswith("License ::") and c != "License :: OSI Approved"
    ]
    if classifiers:
        mapped = [_norm(c) for c in classifiers]
        return all(m in ALLOWED for m in mapped), " + ".join(classifiers)
    text = (meta.get("License") or "").strip()
    if text:
        first = text.splitlines()[0].strip()
        # "MIT OR Apache-2.0" style free text is evaluated like an expression
        return _eval_expression(first), first
    return False, "UNKNOWN"


def installed() -> list[tuple[str, str, str, bool]]:
    rows = []
    seen = set()
    for d in distributions():
        name = d.metadata["Name"]
        if name is None or name.lower().replace("_", "-") == "travelagent-agent":
            continue
        key = name.lower().replace("_", "-")
        if key in seen:
            continue
        seen.add(key)
        ok, desc = licence_ok(d.metadata)
        rows.append((key, d.version, desc, ok))
    return sorted(rows)


def test_every_installed_distribution_has_an_allowed_licence():
    bad = []
    for name, version, desc, ok in installed():
        if ok:
            continue
        if KNOWN_EXCEPTIONS.get(name) == desc:
            continue
        bad.append(f"{name}=={version}: {desc}")
    assert not bad, "licences outside the allowlist (or unknown): " + "; ".join(bad)


def test_known_exceptions_are_still_exact_and_still_needed():
    by_name = {n: (v, d, ok) for n, v, d, ok in installed()}
    for name, desc in KNOWN_EXCEPTIONS.items():
        assert name in by_name, f"{name} is no longer installed: drop it from KNOWN_EXCEPTIONS"
        assert by_name[name][1] == desc, f"{name} changed licence to {by_name[name][1]!r}: review it"
        assert not by_name[name][2], f"{name} is now allowed: drop it from KNOWN_EXCEPTIONS"


def test_expression_evaluator():
    assert _eval_expression("MIT")
    assert _eval_expression("Apache-2.0 OR MIT")
    assert _eval_expression("MPL-2.0 AND (Apache-2.0 OR MIT)")
    assert not _eval_expression("MIT AND GPL-3.0-only")
    assert not _eval_expression("LGPL-2.1-only")
    assert _eval_expression("GPL-3.0-only OR MIT")


def test_langgraph_dependency_set_matches_the_lock():
    """The lock is the source of truth: every runtime pin is installed at exactly that version (no drift, no extras
    from LangChain beyond langchain-core)."""
    lock = Path(__file__).resolve().parents[1] / "requirements.txt"
    pins = dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s\\]+)", lock.read_text(encoding="utf-8"), flags=re.M))
    assert pins, "empty lock"
    versions = {n: v for n, v, _d, _ok in installed()}
    for name, ver in pins.items():
        assert versions.get(name.lower().replace("_", "-")) == ver, f"{name} lock {ver} != installed"
    forbidden = {
        "langchain", "langchain-community", "langchain-openai", "langchain-ollama", "langgraph-cli", "langgraph-api",
        "langgraph-checkpoint-sqlite", "langgraph-checkpoint-postgres",
    }
    assert not (forbidden & set(versions)), forbidden & set(versions)
