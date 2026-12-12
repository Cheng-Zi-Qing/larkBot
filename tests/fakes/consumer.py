from __future__ import annotations

from collections.abc import Iterator


def lines_then_sigterm(*lines: str) -> Iterator[str]:
    yield from lines
    raise KeyboardInterrupt
