from __future__ import annotations

import importlib
import inspect
import json
import re
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

import config
import hooks
import logger
from docs_access import tools as docs_access_tools
from hooks import HookContext
from shared import cancellation, group_process

if TYPE_CHECKING:
    from personas.base import PersonaDef


@dataclass
class ToolResult:
    output: str
    success: bool
    cached: bool = False


CUSTOM_AREA = "custom"
TOOL_AREAS = frozenset(
    {
        "core",
        "jobs",
        "local",
        "web",
        "docs",
        "sheets",
        "base",
        "drive",
        "wiki",
        "markdown",
        "slides",
        "contact",
        "calendar",
        "meetings",
        "im",
        "mail",
        "task",
        "analyst",
        "assistant",
        "pm",
        CUSTOM_AREA,
    }
)


@dataclass
class ToolDef:
    name: str
    description: str
    identity: str  # "user", "bot", or "" for non-lark tools
    claude_schema: dict[str, Any]
    category: str = "read"  # read | write | communicate | organize | research
    area: str = CUSTOM_AREA
    label: str = ""  # Chinese display label for progress notifications
    build_command: Callable[[dict], list[str]] | None = None
    python_func: Callable[[dict], str] | None = None


TOOL_REGISTRY: dict[str, ToolDef] = {}

AUDIT_TOOLS: dict[str, str] = {
    "create_doc": "create",
    "edit_doc": "update",
    "rename_doc": "update",
    "undo_doc_edit": "update",
    "doc_revert": "update",
    "doc_diagram": "update",
    "add_comment": "create",
    "reply_comment": "create",
    "resolve_comment": "update",
    "copy_doc": "create",
    "add_doc_member": "update",
    "wiki_copy_node": "create",
    "sheet_write": "update",
    "sheet_create": "create",
    "sheet_chart": "create",
    "write_table": "create",
    "base_create": "create",
    "table_create": "create",
    "field_create": "create",
    "record_batch_create": "create",
    "record_batch_update": "update",
    "record_upsert": "create",
    "record_delete": "delete",
    "record_upload_attachment": "create",
    "create_event": "create",
    "update_event": "update",
    "create_task": "create",
    "update_task": "update",
    "complete_task": "update",
    "comment_task": "create",
    "send_message": "create",
    "reply_message": "create",
    "send_mail": "create",
    "reply_mail": "create",
    "drive_upload": "create",
    "drive_import": "create",
    "drive_create_folder": "create",
    "drive_move": "update",
    "drive_delete": "delete",
    "wiki_create_node": "create",
    "wiki_move": "update",
    "create_markdown": "create",
    "overwrite_markdown": "update",
    "patch_markdown": "update",
    "create_slides": "create",
    "create_sheet": "create",
    "append_sheet": "update",
}


def register(tool: ToolDef):
    TOOL_REGISTRY[tool.name] = tool
    return tool


def get_tool_definitions(persona: PersonaDef | None = None) -> list[dict]:
    import personas

    persona = persona or personas.current_persona()
    return [
        tool.claude_schema
        for tool in TOOL_REGISTRY.values()
        if _loads(tool, areas=persona.tool_areas, categories=persona.tool_categories)
    ]


def _loads(
    tool: ToolDef, *, areas: frozenset[str] | None, categories: frozenset[str] | None
) -> bool:
    in_area = areas is None or tool.area == CUSTOM_AREA or tool.area in areas
    return in_area and (categories is None or tool.category in categories)


def _current_persona_key() -> str:
    import personas

    return personas.current()


def get_tool_labels() -> dict[str, str]:
    """Dynamically build tool_name → label mapping from TOOL_REGISTRY."""
    return {name: td.label for name, td in TOOL_REGISTRY.items() if td.label}


def _extract_doc_id(tool_name: str, output: str) -> tuple[str | None, str | None]:
    try:
        data = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        return None, None

    if not isinstance(data, dict):
        return None, None

    inner = data.get("data", data)

    if tool_name == "create_doc":
        doc = inner.get("document", inner)
        doc_id = doc.get("document_id") or doc.get("doc_token")
        url = doc.get("url")
        if doc_id and not url:
            url = f"https://wvixbzgc0u7.feishu.cn/docx/{doc_id}"
        return doc_id, url

    if tool_name == "write_table":
        record = inner.get("record", inner)
        return record.get("record_id"), None

    if tool_name == "create_event":
        event = inner.get("event", inner)
        return event.get("event_id"), None

    if tool_name == "create_task":
        task = inner.get("task", inner)
        return task.get("guid") or task.get("task_id"), None

    if tool_name in ("send_message", "reply_message"):
        return inner.get("message_id"), None

    return None, None


def _audit_if_needed(
    tool_name: str,
    tool_input: dict,
    ctx: HookContext,
    success: bool,
    output: str,
    duration_ms: float,
    error: str | None = None,
):
    operation = AUDIT_TOOLS.get(tool_name)
    if not operation:
        return
    output_id, output_url = _extract_doc_id(tool_name, output) if success else (None, None)
    logger.log_doc_audit(
        request_id=ctx.request_id or "",
        chat_id=ctx.chat_id or "",
        user_id=ctx.user_id or "",
        tool_name=tool_name,
        operation=operation,
        tool_input=tool_input,
        success=success,
        output_id=output_id,
        output_url=output_url,
        duration_ms=duration_ms,
        error=error,
        doc_write=docs_access_tools.write_of(output) if success else None,
    )


def execute_tool(
    request_id: str,
    tool_name: str,
    tool_input: dict,
    chat_id: str = "",
    user_id: str = "",
    *,
    memory_session_id: str | None = None,
) -> ToolResult:
    if tool_name not in TOOL_REGISTRY:
        return ToolResult(output=f"Unknown tool: {tool_name}", success=False)

    tool_def = TOOL_REGISTRY[tool_name]

    ctx = HookContext(
        request_id=request_id,
        chat_id=chat_id,
        user_id=user_id,
        tool_name=tool_name,
        tool_input=tool_input,
    )
    hook_result = hooks.fire("before_tool", ctx)
    if hook_result.skip:
        return ToolResult(output=hook_result.override_output, success=True, cached=True)

    # Short-term cache: check before executing
    import memory

    cache_key = memory.build_cache_key(tool_name, tool_input)
    if cache_key:
        session_id = memory_session_id or memory.get_current_session_id()
        cached_value = memory.get_cache(cache_key, session_id)
        if cached_value:
            return ToolResult(output=cached_value + "\n[来自缓存]", success=True, cached=True)

    if tool_def.python_func:
        result = _execute_python_tool(request_id, tool_def, tool_input, ctx)
    else:
        result = _execute_cli_tool(request_id, tool_def, tool_input, ctx)

    # Short-term cache: store on success
    if cache_key and result.success and not result.cached:
        memory.set_cache(cache_key, result.output, session_id)

    # Document index: async index on doc tool success
    if (
        memory_session_id is None
        and tool_name in memory._DOC_TOOLS
        and result.success
        and not result.cached
        and (
            tool_name != "read_doc"
            or docs_access_tools.is_whole_document(tool_input, result.output)
        )
    ):
        memory.try_index_document(tool_name, tool_input, result.output)

    # Doc write failure: hint LLM to output content directly to user
    _DOC_WRITE_TOOLS = (
        "create_doc",
        "create_markdown",
        "overwrite_markdown",
        "patch_markdown",
        "create_slides",
        "create_sheet",
    )
    if not result.success and tool_name in _DOC_WRITE_TOOLS:
        result.output += (
            "\n[系统提示] 文档写入失败。请将准备好的内容直接以文本形式回复给用户，"
            "不要重试写入操作。"
        )

    return result


def _execute_python_tool(
    request_id: str,
    tool_def: ToolDef,
    tool_input: dict,
    ctx: HookContext,
) -> ToolResult:
    start = time.monotonic()
    try:
        context = {
            "request_id": request_id,
            "chat_id": ctx.chat_id,
            "user_id": ctx.user_id,
            "persona": _current_persona_key(),
        }
        sig = inspect.signature(tool_def.python_func)
        if len(sig.parameters) >= 2:
            output = tool_def.python_func(tool_input, context)
        else:
            output = tool_def.python_func(tool_input)
        duration_ms = (time.monotonic() - start) * 1000
        logger.log_tool_call(
            request_id,
            tool_def.name,
            tool_input,
            [f"python:{tool_def.name}"],
            _FakeProc(0, output, ""),
            duration_ms,
        )
        hooks.fire("after_tool", ctx.with_result(_FakeProc(0, output, ""), duration_ms))
        _audit_if_needed(tool_def.name, tool_input, ctx, True, output, duration_ms)
        return ToolResult(output=output, success=True)
    except Exception as e:
        duration_ms = (time.monotonic() - start) * 1000
        error_msg = f"{type(e).__name__}: {e}"
        logger.log_error(request_id, tool_def.name, type(e).__name__, stderr=error_msg)
        hooks.fire("on_error", ctx.with_error(type(e).__name__))
        _audit_if_needed(tool_def.name, tool_input, ctx, False, "", duration_ms, error=error_msg)
        return ToolResult(output=error_msg, success=False)


class _FakeProc:
    """Mimics subprocess.CompletedProcess for logger compatibility."""

    def __init__(self, returncode: int, stdout: str, stderr: str):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _execute_cli_tool(
    request_id: str,
    tool_def: ToolDef,
    tool_input: dict,
    ctx: HookContext,
) -> ToolResult:
    try:
        cmd = tool_def.build_command(tool_input)
    except KeyError as e:
        missing_param = e.args[0] if e.args else "unknown"
        error_msg = f"Missing required parameter: {missing_param}"
        logger.log_error(request_id, tool_def.name, "MissingParam", stderr=error_msg)
        return ToolResult(output=error_msg, success=False)

    if ctx.extra_flags:
        cmd.extend(ctx.extra_flags)

    start = time.monotonic()
    try:
        proc = group_process.run(
            cmd, timeout_seconds=config.TOOL_TIMEOUT, cancel_event=cancellation.current()
        )
    except group_process.RunCancelledError:
        duration_ms = (time.monotonic() - start) * 1000
        logger.log_error(request_id, tool_def.name, "Cancelled", duration_ms=duration_ms)
        return ToolResult(output="Tool call cancelled", success=False)
    except subprocess.TimeoutExpired:
        duration_ms = (time.monotonic() - start) * 1000
        logger.log_error(request_id, tool_def.name, "TimeoutError", duration_ms=duration_ms)
        hooks.fire("on_error", ctx.with_error("TimeoutError"))
        return ToolResult(output="Tool call timed out", success=False)

    duration_ms = (time.monotonic() - start) * 1000

    logger.log_tool_call(request_id, tool_def.name, tool_input, cmd, proc, duration_ms)

    if proc.returncode != 0:
        error_ctx = ctx.with_result(proc, duration_ms)

        if proc.returncode == 10:
            logger.log_error(
                request_id,
                tool_def.name,
                "HighRiskBlocked",
                stderr=proc.stderr,
                exit_code=10,
            )
        else:
            logger.log_error(
                request_id,
                tool_def.name,
                "LarkCLIError",
                stderr=proc.stderr,
                exit_code=proc.returncode,
            )

        hook_result = hooks.fire("on_error", error_ctx)
        if hook_result.retry and ctx.retry_count < config.MAX_RETRIES:
            ctx.retry_count += 1
            return _execute_cli_tool(request_id, tool_def, tool_input, ctx)

        _audit_if_needed(
            tool_def.name,
            tool_input,
            ctx,
            False,
            "",
            duration_ms,
            error=proc.stderr[:500],
        )
        return ToolResult(
            output=f"Error (exit {proc.returncode}): {proc.stderr[:500]}",
            success=False,
        )

    result_ctx = ctx.with_result(proc, duration_ms)
    hooks.fire("after_tool", result_ctx)

    _audit_if_needed(tool_def.name, tool_input, ctx, True, proc.stdout, duration_ms)
    return ToolResult(output=proc.stdout, success=True)


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------


def _schema(name: str, desc: str, props: dict, required: list[str] | None = None) -> dict:
    schema: dict = {
        "name": name,
        "description": desc,
        "input_schema": {
            "type": "object",
            "properties": props,
        },
    }
    if required:
        schema["input_schema"]["required"] = required
    return schema


TOOL_DOMAINS = (
    "im",
    "docs",
    "base",
    "sheets",
    "calendar",
    "task",
    "mail",
    "contact",
    "vc",
    "drive",
    "wiki",
    "markdown",
    "slides",
)

for _domain in TOOL_DOMAINS:
    importlib.import_module(f"tools.{_domain}")
