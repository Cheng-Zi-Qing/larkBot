from __future__ import annotations

ZERO_WIDTH_SPACE = "\u200b"
CLI_INDIRECTION_PREFIXES = ("@", "-")


def literal_value(text: str) -> str:
    if text.startswith(CLI_INDIRECTION_PREFIXES):
        return f"{ZERO_WIDTH_SPACE}{text}"
    return text
