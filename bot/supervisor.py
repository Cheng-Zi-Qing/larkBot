from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from shared.restart_policy import RestartHistory, next_restart

logger = logging.getLogger(__name__)


class Consumer(Protocol):
    def poll(self) -> int | None: ...


def _system_monotonic() -> float:
    return time.monotonic()


def _system_sleep(seconds: float) -> None:
    time.sleep(seconds)


@dataclass
class ConsumerSupervisor[C: Consumer]:
    start: Callable[[], C]
    stop: Callable[[C], None]
    consume: Callable[[C], None]
    alert: Callable[[int], None]
    monotonic: Callable[[], float] = _system_monotonic
    sleep: Callable[[float], None] = _system_sleep
    current: C | None = None
    history: RestartHistory = field(default_factory=RestartHistory)

    def run(self) -> None:
        self._launch()
        while True:
            started = self.monotonic()
            if self.current is not None:
                self._consume_until_exit(self.current)
            exited = self.monotonic()
            decision = next_restart(self.history, exited_at=exited, ran_seconds=exited - started)
            self.history = decision.history
            logger.warning(
                "bot.consumer_restarting delay_seconds=%.0f recent_exits=%d",
                decision.delay_seconds,
                decision.recent_exits,
            )
            if decision.alert:
                self.alert(decision.recent_exits)
            self.sleep(decision.delay_seconds)
            self._restart()

    def _launch(self) -> None:
        self.current = self.start()

    def _consume_until_exit(self, process: C) -> None:
        self.consume(process)
        logger.warning("bot.consumer_exited code=%s", process.poll())
        self.stop(process)
        self.current = None

    def _restart(self) -> None:
        try:
            self._launch()
        except Exception:
            logger.exception("bot.consumer_restart_failed")
