from __future__ import annotations

import subprocess
from collections.abc import Callable

PS_TIMEOUT_SECONDS = 5

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


class PsStartTime:
    def __init__(self, *, run: CommandExecutor = subprocess.run) -> None:
        self._run = run

    def start_time(self, process_id: int) -> str | None:
        try:
            completed = self._run(
                ["ps", "-o", "lstart=", "-p", str(process_id)],
                capture_output=True,
                text=True,
                timeout=PS_TIMEOUT_SECONDS,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        started = completed.stdout.strip()
        return started if completed.returncode == 0 and started else None
