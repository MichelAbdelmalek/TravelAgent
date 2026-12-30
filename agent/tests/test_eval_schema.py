"""Eval brief schema and loader (portfolio readiness, Task 5)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from eval.schema import CONFIRMED_ROWS, load_briefs, load_thresholds

EXAMPLE = Path(__file__).resolve().parents[2] / "contracts" / "examples" / "plan-request.json"


def _brief(bid: str, basis: str = "unconfirmed", rows: list[str] | None = None, request: dict | None = None) -> dict:
    return {
        "id": bid,
        "title": f"Brief {bid}",
        "request": request if request is not None else json.loads(EXAMPLE.read_text()),
        "expected": {
            "basis": basis,
            "per_traveler": {"t1": {"requirement": "VISA_REQUIRED", "apply_by": "2027-04-01", "documents": []}},
        },
        "confirmed_rows": rows or [],
        "notes": "",
    }


def _write(d: Path, name: str, data: dict) -> None:
    (d / name).write_text(yaml.safe_dump(data, sort_keys=False))


def test_load_briefs_sorted_and_valid(tmp_path: Path) -> None:
    _write(tmp_path, "b.yaml", _brief("b2"))
    _write(tmp_path, "a.yaml", _brief("a1"))
    assert [b.id for b in load_briefs(tmp_path)] == ["a1", "b2"]


def test_load_briefs_rejects_duplicate_ids(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", _brief("same"))
    _write(tmp_path, "b.yaml", _brief("same"))
    with pytest.raises(ValueError, match="duplicate"):
        load_briefs(tmp_path)


def test_request_validates_as_planrequest(tmp_path: Path) -> None:
    bad = copy.deepcopy(json.loads(EXAMPLE.read_text()))
    bad["destination"]["country"] = "XX"
    _write(tmp_path, "a.yaml", _brief("a1", request=bad))
    with pytest.raises(ValueError):
        load_briefs(tmp_path)


def test_unconfirmed_brief_may_not_claim_confirmed_basis_for_unconfirmed_row(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", _brief("a1", basis="confirmed", rows=["req.lb.gb"]))
    with pytest.raises(ValueError, match="req.lb.gb"):
        load_briefs(tmp_path)


def test_confirmed_basis_with_confirmed_rows_loads(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", _brief("a1", basis="confirmed", rows=["req.lb.schengen", "centre.lb.fr"]))
    assert load_briefs(tmp_path)[0].expected.basis == "confirmed"


def test_unconfirmed_basis_allows_any_rows(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", _brief("a1", rows=["req.lb.gb"]))
    assert len(load_briefs(tmp_path)) == 1


def test_confirmed_rows_constant() -> None:
    assert CONFIRMED_ROWS == {
        "req.lb.schengen", "req.eg.schengen", "req.us.schengen",
        "centre.eg.nl", "centre.lb.nl", "centre.lb.de", "centre.lb.fr",
    }  # fmt: skip


def test_thresholds_file_is_valid() -> None:
    t = load_thresholds(Path(__file__).resolve().parents[1] / "eval" / "thresholds.yaml")
    assert set(t) == {"visa_entry_rule", "visa_deadline", "visa_documents", "labels", "provenance", "honesty", "budget"}
    assert t["provenance"] == 1.0
    assert all(0.0 <= v <= 1.0 for v in t.values())


def test_thresholds_reject_out_of_range(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("provenance: 1.5\n")
    with pytest.raises(ValueError):
        load_thresholds(p)
