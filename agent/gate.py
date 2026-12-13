from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any, Protocol

from agent.approvals import call_signature
from agent.planner import PlanState
from docs_access.collab import describe_comment, parse_grant
from docs_access.requests import needs_confirmation
from local_files.policy import LocalAccess
from local_files.reader import check_upload
from shared.hidden_text import VISIBLE_CONTROLS, has_invisible_characters
from shared.result import Err, Ok
from tools import AUDIT_TOOLS, TOOL_REGISTRY, get_tool_labels

type ToolResultBlock = dict[str, Any]

PLAN_FREE_ROUNDS = 2
TARGET_CHARS = 50
PREVIEW_CHARS = 30
JOB_SCOPED_ACTIONS: Mapping[str, frozenset[str] | None] = {
    "propose_job_change": frozenset({"modify", "run"}),
    "propose_script": None,
}
UPLOAD_TOOLS: Mapping[str, str] = {
    "doc_insert_media": "update",
    "drive_upload": "create",
    "drive_import": "create",
    "record_upload_attachment": "create",
}
UPLOAD_TARGETS: Mapping[str, tuple[tuple[str, str], ...]] = {
    "doc_insert_media": (("doc", "文档"),),
    "drive_upload": (("folder_token", "文件夹"), ("name", "名字")),
    "drive_import": (("folder_token", "文件夹"), ("name", "名字")),
    "record_upload_attachment": (
        ("base_token", "多维表格"),
        ("table_id", "表"),
        ("record_id", "记录"),
    ),
}
UPLOAD_PATH_KEY = "file"
MAIL_SENT_NOW = "立即发送"
MAIL_DRAFT_ONLY = "只存草稿"
TARGET_KEYS = ("title", "name", "subject", "doc", "app_token", "sheet", "url")
PREVIEW_KEYS = ("content", "text", "body")
OPERATION_LABELS = {"create": "创建", "update": "修改", "delete": "删除"}
SUBMIT_PLAN = "submit_plan"
READ_CATEGORY = "read"
PLAN_FIRST_REFUSAL = (
    "[系统拦截] 你必须先调用 submit_plan 提交执行计划，等待用户确认后再执行。请勿直接调用工具。"
)


class RoundType(Enum):
    PLAN_SUBMIT = "plan_submit"
    TOOL_EXEC = "tool_exec"
    HITL_PAUSE = "hitl_pause"
    PLAN_FIRST_BLOCK = "plan_first"


class ToolCallLike(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def input(self) -> Mapping[str, Any]: ...


def classify_round(
    tool_calls: Sequence[ToolCallLike], plan_state: PlanState, approved_calls: set[str]
) -> RoundType:
    plan_is_new = not plan_state.is_confirmed()
    if plan_is_new and any(call.name == SUBMIT_PLAN for call in tool_calls):
        return RoundType.PLAN_SUBMIT
    if plan_is_new and _needs_a_plan_first(tool_calls, plan_state):
        return RoundType.PLAN_FIRST_BLOCK
    if any(needs_approval(call, approved_calls) for call in tool_calls):
        return RoundType.HITL_PAUSE
    return RoundType.TOOL_EXEC


def _needs_a_plan_first(tool_calls: Sequence[ToolCallLike], plan_state: PlanState) -> bool:
    if not tool_calls:
        return False
    all_reads = all(_is_read_only(call.name) for call in tool_calls)
    return not all_reads or plan_state.step_counter >= PLAN_FREE_ROUNDS


def _is_read_only(tool_name: str) -> bool:
    tool = TOOL_REGISTRY.get(tool_name)
    return tool is None or tool.category == READ_CATEGORY


def approval_operation(tool_name: str) -> str | None:
    return AUDIT_TOOLS.get(tool_name) or UPLOAD_TOOLS.get(tool_name)


def needs_approval(tool_call: ToolCallLike, approved_calls: set[str]) -> bool:
    if approval_operation(tool_call.name) is None:
        return False
    if not needs_confirmation(tool_call.name, tool_call.input):
        return False
    return call_signature(tool_call.name, tool_call.input) not in approved_calls


def build_unloaded_tool_results(
    tool_calls: Sequence[ToolCallLike], loaded: set[str]
) -> list[ToolResultBlock] | None:
    unloaded = [call.name for call in tool_calls if call.name not in loaded]
    if not unloaded:
        return None
    refusal = (
        f"[系统拦截] 当前角色没有加载 {'、'.join(dict.fromkeys(unloaded))}，"
        "这一轮的工具都没有执行。"
        "只用当前工具列表里的工具；做不到的事告诉用户，建议他说「切换到助理」再提一次。"
    )
    return refused_results(tool_calls, refusal)


def build_limited_tool_results(
    tool_calls: Sequence[ToolCallLike], *, allowed: frozenset[str], purpose: str
) -> list[ToolResultBlock] | None:
    blocked = [call.name for call in tool_calls if call.name not in allowed]
    if not blocked:
        return None
    refusal = (
        f"[系统拦截] {purpose}期间这个对话只能读本机文件、看任务、提议修改，"
        f"{'、'.join(dict.fromkeys(blocked))} 没有执行，这一轮的工具都没有执行。"
        "不要换别的工具绕过；告诉用户：要用这些工具，先说「结束讨论」。"
    )
    return refused_results(tool_calls, refusal)


def build_off_job_results(
    tool_calls: Sequence[ToolCallLike], *, job_id: str, purpose: str
) -> list[ToolResultBlock] | None:
    off_job = [call.name for call in tool_calls if _touches_another_job(call, job_id)]
    if not off_job:
        return None
    refusal = (
        f"[系统拦截] {purpose}期间只能改正在讨论的任务 {job_id}："
        "改它的配置（modify）、立即运行它（run）、改它的脚本。"
        f"{'、'.join(dict.fromkeys(off_job))} 没有执行，这一轮的工具都没有执行。"
        "要动别的任务，请用户先说「结束讨论」。"
    )
    return refused_results(tool_calls, refusal)


def _touches_another_job(call: ToolCallLike, job_id: str) -> bool:
    if call.name not in JOB_SCOPED_ACTIONS:
        return False
    actions = JOB_SCOPED_ACTIONS[call.name]
    action_allowed = actions is None or _raw_text(call.input, "action") in actions
    return not action_allowed or _raw_text(call.input, "job_id") != job_id


def build_plan_first_block_results(tool_calls: Sequence[ToolCallLike]) -> list[ToolResultBlock]:
    return refused_results(tool_calls, PLAN_FIRST_REFUSAL)


def build_upload_refusals(
    tool_calls: Sequence[ToolCallLike], access: LocalAccess
) -> list[ToolResultBlock] | None:
    for call in tool_calls:
        if call.name not in UPLOAD_TOOLS:
            continue
        checked = check_upload(access, _raw_text(call.input, UPLOAD_PATH_KEY))
        if isinstance(checked, Err):
            refusal = (
                f"[系统拦截] {call.name} 不能上传这个本机文件：{checked.message}。"
                "这一轮的工具都没有执行。换一个用户目录里的普通文件，写完整路径。"
            )
            return refused_results(tool_calls, refusal)
    return None


def refused_results(tool_calls: Sequence[ToolCallLike], refusal: str) -> list[ToolResultBlock]:
    return [
        {"type": "tool_result", "tool_use_id": call.id, "content": refusal, "is_error": True}
        for call in tool_calls
    ]


def describe_tool_action(tool_name: str, tool_input: Mapping[str, Any], operation: str) -> str:
    operation_label = OPERATION_LABELS.get(operation, operation)
    special = _collaboration_description(tool_name, tool_input)
    if special:
        return f"{operation_label} — {special}"
    tool_label = get_tool_labels().get(tool_name, tool_name)
    target = _delivery_description(tool_name, tool_input) or _target_of(tool_input)
    if target:
        return f"{operation_label} — {tool_label}（{target}）"
    return f"{operation_label} — {tool_label}"


def _collaboration_description(tool_name: str, tool_input: Mapping[str, Any]) -> str:
    if tool_name in ("add_comment", "reply_comment"):
        return describe_comment(tool_name, tool_input)
    if tool_name != "add_doc_member":
        return ""
    grant = parse_grant(tool_input)
    return f"添加文档协作者（{grant.value.describe()}）" if isinstance(grant, Ok) else ""


def _delivery_description(tool_name: str, tool_input: Mapping[str, Any]) -> str:
    if tool_name == "send_mail":
        copied = _text(tool_input, "cc")
        parts = [
            _mail_mode(tool_input),
            f"收件人 {_text(tool_input, 'to') or '（空）'}",
            *([f"抄送 {copied}"] if copied else []),
            f"主题「{_text(tool_input, 'subject')}」",
            _body_summary(_text(tool_input, "body")),
        ]
        return "；".join(parts)
    if tool_name == "reply_mail":
        body = _body_summary(_text(tool_input, "body"))
        return f"{_mail_mode(tool_input)}；原邮件 {_text(tool_input, 'message_id')}；{body}"
    if tool_name == "send_message":
        text = _body_summary(_text(tool_input, "text"))
        return f"发到会话 {_text(tool_input, 'chat_id')}；{text}"
    if tool_name in UPLOAD_TOOLS:
        targets = [
            f"{label} {_text(tool_input, key)}"
            for key, label in UPLOAD_TARGETS[tool_name]
            if _text(tool_input, key)
        ]
        return "；".join([*targets, f"本机文件 {_text(tool_input, UPLOAD_PATH_KEY)}"])
    if tool_name == "reply_message":
        text = _body_summary(_text(tool_input, "text"))
        return f"原消息 {_text(tool_input, 'message_id')}；{text}"
    return ""


def _mail_mode(tool_input: Mapping[str, Any]) -> str:
    return MAIL_SENT_NOW if tool_input.get("confirm_send") else MAIL_DRAFT_ONLY


def _body_summary(body: str) -> str:
    return f"正文 {len(body)} 字：{_preview(body)}" if body else "正文为空"


def _target_of(tool_input: Mapping[str, Any]) -> str:
    for key in TARGET_KEYS:
        value = _text(tool_input, key)
        if value:
            return value[:TARGET_CHARS]
    for key in PREVIEW_KEYS:
        value = _text(tool_input, key)
        if value:
            return _preview(value)
    return ""


def _preview(text: str) -> str:
    return text[:PREVIEW_CHARS] + "..." if len(text) > PREVIEW_CHARS else text


def _text(tool_input: Mapping[str, Any], key: str) -> str:
    return _one_line(_raw_text(tool_input, key))


def _raw_text(tool_input: Mapping[str, Any], key: str) -> str:
    value = tool_input.get(key, "")
    return value if isinstance(value, str) else ""


def _one_line(text: str) -> str:
    shown = "".join(
        " " if char in VISIBLE_CONTROLS or has_invisible_characters(char) else char for char in text
    )
    return " ".join(shown.split())
