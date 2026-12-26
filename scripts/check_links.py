#!/usr/bin/env python3
"""Find broken references to the process documents and broken relative Markdown links.

Two kinds of hit are reported as (file, line, target):
  * a relative Markdown link `[text](path)` whose target does not exist;
  * a mention of PLAN_AMENDMENT_* or CYCLE_REVIEW_* that does not resolve to a file. A mention with a path
    resolves against the mentioning file's folder, then the repo root. A bare mention resolves only
    inside docs/process/ (siblings), so a bare name anywhere else is reported: write docs/process/NAME.md.

Usage: python scripts/check_links.py [repo_root]   (exit code 1 when anything is broken)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", "target", ".superpowers", "node_modules", ".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".claude"}
SELF_TEST_FILES = {"agent/tests/test_repo_links.py", "docs/superpowers/plans/2026-12-26-portfolio-readiness.md"}  # contain deliberately stale names as fixtures
TEXT_SUFFIXES = {".md", ".py", ".java", ".css", ".js", ".yaml", ".yml", ".toml", ".txt", ".html", ".sh", ".example"}
MENTION = re.compile(r"((?:[\w.\-]+/)*)((?:PLAN_AMENDMENT|CYCLE_REVIEW)_\w+)(\.md)?")
MD_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
PROCESS_DIR = "docs/process"


def _files(root: Path):
    for p in sorted(root.rglob("*")):
        if not p.is_file() or any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.relative_to(root).as_posix() in SELF_TEST_FILES:
            continue
        if p.suffix in TEXT_SUFFIXES or p.name.startswith(".env"):
            yield p


def _mention_ok(root: Path, f: Path, prefix: str, name: str, ext: str) -> bool:
    fname = name + ".md"
    if prefix:
        return (f.parent / prefix / fname).is_file() or (root / prefix / fname).is_file()
    # bare name: only a sibling inside docs/process counts
    return f.parent.resolve() == (root / PROCESS_DIR).resolve() and (f.parent / fname).is_file()


def find_broken(root: Path) -> list[tuple[str, int, str]]:
    root = Path(root).resolve()
    out: list[tuple[str, int, str]] = []
    for f in _files(root):
        try:
            text = f.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        rel = f.relative_to(root).as_posix()
        for n, line in enumerate(text.splitlines(), 1):
            for m in MENTION.finditer(line):
                prefix, name, ext = m.group(1), m.group(2), m.group(3) or ""
                if not _mention_ok(root, f, prefix, name, ext):
                    out.append((rel, n, m.group(0)))
            if f.suffix == ".md":
                for m in MD_LINK.finditer(re.sub(r"`[^`]*`", "", line)):
                    target = m.group(1)
                    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:", target) or target.startswith(("#", "/")):
                        continue
                    path = target.split("#", 1)[0].split("?", 1)[0]
                    if path and not (f.parent / path).exists():
                        out.append((rel, n, target))
    return out


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[1]
    broken = find_broken(root)
    for rel, n, target in broken:
        print(f"{rel}:{n}: {target}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
