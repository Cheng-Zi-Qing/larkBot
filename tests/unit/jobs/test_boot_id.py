from __future__ import annotations

import subprocess
from typing import Any

from jobs.boot_id import SysctlBootId


def fake_sysctl(*, stdout: str = "", returncode: int = 0, error: Exception | None = None) -> Any:
    def run(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        if error is not None:
            raise error
        return subprocess.CompletedProcess(argv, returncode, stdout=stdout, stderr="")

    return run


def test_boot_id_is_the_trimmed_kern_boottime_output() -> None:
    boot = SysctlBootId(run=fake_sysctl(stdout="{ sec = 1765400000, usec = 5 } Thu Dec 11\n"))

    assert boot.current() == "{ sec = 1765400000, usec = 5 } Thu Dec 11"


def test_failed_or_missing_sysctl_gives_no_boot_id() -> None:
    assert SysctlBootId(run=fake_sysctl(returncode=1)).current() is None
    assert SysctlBootId(run=fake_sysctl(error=FileNotFoundError())).current() is None
    assert SysctlBootId(run=fake_sysctl(stdout="  \n")).current() is None
