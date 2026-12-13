from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from jobs.model import RunRecord, RunStatus, RunTrigger
from jobs.spec import JobSpec
from shared.result import Err, Ok
from tests.builders import build_agent_job, build_job
from tests.unit.jobs.test_service import HOUR, Harness, build_harness


@dataclass
class RecordingWatcher:
    seen: list[tuple[str, str, str]] = field(default_factory=list)
    broken: bool = False

    def first_failure(self, job: JobSpec, run: RunRecord, *, timezone: str) -> None:
        if self.broken:
            raise RuntimeError("diagnosis queue is gone")
        self.seen.append((job.id, run.run_id, timezone))


def run_with(
    harness: Harness, status: RunStatus, *, trigger: RunTrigger = RunTrigger.SCHEDULE
) -> None:
    harness.runner.queue(status)
    harness.service.run_job("job-a", trigger=trigger, scheduled_at=harness.clock.now())
    harness.clock.advance(HOUR)


def test_only_the_first_failure_of_a_streak_is_watched() -> None:
    watcher = RecordingWatcher()
    harness = build_harness(timezone="Asia/Shanghai", failure_watcher=watcher)

    for status in (RunStatus.FAILED, RunStatus.TIMEOUT, RunStatus.OK, RunStatus.CRASHED):
        run_with(harness, status)

    assert watcher.seen == [
        ("job-a", "run-1", "Asia/Shanghai"),
        ("job-a", "run-4", "Asia/Shanghai"),
    ]


def test_agent_jobs_and_muted_failures_are_not_watched() -> None:
    watcher = RecordingWatcher()
    agent = build_harness(build_agent_job(id="job-a"), failure_watcher=watcher)
    muted = build_harness(build_job(notify={"on_failure": False}), failure_watcher=watcher)

    run_with(agent, RunStatus.FAILED)
    run_with(muted, RunStatus.FAILED)

    assert watcher.seen == []


def test_a_manual_run_of_a_muted_job_is_watched() -> None:
    watcher = RecordingWatcher()
    harness = build_harness(build_job(notify={"on_failure": False}), failure_watcher=watcher)

    run_with(harness, RunStatus.FAILED, trigger=RunTrigger.MANUAL)

    assert [run_id for _, run_id, _ in watcher.seen] == ["run-1"]


def test_a_broken_watcher_does_not_lose_the_run() -> None:
    harness = build_harness(failure_watcher=RecordingWatcher(broken=True))

    run_with(harness, RunStatus.FAILED)

    assert [run.run_id for run in harness.history.runs] == ["run-1"]
    assert len(harness.notifier.sent) == 1


@pytest.mark.parametrize(
    ("statuses", "failed"),
    [
        ((), False),
        ((RunStatus.OK,), False),
        ((RunStatus.FAILED,), True),
        ((RunStatus.FAILED, RunStatus.OK), False),
        ((RunStatus.OK, RunStatus.TIMEOUT), True),
    ],
)
def test_last_run_failed_looks_at_the_latest_real_run(
    statuses: tuple[RunStatus, ...], failed: bool
) -> None:
    harness = build_harness()
    for status in statuses:
        run_with(harness, status)

    assert harness.service.last_run_failed("job-a") is failed


def test_a_run_record_is_found_by_its_id() -> None:
    harness = build_harness()
    run_with(harness, RunStatus.FAILED)

    found = harness.service.run_record("job-a", "run-1")
    missing = harness.service.run_record("job-a", "run-9")

    assert isinstance(found, Ok)
    assert found.value.status is RunStatus.FAILED
    assert isinstance(missing, Err)
    assert missing.code == "jobs.no_such_run"
    assert harness.service.timezone() == "UTC"
