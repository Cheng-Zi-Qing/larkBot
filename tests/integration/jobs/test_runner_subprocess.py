from __future__ import annotations

import os
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from jobs.model import OUTPUT_TAIL_BYTES, RunRecord, RunStatus, RunTrigger
from jobs.runner import SubprocessCommandRunner
from tests.builders import T0, build_job
from tests.fakes.clock import FakeClock

PARENT_ENV = {
    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    "HOME": "/nonexistent-home",
    "LANG": "C",
    "SECRET_TOKEN": "must-not-leak",
}
DAY = 24 * 3600


def build_runner(tmp_path: Path) -> SubprocessCommandRunner:
    return SubprocessCommandRunner(
        log_dir=tmp_path / "logs",
        clock=FakeClock(T0),
        shell_path="/bin/sh",
        parent_env=PARENT_ENV,
    )


def execute(
    tmp_path: Path,
    run_id: str = "run-1",
    started: list[int] | None = None,
    **job_fields: Any,
) -> RunRecord:
    job_fields.setdefault("command", None)
    return build_runner(tmp_path).run(
        build_job(**job_fields),
        run_id=run_id,
        trigger=RunTrigger.MANUAL,
        scheduled_at=T0,
        on_start=(started if started is not None else []).append,
    )


def execute_shell(
    tmp_path: Path, script: str, started: list[int] | None = None, **job_fields: Any
) -> RunRecord:
    return execute(tmp_path, started=started, command=None, **{"shell": script}, **job_fields)


def test_successful_command_is_ok_with_its_output(tmp_path: Path) -> None:
    run = execute(tmp_path, command=("echo", "hello"))

    assert run.status is RunStatus.OK
    assert run.exit_code == 0
    assert run.output_tail == "hello\n"
    assert run.trigger is RunTrigger.MANUAL
    assert run.scheduled_at == T0


def test_run_timestamps_come_from_the_injected_clock(tmp_path: Path) -> None:
    run = execute(tmp_path, command=("true",))

    assert run.started_at == T0
    assert run.finished_at >= T0


def test_nonzero_exit_is_failed_with_the_exit_code(tmp_path: Path) -> None:
    run = execute_shell(tmp_path, "exit 3")

    assert run.status is RunStatus.FAILED
    assert run.exit_code == 3


def test_stderr_is_merged_into_the_output(tmp_path: Path) -> None:
    run = execute_shell(tmp_path, "echo out; echo err 1>&2")

    assert "out" in run.output_tail
    assert "err" in run.output_tail


def test_missing_executable_is_a_crash_with_the_reason(tmp_path: Path) -> None:
    run = execute(tmp_path, command=("definitely-not-a-real-binary-xyz",))

    assert run.status is RunStatus.CRASHED
    assert run.exit_code is None
    assert "definitely-not-a-real-binary-xyz" in run.output_tail


def test_command_over_its_timeout_is_killed_and_marked_timeout(tmp_path: Path) -> None:
    begun = time.monotonic()

    run = execute(tmp_path, command=("sleep", "30"), timeout=timedelta(seconds=1))

    assert run.status is RunStatus.TIMEOUT
    assert time.monotonic() - begun < 15


def test_timeout_kills_the_whole_process_group(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild-survived"
    script = f"(sleep 3; touch {marker}) & wait"

    run = execute_shell(tmp_path, script, timeout=timedelta(seconds=1))
    time.sleep(4)

    assert run.status is RunStatus.TIMEOUT
    assert not marker.exists()


def test_child_gets_only_path_home_lang_plus_job_env(tmp_path: Path) -> None:
    run = execute(tmp_path, command=("env",), env={"JOB_FLAG": "on"})

    lines = run.output_tail.splitlines()
    assert "JOB_FLAG=on" in lines
    assert "HOME=/nonexistent-home" in lines
    assert "LANG=C" in lines
    assert not any(line.startswith("SECRET_TOKEN") for line in lines)


def test_env_file_values_are_loaded_and_job_env_wins(tmp_path: Path) -> None:
    env_file = tmp_path / "job.env"
    env_file.write_text("FROM_FILE=file\nSHARED=file\n", encoding="utf-8")

    run = execute(tmp_path, command=("env",), env_file=str(env_file), env={"SHARED": "job"})

    lines = run.output_tail.splitlines()
    assert "FROM_FILE=file" in lines
    assert "SHARED=job" in lines


def test_tilde_is_expanded_in_cwd_and_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))

    run = execute(tmp_path, command=("pwd",), cwd="~")
    echoed = execute(tmp_path, run_id="run-2", command=("echo", "~/data"))

    assert run.output_tail.strip() == str(tmp_path.resolve())
    assert echoed.output_tail.strip() == f"{tmp_path}/data"


def test_shell_text_runs_through_the_configured_shell(tmp_path: Path) -> None:
    run = execute_shell(tmp_path, "echo abc | tr a-z A-Z")

    assert run.output_tail.strip() == "ABC"


def test_full_output_goes_to_a_log_file_and_only_the_tail_is_kept(tmp_path: Path) -> None:
    run = execute_shell(tmp_path, "head -c 300000 /dev/zero | tr '\\0' 'a'; echo END")

    log = (tmp_path / "logs" / "job-a" / "run-1.log").read_bytes()
    assert len(log) == 300_000 + len("END\n")
    assert len(run.output_tail.encode()) <= OUTPUT_TAIL_BYTES
    assert run.output_tail.endswith("END\n")


def test_log_files_older_than_thirty_days_are_removed_after_a_run(tmp_path: Path) -> None:
    job_logs = tmp_path / "logs" / "job-a"
    job_logs.mkdir(parents=True)
    old = job_logs / "old.log"
    recent = job_logs / "recent.log"
    old.write_text("x")
    recent.write_text("x")
    os.utime(old, (T0.timestamp() - 31 * DAY,) * 2)
    os.utime(recent, (T0.timestamp() - 29 * DAY,) * 2)

    execute(tmp_path, command=("true",))

    assert not old.exists()
    assert recent.exists()


def test_start_callback_reports_the_new_process_group_before_the_run_ends(tmp_path: Path) -> None:
    started: list[int] = []

    execute(tmp_path, started=started, command=("true",))

    assert len(started) == 1
    assert started[0] > 1


def test_missing_env_file_crashes_the_run_without_starting_the_process(tmp_path: Path) -> None:
    started: list[int] = []
    marker = tmp_path / "ran"

    run = execute_shell(
        tmp_path, f"touch {marker}", started=started, env_file=str(tmp_path / "absent.env")
    )

    assert run.status is RunStatus.CRASHED
    assert run.output_tail == f"env_file not found: {tmp_path / 'absent.env'}"
    assert started == []
    assert not marker.exists()


def test_unwritable_log_location_crashes_the_run_without_starting_the_process(
    tmp_path: Path,
) -> None:
    (tmp_path / "logs").write_text("a file where the log directory should be")
    marker = tmp_path / "ran"
    started: list[int] = []

    run = execute_shell(tmp_path, f"touch {marker}", started=started)

    assert run.status is RunStatus.CRASHED
    assert started == []
    assert not marker.exists()


def test_failing_start_callback_kills_the_process_and_crashes_the_run(tmp_path: Path) -> None:
    def refuse(process_group_id: int) -> None:
        raise RuntimeError("database is locked")

    run = build_runner(tmp_path).run(
        build_job(command=("sleep", "30")),
        run_id="run-1",
        trigger=RunTrigger.MANUAL,
        scheduled_at=T0,
        on_start=refuse,
    )

    assert run.status is RunStatus.CRASHED
    assert "database is locked" in run.output_tail
