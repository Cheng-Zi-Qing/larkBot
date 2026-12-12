from __future__ import annotations

import io
import subprocess
from typing import Any

import pytest

from bot import consumer


class SilentConsumer:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.stderr = io.StringIO("[event] connecting\n")
        self.stdout = io.StringIO("")
        self.pid = 4242


def test_a_consumer_that_never_gets_ready_is_stopped_before_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", SilentConsumer)
    monkeypatch.setattr(consumer, "READY_POLLS", 2)
    monkeypatch.setattr(consumer, "READY_POLL_SECONDS", 0.01)
    monkeypatch.setattr(consumer, "shutdown_consumer", stopped.append)

    with pytest.raises(RuntimeError, match="ready"):
        consumer.start_event_consumer()

    assert len(stopped) == 1
    assert isinstance(stopped[0], SilentConsumer)


def test_an_interrupt_while_waiting_stops_the_new_consumer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped: list[object] = []

    def interrupted_sleep(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "Popen", SilentConsumer)
    monkeypatch.setattr("bot.consumer.time.sleep", interrupted_sleep)
    monkeypatch.setattr(consumer, "shutdown_consumer", stopped.append)

    with pytest.raises(KeyboardInterrupt):
        consumer.start_event_consumer()

    assert len(stopped) == 1
