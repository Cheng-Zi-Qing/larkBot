from __future__ import annotations

import time
from pathlib import Path

from jobs.model import AlertKind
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

    runtime = start(settings, notifier=notifier, clock=SystemClock(), version="1", parent_env={})
    runtime.shutdown()

    assert AlertKind.CONFIG_INVALID in [alert.kind for alert in notifier.sent]


def test_project_version_comes_from_pyproject() -> None:
    assert read_project_version().count(".") == 2
