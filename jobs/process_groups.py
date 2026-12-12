from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable, Sequence

POLL_SECONDS = 0.05
KILL_WAIT_SECONDS = 1.0


class PosixProcessGroups:
    def __init__(
        self,
        *,
        grace_seconds: float,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        killpg: Callable[[int, int], None] = os.killpg,
    ) -> None:
        self._grace_seconds = grace_seconds
        self._monotonic = monotonic
        self._sleep = sleep
        self._killpg = killpg

    def terminate(self, process_group_ids: Sequence[int]) -> None:
        live = [
            group_id for group_id in process_group_ids if self._signal(group_id, signal.SIGTERM)
        ]
        live = self._wait_while_alive(live, self._grace_seconds)
        for group_id in live:
            self._signal(group_id, signal.SIGKILL)
        self._wait_while_alive(live, KILL_WAIT_SECONDS)

    def _wait_while_alive(self, group_ids: list[int], seconds: float) -> list[int]:
        deadline = self._monotonic() + seconds
        live = [group_id for group_id in group_ids if self._exists(group_id)]
        while live and self._monotonic() < deadline:
            self._sleep(POLL_SECONDS)
            live = [group_id for group_id in live if self._exists(group_id)]
        return live

    def _signal(self, group_id: int, signal_number: signal.Signals) -> bool:
        try:
            self._killpg(group_id, signal_number)
        except (ProcessLookupError, PermissionError):
            return False
        return True

    def _exists(self, group_id: int) -> bool:
        try:
            self._killpg(group_id, 0)
        except (ProcessLookupError, PermissionError):
            return False
        return True
