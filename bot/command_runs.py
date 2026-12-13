from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from local_files.commands import CommandOutcome, CommandRequest
from local_files.redact import redact

KEPT_RESULTS = 10
NO_RESULTS = "还没有执行过命令（或 larkBot 重启过）"


@dataclass(frozen=True)
class CommandResult:
    request: CommandRequest
    outcome: CommandOutcome
    finished_at: datetime


class CommandLog:
    def __init__(self, *, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._results: deque[CommandResult] = deque(maxlen=KEPT_RESULTS)

    def record(self, request: CommandRequest, outcome: CommandOutcome) -> CommandResult:
        result = CommandResult(request, outcome, self._clock())
        with self._lock:
            self._results.appendleft(result)
        return result

    def text(self, *, limit: int) -> str:
        with self._lock:
            results = list(self._results)[:limit]
        return (
            "\n\n".join(
                f"{result.finished_at:%m-%d %H:%M} 在 {result.request.cwd} 执行\n"
                f"$ {redact(result.request.command)}\n{redact(result.outcome.text)}"
                for result in results
            )
            or NO_RESULTS
        )
