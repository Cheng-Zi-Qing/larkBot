from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jobs.history import SqliteRunHistory
from jobs.model import Alert, AlertKind, RunRecord, RunStatus, RunTrigger
from jobs.process_start import PsStartTime
from jobs.settings import JobsSettings
from jobs.wiring import SystemClock, read_project_version, start
from shared.result import Ok
from tests.fakes.notifier import RecordingNotifier

JOBS_YAML = """\
timezone: UTC
jobs:
  - id: say-hello
    name: Say hello
    type: command
    schedule: "0 3 1 1 *"
    command: ["echo", "hello from job"]
    notify: {on_success: true}
"""


def build_settings(tmp_path: Path) -> JobsSettings:
    (tmp_path / "jobs.yaml").write_text(JOBS_YAML, encoding="utf-8")
    return JobsSettings(
        owner_open_id="ou_owner",
        jobs_file=tmp_path / "jobs.yaml",
        db_path=tmp_path / "jobs.db",
        log_dir=tmp_path / "logs",
        max_workers=2,
    )


def wait_until(condition: object, *, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if callable(condition) and condition():
            return True
        time.sleep(0.05)
    return False


def test_started_runtime_announces_itself_and_runs_manual_jobs_for_real(tmp_path: Path) -> None:
    notifier = RecordingNotifier()
    runtime = start(
        build_settings(tmp_path),
        notifier=notifier,
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="9.9.9",
        parent_env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    try:
        startup = [alert for alert in notifier.sent if alert.kind is AlertKind.STARTUP]
        assert len(startup) == 1
        assert "9.9.9" in startup[0].text
        notifier.sent.clear()

        reply = runtime.service.run_now("say-hello")
        assert isinstance(reply, Ok)
        assert wait_until(lambda: len(notifier.sent) >= 1)
    finally:
        runtime.shutdown()

    report = notifier.sent[0]
    assert report.kind is AlertKind.SUCCESS_REPORT
    assert "hello from job" in report.text
    assert (tmp_path / "jobs.db").exists()
    assert len(list((tmp_path / "logs" / "say-hello").glob("*.log"))) == 1


def test_shutdown_stops_the_scheduler_thread(tmp_path: Path) -> None:
    runtime = start(
        build_settings(tmp_path),
        notifier=RecordingNotifier(),
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={"PATH": "/usr/bin:/bin"},
    )

    runtime.shutdown()

    assert runtime.thread.is_alive() is False


def test_jobs_run_from_a_missing_jobs_file_is_an_empty_scheduler(tmp_path: Path) -> None:
    settings = JobsSettings(
        owner_open_id="ou_owner",
        jobs_file=tmp_path / "absent.yaml",
        db_path=tmp_path / "jobs.db",
        log_dir=tmp_path / "logs",
        max_workers=1,
    )
    runtime = start(
        settings,
        notifier=RecordingNotifier(),
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={},
    )

    try:
        assert "没有配置任何任务" in runtime.service.list_text()
    finally:
        runtime.shutdown()


def test_invalid_jobs_file_at_startup_is_reported_to_the_owner(tmp_path: Path) -> None:
    settings = build_settings(tmp_path)
    settings.jobs_file.write_text("jobs:\n  - id: Bad Id\n", encoding="utf-8")
    notifier = RecordingNotifier()

    runtime = start(
        settings,
        notifier=notifier,
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={},
    )
    runtime.shutdown()

    assert AlertKind.CONFIG_INVALID in [alert.kind for alert in notifier.sent]


def test_project_version_comes_from_pyproject() -> None:
    assert read_project_version().count(".") == 2


SLEEPER_YAML = """\
timezone: UTC
jobs:
  - id: sleeper
    name: Sleeper
    type: command
    schedule: "0 3 1 1 *"
    shell: "sleep 60"
    timeout: 5m
"""


def test_shutdown_kills_running_jobs_and_returns_promptly(tmp_path: Path) -> None:
    settings = build_settings(tmp_path)
    settings.jobs_file.write_text(SLEEPER_YAML, encoding="utf-8")
    runtime = start(
        settings,
        notifier=RecordingNotifier(),
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={"PATH": "/usr/bin:/bin"},
    )
    assert isinstance(runtime.service.run_now("sleeper"), Ok)
    observer = SqliteRunHistory(settings.db_path)
    assert wait_until(lambda: len(observer.running_runs()) == 1)
    begun = time.monotonic()

    runtime.shutdown()

    assert time.monotonic() - begun < 8
    [run] = observer.recent("sleeper", limit=5)
    assert run.status is RunStatus.INTERRUPTED
    assert run.output_tail.startswith("larkBot 退出时中断")
    assert observer.running_runs() == []


def test_start_kills_orphans_left_by_a_previous_process_and_reports_them(tmp_path: Path) -> None:
    settings = build_settings(tmp_path)
    orphan = os.posix_spawn("/bin/sleep", ["sleep", "60"], dict(os.environ), setsid=True)
    threading.Thread(target=os.waitpid, args=(orphan, 0), daemon=True).start()
    now = datetime.now(UTC)
    SqliteRunHistory(settings.db_path).save_running(
        RunRecord(
            run_id="orphan-run",
            job_id="say-hello",
            trigger=RunTrigger.SCHEDULE,
            status=RunStatus.RUNNING,
            scheduled_at=now,
            started_at=now,
            finished_at=now,
            exit_code=None,
            output_tail="",
        ),
        process_group_id=orphan,
        boot_id="boot-1",
        leader_started=PsStartTime().start_time(orphan),
    )
    notifier = RecordingNotifier()

    runtime = start(
        settings,
        notifier=notifier,
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={},
    )
    runtime.shutdown()

    assert wait_until(lambda: _group_gone(orphan), seconds=5)
    [run] = SqliteRunHistory(settings.db_path).recent("say-hello", limit=5)
    assert run.status is RunStatus.INTERRUPTED
    assert run.output_tail.startswith("larkBot 重启时中断")
    startup = next(alert for alert in notifier.sent if alert.kind is AlertKind.STARTUP)
    assert "say-hello (orphan-run)" in startup.text


def _group_gone(group_id: int) -> bool:
    try:
        os.killpg(group_id, 0)
    except ProcessLookupError:
        return True
    return False


TWO_SLEEPERS_YAML = """\
timezone: UTC
jobs:
  - id: first
    name: First
    type: command
    schedule: "0 3 1 1 *"
    shell: "sleep 60"
    timeout: 5m
  - id: second
    name: Second
    type: command
    schedule: "0 3 1 1 *"
    shell: "sleep 61"
    timeout: 5m
"""


def test_shutdown_with_a_queued_job_never_starts_it(tmp_path: Path) -> None:
    settings = replace(build_settings(tmp_path), max_workers=1)
    settings.jobs_file.write_text(TWO_SLEEPERS_YAML, encoding="utf-8")
    runtime = start(
        settings,
        notifier=RecordingNotifier(),
        clock=SystemClock(),
        boot_id=lambda: "boot-1",
        process_start=PsStartTime().start_time,
        version="1",
        parent_env={"PATH": "/usr/bin:/bin"},
    )
    assert isinstance(runtime.service.run_now("first"), Ok)
    assert isinstance(runtime.service.run_now("second"), Ok)
    observer = SqliteRunHistory(settings.db_path)
    assert wait_until(lambda: len(observer.running_runs()) == 1)
    begun = time.monotonic()

    runtime.shutdown()

    assert time.monotonic() - begun < 8
    assert observer.recent("second", limit=5) == []
    assert [run.status for run in observer.recent("first", limit=5)] == [RunStatus.INTERRUPTED]


CATCH_UP_YAML = """\
timezone: UTC
jobs:
  - id: catcher
    name: Catcher
    type: command
    schedule: "* * * * *"
    shell: "sleep 60"
    timeout: 5m
"""


class InterruptingNotifier:
    def __init__(self, observer: SqliteRunHistory) -> None:
        self._observer = observer

    def send(self, alert: Alert) -> Ok[None]:
        assert wait_until(lambda: len(self._observer.running_runs()) == 1, seconds=5)
        raise KeyboardInterrupt


def test_an_interrupt_during_startup_stops_the_jobs_it_already_started(tmp_path: Path) -> None:
    settings = build_settings(tmp_path)
    settings.jobs_file.write_text(CATCH_UP_YAML, encoding="utf-8")
    observer = SqliteRunHistory(settings.db_path)
    earlier = datetime.now(UTC) - timedelta(minutes=5)
    observer.save(
        RunRecord(
            run_id="earlier",
            job_id="catcher",
            trigger=RunTrigger.SCHEDULE,
            status=RunStatus.OK,
            scheduled_at=earlier,
            started_at=earlier,
            finished_at=earlier,
            exit_code=0,
            output_tail="",
        )
    )
    begun = time.monotonic()

    with pytest.raises(KeyboardInterrupt):
        start(
            settings,
            notifier=InterruptingNotifier(observer),
            clock=SystemClock(),
            boot_id=lambda: "boot-1",
            process_start=PsStartTime().start_time,
            version="1",
            parent_env={"PATH": "/usr/bin:/bin"},
        )

    assert wait_until(lambda: observer.running_runs() == [], seconds=8)
    assert time.monotonic() - begun < 8
