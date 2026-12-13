from __future__ import annotations

import unicodedata

HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs"})
VISIBLE_CONTROLS = frozenset({"\n", "\t"})


def has_hidden_characters(text: str) -> bool:
    return any(
        unicodedata.category(char) in HIDDEN_CATEGORIES and char not in VISIBLE_CONTROLS
        for char in text
    )
