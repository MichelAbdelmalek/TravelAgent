"""Small wording helpers shared by the server-built texts (A8.10). Pure."""

from __future__ import annotations

import re

_VOWEL_SOUND_NUMBER = re.compile(r"^(?:8|11|18)(?!\d)")


def a_an(word: str) -> str:
    """'a' or 'an' by the first sound: a vowel letter (Egypt -> an, Lebanese -> a, Ukraine -> a, but 'an Uzbek' and 'a
    Uganda' follow the letter rule except the U that sounds 'yoo'), or a number that is read with a vowel (8, 11, 18)."""
    w = (word or "").strip()
    if not w:
        return "a"
    if _VOWEL_SOUND_NUMBER.match(w):
        return "an"
    return "an" if w[:1].lower() in "aeio" else "a"
