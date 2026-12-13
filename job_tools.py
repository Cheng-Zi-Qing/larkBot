from __future__ import annotations

from typing import Any

from bot import job_control
from jobs.change import ChangeKind, JobChange
from tools import ToolDef, _schema, register

DISABLED_REPLY = "定时任务没有启用"
ACTIONS = [kind.value for kind in ChangeKind]
LIST_JOBS_GUIDE = (
    "查看全部定时任务：状态、计划、下次运行和上次结果。"
    "结果会以卡片直接发给用户，卡片上有暂停、运行、删除按钮；你只补充一两句结论，不要复述列表。"
)
JOB_RUNS_GUIDE = (
    "查看定时任务的运行记录。给 job_id 时看这个任务的详情、最近 10 次运行和最近一次输出；"
    "不给 job_id 时看最近 24 小时所有任务的运行。结果会以卡片直接发给用户，你只补充一两句结论。"
)
PROPOSE_GUIDE = (
    "提议删除、暂停、恢复或立即运行一个已有的定时任务。会给用户发一张确认卡片，"
    "用户点按钮或回复“确认”后才由系统执行。调用后不要说已删除、已暂停之类，改动还没发生。"
    "不知道 job_id 时先调用 list_jobs。新增或修改任务不能用这个工具。"
)
BAD_INPUT_REPLY = f"action 必须是 {'、'.join(ACTIONS)} 之一，job_id 必须是 list_jobs 里的任务 id"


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
    if action not in ACTIONS or not isinstance(job_id, str) or not job_id:
        return BAD_INPUT_REPLY
    change = JobChange(ChangeKind(action), job_id)
    return control.propose(_chat_id(context), change)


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
                "job_id": {"type": "string", "description": "Job id from list_jobs"},
            },
            ["action", "job_id"],
        ),
        python_func=propose_job_change,
    )
)
