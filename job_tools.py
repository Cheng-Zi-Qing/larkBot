from __future__ import annotations

from typing import Any

from bot import job_control
from jobs.change import ChangeKind, EditKind, JobChange
from tools import ToolDef, _schema, register

DISABLED_REPLY = "定时任务没有启用"
ACTIONS = [kind.value for kind in ChangeKind] + [kind.value for kind in EditKind]
LIST_JOBS_GUIDE = (
    "查看全部定时任务：状态、计划、下次运行和上次结果。"
    "结果会以卡片直接发给用户，卡片上有暂停、运行、删除按钮；你只补充一两句结论，不要复述列表。"
)
JOB_RUNS_GUIDE = (
    "查看定时任务的运行记录。给 job_id 时看这个任务的详情、最近 10 次运行和最近一次输出；"
    "不给 job_id 时看最近 24 小时所有任务的运行。结果会以卡片直接发给用户，你只补充一两句结论。"
)
PROPOSE_GUIDE = (
    "提议改动定时任务：delete、pause、resume、run 针对已有任务，给 job_id；"
    "add 新增任务、modify 修改已有任务，给 job_yaml（一个任务的完整 YAML，modify 还要给 job_id，"
    "id 不能改）。会给用户发一张确认卡片，新增和修改要用户点按钮或回复卡片上的确认码才写入。"
    "调用后不要说已删除、已新增之类，改动还没发生。不知道 job_id 时先调用 list_jobs。"
    'job_yaml 的字段：id（小写字母、数字、-）、name、schedule（5 段 cron 如 "30 8 * * 1-5"，'
    "或 {every: 15m}）、timeout（如 10m）、enabled。"
    "命令任务写 type: command 加 command（参数数组）或 shell（一行命令），可选 cwd、env_file；"
    "需要你定时去查、去汇总的事写 type: agent 加 prompt（要做的事），可选 persona、max_rounds、"
    "allow_write（create_doc、append_doc、append_sheet_rows，默认只读）、"
    "write_targets（追加的目标文档或表格链接）、allow_web: true（要上网查资料时）、"
    "notify.on_result（always、changed、never）。"
)
BAD_INPUT_REPLY = (
    f"action 必须是 {'、'.join(ACTIONS)} 之一；"
    "delete、pause、resume、run、modify 要给 list_jobs 里的 job_id，add 和 modify 要给 job_yaml"
)
EDIT_ACTIONS = frozenset(kind.value for kind in EditKind)


def list_jobs(tool_input: dict[str, Any], context: dict[str, Any] | None = None) -> str:
    control = job_control.installed()
    if control is None:
        return DISABLED_REPLY
    return control.show_jobs(_chat_id(context))


def get_job_runs(tool_input: dict[str, Any], context: dict[str, Any] | None = None) -> str:
    control = job_control.installed()
    if control is None:
        return DISABLED_REPLY
    job_id = tool_input.get("job_id")
    return control.show_runs(
        _chat_id(context), job_id if isinstance(job_id, str) and job_id else None
    )


def propose_job_change(tool_input: dict[str, Any], context: dict[str, Any] | None = None) -> str:
    control = job_control.installed()
    if control is None:
        return DISABLED_REPLY
    action, job_id = tool_input.get("action"), tool_input.get("job_id")
    job_id = job_id.strip() if isinstance(job_id, str) else ""
    if action in EDIT_ACTIONS:
        job_yaml = tool_input.get("job_yaml")
        kind = EditKind(action)
        if not isinstance(job_yaml, str) or not job_yaml.strip():
            return BAD_INPUT_REPLY
        if kind is EditKind.MODIFY and not job_id:
            return BAD_INPUT_REPLY
        return control.propose_edit(_chat_id(context), kind, job_yaml, job_id=job_id)
    if action not in ACTIONS or not job_id:
        return BAD_INPUT_REPLY
    return control.propose(_chat_id(context), JobChange(ChangeKind(action), job_id))


def _chat_id(context: dict[str, Any] | None) -> str:
    return str((context or {}).get("chat_id") or "")


register(
    ToolDef(
        name="list_jobs",
        area="jobs",
        description=LIST_JOBS_GUIDE,
        identity="",
        category="read",
        label="查看定时任务",
        claude_schema=_schema("list_jobs", LIST_JOBS_GUIDE, {}),
        python_func=list_jobs,
    )
)

register(
    ToolDef(
        name="get_job_runs",
        area="jobs",
        description=JOB_RUNS_GUIDE,
        identity="",
        category="read",
        label="查看运行记录",
        claude_schema=_schema(
            "get_job_runs",
            JOB_RUNS_GUIDE,
            {
                "job_id": {
                    "type": "string",
                    "description": "Job id from list_jobs; omit for all jobs",
                },
            },
        ),
        python_func=get_job_runs,
    )
)

register(
    ToolDef(
        name="propose_job_change",
        area="jobs",
        description=PROPOSE_GUIDE,
        identity="",
        category="read",
        label="准备任务改动",
        claude_schema=_schema(
            "propose_job_change",
            PROPOSE_GUIDE,
            {
                "action": {"type": "string", "enum": ACTIONS, "description": "What to do"},
                "job_id": {
                    "type": "string",
                    "description": "Job id from list_jobs; not needed for add",
                },
                "job_yaml": {
                    "type": "string",
                    "description": "add/modify only: one job's full YAML mapping, not a list",
                },
            },
            ["action"],
        ),
        python_func=propose_job_change,
    )
)
