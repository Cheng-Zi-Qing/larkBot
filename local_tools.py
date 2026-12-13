from __future__ import annotations

from pathlib import Path
from typing import Any

import config
from bot import job_control
from local_files import commands, reader
from local_files.policy import LocalAccess
from local_files.redact import redact
from shared.result import Err, Result
from tools import ToolDef, _schema, register

LIST_GUIDE = "列出本机一个目录下的文件和子目录（默认用户目录）。含密钥、凭据的文件不显示。"
SEARCH_GUIDE = (
    "在本机一个目录下按文件名（name_glob，如 *.py）或内容（contains，不分大小写）找文件，"
    "最多返回 50 条。跳过 node_modules、.venv 和含密钥、凭据的文件。"
)
READ_GUIDE = (
    "读本机一个文本文件，带行号，默认从第 1 行读 400 行。.env、私钥、~/.ssh、~/.config 等"
    "含密钥或凭据的文件不能读。"
)
RUN_GUIDE = (
    "提议在本机执行一条 shell 命令（zsh）。不会马上执行："
    "会给用户发一张确认卡片，上面有完整命令和目录，"
    "用户点按钮或回复卡片上的确认码后系统才执行，结果用卡片发给用户。只继承 PATH、HOME、LANG。"
    "只在用户要求、或和用户讨论好要这样修的时候用；查信息用 local_read、local_search，不要跑命令。"
)
RESULTS_GUIDE = "查看最近几条已确认执行的命令的退出码和输出末尾。"
DISABLED_REPLY = "确认功能没有启用（定时任务没有启用），不能执行命令"


def local_list(tool_input: dict[str, Any]) -> str:
    return _text(reader.list_directory(_access(), str(tool_input.get("path") or "~")))


def local_search(tool_input: dict[str, Any]) -> str:
    return _text(
        reader.search(
            _access(),
            str(tool_input.get("path") or "~"),
            name_glob=str(tool_input.get("name_glob") or ""),
            contains=str(tool_input.get("contains") or ""),
        )
    )


def local_read(tool_input: dict[str, Any]) -> str:
    return _text(
        reader.read_file(
            _access(),
            str(tool_input.get("path") or ""),
            start_line=_number(tool_input.get("start_line"), 1),
            max_lines=_number(tool_input.get("max_lines"), reader.DEFAULT_READ_LINES),
        )
    )


def run_command(tool_input: dict[str, Any], context: dict[str, Any] | None = None) -> str:
    control = job_control.installed()
    if control is None:
        return DISABLED_REPLY
    request = commands.parse_request(_access(), tool_input)
    if isinstance(request, Err):
        return _text(request)
    return control.propose_command(str((context or {}).get("chat_id") or ""), request.value)


def get_command_results(tool_input: dict[str, Any]) -> str:
    control = job_control.installed()
    return DISABLED_REPLY if control is None else control.command_results()


def _access() -> LocalAccess:
    return LocalAccess(
        home=Path.home().resolve(),
        roots=config.LOCAL_READ_ROOTS,
        private_paths=config.LOCAL_PRIVATE_PATHS,
    )


def _text(result: Result[str]) -> str:
    if isinstance(result, Err):
        raise ValueError(f"{result.code}: {result.message}")
    return redact(result.value)


def _number(value: object, default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


PATH_PROPERTY = {"type": "string", "description": "Absolute path, ~/..., or relative to home"}

register(
    ToolDef(
        name="local_list",
        area="local",
        description=LIST_GUIDE,
        identity="",
        label="查看本机目录",
        claude_schema=_schema("local_list", LIST_GUIDE, {"path": PATH_PROPERTY}),
        python_func=local_list,
    )
)

register(
    ToolDef(
        name="local_search",
        area="local",
        description=SEARCH_GUIDE,
        identity="",
        label="搜索本机文件",
        claude_schema=_schema(
            "local_search",
            SEARCH_GUIDE,
            {
                "path": PATH_PROPERTY,
                "name_glob": {"type": "string", "description": "File name pattern, e.g. *.mjs"},
                "contains": {"type": "string", "description": "Text the file must contain"},
            },
        ),
        python_func=local_search,
    )
)

register(
    ToolDef(
        name="local_read",
        area="local",
        description=READ_GUIDE,
        identity="",
        label="读取本机文件",
        claude_schema=_schema(
            "local_read",
            READ_GUIDE,
            {
                "path": PATH_PROPERTY,
                "start_line": {"type": "integer", "description": "First line, from 1"},
                "max_lines": {"type": "integer", "description": "At most 1000"},
            },
            ["path"],
        ),
        python_func=local_read,
    )
)

register(
    ToolDef(
        name="run_command",
        area="local",
        description=RUN_GUIDE,
        identity="",
        label="提议执行本机命令",
        claude_schema=_schema(
            "run_command",
            RUN_GUIDE,
            {
                "command": {
                    "type": "string",
                    "description": "zsh command, at most 40 lines; put longer work in a script",
                },
                "cwd": {"type": "string", "description": "Working directory; default home"},
                "timeout_minutes": {"type": "integer", "description": "1 to 30, default 5"},
            },
            ["command", "cwd"],
        ),
        python_func=run_command,
    )
)

register(
    ToolDef(
        name="get_command_results",
        area="local",
        description=RESULTS_GUIDE,
        identity="",
        label="查看命令结果",
        claude_schema=_schema("get_command_results", RESULTS_GUIDE, {}),
        python_func=get_command_results,
    )
)
