from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from xml.sax.saxutils import escape

from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

INVALID_REQUEST = "docs.invalid_request"
LATEST_REVISION = -1
SCOPES = ("full", "outline", "section", "range", "keyword")
DETAILS = ("simple", "with-ids", "full")
DOC_FORMATS = ("xml", "markdown")
COMMANDS = (
    "append",
    "overwrite",
    "str_replace",
    "block_insert_after",
    "block_replace",
    "block_delete",
    "block_move_after",
    "block_copy_insert_after",
)
NEEDS_CONTENT = frozenset(
    {"append", "overwrite", "block_insert_after", "block_replace", "str_replace"}
)
NEEDS_BLOCK_ID = frozenset({"block_insert_after", "block_move_after", "block_copy_insert_after"})
NEEDS_TARGET = frozenset({"block_replace", "block_delete"})
NEEDS_SOURCES = frozenset({"block_move_after", "block_copy_insert_after"})


@dataclass(frozen=True)
class FetchRequest:
    doc: str
    scope: str = "full"
    detail: str = "simple"
    keyword: str = ""
    start_block_id: str = ""
    end_block_id: str = ""
    context_before: int = 0
    context_after: int = 0
    max_depth: int = -1


@dataclass(frozen=True)
class UpdateRequest:
    doc: str
    command: str
    content: str = ""
    pattern: str = ""
    doc_format: str = ""
    block_id: str = ""
    start_block_id: str = ""
    end_block_id: str = ""
    src_block_ids: str = ""


def parse_fetch(tool_input: Mapping[str, object]) -> Result[FetchRequest]:
    doc = _text(tool_input, "doc")
    scope = _text(tool_input, "scope") or "full"
    detail = _text(tool_input, "detail") or "simple"
    request = FetchRequest(
        doc=doc,
        scope=scope,
        detail=detail,
        keyword=_text(tool_input, "keyword"),
        start_block_id=_text(tool_input, "start_block_id"),
        end_block_id=_text(tool_input, "end_block_id"),
        context_before=_count(tool_input, "context_before", 0),
        context_after=_count(tool_input, "context_after", 0),
        max_depth=_count(tool_input, "max_depth", -1),
    )
    problem = _fetch_problem(request)
    return Err(INVALID_REQUEST, problem) if problem else Ok(request)


def _fetch_problem(request: FetchRequest) -> str:
    if not request.doc:
        return "缺少 doc"
    if request.scope not in SCOPES:
        return f"scope 只能是 {'、'.join(SCOPES)}"
    if request.detail not in DETAILS:
        return f"detail 只能是 {'、'.join(DETAILS)}"
    if request.scope == "section" and not request.start_block_id:
        return "scope=section 要给 start_block_id（节标题的段落 ID，先用 outline 和 with-ids 取）"
    if request.scope == "keyword" and not request.keyword:
        return "scope=keyword 要给 keyword"
    return ""


def parse_update(tool_input: Mapping[str, object]) -> Result[UpdateRequest]:
    request = UpdateRequest(
        doc=_text(tool_input, "doc"),
        command=_text(tool_input, "command"),
        content=_raw_text(tool_input, "content"),
        pattern=_raw_text(tool_input, "pattern"),
        doc_format=_text(tool_input, "doc_format"),
        block_id=_text(tool_input, "block_id"),
        start_block_id=_text(tool_input, "start_block_id"),
        end_block_id=_text(tool_input, "end_block_id"),
        src_block_ids=_text(tool_input, "src_block_ids"),
    )
    problem = _update_problem(request)
    return Err(INVALID_REQUEST, problem) if problem else Ok(request)


def _update_problem(request: UpdateRequest) -> str:
    command = request.command
    checks = (
        (not request.doc, "缺少 doc"),
        (command not in COMMANDS, f"command 只能是 {'、'.join(COMMANDS)}"),
        (
            bool(request.doc_format) and request.doc_format not in DOC_FORMATS,
            "doc_format 只能是 xml 或 markdown",
        ),
        (
            command in NEEDS_CONTENT - {"str_replace"} and not request.content,
            f"{command} 要给 content",
        ),
        (command == "str_replace" and not request.pattern, "str_replace 要给 pattern"),
        (command in NEEDS_BLOCK_ID and not request.block_id, f"{command} 要给 block_id"),
        (
            command in NEEDS_SOURCES and not request.src_block_ids,
            f"{command} 要给 src_block_ids",
        ),
    )
    failed = next((message for broken, message in checks if broken), "")
    return failed or _target_problem(request)


def _target_problem(request: UpdateRequest) -> str:
    if request.command not in NEEDS_TARGET:
        return ""
    has_range = bool(request.start_block_id or request.end_block_id)
    if request.block_id and has_range:
        return "block_id 和 start_block_id/end_block_id 只能二选一"
    if has_range and not (request.start_block_id and request.end_block_id):
        return "start_block_id 和 end_block_id 要一起给"
    if not request.block_id and not has_range:
        return f"{request.command} 要给 block_id，或 start_block_id 加 end_block_id"
    return ""


def fetch_argv(request: FetchRequest, *, revision_id: int = LATEST_REVISION) -> list[str]:
    argv = ["lark-cli", "docs", "+fetch", "--as", "user", "--doc", request.doc]
    argv += ["--detail", request.detail]
    if request.scope != "full":
        argv += ["--scope", request.scope]
    argv += _optional("--keyword", request.keyword)
    argv += _optional("--start-block-id", request.start_block_id)
    argv += _optional("--end-block-id", request.end_block_id)
    argv += _positive("--context-before", request.context_before)
    argv += _positive("--context-after", request.context_after)
    if request.max_depth >= 0:
        argv += ["--max-depth", str(request.max_depth)]
    if revision_id != LATEST_REVISION:
        argv += ["--revision-id", str(revision_id)]
    return argv


def update_argv(request: UpdateRequest, *, base_revision: int = LATEST_REVISION) -> list[str]:
    argv = ["lark-cli", "docs", "+update", "--as", "user", "--doc", request.doc]
    argv += ["--command", request.command]
    if request.command in NEEDS_CONTENT:
        argv += ["--content", literal_value(request.content)]
    if request.pattern:
        argv += ["--pattern", literal_value(request.pattern)]
    argv += _optional("--doc-format", request.doc_format)
    argv += _optional("--block-id", request.block_id)
    argv += _optional("--start-block-id", request.start_block_id)
    argv += _optional("--end-block-id", request.end_block_id)
    argv += _optional("--src-block-ids", request.src_block_ids)
    if base_revision != LATEST_REVISION:
        argv += ["--revision-id", str(base_revision)]
    return argv


def _optional(flag: str, value: str) -> list[str]:
    return [flag, value] if value else []


def _positive(flag: str, value: int) -> list[str]:
    return [flag, str(value)] if value > 0 else []


def _text(tool_input: Mapping[str, object], key: str) -> str:
    return _raw_text(tool_input, key).strip()


def _raw_text(tool_input: Mapping[str, object], key: str) -> str:
    value = tool_input.get(key)
    return value if isinstance(value, str) else ""


def _count(tool_input: Mapping[str, object], key: str, default: int) -> int:
    value = tool_input.get(key)
    if isinstance(value, bool) or not isinstance(value, int | str):
        return default
    try:
        return int(value)
    except ValueError:
        return default


CONFIRMED_EDIT_COMMANDS = frozenset({"overwrite", "block_delete"})
UNCONFIRMED_TOOLS = frozenset({"undo_doc_edit", "resolve_comment", "sheet_chart"})
HISTORY_PAGE_SIZE = 20
REVERT_WAIT_MS = 15_000


def needs_confirmation(tool_name: str, tool_input: Mapping[str, object]) -> bool:
    if tool_name in UNCONFIRMED_TOOLS:
        return False
    if tool_name == "edit_doc":
        parsed = parse_update(tool_input)
        return isinstance(parsed, Err) or parsed.value.command in CONFIRMED_EDIT_COMMANDS
    if tool_name == "sheet_write":
        return _text(tool_input, "mode") != "append"
    if tool_name == "doc_diagram":
        return bool(_text(tool_input, "whiteboard_token"))
    return True


def history_list_argv(doc: str, *, page_token: str = "") -> list[str]:
    argv = ["lark-cli", "docs", "+history-list", "--as", "user", "--doc", doc]
    argv += ["--page-size", str(HISTORY_PAGE_SIZE)]
    return argv + _optional("--page-token", page_token)


def history_revert_argv(doc: str, history_version_id: str) -> list[str]:
    return [
        "lark-cli",
        "docs",
        "+history-revert",
        "--as",
        "user",
        "--doc",
        doc,
        "--history-version-id",
        history_version_id,
        "--wait-timeout-ms",
        str(REVERT_WAIT_MS),
    ]


def revert_status_argv(doc: str, task_id: str) -> list[str]:
    return [
        "lark-cli",
        "docs",
        "+history-revert-status",
        "--as",
        "user",
        "--doc",
        doc,
        "--task-id",
        task_id,
    ]


def restore_argv(
    doc: str, content: str, *, base_revision: int, reference_map: str = ""
) -> list[str]:
    request = UpdateRequest(doc=doc, command="overwrite", content=content)
    argv = update_argv(request, base_revision=base_revision)
    return argv + _optional("--reference-map", reference_map)


def whiteboard_update_argv(whiteboard_token: str, mermaid: str) -> list[str]:
    return [
        "lark-cli",
        "docs",
        "+whiteboard-update",
        "--as",
        "user",
        "--whiteboard-token",
        whiteboard_token,
        "--input_format",
        "mermaid",
        "--overwrite",
        "--source",
        literal_value(mermaid),
    ]


def whiteboard_xml(mermaid: str) -> str:
    return f'<whiteboard type="mermaid">{escape(mermaid)}</whiteboard>'
