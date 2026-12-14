from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from itertools import takewhile

from jobs import cards
from jobs.cards import Card
from jobs.model import Alert, AlertKind, RunRecord, RunStatus, RunTrigger
from jobs.spec import DEFAULT_TIMEZONE, NO_UPDATE, JobSpec

OVERLAP_ALERT_INTERVAL = timedelta(hours=1)
FAILURE_REPORT_LINES = cards.FAILURE_REPORT_LINES
SUCCESS_REPORT_LINES = cards.SUCCESS_REPORT_LINES


def decide_run_alerts(
    run: RunRecord,
    *,
    previous: Sequence[RunRecord],
    job: JobSpec,
    timezone: str = DEFAULT_TIMEZONE,
) -> list[Alert]:
    if run.status is RunStatus.SKIPPED_OVERLAP:
        return _overlap_alerts(run, previous=previous, job=job, timezone=timezone)
    counted = [earlier for earlier in previous if _counts_toward_streak(earlier)]
    if run.is_failure:
        return _failure_alerts(run, counted=counted, job=job, timezone=timezone)
    if run.status is RunStatus.OK:
        return _success_alerts(run, counted=counted, job=job, timezone=timezone)
    return []


def decide_stall_alert(
    job: JobSpec,
    *,
    last_success_at: datetime | None,
    stalled_since_alerted: bool,
    now: datetime,
    timezone: str = DEFAULT_TIMEZONE,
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
        card_json=_serialize(
            cards.stall_card(job=job, last_success_at=last_success_at, timezone=timezone)
        ),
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
        card_json=_serialize(
            cards.digest_card(jobs, runs_24h=runs_24h, now=now, stalled_job_ids=stalled_job_ids)
        ),
    )


def build_startup_notice(
    *,
    version: str,
    started_at: datetime,
    last_stop_at: datetime | None,
    missed: Sequence[RunRecord],
    interrupted: Sequence[str] = (),
    restarts: int = 0,
    timezone: str = DEFAULT_TIMEZONE,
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
        card_json=_serialize(
            cards.startup_card(
                version=version,
                last_stop_at=last_stop_at,
                missed=missed,
                interrupted=interrupted,
                restarts=restarts,
                timezone=timezone,
            )
        ),
    )


def _counts_toward_streak(run: RunRecord) -> bool:
    return run.status is RunStatus.OK or run.is_failure


def _overlap_alerts(
    run: RunRecord, *, previous: Sequence[RunRecord], job: JobSpec, timezone: str
) -> list[Alert]:
    last_overlap = next((r for r in previous if r.status is RunStatus.SKIPPED_OVERLAP), None)
    if last_overlap and run.started_at - last_overlap.started_at < OVERLAP_ALERT_INTERVAL:
        return []
    return [
        _run_alert(
            AlertKind.OVERLAP,
            run,
            text=f"{job.name} 上一次还没跑完，本次触发已跳过（run_id={run.run_id}）",
            card=cards.overlap_card(job=job, run=run, timezone=timezone),
        )
    ]


def _failure_alerts(
    run: RunRecord, *, counted: Sequence[RunRecord], job: JobSpec, timezone: str
) -> list[Alert]:
    streak = len(list(takewhile(lambda earlier: earlier.is_failure, counted))) + 1
    if not job.notify.on_failure:
        return []
    card = cards.failure_card(job=job, run=run, streak=streak, timezone=timezone)
    if streak == 1:
        return [_run_alert(AlertKind.FAILURE, run, text=_failure_text(run, job), card=card)]
    if (streak - 1) % job.notify.repeat_every == 0:
        text = f"{_failure_text(run, job)}\n已连续失败 {streak} 次"
        return [_run_alert(AlertKind.REPEAT_FAILURE, run, text=text, card=card)]
    return []


def _success_alerts(
    run: RunRecord, *, counted: Sequence[RunRecord], job: JobSpec, timezone: str
) -> list[Alert]:
    alerts: list[Alert] = []
    failures = list(takewhile(lambda earlier: earlier.is_failure, counted))
    if failures and job.notify.on_recovery:
        downtime = run.finished_at - failures[-1].started_at
        alerts.append(
            _run_alert(
                AlertKind.RECOVERY,
                run,
                text=f"已恢复：{job.name} 中断了 {cards.describe_downtime(downtime)}",
                card=cards.recovery_card(job=job, run=run, downtime=downtime, timezone=timezone),
            )
        )
    if job.is_agent and _result_is_news(run, counted=counted, job=job):
        alerts.append(
            _run_alert(
                AlertKind.AGENT_RESULT,
                run,
                text=f"{job.name}\n{run.output_tail.strip()}",
                card=cards.agent_result_card(job=job, run=run, timezone=timezone),
            )
        )
    if job.notify.on_success:
        alerts.append(
            _run_alert(
                AlertKind.SUCCESS_REPORT,
                run,
                text=_success_text(run, job),
                card=cards.success_card(job=job, run=run, timezone=timezone),
            )
        )
    return alerts


def _result_is_news(run: RunRecord, *, counted: Sequence[RunRecord], job: JobSpec) -> bool:
    if run.trigger is RunTrigger.MANUAL:
        return True
    result = run.output_tail.strip()
    if _is_quiet(result) or job.notify.on_result == "never":
        return False
    if job.notify.on_result == "always":
        return True
    last_said = next(
        (
            earlier.output_tail.strip()
            for earlier in counted
            if earlier.status is RunStatus.OK and not _is_quiet(earlier.output_tail.strip())
        ),
        None,
    )
    return last_said != result


def _is_quiet(result: str) -> bool:
    return not result or result == NO_UPDATE


def _run_alert(kind: AlertKind, run: RunRecord, *, text: str, card: Card) -> Alert:
    return Alert(
        kind=kind,
        job_id=run.job_id,
        text=text,
        idempotency_key=f"job:{run.run_id}:{kind.value}",
        card_json=_serialize(card),
    )


def _serialize(card: Card) -> str:
    return json.dumps(card, ensure_ascii=False)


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
