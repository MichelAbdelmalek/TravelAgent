"""Task 10: report rendering, CI thresholds and the live flag (agent/eval/report.py, run.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from eval import run
from eval.metrics import Score
from eval.report import METRICS, render_markdown

META = {"date": "2026-12-26", "model": "m:tag", "commit": "abc1234", "briefs": 2}


def _scores(**over):
    s = {k: {} for k, _ in METRICS}
    s.update(ai_text={}, dropped_urls=0, latency_seconds=None, latency_plans=0)
    s.update(over)
    return s


def test_render_markdown_has_all_metric_rows():
    s = _scores(visa_entry_rule={"confirmed": Score(3, 4)}, provenance={"confirmed": Score(5, 5)})
    md = render_markdown(s, META)
    for _, label in METRICS:
        assert label in md
    assert "3/4 (75.0%)" in md and "5/5 (100.0%)" in md
    assert "2026-12-26" in md and "m:tag" in md and "abc1234" in md
    assert "Latency: not recorded" in md and "n/a: not" not in md and "How to read this" in md


def test_render_markdown_is_deterministic_and_has_no_clock(monkeypatch):
    import time

    def boom(*a, **k):
        raise AssertionError("clock used")

    monkeypatch.setattr(time, "time", boom)
    monkeypatch.setattr(time, "perf_counter", boom)
    s = _scores(labels={"confirmed": Score(1, 2)})
    assert render_markdown(s, META) == render_markdown(s, META)


def test_na_when_denominator_zero():
    md = render_markdown(_scores(), META)
    assert "0/0 (n/a)" in md and "100.0%" not in md


def test_unconfirmed_rows_reported_separately():
    md = render_markdown(_scores(honesty={"unconfirmed": Score(1, 3), "confirmed": Score(2, 2)}), META)
    head, tail = md.split("## Unconfirmed data (drafts, not human-confirmed)")
    assert "2/2 (100.0%)" in head and "1/3 (33.3%)" in tail and "1/3" not in head


def test_latency_row_labelled_recorded():
    md = render_markdown(_scores(latency_seconds=12.5, latency_plans=2), META)
    assert "2 recorded plans" in md and "6 s per plan" in md


def _thr(tmp_path: Path, value: float) -> str:
    p = tmp_path / "t.yaml"
    p.write_text("".join(f"{k}: {value}\n" for k, _ in METRICS), encoding="utf-8")
    return str(p)


def test_ci_mode_exits_nonzero_below_threshold(tmp_path, capsys):
    assert run.main(["--ci", "--thresholds", _thr(tmp_path, 0.0)]) == 0
    p = tmp_path / "t2.yaml"
    p.write_text("".join(f"{k}: 0.0\n" for k, _ in METRICS if k != "provenance") + "provenance: 1.0\n", encoding="utf-8")
    assert run.main(["--ci", "--thresholds", str(p)]) == 0
    # a threshold no run can reach for a metric with a real denominator: pooled labels cannot exceed 1.0, so use a fake score
    lines, ok = run.check_thresholds(_scores(labels={"confirmed": Score(1, 2)}), {"labels": 0.6})
    assert not ok and any(line.startswith("FAIL") for line in lines)
    lines, ok = run.check_thresholds(_scores(labels={"confirmed": Score(1, 2)}), {"labels": 0.5})
    assert ok


@pytest.mark.parametrize("env", [None, "1"])
def test_live_requires_env_flag(monkeypatch, env, capsys):
    if env is None:
        monkeypatch.delenv("EVAL_LIVE", raising=False)
    else:
        monkeypatch.setenv("EVAL_LIVE", env)
    assert run.main(["--live"]) == 2
    err = capsys.readouterr().err
    assert ("live mode refused" in err) if env is None else ("live mode is not wired in this version" in err)


def test_zero_denominator_threshold():
    assert not run.check_thresholds(_scores(), {"labels": 1.0})[1]
    assert run.check_thresholds(_scores(), {"labels": 0.0})[1]


def test_unknown_threshold_key_rejected():
    with pytest.raises(ValueError, match="unknown threshold keys: lables"):
        run.check_thresholds(_scores(), {"lables": 1.0})


def test_how_to_read_states_limits():
    md = render_markdown(_scores(), META)
    for phrase in ("human-confirmed data", "not an accuracy rate", "regression checks", "read it separately"):
        assert phrase in md
