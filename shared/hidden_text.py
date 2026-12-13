from __future__ import annotations

import unicodedata

HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs"})
INVISIBLE_CATEGORIES = HIDDEN_CATEGORIES | {"Cn", "Zl", "Zp"}
INVISIBLE_LETTERS = frozenset({"ᅟ", "ᅠ", "ㅤ", "ﾠ"})
VISIBLE_CONTROLS = frozenset({"\n", "\t"})


def has_hidden_characters(text: str) -> bool:
    return any(
        unicodedata.category(char) in HIDDEN_CATEGORIES and char not in VISIBLE_CONTROLS
        for char in text
    )


def has_invisible_characters(text: str) -> bool:
    return any(
        (unicodedata.category(char) in INVISIBLE_CATEGORIES or char in INVISIBLE_LETTERS)
        and char not in VISIBLE_CONTROLS
        for char in text
    )
