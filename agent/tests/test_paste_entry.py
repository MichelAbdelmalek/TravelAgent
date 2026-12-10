"""Task 1 (visa paste, entry rule): reading the entry rule for one nationality from pasted official text."""

from __future__ import annotations

from app.models.sections import Requirement
from app.services.paste_entry import PasteMissing, read_entry
from app.services.paste_extract import normalize_paste


def test_visa_required_sentence_is_found() -> None:
    text = "Short stays. Lebanese citizens require a visa before travelling. Apply at the embassy."
    r = read_entry(text, "LB")
    assert r.found and r.entry_type is Requirement.VISA_REQUIRED and r.missing == ()
    assert r.quote is not None and r.quote in normalize_paste(text)


def test_visa_free_with_days_is_found() -> None:
    r = read_entry("Lebanese nationals are visa-free for up to 90 days.", "LB")
    assert r.found and r.entry_type is Requirement.VISA_FREE and r.max_stay_days == 90


def test_html_is_stripped_before_reading() -> None:
    r = read_entry("<div><p>Lebanese citizens <b>require</b> a visa before travelling.</p></div>", "lb")
    assert r.found and r.entry_type is Requirement.VISA_REQUIRED


def test_nationality_not_named() -> None:
    r = read_entry("Egyptian citizens need a visa for a short stay of up to 90 days.", "LB")
    assert not r.found and r.missing == (PasteMissing.NATIONALITY_NOT_NAMED,)
    assert r.entry_type is None and r.quote is None


def test_named_but_no_rule() -> None:
    r = read_entry("Lebanese citizens are welcome to read our travel blog about Beirut.", "LB")
    assert not r.found and r.missing == (PasteMissing.RULE_NOT_CLEAR,)


def test_two_different_rules_are_ambiguous() -> None:
    r = read_entry("Lebanese citizens need a visa. Lebanese citizens do not need a visa.", "LB")
    assert not r.found and r.missing == (PasteMissing.CONFLICTING_SENTENCES,)


def test_diplomatic_passport_sentence_is_not_the_rule() -> None:
    r = read_entry("Holders of Lebanese diplomatic and service passports do not need a visa for a short stay.", "LB")
    assert not r.found and r.entry_type is None


def test_quote_is_capped_and_verbatim() -> None:
    long_tail = " and also " + "very " * 120 + "long"
    text = "Lebanese citizens require a visa before travelling" + long_tail + "."
    r = read_entry(text, "LB")
    assert r.found and r.quote is not None and len(r.quote) <= 300 and r.quote in normalize_paste(text)


def test_a_sentence_about_another_nationality_is_not_the_rule():
    # Final review I1: the keyword sits in a sentence about Jordan, the Lebanese sentence has no rule keyword
    text = "Nationals of Jordan do not need a visa for stays of up to 90 days. Lebanese nationals should contact the embassy for information."
    r = read_entry(text, "LB")
    assert r.found is False and r.missing


def test_a_negated_sentence_is_not_read_as_visa_free():
    r = read_entry("It is not true that Lebanese citizens do not need a visa.", "LB")
    assert r.found is False


def test_other_spellings_of_cote_d_ivoire_name_the_nationality():
    for name in ("Côte d'Ivoire", "Côte d’Ivoire", "Cote d'Ivoire", "Cote d’Ivoire", "Ivory Coast", "Ivorian"):
        r = read_entry(f"Citizens of {name} need a visa to enter France.", "CI")
        assert r.found and r.entry_type.value == "VISA_REQUIRED", name


def test_a_plain_ascii_name_still_does_not_name_another_country():
    r = read_entry("Citizens of Cote d'Ivoire need a visa to enter France.", "BR")
    assert not r.found
