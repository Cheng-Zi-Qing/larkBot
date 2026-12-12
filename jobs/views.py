from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from jobs.model import RunRecord
from jobs.schedule import next_fire
from jobs.spec import JobsFile, JobSpec

TIME_FORMAT = "%m-%d %H:%M"
NO_JOBS_TEXT = "没有配置任何任务"


def format_local(moment: datetime, timezone: str) -> str:
    return moment.astimezone(ZoneInfo(timezone)).strftime(TIME_FORMAT)


def render_job_list(
    jobs_file: JobsFile,
    *,
    last_runs: dict[str, RunRecord],
    running_job_ids: frozenset[str],
    now: datetime,
) -> str:
    if not jobs_file.jobs:
        return NO_JOBS_TEXT
    return "\n".join(
        _job_line(
            job,
            timezone=jobs_file.timezone,
            last_run=last_runs.get(job.id),
            running_job_ids=running_job_ids,
            now=now,
        )
        for job in jobs_file.jobs
    )


def render_job_detail(job: JobSpec, *, runs: Sequence[RunRecord], timezone: str) -> str:
    lines = [
        f"{job.id}：{job.name}",
        f"状态：{'启用' if job.enabled else '已暂停'}，超时 {job.timeout}",
        "最近运行：",
    ]
    lines += [_run_line(run, timezone) for run in runs] or ["（还没有运行记录）"]
    return "\n".join(lines)


def render_run_output(run: RunRecord, *, timezone: str, max_lines: int) -> str:
    header = (
        f"{run.job_id} {format_local(run.started_at, timezone)} "
        f"{run.status.value} 退出码 {run.exit_code} run_id={run.run_id}"
    )
    return "\n".join([header, *run.output_tail.splitlines()[-max_lines:]])


def _job_line(
    job: JobSpec,
    *,
    timezone: str,
    last_run: RunRecord | None,
    running_job_ids: frozenset[str],
    now: datetime,
) -> str:
    state = "运行中" if job.id in running_job_ids else "启用" if job.enabled else "已暂停"
    upcoming = (
        f"下次 {format_local(next_fire(job.schedule, after=now, timezone=timezone), timezone)}"
        if job.enabled
        else "下次 -"
    )
    last = (
        f"上次 {last_run.status.value} {format_local(last_run.started_at, timezone)}"
        if last_run
        else "上次 -"
    )
    return f"{job.id}（{job.name}）[{state}] {upcoming}，{last}"


def _run_line(run: RunRecord, timezone: str) -> str:
    return (
        f"- {format_local(run.started_at, timezone)} {run.status.value} "
        f"退出码 {run.exit_code} {run.duration_seconds:.1f}s run_id={run.run_id}"
    )
