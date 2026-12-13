from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from jobs.model import RunRecord, RunStatus, RunTrigger
from jobs.schedule import CronSchedule
from jobs.spec import JobSpec, NotifySpec

T0 = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)

BASE_JOB = JobSpec(
    id="job-a",
    name="Job A",
    type="command",
    schedule=CronSchedule("0 * * * *"),
    command=("echo", "hi"),
)

BASE_AGENT_JOB = JobSpec(
    id="job-a",
    name="Agent A",
    type="agent",
    schedule=CronSchedule("30 8 * * *"),
    prompt="汇总今天的日程",
)

BASE_RUN = RunRecord(
    run_id="run-1",
    job_id="job-a",
    trigger=RunTrigger.SCHEDULE,
    status=RunStatus.OK,
    scheduled_at=T0,
    started_at=T0,
    finished_at=T0 + timedelta(seconds=5),
    exit_code=0,
    output_tail="done",
)


def build_job(**overrides: Any) -> JobSpec:
    return replace_job(BASE_JOB, **overrides)


def build_agent_job(**overrides: Any) -> JobSpec:
    return replace_job(BASE_AGENT_JOB, **overrides)


def build_shell_job(script: str, **overrides: Any) -> JobSpec:
    return build_job(**overrides).model_copy(update={"command": None, "shell": script})


def replace_job(job: JobSpec, **overrides: Any) -> JobSpec:
    notify_overrides = overrides.pop("notify", None)
    updated = job.model_copy(update=overrides)
    if notify_overrides is None:
        return updated
    notify = (
        notify_overrides
        if isinstance(notify_overrides, NotifySpec)
        else updated.notify.model_copy(update=notify_overrides)
    )
    return updated.model_copy(update={"notify": notify})


def build_run(**overrides: Any) -> RunRecord:
    return replace(BASE_RUN, **overrides)


def build_run_at(
    started_at: datetime, *, run_id: str, status: RunStatus, **overrides: Any
) -> RunRecord:
    return build_run(
        run_id=run_id,
        status=status,
        scheduled_at=started_at,
        started_at=started_at,
        finished_at=started_at + timedelta(seconds=5),
        exit_code=0 if status is RunStatus.OK else 1,
        **overrides,
    )
