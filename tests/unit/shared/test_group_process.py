from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from shared import cancellation, group_process

SPAWN_SLEEPING_CHILD = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, flush=True)
time.sleep(60)
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        finished, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return True
    return finished == 0


def wait_until_gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


def test_a_finished_command_returns_its_output() -> None:
    completed = group_process.run(
        [sys.executable, "-c", "print('ok')"], timeout_seconds=10, cancel_event=None
    )

    assert completed.returncode == 0
    assert completed.stdout.strip() == "ok"


def test_a_failing_command_keeps_its_exit_code_and_stderr() -> None:
    completed = group_process.run(
        [sys.executable, "-c", "import sys; sys.stderr.write('bad'); sys.exit(3)"],
        timeout_seconds=10,
    )

    assert completed.returncode == 3
    assert completed.stderr == "bad"


def child_pid_from(path: Path) -> int:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        text = path.read_text() if path.exists() else ""
        if text.strip():
            return int(text.strip())
        time.sleep(0.05)
    raise AssertionError("child never started")


def spawn_script(tmp_path: Path) -> tuple[list[str], Path]:
    pid_file = tmp_path / "child.pid"
    script = SPAWN_SLEEPING_CHILD.replace(
        "print(child.pid, flush=True)", f"open({str(pid_file)!r}, 'w').write(str(child.pid))"
    )
    return [sys.executable, "-c", script], pid_file


def test_cancelling_kills_the_command_and_its_children(tmp_path: Path) -> None:
    argv, pid_file = spawn_script(tmp_path)
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()

    with pytest.raises(group_process.RunCancelledError):
        group_process.run(argv, timeout_seconds=30, cancel_event=cancel)

    assert wait_until_gone(child_pid_from(pid_file))


def test_a_timeout_kills_the_command_and_its_children(tmp_path: Path) -> None:
    argv, pid_file = spawn_script(tmp_path)

    with pytest.raises(subprocess.TimeoutExpired):
        group_process.run(argv, timeout_seconds=0.5)

    assert wait_until_gone(child_pid_from(pid_file))


def test_a_command_that_ignores_sigterm_is_killed(tmp_path: Path) -> None:
    ignores_term = (
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    )
    sent: list[int] = []

    def record(group_id: int, signal_number: int) -> None:
        sent.append(signal_number)
        os.killpg(group_id, signal_number)

    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        group_process.run(
            [sys.executable, "-c", ignores_term], timeout_seconds=0.3, signal_group=record
        )

    assert sent == [signal.SIGTERM, signal.SIGKILL]
    assert time.monotonic() - started < group_process.GRACE_SECONDS + 3


def test_the_bound_cancel_event_is_visible_only_inside_the_block() -> None:
    event = threading.Event()

    with cancellation.bound(event):
        assert cancellation.current() is event
    assert cancellation.current() is None


def test_a_finished_command_is_not_held_up_by_a_child_keeping_its_output_open(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "child.pid"
    leaves_child = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "print('done', flush=True)\n"
    )
    started = time.monotonic()

    completed = group_process.run([sys.executable, "-c", leaves_child], timeout_seconds=30)

    assert completed.returncode == 0
    assert completed.stdout.strip() == "done"
    assert time.monotonic() - started < 10
    assert wait_until_gone(child_pid_from(pid_file))


def test_an_unexpected_error_while_waiting_stops_the_command(tmp_path: Path) -> None:
    argv, pid_file = spawn_script(tmp_path)
    calls = {"count": 0}

    def failing_clock() -> float:
        calls["count"] += 1
        if calls["count"] > 3:
            raise RuntimeError("clock broke")
        return 0.0

    with pytest.raises(RuntimeError, match="clock broke"):
        group_process.run(argv, timeout_seconds=30, monotonic=failing_clock)

    assert wait_until_gone(child_pid_from(pid_file))
