from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from shared.lark_cli import ZERO_WIDTH_SPACE, literal_value


@given(st.text())
def test_a_literal_value_never_starts_like_a_file_or_stdin_reference(text: str) -> None:
    value = literal_value(text)

    assert not value.startswith(("@", "-"))
    assert value.removeprefix(ZERO_WIDTH_SPACE) == text or value == text


@given(st.text().filter(lambda text: not text.startswith(("@", "-"))))
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert literal_value(text) == text
