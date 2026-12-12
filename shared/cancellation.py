from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[threading.Event | None] = ContextVar("cancel_event", default=None)


@contextmanager
def bound(cancel_event: threading.Event | None) -> Iterator[None]:
    token = _current.set(cancel_event)
    try:
        yield
    finally:
        _current.reset(token)


def current() -> threading.Event | None:
    return _current.get()
