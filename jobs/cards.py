from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from jobs.model import RunRecord, RunStatus
from jobs.spec import NO_UPDATE, JobSpec

type Card = dict[str, Any]
type Template = Literal["blue", "green", "red", "orange", "grey", "turquoise"]

TIME_FORMAT = "%m-%d %H:%M"
FAILURE_REPORT_LINES = 30
SUCCESS_REPORT_LINES = 15
OUTPUT_CHARS_IN_CARD = 3000
AGENT_RESULT_CHARS = 8000
QUIET_RESULT = "这次没有值得汇报的新内容。"
TRUNCATED_NOTE = "\n\n（结果太长，只显示前一部分）"
FENCE = "```"
SPLIT_FENCE = "`\u200b`\u200b`"
NO_JOBS_TEXT = "没有配置任何任务"
LESS_THAN_A_MINUTE = "不到 1 分钟"
SECONDS_PER_MINUTE = 60
MINUTES_PER_HOUR = 60
MINUTES_PER_DAY = 24 * 60
MARKDOWN_ESCAPES = {
    char: f"&#{ord(char)};" for char in ("&", "<", ">", "*", "_", "~", "`", "[", "]", "#", "\\")
}

STATUS_LABELS: dict[RunStatus, str] = {
    RunStatus.OK: "成功",
    RunStatus.FAILED: "失败",
    RunStatus.TIMEOUT: "超时",
    RunStatus.CRASHED: "崩溃",
    RunStatus.SKIPPED_OVERLAP: "跳过（上次未完）",
    RunStatus.MISSED: "错过",
    RunStatus.RUNNING: "运行中",
    RunStatus.INTERRUPTED: "中断",
}


def format_local(moment: datetime, timezone: str) -> str:
    return moment.astimezone(ZoneInfo(timezone)).strftime(TIME_FORMAT)


def status_label(status: RunStatus) -> str:
    return STATUS_LABELS[status]


def failure_card(*, job: JobSpec, run: RunRecord, streak: int, timezone: str) -> Card:
    subtitle = f"已连续失败 {streak} 次" if streak > 1 else None
    return build_card(
        title=f"任务失败：{job.name}",
        template="red",
        subtitle=subtitle,
        elements=[
            markdown_element(_run_facts(run, timezone)),
            markdown_element(output_block(run.output_tail, FAILURE_REPORT_LINES)),
        ],
    )


def success_card(*, job: JobSpec, run: RunRecord, timezone: str) -> Card:
    return build_card(
        title=f"运行报告：{job.name}",
        template="green",
        elements=[
            markdown_element(_run_facts(run, timezone)),
            markdown_element(output_block(run.output_tail, SUCCESS_REPORT_LINES)),
        ],
    )


def agent_result_card(*, job: JobSpec, run: RunRecord, timezone: str) -> Card:
    result = run.output_tail.strip()
    if not result or result == NO_UPDATE:
        result = QUIET_RESULT
    if len(result) > AGENT_RESULT_CHARS:
        result = result[:AGENT_RESULT_CHARS] + TRUNCATED_NOTE
    return build_card(
        title=job.name,
        template="blue",
        elements=[
            markdown_element(result),
            hr_element(),
            markdown_element(
                f"<font color='grey'>定时任务 · {format_local(run.started_at, timezone)} · "
                f"耗时 {run.duration_seconds:.0f} 秒</font>"
            ),
        ],
    )


def describe_downtime(downtime: timedelta) -> str:
    minutes_total = int(downtime.total_seconds()) // SECONDS_PER_MINUTE
    if minutes_total < 1:
        return LESS_THAN_A_MINUTE
    days, minutes_left = divmod(minutes_total, MINUTES_PER_DAY)
    hours, minutes = divmod(minutes_left, MINUTES_PER_HOUR)
    parts = [(days, "天"), (hours, "小时"), (minutes, "分钟")]
    return " ".join(f"{count} {unit}" for count, unit in parts if count)


def recovery_card(*, job: JobSpec, run: RunRecord, downtime: timedelta, timezone: str) -> Card:
    return build_card(
        title=f"已恢复：{job.name}",
        template="green",
        elements=[
            markdown_element(
                f"**中断时长** {describe_downtime(downtime)}\n"
                f"**恢复于** {format_local(run.finished_at, timezone)}"
            )
        ],
    )


def overlap_card(*, job: JobSpec, run: RunRecord, timezone: str) -> Card:
    return build_card(
        title=f"已跳过：{job.name}",
        template="orange",
        elements=[
            markdown_element(
                f"上一次还没跑完，{format_local(run.scheduled_at, timezone)} 这次触发已跳过\n"
                f"**run_id** `{run.run_id}`"
            )
        ],
    )


def stall_card(*, job: JobSpec, last_success_at: datetime, timezone: str) -> Card:
    return build_card(
        title=f"疑似停摆：{job.name}",
        template="orange",
        elements=[
            markdown_element(
                f"**{escape_markdown(job.name)}** 已超过 {job.expect_success_within} 没有成功运行\n"
                f"**上次成功** {format_local(last_success_at, timezone)}"
            )
        ],
    )


def digest_card(
    jobs: Sequence[JobSpec],
    *,
    runs_24h: Sequence[RunRecord],
    now: datetime,
    stalled_job_ids: frozenset[str],
) -> Card:
    lines = [_digest_line(job, runs_24h, stalled_job_ids) for job in jobs] or [NO_JOBS_TEXT]
    return build_card(
        title=f"日报 {now.date().isoformat()}",
        template="orange" if _has_trouble(jobs, runs_24h, stalled_job_ids) else "green",
        elements=[
            markdown_element(_digest_summary(jobs, runs_24h)),
            hr_element(),
            markdown_element("\n".join(lines)),
        ],
    )


def startup_card(
    *,
    version: str,
    last_stop_at: datetime | None,
    missed: Sequence[RunRecord],
    interrupted: Sequence[str],
    restarts: int,
    timezone: str,
) -> Card:
    last_stop = format_local(last_stop_at, timezone) if last_stop_at else "首次启动"
    sections = [f"**版本** {escape_markdown(version)}\n**上次退出** {last_stop}"]
    if missed:
        sections.append(
            "**停机期间错过的任务**\n"
            + "\n".join(
                f"- {escape_markdown(run.job_id)} 计划于 {format_local(run.scheduled_at, timezone)}"
                for run in missed
            )
        )
    if interrupted:
        sections.append(
            "**退出或重启时中断的任务**\n"
            + "\n".join(f"- {escape_markdown(entry)}" for entry in interrupted)
        )
    if restarts:
        sections.append(f"期间重启 {restarts} 次")
    return build_card(
        title="larkBot 已启动",
        template="orange" if missed or interrupted else "turquoise",
        elements=[markdown_element(section) for section in sections],
    )


def config_invalid_card(*, message: str, kept_previous: bool) -> Card:
    consequence = "继续使用上一份有效配置。" if kept_previous else "当前没有任何任务在运行。"
    return build_card(
        title="jobs.yaml 校验失败",
        template="red",
        elements=[
            markdown_element(consequence),
            markdown_element(code_block(message[:OUTPUT_CHARS_IN_CARD])),
        ],
    )


def build_card(
    *, title: str, template: Template, elements: list[Card], subtitle: str | None = None
) -> Card:
    header: Card = {"title": {"tag": "plain_text", "content": title}, "template": template}
    if subtitle:
        header["subtitle"] = {"tag": "plain_text", "content": subtitle}
    return {"schema": "2.0", "header": header, "body": {"elements": elements}}


def markdown_element(content: str) -> Card:
    return {"tag": "markdown", "content": content}


def hr_element() -> Card:
    return {"tag": "hr"}


def escape_markdown(text: str) -> str:
    return "".join(MARKDOWN_ESCAPES.get(char, char) for char in text)


def _run_facts(run: RunRecord, timezone: str) -> str:
    return (
        f"**状态** {status_label(run.status)} · **退出码** {run.exit_code} · "
        f"**耗时** {run.duration_seconds:.1f} 秒\n"
        f"**开始** {format_local(run.started_at, timezone)} · **run_id** `{run.run_id}`"
    )


def output_block(output: str, max_lines: int) -> str:
    tail = "\n".join(output.splitlines()[-max_lines:])[-OUTPUT_CHARS_IN_CARD:]
    return f"**输出末尾**\n{code_block(tail or '（没有输出）')}"


def code_block(text: str) -> str:
    safe = text
    while FENCE in safe:
        safe = safe.replace(FENCE, SPLIT_FENCE)
    return f"{FENCE}\n{safe}\n{FENCE}"


def _digest_summary(jobs: Sequence[JobSpec], runs: Sequence[RunRecord]) -> str:
    succeeded = sum(1 for run in runs if run.status is RunStatus.OK)
    failed = sum(1 for run in runs if run.is_failure)
    return f"{len(jobs)} 个任务，过去 24 小时成功 {succeeded} 次、失败 {failed} 次"


def _digest_line(job: JobSpec, runs: Sequence[RunRecord], stalled_job_ids: frozenset[str]) -> str:
    name = f"**{escape_markdown(job.name)}**"
    if not job.enabled:
        return f"{name} <font color='grey'>已暂停</font>"
    own = [run for run in runs if run.job_id == job.id]
    succeeded = sum(1 for run in own if run.status is RunStatus.OK)
    failed = sum(1 for run in own if run.is_failure)
    failed_text = f"失败 {failed} 次"
    parts = [f"成功 {succeeded} 次", red(failed_text) if failed else failed_text]
    if job.id in stalled_job_ids:
        parts.append("<font color='orange'>疑似停摆</font>")
    return f"{name} " + " · ".join(parts)


def red(text: str) -> str:
    return f"<font color='red'>{text}</font>"


def _has_trouble(
    jobs: Sequence[JobSpec], runs: Sequence[RunRecord], stalled_job_ids: frozenset[str]
) -> bool:
    enabled_ids = {job.id for job in jobs if job.enabled}
    failed = any(run.is_failure and run.job_id in enabled_ids for run in runs)
    return failed or bool(enabled_ids & stalled_job_ids)
