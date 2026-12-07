"""Pasted official country lists (Annex I / II style) -> ISO2. Short excerpts only."""

from __future__ import annotations

import time

from app.services.list_import import ParsedList, parse_country_list, split_items


def test_line_bullet_numbered_and_semicolon_forms_give_the_same_items() -> None:
    want = ["Egypt", "Lebanon", "Jordan"]
    assert split_items("Egypt\nLebanon\nJordan") == want
    assert split_items("— Egypt\n— Lebanon\n— Jordan") == want
    assert split_items("• Egypt\n- Lebanon\n· Jordan") == want
    assert split_items("1. Egypt\n2. Lebanon\n(3) Jordan") == want
    assert split_items("Egypt; Lebanon; Jordan") == want


def test_common_annex_names_map_with_nothing_unmatched() -> None:
    text = "Egypt\nLebanon\nCôte d'Ivoire\nCabo Verde\nBurma/Myanmar\nNorth Macedonia\nEswatini\nTimor-Leste\nRussian Federation"
    r = parse_country_list(text)
    assert r.unmatched == ()
    assert set(r.iso2) == {"EG", "LB", "CI", "CV", "MM", "MK", "SZ", "TL", "RU"}


def test_special_names_have_aliases() -> None:
    r = parse_country_list("Kosovo\nHong Kong\nMacao\nTaiwan")
    assert set(r.iso2) == {"XK", "HK", "MO", "TW"} and r.unmatched == ()


def test_unmappable_entries_are_listed_verbatim_and_footnote_marks_are_stripped() -> None:
    r = parse_country_list("Palestinian Authority\nRefugees and stateless persons\nKosovo*\nEgypt (1)")
    assert set(r.iso2) == {"XK", "EG"}
    assert r.unmatched == ("Palestinian Authority", "Refugees and stateless persons")


def test_result_is_sorted_unique() -> None:
    r = parse_country_list("Lebanon\nEgypt\nLebanon")
    assert isinstance(r, ParsedList) and r.iso2 == ("EG", "LB")


def test_a_sentence_is_not_a_country_and_large_input_is_fast() -> None:
    long_line = "This regulation shall enter into force on the twentieth day following that of its publication in the Official Journal"
    assert parse_country_list(long_line).unmatched == (long_line,)
    t0 = time.monotonic()
    parse_country_list("x\n" * 30_000)
    assert time.monotonic() - t0 < 1.0


# ---- final review fixes (C1, C2, I1, I2)


def test_a_qualified_name_never_maps_to_a_different_country() -> None:
    for item in ("Congo (Democratic Republic)", "Guinea (Equatorial)", "Sudan (South)", "Samoa (American)", "China (Hong Kong SAR)"):
        got = parse_country_list(item)
        assert got.iso2 == (), item
        assert got.unmatched == (item,)


def test_stray_words_and_numbers_are_not_iso_codes() -> None:
    got = parse_country_list("and\nNo\nto\nit\nper\n250\n004\nFrance")
    assert got.iso2 == ("FR",)
    assert set(got.unmatched) == {"and", "No", "to", "it", "per", "250", "004"}


def test_footnote_marks_are_reported_with_their_country() -> None:
    got = parse_country_list("Albania (1)\nKosovo*\nVanuatu (7)\nFrance")
    assert got.iso2 == ("AL", "FR", "VU", "XK")
    assert {(n, c) for n, c, _m in got.flagged} == {("Albania", "AL"), ("Kosovo", "XK"), ("Vanuatu", "VU")}


def test_oversized_input_is_cut_at_a_line_and_reported() -> None:
    text = "France\n" + "x" * 30 + "\n" * 1 + "France\n" * 4000 + "Nigeria\nZambia"
    got = parse_country_list(text)
    assert got.truncated is True
    assert "NG" not in got.iso2 and "NE" not in got.iso2
    assert parse_country_list("France").truncated is False
