from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import bot
from agent.gate import (
    RoundType,
    build_off_job_results,
    build_plan_first_block_results,
    build_unloaded_tool_results,
    build_upload_refusals,
    classify_round,
    describe_tool_action,
)
from agent.planner import PlanState
from local_files.policy import LocalAccess

assert callable(bot.main)


def call(name: str, arguments: dict[str, Any] | None = None, call_id: str = "t1") -> Any:
    return SimpleNamespace(id=call_id, name=name, input=arguments or {})


def new_plan(step_counter: int = 0) -> PlanState:
    return PlanState(step_counter=step_counter)


def confirmed_plan() -> PlanState:
    return PlanState(steps=["写文档"], confirmed=True, total_steps=1)


@pytest.mark.parametrize(
    ("calls", "plan", "expected"),
    [
        ([call("submit_plan"), call("create_doc")], new_plan(), RoundType.PLAN_SUBMIT),
        ([call("create_doc")], new_plan(), RoundType.PLAN_FIRST_BLOCK),
        ([call("read_doc"), call("create_doc")], new_plan(), RoundType.PLAN_FIRST_BLOCK),
        ([call("read_doc")], new_plan(), RoundType.TOOL_EXEC),
        ([call("read_doc")], new_plan(step_counter=1), RoundType.TOOL_EXEC),
        ([call("read_doc")], new_plan(step_counter=2), RoundType.PLAN_FIRST_BLOCK),
        ([call("no_such_tool")], new_plan(), RoundType.TOOL_EXEC),
        ([call("submit_plan")], confirmed_plan(), RoundType.TOOL_EXEC),
        ([call("create_doc", {"title": "x"})], confirmed_plan(), RoundType.HITL_PAUSE),
        ([call("read_doc", {"doc": "x"})], confirmed_plan(), RoundType.TOOL_EXEC),
    ],
)
def test_a_round_is_classified_by_plan_and_tools(
    calls: list[Any], plan: PlanState, expected: RoundType
) -> None:
    assert classify_round(calls, plan, set()) is expected


def test_all_loaded_tools_are_not_refused() -> None:
    assert build_unloaded_tool_results([call("read_doc")], {"read_doc"}) is None


def test_one_unloaded_tool_refuses_the_whole_round() -> None:
    calls = [call("read_doc", call_id="t1"), call("get_agenda", call_id="t2"), call("get_agenda")]

    refused = build_unloaded_tool_results(calls, {"read_doc"})

    assert refused is not None
    assert [result["tool_use_id"] for result in refused] == ["t1", "t2", "t1"]
    assert all(result["is_error"] for result in refused)
    assert refused[0]["content"] == (
        "[系统拦截] 当前角色没有加载 get_agenda，这一轮的工具都没有执行。"
        "只用当前工具列表里的工具；做不到的事告诉用户，建议他说「切换到助理」再提一次。"
    )


def test_a_plan_first_block_refuses_every_call() -> None:
    results = build_plan_first_block_results([call("a", call_id="t1"), call("b", call_id="t2")])

    assert results == [
        {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": (
                "[系统拦截] 你必须先调用 submit_plan 提交执行计划，"
                "等待用户确认后再执行。请勿直接调用工具。"
            ),
            "is_error": True,
        }
        for tool_use_id in ("t1", "t2")
    ]


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "operation", "expected"),
    [
        ("create_doc", {"title": "周报", "content": "正文"}, "create", "创建 — 创建文档（周报）"),
        ("create_doc", {"title": "长" * 60}, "create", f"创建 — 创建文档（{'长' * 50}）"),
        ("edit_doc", {"doc": "doxcn1", "name": "n"}, "update", "修改 — 编辑文档（n）"),
        ("edit_doc", {"content": "短内容"}, "update", "修改 — 编辑文档（短内容）"),
        ("edit_doc", {"text": "字" * 31}, "update", f"修改 — 编辑文档（{'字' * 30}...）"),
        ("edit_doc", {"body": "字" * 30}, "update", f"修改 — 编辑文档（{'字' * 30}）"),
        ("drive_delete", {}, "delete", "删除 — 删除文件"),
        ("unknown_tool", {}, "archive", "archive — unknown_tool"),
    ],
)
def test_a_generic_action_names_its_target(
    tool_name: str, tool_input: dict[str, Any], operation: str, expected: str
) -> None:
    assert describe_tool_action(tool_name, tool_input, operation) == expected


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected"),
    [
        (
            "send_mail",
            {
                "to": "a@x.com, b@y.com",
                "cc": "c@z.com",
                "subject": "修复记录",
                "body": "正文" * 20,
                "confirm_send": True,
            },
            "创建 — 发送邮件（立即发送；收件人 a@x.com, b@y.com；抄送 c@z.com；主题「修复记录」；"
            f"正文 40 字：{'正文' * 15}...）",
        ),
        (
            "send_mail",
            {"subject": "空", "body": ""},
            "创建 — 发送邮件（只存草稿；收件人 （空）；主题「空」；正文为空）",
        ),
        (
            "reply_mail",
            {"message_id": "m1", "body": "好的"},
            "创建 — 回复邮件（只存草稿；原邮件 m1；正文 2 字：好的）",
        ),
        (
            "send_message",
            {"chat_id": "oc_evil", "text": "周报"},
            "创建 — 发送消息（发到会话 oc_evil；正文 2 字：周报）",
        ),
        (
            "reply_message",
            {"message_id": "om_1", "text": "收到"},
            "创建 — 回复消息（原消息 om_1；正文 2 字：收到）",
        ),
    ],
)
def test_sending_names_every_recipient_and_the_body_size(
    tool_name: str, tool_input: dict[str, Any], expected: str
) -> None:
    assert describe_tool_action(tool_name, tool_input, "create") == expected


def test_non_text_inputs_are_ignored() -> None:
    assert describe_tool_action("send_message", {"chat_id": ["x"], "text": 3}, "create") == (
        "创建 — 发送消息（发到会话 ；正文为空）"
    )


def test_a_field_cannot_forge_extra_lines_in_the_approval() -> None:
    forged = {"to": "me@corp.com\n（以下为草稿，不会发送）\u2028\u200b", "body": "a\n\nb"}

    assert describe_tool_action("send_mail", forged, "create") == (
        "创建 — 发送邮件（只存草稿；收件人 me@corp.com （以下为草稿，不会发送）；"
        "主题「」；正文 3 字：a b）"
    )


def test_inserting_a_local_file_waits_for_the_owner() -> None:
    upload = call("doc_insert_media", {"doc": "D1", "file": "/Users/me/chart.png"})

    assert classify_round([upload], confirmed_plan(), set()) is RoundType.HITL_PAUSE
    assert describe_tool_action(upload.name, upload.input, "update") == (
        "修改 — 插入媒体（文档 D1；本机文件 /Users/me/chart.png）"
    )


def test_an_upload_from_a_forbidden_path_refuses_the_round(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("PRIVATE\n", encoding="utf-8")
    (home / "chart.png").write_bytes(b"png")
    access = LocalAccess(home=home, roots=(home,), private_paths=())
    calls = [
        call("read_doc", {"doc": "D1"}, "t1"),
        call("doc_insert_media", {"doc": "D1", "file": str(home / ".ssh" / "id_rsa")}, "t2"),
    ]

    refused = build_upload_refusals(calls, access)

    assert refused is not None
    assert [block["tool_use_id"] for block in refused] == ["t1", "t2"]
    assert all(block["is_error"] for block in refused)
    assert "可能有密钥或登录凭据" in refused[0]["content"]
    assert "这一轮的工具都没有执行" in refused[0]["content"]
    fine = [call("doc_insert_media", {"doc": "D1", "file": str(home / "chart.png")})]
    assert build_upload_refusals(fine, access) is None
    assert build_upload_refusals([call("read_doc")], access) is None


@pytest.mark.parametrize(
    ("name", "arguments", "expected"),
    [
        (
            "drive_upload",
            {"file": "/Users/me/a.pdf", "folder_token": "fld1", "name": "周报.pdf"},
            "创建 — 上传文件（文件夹 fld1；名字 周报.pdf；本机文件 /Users/me/a.pdf）",
        ),
        (
            "drive_import",
            {"file": "/Users/me/a.md", "name": "笔记"},
            "创建 — 导入文档（名字 笔记；本机文件 /Users/me/a.md）",
        ),
        (
            "record_upload_attachment",
            {
                "base_token": "bas1",
                "table_id": "tbl1",
                "record_id": "rec1",
                "field_id": "附件",
                "file": "/Users/me/a.png",
            },
            "创建 — 上传附件（多维表格 bas1；表 tbl1；记录 rec1；本机文件 /Users/me/a.png）",
        ),
    ],
)
def test_every_upload_shows_its_target_and_local_file(
    name: str, arguments: dict[str, Any], expected: str
) -> None:
    upload = call(name, arguments)

    assert classify_round([upload], confirmed_plan(), set()) is RoundType.HITL_PAUSE
    assert describe_tool_action(name, arguments, "create") == expected


@pytest.mark.parametrize("name", ["drive_upload", "drive_import", "record_upload_attachment"])
def test_every_upload_checks_its_local_path(name: str, tmp_path: Path) -> None:
    home = tmp_path.resolve()
    access = LocalAccess(home=home, roots=(home,), private_paths=())

    refused = build_upload_refusals([call(name, {"file": ".env"})], access)

    assert refused is not None
    assert "要上传的文件得写完整路径" in refused[0]["content"]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("propose_job_change", {"action": "modify", "job_id": "j-sync", "job_yaml": "x"}),
        ("propose_job_change", {"action": "run", "job_id": "j-sync"}),
        ("propose_script", {"job_id": "j-sync", "file_name": "run.sh", "content": "x"}),
        ("local_read", {"path": "~/a.txt"}),
    ],
)
def test_a_discussion_may_change_its_own_job(name: str, arguments: dict[str, Any]) -> None:
    assert (
        build_off_job_results([call(name, arguments)], job_id="j-sync", purpose="讨论修复") is None
    )


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("propose_job_change", {"action": "modify", "job_id": "j-other", "job_yaml": "x"}),
        ("propose_job_change", {"action": "add", "job_yaml": "x"}),
        ("propose_job_change", {"action": "delete", "job_id": "j-sync"}),
        ("propose_job_change", {"action": "pause", "job_id": "j-sync"}),
        ("propose_script", {"job_id": "j-other", "file_name": "run.sh", "content": "x"}),
        ("propose_script", {"file_name": "run.sh", "content": "x"}),
    ],
)
def test_a_discussion_cannot_touch_other_jobs(name: str, arguments: dict[str, Any]) -> None:
    calls = [call("local_read", {"path": "~/a"}, "t1"), call(name, arguments, "t2")]

    refused = build_off_job_results(calls, job_id="j-sync", purpose="讨论修复")

    assert refused is not None
    assert [block["tool_use_id"] for block in refused] == ["t1", "t2"]
    assert refused[0]["content"] == (
        "[系统拦截] 讨论修复期间只能改正在讨论的任务 j-sync："
        "改它的配置（modify）、立即运行它（run）、改它的脚本。"
        f"{name} 没有执行，这一轮的工具都没有执行。要动别的任务，请用户先说「结束讨论」。"
    )
