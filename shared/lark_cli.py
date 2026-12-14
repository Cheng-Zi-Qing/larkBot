from __future__ import annotations

from collections.abc import Mapping

ZERO_WIDTH_SPACE = "\u200b"
CLI_INDIRECTION_PREFIXES = ("@", "-")
FILE_REFERENCE = "@"
STDIN_REFERENCE = "-"


def literal_value(text: str) -> str:
    if text.startswith(CLI_INDIRECTION_PREFIXES):
        return f"{ZERO_WIDTH_SPACE}{text}"
    return text


def cli_literal_inputs(tool_input: Mapping[str, object]) -> dict[str, object]:
    return {key: _cli_literal(value) for key, value in tool_input.items()}


def _cli_literal(value: object) -> object:
    if isinstance(value, str) and (value.startswith(FILE_REFERENCE) or value == STDIN_REFERENCE):
        return f"{ZERO_WIDTH_SPACE}{value}"
    return value
