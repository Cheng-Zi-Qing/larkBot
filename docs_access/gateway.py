from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

import config
from shared import cancellation, group_process
from shared.result import Err, Ok, Result

CLI_FAILED = "docs.cli_failed"
STDERR_EXCERPT_CHARS = 300

type RunCommand = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def run_cancellable(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return group_process.run(
        argv, timeout_seconds=config.TOOL_TIMEOUT, cancel_event=cancellation.current()
    )


class LarkDocs:
    def __init__(self, *, run: RunCommand = run_cancellable) -> None:
        self._run = run

    def call(self, argv: Sequence[str]) -> Result[dict[str, Any]]:
        try:
            completed = self._run(argv)
        except subprocess.TimeoutExpired:
            return Err(CLI_FAILED, f"lark-cli 超时（{config.TOOL_TIMEOUT} 秒）")
        except OSError as error:
            return Err(CLI_FAILED, f"lark-cli 运行不了：{error}")
        return parse_reply(completed)


def parse_reply(completed: subprocess.CompletedProcess[str]) -> Result[dict[str, Any]]:
    try:
        reply = json.loads(completed.stdout)
    except json.JSONDecodeError:
        detail = (completed.stderr or completed.stdout)[:STDERR_EXCERPT_CHARS]
        return Err(CLI_FAILED, f"lark-cli 没有返回 JSON（退出码 {completed.returncode}）：{detail}")
    if not isinstance(reply, dict):
        return Err(CLI_FAILED, "lark-cli 返回的不是 JSON 对象")
    if reply.get("ok") is not True:
        error = reply.get("error")
        message = error.get("message") if isinstance(error, dict) else None
        return Err(CLI_FAILED, str(message or completed.stderr[:STDERR_EXCERPT_CHARS] or reply))
    data = reply.get("data")
    return Ok(data if isinstance(data, dict) else {})
