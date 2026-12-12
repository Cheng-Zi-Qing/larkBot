from __future__ import annotations

import os
import select
import signal
import threading
import time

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
    except (ProcessLookupError, PermissionError):
        return False
    return True


def test_a_running_group_is_terminated() -> None:
    group_id = spawn_in_new_group(SLEEP, ["60"])

    PosixProcessGroups(grace_seconds=2).terminate([group_id])

    assert group_exists(group_id) is False


def wait_until_unreaped_zombie(group_id: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.killpg(group_id, 0)
        except PermissionError:
            return
        time.sleep(0.01)
    raise AssertionError("child never became an unreaped zombie")


def spawn_ignoring_sigterm() -> tuple[int, int]:
    read_end, write_end = os.pipe()
    command = "trap '' TERM; echo ready; exec sleep 60"
    pid = os.posix_spawn(
        SH,
        [SH, "-c", command],
        dict(os.environ),
        setsid=True,
        file_actions=[(os.POSIX_SPAWN_DUP2, write_end, 1), (os.POSIX_SPAWN_CLOSE, read_end)],
    )
    os.close(write_end)
    return pid, read_end


def wait_until_ready(read_end: int) -> None:
    readable, _, _ = select.select([read_end], [], [], 10)
    assert readable, "child never reported ready"
    assert os.read(read_end, 16) == b"ready\n"
    os.close(read_end)


def test_a_group_that_ignores_sigterm_is_killed_with_sigkill() -> None:
    pid, read_end = spawn_ignoring_sigterm()
    wait_until_ready(read_end)

    PosixProcessGroups(grace_seconds=0.2).terminate([pid])

    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status)
    assert os.WTERMSIG(status) == signal.SIGKILL


def test_a_group_whose_members_are_unreaped_zombies_does_not_stall_terminate() -> None:
    pid = os.posix_spawn(SH, [SH, "-c", "exit 0"], dict(os.environ), setsid=True)
    wait_until_unreaped_zombie(pid)
    begun = time.monotonic()

    PosixProcessGroups(grace_seconds=5).terminate([pid])

    assert time.monotonic() - begun < 2
    os.waitpid(pid, 0)


def test_groups_that_no_longer_exist_are_ignored() -> None:
    PosixProcessGroups(grace_seconds=0.5).terminate([2_000_000_000])


def test_several_groups_are_terminated_together() -> None:
    groups = [spawn_in_new_group(SLEEP, ["60"]) for _ in range(3)]

    PosixProcessGroups(grace_seconds=2).terminate(groups)

    assert [group_exists(group_id) for group_id in groups] == [False, False, False]
