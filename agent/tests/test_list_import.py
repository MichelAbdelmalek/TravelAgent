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
