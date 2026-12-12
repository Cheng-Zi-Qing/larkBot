from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from jobs.process_groups import PosixProcessGroups

SLEEP = "/bin/sleep"
SH = "/bin/sh"


def spawn_in_new_group(program: str, arguments: list[str]) -> int:
    pid = os.posix_spawn(program, [program, *arguments], dict(os.environ), setsid=True)
    threading.Thread(target=os.waitpid, args=(pid, 0), daemon=True).start()
    return pid


def group_exists(group_id: int) -> bool:
    try:
        os.killpg(group_id, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_running_group_is_terminated() -> None:
    group_id = spawn_in_new_group(SLEEP, ["60"])

    PosixProcessGroups(grace_seconds=2).terminate([group_id])

    assert group_exists(group_id) is False


def test_a_group_that_ignores_sigterm_is_killed_after_the_grace_period(tmp_path: Path) -> None:
    ready = tmp_path / "ready"
    group_id = spawn_in_new_group(SH, ["-c", f"trap '' TERM; touch {ready}; sleep 60"])
    deadline = time.monotonic() + 10
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    begun = time.monotonic()

    PosixProcessGroups(grace_seconds=0.5).terminate([group_id])

    assert group_exists(group_id) is False
    assert time.monotonic() - begun >= 0.5


def test_groups_that_no_longer_exist_are_ignored() -> None:
    PosixProcessGroups(grace_seconds=0.5).terminate([2_000_000_000])


def test_several_groups_are_terminated_together() -> None:
    groups = [spawn_in_new_group(SLEEP, ["60"]) for _ in range(3)]

    PosixProcessGroups(grace_seconds=2).terminate(groups)

    assert [group_exists(group_id) for group_id in groups] == [False, False, False]
