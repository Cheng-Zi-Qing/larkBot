from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence

POLL_SECONDS = 0.1
GRACE_SECONDS = 2.0

type Popen = Callable[..., subprocess.Popen[str]]
type SignalGroup = Callable[[int, int], None]


class RunCancelledError(Exception):
    pass


def run(
    argv: Sequence[str],
    *,
    timeout_seconds: float,
    cancel_event: threading.Event | None = None,
    popen: Popen = subprocess.Popen,
    signal_group: SignalGroup = os.killpg,
    monotonic: Callable[[], float] = time.monotonic,
) -> subprocess.CompletedProcess[str]:
    process = popen(
        list(argv),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    deadline = monotonic() + timeout_seconds
    try:
        return _wait(
            process,
            list(argv),
            deadline=deadline,
            timeout_seconds=timeout_seconds,
            cancel_event=cancel_event,
            signal_group=signal_group,
            monotonic=monotonic,
        )
    except BaseException:
        if process.poll() is None:
            _stop_group(process, signal_group)
        raise


def _wait(
    process: subprocess.Popen[str],
    argv: list[str],
    *,
    deadline: float,
    timeout_seconds: float,
    cancel_event: threading.Event | None,
    signal_group: SignalGroup,
    monotonic: Callable[[], float],
) -> subprocess.CompletedProcess[str]:
    while True:
        try:
            stdout, stderr = process.communicate(timeout=POLL_SECONDS)
        except subprocess.TimeoutExpired:
            if process.poll() is not None:
                leader_code = process.returncode
                stdout, stderr = _stop_group(process, signal_group)
                return subprocess.CompletedProcess(argv, leader_code, stdout, stderr)
            if cancel_event is not None and cancel_event.is_set():
                _stop_group(process, signal_group)
                raise RunCancelledError(" ".join(argv[:2])) from None
            if monotonic() >= deadline:
                _stop_group(process, signal_group)
                raise subprocess.TimeoutExpired(argv, timeout_seconds) from None
            continue
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def _stop_group(process: subprocess.Popen[str], signal_group: SignalGroup) -> tuple[str, str]:
    _signal(process.pid, signal.SIGTERM, signal_group)
    try:
        return process.communicate(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        _signal(process.pid, signal.SIGKILL, signal_group)
        return process.communicate(timeout=GRACE_SECONDS)


def _signal(group_id: int, signal_number: int, signal_group: SignalGroup) -> None:
    try:
        signal_group(group_id, signal_number)
    except (ProcessLookupError, PermissionError):
        return
