from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import config
import tools
from agent.gate import RoundType, classify_round, describe_tool_action
from agent.loop import _pending_actions_text
from agent.planner import PlanState
from docs_access import collab_tools
from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.tools import DocToolError
from workflows import match
from workflows.prd import _save_step, _template_steps

DOC = "https://x.feishu.cn/docx/doxcnABC"


class ScriptedCli:
    def __init__(self, *replies: dict[str, Any]) -> None:
        self.calls: list[list[str]] = []
        self._replies = list(replies)

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, json.dumps(self._replies.pop(0)), "")


def ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


@pytest.mark.parametrize(
    ("tool", "tool_input", "command"),
    [
        (collab_tools.list_document_comments, {"doc": DOC}, "+list-comments"),
        (collab_tools.add_document_comment, {"doc": DOC, "text": "t"}, "+add-comment"),
        (
            collab_tools.reply_document_comment,
            {"doc": DOC, "comment_id": "c", "text": "t"},
            "+add-reply",
        ),
        (
            collab_tools.resolve_document_comment,
            {"doc": DOC, "comment_id": "c"},
            "+resolve-comment",
        ),
        (collab_tools.copy_document, {"source": DOC, "name": "n"}, "+copy"),
        (collab_tools.list_document_members, {"doc": DOC}, "+member-list"),
    ],
)
def test_each_tool_calls_its_command_and_returns_the_data(
    tool: Any, tool_input: dict[str, str], command: str
) -> None:
    cli = ScriptedCli(ok({"items": [1]}))

    output = tool(tool_input, docs=LarkDocs(run=cli))

    assert cli.calls[0][2] == command
    assert json.loads(output) == {"data": {"items": [1]}}


def test_listing_all_comments_is_opt_in() -> None:
    cli = ScriptedCli(ok({}), ok({}))

    collab_tools.list_document_comments({"doc": DOC}, docs=LarkDocs(run=cli))
    collab_tools.list_document_comments(
        {"doc": DOC, "unresolved_only": False}, docs=LarkDocs(run=cli)
    )

    assert "false" in cli.calls[0]
    assert "all" in cli.calls[1]


def test_a_grant_reports_who_got_what() -> None:
    cli = ScriptedCli(ok({"member": {"member_id": "ou_1"}}))

    output = collab_tools.add_document_member(
        {"doc": DOC, "member_id": "ou_1", "permission": "edit"}, docs=LarkDocs(run=cli)
    )

    assert "可编辑" in json.loads(output)["data"]["granted"]


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        (collab_tools.add_document_comment, {"doc": DOC}),
        (collab_tools.reply_document_comment, {"doc": DOC, "text": "t"}),
        (collab_tools.copy_document, {"source": DOC}),
        (collab_tools.add_document_member, {"doc": DOC, "member_id": "x", "permission": "owner"}),
    ],
)
def test_incomplete_requests_never_reach_the_cli(tool: Any, tool_input: dict[str, str]) -> None:
    cli = ScriptedCli()

    with pytest.raises(DocToolError):
        tool(tool_input, docs=LarkDocs(run=cli))

    assert cli.calls == []


def test_a_cli_failure_surfaces_its_message() -> None:
    cli = ScriptedCli({"ok": False, "error": {"message": "no permission"}})

    with pytest.raises(DocToolError, match="no permission"):
        collab_tools.list_document_members({"doc": DOC}, docs=LarkDocs(run=cli))


def test_the_registered_comment_tool_runs_through_the_registry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    cli = ScriptedCli(ok({"comment_id": "c9"}))
    monkeypatch.setattr(doc_tools._Defaults, "docs", LarkDocs(run=cli))

    result = tools.execute_tool(
        "req_c", "add_comment", {"doc": DOC, "text": "请补充", "block_id": "b"}
    )

    assert result.success is True
    assert "c9" in result.output


def call(name: str, arguments: dict[str, str]) -> Any:
    return SimpleNamespace(id="t1", name=name, input=arguments)


@pytest.mark.parametrize(
    ("name", "arguments", "disposition"),
    [
        ("add_comment", {"doc": DOC, "text": "t"}, RoundType.HITL_PAUSE),
        ("reply_comment", {"doc": DOC, "comment_id": "c", "text": "t"}, RoundType.HITL_PAUSE),
        ("add_doc_member", {"doc": DOC, "member_id": "ou_1"}, RoundType.HITL_PAUSE),
        ("copy_doc", {"source": DOC, "name": "n"}, RoundType.HITL_PAUSE),
        ("resolve_comment", {"doc": DOC, "comment_id": "c"}, RoundType.TOOL_EXEC),
        ("list_comments", {"doc": DOC}, RoundType.TOOL_EXEC),
    ],
)
def test_visible_collaboration_writes_need_confirmation(
    name: str, arguments: dict[str, str], disposition: RoundType
) -> None:
    plan = PlanState(steps=["处理评论"], confirmed=True, total_steps=1)

    assert classify_round([call(name, arguments)], plan, set(), []) is disposition


def test_a_sharing_confirmation_names_the_person_and_permission() -> None:
    text = describe_tool_action(
        "add_doc_member",
        {"doc": DOC, "member_id": "a@x.com", "member_type": "email", "permission": "edit"},
        "update",
    )

    assert "a@x.com" in text
    assert "可编辑" in text
    assert "邮箱" in text


@pytest.mark.parametrize(
    ("message", "persona", "workflow_id"),
    [
        ("帮我审阅这篇文档", "reviewer", "doc_comment_review"),
        ("把意见加评论到文档里", "reviewer", "doc_comment_review"),
        ("帮我审阅这篇", "reviewer", "doc_comment_review"),
        ("帮我审一下这篇报告", "reviewer", "report_review"),
        ("处理评论", "pm", "resolve_comments"),
        ("看看这篇的未解决评论", "pm", "resolve_comments"),
        ("写个 prd", "pm", "prd"),
    ],
)
def test_comment_workflows_are_matched(message: str, persona: str, workflow_id: str) -> None:
    found = match(message, persona)

    assert found is not None
    assert found.id == workflow_id


def test_a_configured_prd_template_is_copied_then_filled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "PRD_TEMPLATE_DOC", "https://x.feishu.cn/docx/tpl")

    assert "copy_doc" in _template_steps()[0]
    assert "https://x.feishu.cn/docx/tpl" in _template_steps()[0]
    assert "edit_doc" in _save_step()


def test_without_a_template_the_prd_is_a_new_doc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "PRD_TEMPLATE_DOC", "")

    assert _template_steps() == []
    assert _save_step() == "保存为飞书文档"


@pytest.mark.parametrize(
    ("message", "persona"),
    [("分析一下应用商店的用户评论", "pm"), ("审阅这份报告", "reviewer")],
)
def test_unrelated_mentions_do_not_start_comment_workflows(message: str, persona: str) -> None:
    found = match(message, persona)

    assert found is None or found.id not in ("resolve_comments", "doc_comment_review")


@pytest.mark.parametrize("flag_value", [False, "false", "False"])
def test_all_comments_can_be_asked_for_as_text(flag_value: object) -> None:
    cli = ScriptedCli(ok({}))

    collab_tools.list_document_comments(
        {"doc": DOC, "unresolved_only": flag_value}, docs=LarkDocs(run=cli)
    )

    assert "all" in cli.calls[0]


def test_a_batched_confirmation_lists_every_call() -> None:
    single = _pending_actions_text(["创建 — 添加文档评论"])
    batch = _pending_actions_text(
        ["创建 — 评论一", "修改 — 添加文档协作者（给 用户 ou_x 可管理权限）"]
    )

    assert single == "⚠️ 即将执行: 创建 — 添加文档评论"
    assert batch.startswith("⚠️ 即将执行以下 2 项操作")
    assert "1. 创建 — 评论一" in batch
    assert "2. 修改 — 添加文档协作者（给 用户 ou_x 可管理权限）" in batch
