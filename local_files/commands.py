from __future__ import annotations

import functools
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from local_files.policy import LocalAccess
from local_files.reader import checked_directory
from shared import cancellation, group_process
from shared.hidden_text import has_invisible_characters
from shared.result import Err, Ok, Result

SHELL = "/bin/zsh"
INHERITED_ENV_NAMES = ("PATH", "HOME", "LANG")
DEFAULT_TIMEOUT_MINUTES = 5
MAX_TIMEOUT_MINUTES = 30
OUTPUT_TAIL_CHARS = 8000
OUTPUT_TAIL_BYTES = 4 * OUTPUT_TAIL_CHARS
MAX_COMMAND_CHARS = 4000
MAX_COMMAND_LINES = 40
LONG_GAPS = ("\n\n\n", " " * 40)
TAIL_SCRIPT = f'eval "$1" 2>&1 | tail -c {OUTPUT_TAIL_BYTES}; exit ${{pipestatus[1]}}'
COMMAND_VERB = "执行命令"


@dataclass(frozen=True)
class CommandRequest:
    command: str
    cwd: Path
    timeout_minutes: int

    @property
    def verb(self) -> str:
        return COMMAND_VERB


def parse_request(access: LocalAccess, tool_input: Mapping[str, object]) -> Result[CommandRequest]:
    command = tool_input.get("command")
    if not isinstance(command, str) or not command.strip():
        return Err("local.bad_command", "command 要是非空的命令")
    problem = _command_problem(command.strip())
    if problem is not None:
        return problem
    minutes = _timeout_minutes(tool_input.get("timeout_minutes", DEFAULT_TIMEOUT_MINUTES))
    if isinstance(minutes, Err):
        return minutes
    cwd = _working_directory(access, str(tool_input.get("cwd") or "~"))
    if isinstance(cwd, Err):
        return cwd
    return Ok(CommandRequest(command.strip(), cwd.value, minutes.value))


def _timeout_minutes(minutes: object) -> Result[int]:
    if not isinstance(minutes, int) or isinstance(minutes, bool):
        return Err("local.bad_command", "timeout_minutes 要是整数")
    if not 1 <= minutes <= MAX_TIMEOUT_MINUTES:
        return Err("local.bad_command", f"timeout_minutes 要在 1 到 {MAX_TIMEOUT_MINUTES} 之间")
    return Ok(minutes)


def _working_directory(access: LocalAccess, path_text: str) -> Result[Path]:
    cwd = checked_directory(access, path_text)
    if isinstance(cwd, Ok) and (has_invisible_characters(str(cwd.value)) or "`" in str(cwd.value)):
        return Err("local.bad_command", "执行目录的名字里有反引号或看不见的字符，换一个目录")
    return cwd


def _command_problem(command: str) -> Err | None:
    if has_invisible_characters(command):
        return Err("local.hidden_characters", "命令里不能有看不见的控制字符或格式字符")
    if len(command) > MAX_COMMAND_CHARS:
        return Err("local.bad_command", f"命令不能超过 {MAX_COMMAND_CHARS} 个字符")
    if command.count("\n") >= MAX_COMMAND_LINES:
        return Err("local.bad_command", f"命令不能超过 {MAX_COMMAND_LINES} 行，长的写成脚本")
    if any(gap in command for gap in LONG_GAPS):
        return Err("local.bad_command", "命令里不能有成片的空行或空格")
    return None


@dataclass(frozen=True)
class CommandOutcome:
    exit_code: int | None
    text: str

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0


def run(request: CommandRequest, *, parent_env: Mapping[str, str] = os.environ) -> CommandOutcome:
    environment = {name: parent_env[name] for name in INHERITED_ENV_NAMES if name in parent_env}
    popen = functools.partial(
        subprocess.Popen, cwd=request.cwd, env=environment, encoding="utf-8", errors="replace"
    )
    argv = [SHELL, "-c", TAIL_SCRIPT, SHELL, request.command]
    try:
        completed = group_process.run(
            argv,
            timeout_seconds=request.timeout_minutes * 60,
            cancel_event=cancellation.current(),
            popen=popen,
        )
    except group_process.RunCancelledError:
        return CommandOutcome(None, "已取消，命令被停止")
    except subprocess.TimeoutExpired:
        return CommandOutcome(None, f"超过 {request.timeout_minutes} 分钟没跑完，已停止")
    except OSError as error:
        return CommandOutcome(None, f"启动失败：{error}")
    output = (completed.stdout or "") + (completed.stderr or "")
    tail = output[-OUTPUT_TAIL_CHARS:]
    cut = (
        f"（输出较长，只保留最后 {len(tail)} 个字符）\n"
        if len(tail) < len(output) or len(output.encode()) >= OUTPUT_TAIL_BYTES
        else ""
    )
    text = f"退出码 {completed.returncode}\n{cut}{tail or '（没有输出）'}"
    return CommandOutcome(completed.returncode, text)
