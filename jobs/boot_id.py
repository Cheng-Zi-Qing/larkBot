from __future__ import annotations

import subprocess
from collections.abc import Callable

SYSCTL_TIMEOUT_SECONDS = 5

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


class SysctlBootId:
    def __init__(self, *, run: CommandExecutor = subprocess.run) -> None:
        self._run = run

    def current(self) -> str | None:
        try:
            completed = self._run(
                ["sysctl", "-n", "kern.boottime"],
                capture_output=True,
                text=True,
                timeout=SYSCTL_TIMEOUT_SECONDS,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        boot_id = completed.stdout.strip()
        return boot_id if completed.returncode == 0 and boot_id else None
