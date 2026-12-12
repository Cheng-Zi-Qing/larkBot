from __future__ import annotations

import subprocess
from typing import Any

from jobs.process_start import PsStartTime


class FakePs:
    def __init__(
        self, *, stdout: str = "", returncode: int = 0, error: Exception | None = None
    ) -> None:
        self.calls: list[list[str]] = []
        self._stdout = stdout
        self._returncode = returncode
        self._error = error

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if self._error is not None:
            raise self._error
        return subprocess.CompletedProcess(argv, self._returncode, stdout=self._stdout, stderr="")


def test_start_time_is_the_trimmed_ps_lstart_of_the_group_leader() -> None:
    ps = FakePs(stdout="Thu Dec 11 08:00:00 2026\n")

    assert PsStartTime(run=ps).start_time(4242) == "Thu Dec 11 08:00:00 2026"
    assert ps.calls == [["ps", "-o", "lstart=", "-p", "4242"]]


def test_missing_leader_or_failing_ps_gives_no_start_time() -> None:
    assert PsStartTime(run=FakePs(returncode=1)).start_time(1) is None
    assert PsStartTime(run=FakePs(stdout=" \n")).start_time(1) is None
    assert PsStartTime(run=FakePs(error=FileNotFoundError())).start_time(1) is None
