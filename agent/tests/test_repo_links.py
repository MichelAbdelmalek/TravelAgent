"""Process documents live in docs/process/; no file may point at the old root-level names."""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_links", REPO / "scripts" / "check_links.py")
assert _spec and _spec.loader
check_links = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_links)

# Temporary allowlist: these two files are SHA-256 pinned in agent/app/data/CHECKSUMS, so Task 2 does not edit
# them. Removed in Task 3 (which updates the references and the checksums together).
PINNED_ALLOWLIST = {"agent/app/data/visa_kb.yaml", "agent/app/data/diet_terms.yaml"}


def test_no_broken_process_references():
    broken = [b for b in check_links.find_broken(REPO) if b[0] not in PINNED_ALLOWLIST]
    assert broken == []


def test_detects_old_path(tmp_path):
    (tmp_path / "docs" / "process").mkdir(parents=True)
    (tmp_path / "docs" / "process" / "PLAN_AMENDMENT_X.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("See PLAN_AMENDMENT_X.md for details.\n", encoding="utf-8")
    assert check_links.find_broken(tmp_path) == [("README.md", 1, "PLAN_AMENDMENT_X.md")]


def test_accepts_new_path_and_sibling_names(tmp_path):
    proc = tmp_path / "docs" / "process"
    proc.mkdir(parents=True)
    (proc / "PLAN_AMENDMENT_X.md").write_text("see PLAN_AMENDMENT_Y.md\n", encoding="utf-8")
    (proc / "PLAN_AMENDMENT_Y.md").write_text("y\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "See docs/process/PLAN_AMENDMENT_X.md and [y](docs/process/PLAN_AMENDMENT_Y.md).\n", encoding="utf-8"
    )
    assert check_links.find_broken(tmp_path) == []


def test_detects_broken_markdown_link(tmp_path):
    (tmp_path / "README.md").write_text("[a](missing.md) [b](https://x.y) [c](#top)\n", encoding="utf-8")
    assert check_links.find_broken(tmp_path) == [("README.md", 1, "missing.md")]
