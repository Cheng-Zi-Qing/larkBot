from __future__ import annotations

import os
import signal
import time
from collections.abc import Sequence

POLL_SECONDS = 0.05
KILL_WAIT_SECONDS = 1.0


class PosixProcessGroups:
    def __init__(self, *, grace_seconds: float) -> None:
        self._grace_seconds = grace_seconds

    def terminate(self, process_group_ids: Sequence[int]) -> None:
        live = [group_id for group_id in process_group_ids if _signal(group_id, signal.SIGTERM)]
        deadline = time.monotonic() + self._grace_seconds
        while live and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)
            live = [group_id for group_id in live if _exists(group_id)]
        for group_id in live:
            _signal(group_id, signal.SIGKILL)
        deadline = time.monotonic() + KILL_WAIT_SECONDS
        while any(_exists(group_id) for group_id in live) and time.monotonic() < deadline:
            time.sleep(POLL_SECONDS)


def _signal(group_id: int, signal_number: signal.Signals) -> bool:
    try:
        os.killpg(group_id, signal_number)
    except ProcessLookupError:
        return False
    return True


def _exists(group_id: int) -> bool:
    try:
        os.killpg(group_id, 0)
    except ProcessLookupError:
        return False
    return True
