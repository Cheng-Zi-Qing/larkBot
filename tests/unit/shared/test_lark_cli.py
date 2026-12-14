from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from shared.lark_cli import ZERO_WIDTH_SPACE, cli_literal_inputs, literal_value


@given(st.text())
def test_a_literal_value_never_starts_like_a_file_or_stdin_reference(text: str) -> None:
    value = literal_value(text)

    assert not value.startswith(("@", "-"))
    assert value.removeprefix(ZERO_WIDTH_SPACE) == text or value == text


@given(st.text().filter(lambda text: not text.startswith(("@", "-"))))
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert literal_value(text) == text


def test_inputs_that_lark_cli_would_read_as_a_file_or_stdin_are_made_literal() -> None:
    tool_input = {
        "text": "@.env",
        "content": "-",
        "markdown": "- 第一点",
        "chat_id": "oc_1",
        "count": 3,
        "items": ["@x"],
    }

    assert cli_literal_inputs(tool_input) == {
        "text": f"{ZERO_WIDTH_SPACE}@.env",
        "content": f"{ZERO_WIDTH_SPACE}-",
        "markdown": "- 第一点",
        "chat_id": "oc_1",
        "count": 3,
        "items": ["@x"],
    }
    assert tool_input["text"] == "@.env"


@given(st.dictionaries(st.text(), st.text()))
def test_no_literal_input_starts_a_file_or_stdin_reference(tool_input: dict[str, str]) -> None:
    for value in cli_literal_inputs(tool_input).values():
        assert isinstance(value, str)
        assert not value.startswith("@")
        assert value != "-"
