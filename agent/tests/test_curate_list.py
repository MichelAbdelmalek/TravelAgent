"""make curate-list: a pasted official country list -> a DRAFT requirements row. Nothing is written to disk."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import curate_list  # noqa: E402

EURLEX = "https://eur-lex.europa.eu/eli/reg/2018/1806/oj"
ANNEX = "ANNEX I\n— Egypt\n— Lebanon\n— Kosovo*\n— Palestinian Authority\n— Jordan"


def _run(extra: list[str], text: str, capsys: pytest.CaptureFixture[str], url: str = EURLEX) -> tuple[int, str]:
    argv = ["--url", url, "--destination", "SCHENGEN", "--requirement", "VISA_REQUIRED", "--label", "Annex I", *extra]
    code = curate_list.main(argv, stdin=text)
    return code, capsys.readouterr().out


def _row(out: str) -> dict:  # type: ignore[type-arg]
    return yaml.safe_load("\n".join(x for x in out.splitlines() if not x.startswith("#")))[0]


def test_prints_a_draft_row_with_the_mapped_nationalities(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run([], ANNEX, capsys)
    assert code == 0, out
    row = _row(out)
    assert row["nationalities"] == ["EG", "JO", "LB", "XK"]
    assert row["destination_group"] == "SCHENGEN" and row["requirement"] == "VISA_REQUIRED"
    assert row["checked_by"] == "agent_curation" and row["confidence"] == "LOW"
    assert row["last_checked"] is not None
    assert "checked_by: person" not in out


def test_quote_is_verbatim_from_the_normalized_paste_and_rows_pass_kb_rules(capsys) -> None:  # type: ignore[no-untyped-def]
    from app.services.paste_extract import normalize_paste
    from app.services.visa_kb import _entry, kb_rule_problems, person_confirmed

    _, out = _run([], ANNEX, capsys)
    row = _row(out)
    assert row["quote"] in normalize_paste(ANNEX) and len(row["quote"]) <= 240
    entry = _entry("visa_requirements.yaml", "requirements", row, set())
    assert kb_rule_problems([entry])[0] == [] and not person_confirmed(entry)


def test_unmatched_names_are_printed_as_comments(capsys) -> None:  # type: ignore[no-untyped-def]
    _, out = _run([], ANNEX, capsys)
    assert "# UNMATCHED: Palestinian Authority" in out


def test_destination_iso2_row_uses_destination_key(capsys) -> None:  # type: ignore[no-untyped-def]
    code = curate_list.main(["--url", "https://www.gov.uk/x", "--destination", "GB", "--requirement", "VISA_REQUIRED",
                             "--label", "Visa national list"], stdin="Egypt\nLebanon")
    row = _row(capsys.readouterr().out)
    assert code == 0 and row["destination"] == "GB" and "destination_group" not in row


def test_max_stay_and_note_options(capsys) -> None:  # type: ignore[no-untyped-def]
    _, out = _run(["--max-stay-days", "90", "--note", "Only for biometric passports"], "Egypt", capsys)
    row = _row(out)
    assert row["max_stay"]["days"] == 90 and "biometric" in row["note"]


def test_non_official_url_exits_2(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run([], ANNEX, capsys, url="https://example.com/annex")
    assert code == 2 and "official" in out.lower()


def test_empty_list_exits_2(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run([], "   \n  ", capsys)
    assert code == 2 and "no country" in out.lower()


def test_writes_no_file(tmp_path, monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.chdir(tmp_path)
    _run([], ANNEX, capsys)
    assert os.listdir(tmp_path) == []


# ---- final review fixes (I1, I2, I4)


def test_footnoted_names_are_printed_and_named_in_the_note(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run([], "Albania (1)\nFrance\nKosovo*", capsys)
    assert code == 0
    assert "# FOOTNOTE: Albania -> AL" in out
    assert "AL" in _row(out)["note"] and "footnote" in _row(out)["note"].lower()


def test_oversized_paste_is_rejected_not_cut(capsys) -> None:  # type: ignore[no-untyped-def]
    code, out = _run([], "France\n" * 4000 + "Nigeria", capsys)
    assert code == 2 and "REJECTED" in out and "20,000" in out


def test_destination_must_be_schengen_or_a_real_iso2(capsys) -> None:  # type: ignore[no-untyped-def]
    for bad in ("zz", "Schengen Area", "FRA"):
        code = curate_list.main(["--url", EURLEX, "--destination", bad, "--requirement", "VISA_REQUIRED", "--label", "x"], stdin="France")
        assert code == 2, bad
        assert "REJECTED" in capsys.readouterr().out


def test_source_host_must_match_the_destination(capsys) -> None:  # type: ignore[no-untyped-def]
    for dest, url in (("SCHENGEN", "https://www.gov.uk/x"), ("SCHENGEN", "https://travel.state.gov/x"), ("JP", "https://www.gov.uk/x")):
        code = curate_list.main(["--url", url, "--destination", dest, "--requirement", "VISA_REQUIRED", "--label", "x"], stdin="France")
        assert code == 2, (dest, url)
        capsys.readouterr()
    code = curate_list.main(["--url", "https://www.gov.uk/x", "--destination", "GB", "--requirement", "VISA_REQUIRED", "--label", "x"], stdin="Egypt")
    assert code == 0
