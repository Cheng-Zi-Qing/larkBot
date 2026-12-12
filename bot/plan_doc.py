from __future__ import annotations

import json
import subprocess
from collections.abc import Callable

from plans.journal import DocLink
from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]

LARK_CLI = "lark-cli"
COMMAND_TIMEOUT_SECONDS = 30
STDERR_EXCERPT_CHARS = 200
CREATE_FAILED = "plan_doc.create_failed"
SHARE_FAILED = "plan_doc.share_failed"
APPEND_FAILED = "plan_doc.append_failed"


class LarkPlanDoc:
    def __init__(self, *, run: CommandExecutor = subprocess.run) -> None:
        self._run = run

    def create(self, title: str, markdown: str) -> Result[DocLink]:
        ran = self._lark(
            ["docs", "+create", "--as", "bot", "--doc-format", "markdown"],
            content=markdown,
            failure=CREATE_FAILED,
        )
        if isinstance(ran, Err):
            return ran
        return _parse_created(ran.value, title)

    def share(self, document_id: str, owner_open_id: str) -> Result[None]:
        ran = self._lark(
            [
                "drive",
                "+member-add",
                "--as",
                "bot",
                "--token",
                document_id,
                "--type",
                "docx",
                "--member-type",
                "openid",
                "--member-id",
                owner_open_id,
                "--perm",
                "full_access",
                "--yes",
            ],
            failure=SHARE_FAILED,
        )
        return ran if isinstance(ran, Err) else Ok(None)

    def append(self, document_id: str, markdown: str) -> Result[None]:
        ran = self._lark(
            [
                "docs",
                "+update",
                "--as",
                "bot",
                "--doc",
                document_id,
                "--command",
                "append",
                "--doc-format",
                "markdown",
            ],
            content=markdown,
            failure=APPEND_FAILED,
        )
        return ran if isinstance(ran, Err) else Ok(None)

    def _lark(
        self, arguments: list[str], *, failure: str, content: str | None = None
    ) -> Result[str]:
        argv = [LARK_CLI, *arguments]
        if content is not None:
            argv += ["--content", literal_value(content)]
        try:
            completed = self._run(
                argv, capture_output=True, text=True, timeout=COMMAND_TIMEOUT_SECONDS, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return Err(failure, f"{type(error).__name__}: {error}")
        if completed.returncode != 0:
            stderr = (completed.stderr or "").strip()[:STDERR_EXCERPT_CHARS]
            return Err(failure, f"exit {completed.returncode}: {stderr}")
        return Ok(completed.stdout or "")


def _parse_created(stdout: str, title: str) -> Result[DocLink]:
    try:
        output = json.loads(stdout)
    except json.JSONDecodeError:
        return Err(CREATE_FAILED, f"创建「{title}」后输出不是 JSON")
    match output:
        case {"data": {"document": {"document_id": str(document_id), "url": str(url)}}}:
            return Ok(DocLink(document_id=document_id, url=url))
        case _:
            return Err(CREATE_FAILED, f"创建「{title}」后没有拿到文档 id 和链接")
