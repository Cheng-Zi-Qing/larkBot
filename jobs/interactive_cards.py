from __future__ import annotations

import shlex
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal

from jobs.cards import (
    NO_JOBS_TEXT,
    Card,
    Template,
    build_card,
    code_block,
    escape_markdown,
    format_local,
    hr_element,
    markdown_element,
    output_block,
    red,
    status_label,
)
from jobs.change import (
    AppliedChange,
    ChangeKind,
    Decision,
    JobChange,
    JobEdit,
    View,
    change_value,
    decision_value,
)
from jobs.model import RunRecord
from jobs.schedule import CronSchedule, Schedule, next_fire
from jobs.spec import EditPreview, JobsFile, JobSpec

type ButtonStyle = Literal["default", "primary", "danger"]

MAX_JOBS_IN_LIST = 20
MAX_RUNS_IN_CARD = 30
DETAIL_OUTPUT_LINES = 20
PROPOSAL_MINUTES = 10
DURATION_UNITS = ((86400, "天"), (3600, "小时"), (60, "分钟"))
NO_RUNS_TEXT = "还没有运行记录"
EMPTY_LIST_HINT = "在 data/jobs.yaml 里添加任务后会出现在这里。"
CONFIRM_HINT = f"点下面的按钮，或直接回复「确认」。{PROPOSAL_MINUTES} 分钟内有效。"
DELETE_NOTE = "运行记录会保留。删除后会把这个任务的配置发给你，误删时粘回 data/jobs.yaml 即可恢复。"
RESTORE_HINT = "误删时把下面这段粘回 data/jobs.yaml 的 `jobs:` 下面即可恢复："
PREVIOUS_HINT = "改之前的配置，想改回去时把它发给我，或粘回 data/jobs.yaml："
EDIT_YAML_TITLE = "**写进 data/jobs.yaml 的内容**"
EDIT_CHANGES_TITLE = "**改了什么**"
NO_FIELD_CHANGES = "字段没有变化（只是格式或注释不同）"
DIFF_VALUE_CHARS = 80


def edit_hint(confirm_code: str) -> str:
    return f"点下面的按钮，或回复「确认 {confirm_code}」。{PROPOSAL_MINUTES} 分钟内有效。"


def job_list_card(
    jobs_file: JobsFile,
    *,
    last_runs: dict[str, RunRecord],
    running_job_ids: frozenset[str],
    now: datetime,
    notice: str | None = None,
) -> Card:
    jobs = jobs_file.jobs
    elements = [markdown_element(notice)] if notice else []
    if not jobs:
        elements.append(markdown_element(f"{NO_JOBS_TEXT}。{EMPTY_LIST_HINT}"))
    for index, job in enumerate(jobs[:MAX_JOBS_IN_LIST]):
        if index or notice:
            elements.append(hr_element())
        running = job.id in running_job_ids
        elements.append(
            markdown_element(
                _job_summary(
                    job,
                    timezone=jobs_file.timezone,
                    last_run=last_runs.get(job.id),
                    running=running,
                    now=now,
                )
            )
        )
        elements.append(button_row(_job_buttons(job, running=running, view=View.LIST)))
    if len(jobs) > MAX_JOBS_IN_LIST:
        elements.append(markdown_element(f"还有 {len(jobs) - MAX_JOBS_IN_LIST} 个任务没有列出"))
    return build_card(
        title="定时任务", template="blue", subtitle=f"共 {len(jobs)} 个", elements=elements
    )


def job_detail_card(
    job: JobSpec,
    *,
    runs: Sequence[RunRecord],
    timezone: str,
    running: bool,
    notice: str | None = None,
) -> Card:
    elements = [markdown_element(notice)] if notice else []
    elements += [markdown_element(_job_facts(job)), hr_element(), markdown_element("**最近运行**")]
    elements.append(markdown_element(_run_lines(runs, timezone) or NO_RUNS_TEXT))
    if runs:
        elements.append(markdown_element(output_block(runs[0].output_tail, DETAIL_OUTPUT_LINES)))
    elements.append(button_row(_job_buttons(job, running=running, view=View.DETAIL)))
    return build_card(
        title=job.name,
        template="blue" if job.enabled else "grey",
        subtitle=_state_text(job, running=running),
        elements=elements,
    )


def recent_runs_card(
    jobs: Sequence[JobSpec], *, runs: Sequence[RunRecord], timezone: str, window: timedelta
) -> Card:
    names = {job.id: job.name for job in jobs}
    newest = sorted(runs, key=lambda run: run.started_at, reverse=True)[:MAX_RUNS_IN_CARD]
    lines = [_run_line(run, timezone, name=names.get(run.job_id, run.job_id)) for run in newest]
    failed = sum(1 for run in runs if run.is_failure)
    return build_card(
        title=f"最近 {_describe_duration(window)}的运行",
        template="red" if failed else "green",
        subtitle=f"共 {len(runs)} 次，失败 {failed} 次",
        elements=[markdown_element("\n".join(lines) or NO_RUNS_TEXT)],
    )


def change_confirm_card(change: JobChange, *, job: JobSpec, proposal_id: str) -> Card:
    deleting = change.kind is ChangeKind.DELETE
    elements = [markdown_element(_job_facts(job))]
    if deleting:
        elements.append(markdown_element(DELETE_NOTE))
    elements += [
        markdown_element(CONFIRM_HINT),
        button_row(
            [
                button(
                    f"确认{change.verb}",
                    decision_value(Decision.CONFIRM, proposal_id),
                    style="danger" if deleting else "primary",
                ),
                button("取消", decision_value(Decision.CANCEL, proposal_id)),
            ]
        ),
    ]
    return build_card(
        title=f"确认{change.verb}：{job.name}？",
        template="red" if deleting else "orange",
        elements=elements,
    )


def edit_confirm_card(
    preview: EditPreview, *, proposal_id: str, confirm_code: str, notice: str = ""
) -> Card:
    edit = preview.edit
    elements = [markdown_element(_job_headline(preview.job))]
    if notice:
        elements.append(markdown_element(f"**{notice}**"))
    if preview.previous is not None:
        elements.append(markdown_element(_field_changes(preview.previous, preview.job)))
    elements += [
        markdown_element(EDIT_YAML_TITLE),
        markdown_element(code_block(edit.job_yaml.strip())),
        markdown_element(edit_hint(confirm_code)),
        button_row(
            [
                button(
                    f"确认{edit.verb}",
                    decision_value(Decision.CONFIRM, proposal_id),
                    style="primary",
                ),
                button("取消", decision_value(Decision.CANCEL, proposal_id)),
            ]
        ),
    ]
    return build_card(
        title=f"确认{edit.verb}：{preview.job.name}？", template="orange", elements=elements
    )


def change_result_card(applied: AppliedChange) -> Card:
    elements = [markdown_element(escape_markdown(applied.summary))]
    if applied.removed_yaml is not None:
        elements += [
            markdown_element(RESTORE_HINT),
            markdown_element(code_block(applied.removed_yaml)),
        ]
    if applied.previous_yaml is not None:
        elements += [
            markdown_element(PREVIOUS_HINT),
            markdown_element(code_block(applied.previous_yaml)),
        ]
    return build_card(
        title=f"已{applied.change.verb}：{applied.job_name}", template="green", elements=elements
    )


def change_failed_card(change: JobChange | JobEdit, *, message: str) -> Card:
    return build_card(
        title=f"{change.verb}失败：{change.job_id}",
        template="red",
        elements=[markdown_element(escape_markdown(message))],
    )


def _command_context(job: JobSpec) -> str:
    lines = [
        f"**{label}** `{value}`"
        for label, value in (
            ("工作目录", job.cwd),
            ("环境文件", job.env_file),
            ("环境变量", "、".join(job.env)),
        )
        if value
    ]
    return "".join(f"{line}\n" for line in lines)


def _targets_line(job: JobSpec) -> str:
    if not job.write_targets:
        return ""
    return "**追加到** " + "、".join(f"`{target}`" for target in job.write_targets) + "\n"


AGENT_WRITE_LABELS = {
    "create_doc": "新建文档",
    "append_doc": "文档末尾追加",
    "append_sheet_rows": "表格追加行",
}
AGENT_RESULT_LABELS = {"always": "每次", "changed": "结果变了才发", "never": "不发"}


def closed_card(*, title: str, reason: str) -> Card:
    return build_card(title=title, template="grey", elements=[markdown_element(reason)])


def describe_schedule(schedule: Schedule) -> str:
    if isinstance(schedule, CronSchedule):
        return f"cron `{schedule.expression}`"
    return f"每 {_describe_duration(schedule.every)}"


def describe_command(job: JobSpec) -> str:
    return shlex.join(job.command) if job.command is not None else job.shell or ""


def _job_summary(
    job: JobSpec, *, timezone: str, last_run: RunRecord | None, running: bool, now: datetime
) -> str:
    upcoming = (
        format_local(next_fire(job.schedule, after=now, timezone=timezone), timezone)
        if job.enabled
        else "-"
    )
    last = (
        f"{_colored_status(last_run)} {format_local(last_run.started_at, timezone)}"
        if last_run
        else "-"
    )
    return (
        f"**{escape_markdown(job.name)}** `{job.id}` · {_colored_state(job, running=running)}\n"
        f"{describe_schedule(job.schedule)} · 下次 {upcoming} · 上次 {last}"
    )


def _job_facts(job: JobSpec) -> str:
    return f"{_job_headline(job)}\n{_job_body(job)}"


def _job_headline(job: JobSpec) -> str:
    return (
        f"**任务** {escape_markdown(job.name)} `{job.id}`\n"
        f"**计划** {describe_schedule(job.schedule)} · **超时** {_describe_duration(job.timeout)}"
    )


def _job_body(job: JobSpec) -> str:
    if not job.is_agent:
        return f"{_command_context(job)}**命令**\n{code_block(describe_command(job))}"
    writes = "、".join(AGENT_WRITE_LABELS[grant] for grant in job.allow_write) or "无（只读）"
    return (
        f"**类型** agent · **角色** `{job.persona}` · **最多** {job.max_rounds} 轮\n"
        f"**允许写入** {writes} · **联网** {'是' if job.allow_web else '否'} · "
        f"**结果通知** {AGENT_RESULT_LABELS[job.notify.on_result]}\n"
        f"{_targets_line(job)}"
        f"**要做的事**\n{code_block(job.prompt or '')}"
    )


def _field_changes(previous: JobSpec, job: JobSpec) -> str:
    before, after = _display_fields(previous), _display_fields(job)
    lines = [
        f"- `{field}`：{_short(before.get(field))} → {_short(after.get(field))}"
        for field in after
        if before.get(field) != after.get(field)
    ]
    return EDIT_CHANGES_TITLE + "\n" + ("\n".join(lines) or NO_FIELD_CHANGES)


def _display_fields(job: JobSpec) -> dict[str, object]:
    fields: dict[str, object] = job.model_dump(mode="json")
    fields["schedule"] = describe_schedule(job.schedule).replace("`", "")
    fields["timeout"] = _describe_duration(job.timeout)
    if job.expect_success_within is not None:
        fields["expect_success_within"] = _describe_duration(job.expect_success_within)
    return fields


def _short(value: object) -> str:
    text = " ".join(str(value).replace("`", "'").split())
    shown = text if len(text) <= DIFF_VALUE_CHARS else text[:DIFF_VALUE_CHARS] + "…"
    return f"`{shown}`"


def _job_buttons(job: JobSpec, *, running: bool, view: View) -> list[Card]:
    toggle = JobChange(ChangeKind.PAUSE if job.enabled else ChangeKind.RESUME, job.id)
    run = JobChange(ChangeKind.RUN, job.id)
    delete = JobChange(ChangeKind.DELETE, job.id)
    buttons = [button(toggle.verb, change_value(toggle, view=view))]
    if not running:
        buttons.append(button(run.verb, change_value(run, view=view)))
    buttons.append(button(delete.verb, change_value(delete, view=view), style="danger"))
    return buttons


def button(label: str, value: dict[str, str], *, style: ButtonStyle = "default") -> Card:
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": label},
        "type": style,
        "size": "small",
        "behaviors": [{"type": "callback", "value": value}],
    }


def button_row(buttons: list[Card]) -> Card:
    return {
        "tag": "column_set",
        "horizontal_spacing": "8px",
        "columns": [{"tag": "column", "width": "auto", "elements": [button]} for button in buttons],
    }


def _run_lines(runs: Sequence[RunRecord], timezone: str) -> str:
    return "\n".join(
        f"{format_local(run.started_at, timezone)} {_colored_status(run)} "
        f"{run.duration_seconds:.1f} 秒"
        for run in runs
    )


def _run_line(run: RunRecord, timezone: str, *, name: str) -> str:
    return (
        f"{format_local(run.started_at, timezone)} **{escape_markdown(name)}** "
        f"{_colored_status(run)} {run.duration_seconds:.1f} 秒"
    )


def _colored_status(run: RunRecord) -> str:
    label = status_label(run.status)
    return red(label) if run.is_failure else label


def _colored_state(job: JobSpec, *, running: bool) -> str:
    color: Template = "blue" if running else "green" if job.enabled else "grey"
    return f"<font color='{color}'>{_state_text(job, running=running)}</font>"


def _state_text(job: JobSpec, *, running: bool) -> str:
    return "运行中" if running else "启用" if job.enabled else "已暂停"


def _describe_duration(duration: timedelta) -> str:
    seconds = int(duration.total_seconds())
    for unit_seconds, unit in DURATION_UNITS:
        if seconds and seconds % unit_seconds == 0:
            return f"{seconds // unit_seconds} {unit}"
    return f"{seconds} 秒"
