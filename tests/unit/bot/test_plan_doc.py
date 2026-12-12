from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from bot.plan_doc import LarkPlanDoc
from plans.journal import DocLink
from shared.result import Err, Ok

OWNER = "ou_owner"
DOC_ID = "doxcn1"
DOC_URL = "https://x.feishu.cn/docx/doxcn1"
CREATED_OUTPUT = json.dumps(
    {"ok": True, "data": {"document": {"document_id": DOC_ID, "url": DOC_URL}}}
)


@dataclass
class ScriptedLarkCli:
    stdout: str = ""
    returncode: int = 0
    error: Exception | None = None
    calls: list[list[str]] = field(default_factory=list)
    options: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        self.options.append(options)
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, "denied")


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_create_makes_a_markdown_doc_as_the_bot_and_returns_its_link() -> None:
    cli = ScriptedLarkCli(stdout=CREATED_OUTPUT)

    created = LarkPlanDoc(run=cli).create("执行计划", "# 执行计划\n\n说明")

    assert created == Ok(DocLink(document_id=DOC_ID, url=DOC_URL))
    [argv] = cli.calls
    assert argv[:3] == ["lark-cli", "docs", "+create"]
    assert flag_value(argv, "--as") == "bot"
    assert flag_value(argv, "--doc-format") == "markdown"
    assert flag_value(argv, "--content") == "# 执行计划\n\n说明"
    assert cli.options[0]["timeout"] > 0
    assert cli.options[0]["check"] is False


@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        json.dumps({"ok": True, "data": {}}),
        json.dumps({"ok": True, "data": {"document": {"document_id": DOC_ID}}}),
        json.dumps([1, 2]),
    ],
)
def test_create_rejects_output_without_a_document(stdout: str) -> None:
    created = LarkPlanDoc(run=ScriptedLarkCli(stdout=stdout)).create("t", "x")

    assert isinstance(created, Err)
    assert created.code == "plan_doc.create_failed"


def test_create_reports_a_failed_command() -> None:
    created = LarkPlanDoc(run=ScriptedLarkCli(returncode=1)).create("t", "x")

    assert isinstance(created, Err)
    assert created.code == "plan_doc.create_failed"
    assert "denied" in created.message


def test_share_grants_the_owner_full_access() -> None:
    cli = ScriptedLarkCli()

    assert LarkPlanDoc(run=cli).share(DOC_ID, OWNER) == Ok(None)

    [argv] = cli.calls
    assert argv[:3] == ["lark-cli", "drive", "+member-add"]
    assert flag_value(argv, "--as") == "bot"
    assert flag_value(argv, "--token") == DOC_ID
    assert flag_value(argv, "--type") == "docx"
    assert flag_value(argv, "--member-type") == "openid"
    assert flag_value(argv, "--member-id") == OWNER
    assert flag_value(argv, "--perm") == "full_access"
    assert "--yes" in argv


def test_share_reports_a_failed_command() -> None:
    shared = LarkPlanDoc(run=ScriptedLarkCli(returncode=2)).share(DOC_ID, OWNER)

    assert isinstance(shared, Err)
    assert shared.code == "plan_doc.share_failed"


def test_append_adds_markdown_to_the_end_of_the_doc() -> None:
    cli = ScriptedLarkCli()

    assert LarkPlanDoc(run=cli).append(DOC_ID, "## #1 · 待确认") == Ok(None)

    [argv] = cli.calls
    assert argv[:3] == ["lark-cli", "docs", "+update"]
    assert flag_value(argv, "--as") == "bot"
    assert flag_value(argv, "--doc") == DOC_ID
    assert flag_value(argv, "--command") == "append"
    assert flag_value(argv, "--doc-format") == "markdown"
    assert flag_value(argv, "--content") == "## #1 · 待确认"


def test_append_keeps_text_that_looks_like_a_file_reference_literal() -> None:
    cli = ScriptedLarkCli()

    LarkPlanDoc(run=cli).append(DOC_ID, "@secrets.txt")

    assert flag_value(cli.calls[0], "--content") != "@secrets.txt"
    assert flag_value(cli.calls[0], "--content").endswith("@secrets.txt")


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("lark-cli", 30), FileNotFoundError("lark-cli")]
)
def test_append_reports_a_command_that_cannot_run(error: Exception) -> None:
    appended = LarkPlanDoc(run=ScriptedLarkCli(error=error)).append(DOC_ID, "x")

    assert isinstance(appended, Err)
    assert appended.code == "plan_doc.append_failed"
