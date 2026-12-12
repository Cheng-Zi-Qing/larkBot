from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import takewhile

from jobs.model import Alert, AlertKind, RunRecord, RunStatus
from jobs.spec import JobSpec

OVERLAP_ALERT_INTERVAL = timedelta(hours=1)
FAILURE_REPORT_LINES = 30
SUCCESS_REPORT_LINES = 15


def decide_run_alerts(
    run: RunRecord, *, previous: Sequence[RunRecord], job: JobSpec
) -> list[Alert]:
    if run.status is RunStatus.SKIPPED_OVERLAP:
        return _overlap_alerts(run, previous=previous, job=job)
    counted = [earlier for earlier in previous if _counts_toward_streak(earlier)]
    if run.is_failure:
        return _failure_alerts(run, counted=counted, job=job)
    if run.status is RunStatus.OK:
        return _success_alerts(run, counted=counted, job=job)
    return []


def decide_stall_alert(
    job: JobSpec,
    *,
    last_success_at: datetime | None,
    stalled_since_alerted: bool,
    now: datetime,
) -> Alert | None:
    if job.expect_success_within is None or not job.enabled or last_success_at is None:
        return None
    if stalled_since_alerted or now - last_success_at <= job.expect_success_within:
        return None
    return Alert(
        kind=AlertKind.STALLED,
        job_id=job.id,
        text=(
            f"疑似停摆：{job.name} 已超过 {job.expect_success_within} 没有成功运行，"
            f"上次成功 {last_success_at.isoformat()}"
        ),
        idempotency_key=f"stall:{job.id}:{last_success_at.isoformat()}",
    )


def build_digest(
    jobs: Sequence[JobSpec],
    *,
    runs_24h: Sequence[RunRecord],
    now: datetime,
    stalled_job_ids: frozenset[str] = frozenset(),
) -> Alert:
    lines = [f"日报 {now.date().isoformat()}"]
    lines += [_digest_line(job, runs_24h, stalled_job_ids) for job in jobs]
    if not jobs:
        lines.append("没有配置任何任务")
    return Alert(
        kind=AlertKind.DIGEST,
        job_id=None,
        text="\n".join(lines),
        idempotency_key=f"digest:{now.date().isoformat()}",
    )


def build_startup_notice(
    *,
    version: str,
    started_at: datetime,
    last_stop_at: datetime | None,
    missed: Sequence[RunRecord],
    interrupted: Sequence[str] = (),
    restarts: int = 0,
) -> Alert:
    last_stop = f"上次退出 {last_stop_at.isoformat()}" if last_stop_at else "首次启动"
    lines = [f"larkBot 已启动，版本 {version}，{last_stop}"]
    if missed:
        lines.append("停机期间错过的任务：")
        lines += [f"- {run.job_id} 计划于 {run.scheduled_at.isoformat()}" for run in missed]
    if interrupted:
        lines.append("退出或重启时中断的任务：")
        lines += [f"- {entry}" for entry in interrupted]
    if restarts:
        lines.append(f"期间重启 {restarts} 次")
    return Alert(
        kind=AlertKind.STARTUP,
        job_id=None,
        text="\n".join(lines),
        idempotency_key=f"startup:{started_at.isoformat()}",
    )


def _counts_toward_streak(run: RunRecord) -> bool:
    return run.status is RunStatus.OK or run.is_failure


def _overlap_alerts(run: RunRecord, *, previous: Sequence[RunRecord], job: JobSpec) -> list[Alert]:
    last_overlap = next((r for r in previous if r.status is RunStatus.SKIPPED_OVERLAP), None)
    if last_overlap and run.started_at - last_overlap.started_at < OVERLAP_ALERT_INTERVAL:
        return []
    return [
        _run_alert(
            AlertKind.OVERLAP,
            run,
            f"{job.name} 上一次还没跑完，本次触发已跳过（run_id={run.run_id}）",
        )
    ]


def _failure_alerts(run: RunRecord, *, counted: Sequence[RunRecord], job: JobSpec) -> list[Alert]:
    streak = len(list(takewhile(lambda earlier: earlier.is_failure, counted))) + 1
    if not job.notify.on_failure:
        return []
    if streak == 1:
        return [_run_alert(AlertKind.FAILURE, run, _failure_text(run, job))]
    if (streak - 1) % job.notify.repeat_every == 0:
        text = f"{_failure_text(run, job)}\n已连续失败 {streak} 次"
        return [_run_alert(AlertKind.REPEAT_FAILURE, run, text)]
    return []


def _success_alerts(run: RunRecord, *, counted: Sequence[RunRecord], job: JobSpec) -> list[Alert]:
    alerts: list[Alert] = []
    failures = list(takewhile(lambda earlier: earlier.is_failure, counted))
    if failures and job.notify.on_recovery:
        downtime = run.finished_at - failures[-1].started_at
        alerts.append(_run_alert(AlertKind.RECOVERY, run, f"已恢复：{job.name} 中断了 {downtime}"))
    if job.notify.on_success:
        alerts.append(_run_alert(AlertKind.SUCCESS_REPORT, run, _success_text(run, job)))
    return alerts


def _run_alert(kind: AlertKind, run: RunRecord, text: str) -> Alert:
    return Alert(
        kind=kind,
        job_id=run.job_id,
        text=text,
        idempotency_key=f"job:{run.run_id}:{kind.value}",
    )


def _failure_text(run: RunRecord, job: JobSpec) -> str:
    return (
        f"任务失败：{job.name}\n"
        f"状态 {run.status.value}，退出码 {run.exit_code}，耗时 {run.duration_seconds:.1f} 秒\n"
        f"run_id={run.run_id}\n"
        f"{_last_lines(run.output_tail, FAILURE_REPORT_LINES)}"
    )


def _success_text(run: RunRecord, job: JobSpec) -> str:
    return (
        f"运行报告：{job.name}\n"
        f"耗时 {run.duration_seconds:.1f} 秒\n"
        f"{_last_lines(run.output_tail, SUCCESS_REPORT_LINES)}"
    )


def _last_lines(output: str, count: int) -> str:
    return "\n".join(output.splitlines()[-count:])


def _digest_line(job: JobSpec, runs: Sequence[RunRecord], stalled_job_ids: frozenset[str]) -> str:
    if not job.enabled:
        return f"- {job.name}: 已暂停"
    own = [run for run in runs if run.job_id == job.id]
    succeeded = sum(1 for run in own if run.status is RunStatus.OK)
    failed = sum(1 for run in own if run.is_failure)
    stalled = "，疑似停摆" if job.id in stalled_job_ids else ""
    return f"- {job.name}: 成功 {succeeded} 次，失败 {failed} 次{stalled}"
