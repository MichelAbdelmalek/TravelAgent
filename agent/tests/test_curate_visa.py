"""make curate-visa: pasted official page text -> a draft centre row on stdout. Nothing is written to disk."""

from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import curate_visa  # noqa: E402

CASES = [
    ("EG", "NL", "https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-egypt",
     "To apply for a Schengen visa in Egypt go to the VFS Global application centre in Cairo.", "VFS_GLOBAL"),
    ("LB", "NL", "https://www.netherlandsworldwide.nl/visa-the-netherlands/schengen-visa/apply-lebanon",
     "Residents of Lebanon, Iraq and Syria apply for a Schengen visa at the VFS Global centre in Beirut.", "VFS_GLOBAL"),
    ("LB", "DE", "https://beirut.diplo.de/lb-ar/service/visa-einreise/2088956-2088956",
     "يقدم المقيمون في لبنان طلبات التأشيرة لدى مركز VFS Global في بيروت.", "VFS_GLOBAL"),
    ("LB", "FR", "https://lb.diplomatie.gouv.fr/fr/demander-un-visa",
     "Les résidents du Liban déposent leur demande au centre TLScontact de Beyrouth.", "TLSCONTACT"),
]


def _run(res: str, dst: str, url: str, text: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = curate_visa.main(["--url", url, "--residence", res, "--destination", dst], stdin=text)
    return code, capsys.readouterr().out


@pytest.mark.parametrize(("res", "dst", "url", "text", "channel"), CASES)
def test_replay_gives_draft_row_with_committed_channel(res, dst, url, text, channel, capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run(res, dst, url, text, capsys)
    assert code == 0, out
    body = "\n".join(line for line in out.splitlines() if not line.startswith("#"))
    row = yaml.safe_load(body)[0]
    assert row["id"] == f"centre.{res.lower()}.{dst.lower()}"
    assert row["channel"] == channel
    assert row["last_checked"] == dt.date.today()
    assert row["checked_by"] == "agent_curation" and row["quote"] in out  # never reads as person-confirmed
    assert row["confidence"] == "LOW"
    assert "checked_by: person" not in out


def test_non_official_url_exits_2(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run("EG", "NL", "https://example.com/x", CASES[0][3], capsys)
    assert code == 2 and "official" in out.lower()


def test_prints_note_that_requirement_rows_are_read_by_a_person(capsys) -> None:  # type: ignore[no-untyped-def]
    _, out = _run(*CASES[0][:4], capsys)
    assert "requirement rows" in out.lower()


def test_rule_failure_is_printed(capsys) -> None:  # type: ignore[no-untyped-def]
    text = "Residents of Egypt apply at the VFS Global centre in Cairo, see www.vfsglobal.com/egypt for details."
    code, out = _run("EG", "NL", CASES[0][2], text, capsys)
    assert code == 2 and "URL or domain" in out


def test_writes_no_file(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    _run(*CASES[0][:4], capsys)
    assert os.listdir(tmp_path) == []


def test_reads_a_file_argument(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    f = tmp_path / "page.txt"
    f.write_text(CASES[0][3], encoding="utf-8")
    code = curate_visa.main(["--url", CASES[0][2], "--residence", "EG", "--destination", "NL", "--file", str(f)])
    assert code == 0 and "VFS_GLOBAL" in capsys.readouterr().out


def test_printed_row_is_not_person_confirmed_when_loaded(capsys) -> None:  # type: ignore[no-untyped-def]
    from app.services.visa_kb import _entry, person_confirmed

    _, out = _run(*CASES[0][:4], capsys)
    row = yaml.safe_load("\n".join(x for x in out.splitlines() if not x.startswith("#")))[0]
    assert not person_confirmed(_entry("visa_centres.yaml", "centres", row, set()))
