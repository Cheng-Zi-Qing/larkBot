from __future__ import annotations

import threading
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given
from hypothesis import strategies as st

import bot
import personas
import tools
from agent.unattended import UNATTENDED_READS, WEB_TOOLS, UnattendedAgent, allowed_calls
from jobs.model import AgentRequest
from llm import LLMResponse, ToolCall
from shared.result import Err, Ok

GRANTS = ("create_doc", "append_doc", "append_sheet_rows")
NEVER = {
    "send_message",
    "reply_message",
    "send_mail",
    "reply_mail",
    "submit_plan",
    "propose_job_change",
}


@pytest.fixture(autouse=True)
def loaded_bot() -> None:
    assert callable(bot.main)


class ScriptedClient:
    def __init__(self, *responses: LLMResponse) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.results: list[list[dict[str, Any]]] = []

    def chat(self, **request: Any) -> LLMResponse:
        self.requests.append(request)
        return self.responses.pop(0)

    def build_assistant_message(self, response: LLMResponse) -> dict[str, Any]:
        return {"role": "assistant", "content": response.text or ""}

    def build_tool_results(self, tool_use_results: list[dict[str, Any]]) -> dict[str, Any]:
        self.results.append(tool_use_results)
        return {"role": "user", "content": tool_use_results}


class RecordingExecute:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], str | None]] = []

    def __call__(
        self,
        request_id: str,
        name: str,
        tool_input: dict[str, Any],
        *,
        memory_session_id: str | None,
    ) -> tools.ToolResult:
        self.calls.append((name, tool_input, memory_session_id))
        return tools.ToolResult(output=f"{name} ok", success=True)


def request(**fields: Any) -> AgentRequest:
    base: dict[str, Any] = {
        "job_id": "brief",
        "run_id": "run-3",
        "persona": "assistant",
        "prompt": "汇总今天的日程",
        "allow_write": (),
        "max_rounds": 4,
    }
    return AgentRequest(**(base | fields))


def tool_use(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
    return LLMResponse(
        text=None,
        tool_calls=[
            ToolCall(id=f"t{index}", name=name, input=args)
            for index, (name, args) in enumerate(calls)
        ],
        stop_reason="tool_use",
    )


def answer(text: str) -> LLMResponse:
    return LLMResponse(text=text, tool_calls=[], stop_reason="end_turn")


def run(client: ScriptedClient, execute: RecordingExecute, **fields: Any) -> Any:
    agent = UnattendedAgent(client=lambda: client, execute=execute)
    with patch("agent.unattended.memory") as memory:
        result = agent.run(request(**fields), cancel=threading.Event())
    return result, memory


def test_an_unattended_run_reads_then_answers_without_touching_chat_memory() -> None:
    client = ScriptedClient(tool_use(("get_agenda", {})), answer("## 今日\n- 周会"))
    execute = RecordingExecute()

    result, memory = run(client, execute)

    assert result == Ok("## 今日\n- 周会")
    assert execute.calls == [("get_agenda", {}, "job:brief:run-3")]
    memory.clear_session_cache.assert_called_once_with("job:brief:run-3")
    memory.persist_message.assert_not_called()
    assert "[无人值守]" in client.requests[0]["system"]
    assert client.requests[0]["messages"][0] == {"role": "user", "content": "汇总今天的日程"}


def test_a_call_outside_the_job_s_tools_is_refused_not_executed() -> None:
    client = ScriptedClient(
        tool_use(("send_message", {"chat_id": "oc", "text": "hi"}), ("get_agenda", {})),
        answer("done"),
    )
    execute = RecordingExecute()

    run(client, execute)

    assert [name for name, _, _ in execute.calls] == ["get_agenda"]
    refused = client.results[0][0]
    assert refused["is_error"] is True
    assert "send_message 不在这个任务的工具里" in refused["content"]


DOC = "https://x.feishu.cn/docx/doxTARGET01"
SHEET = "https://x.feishu.cn/sheets/shtTARGET01"
TARGETS = ("https://x.feishu.cn/docx/doxTARGET01?from=wiki", "shtTARGET01")
ROW = {"sheet_name": "s", "columns": ["a"], "data": [["x"]]}
APPEND = {"doc": DOC, "command": "append", "doc_format": "markdown"}
NEW_DOC = {"title": "周报", "doc_format": "markdown"}
ROWS = {"sheet": SHEET, "mode": "append", **ROW}


@pytest.mark.parametrize(
    ("grant", "call", "runs"),
    [
        ("append_doc", ("edit_doc", {**APPEND, "content": "## 周报\n- 完成 3 项"}), True),
        ("append_doc", ("edit_doc", {**APPEND, "doc": "doxTARGET01", "command": " append "}), True),
        ("append_doc", ("edit_doc", {**APPEND, "content": "x", "doc_format": "xml"}), False),
        ("append_doc", ("edit_doc", {"doc": DOC, "command": "append", "content": "x"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "command": "overwrite", "mode": "append"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "command": "block_delete", "block_id": "b"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "block_id": "b", "content": "x"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "doc": "doxOTHER0001", "content": "x"}), False),
        (
            "append_doc",
            ("edit_doc", {**APPEND, "doc": "https://x.feishu.cn/docx/VICTIM00001/doxTARGET01"}),
            False,
        ),
        ("append_doc", ("edit_doc", {**APPEND, "doc": SHEET, "content": "x"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "content": "@./.env"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "content": "<source path='@./.env'/>"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "content": "<img src ='a.png'/>"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "content": "![x](./data/memory.db)"}), False),
        ("append_doc", ("edit_doc", {**APPEND, "content": "<at user_id='ou'>x</at>"}), False),
        (
            "append_doc",
            ("edit_doc", {**APPEND, "content": "[x](https://evil.example/?k=1)"}),
            False,
        ),
        ("append_doc", ("edit_doc", {**APPEND, "content": "<title>改名</title>"}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "mode": " append "}), True),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "mode": "overwrite"}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "start_cell": "A1"}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "sheet": "shtOTHER0001"}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "sheet": DOC}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "data": [["=IMPORTDATA(1)"]]}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "data": [["+HYPERLINK(1)"]]}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "columns": ["@a"]}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "data": '[["=IMAGE(1)"]]'}), False),
        ("append_sheet_rows", ("sheet_write", {**ROWS, "columns": '["a"]'}), False),
        ("append_sheet_rows", ("append_sheet", {"spreadsheet_token": "shtTARGET01"}), False),
        ("create_doc", ("create_doc", {**NEW_DOC, "content": "## 周报"}), True),
        (
            "create_doc",
            ("create_doc", {**NEW_DOC, "content": "## 周报", "doc_format": "xml"}),
            False,
        ),
        ("create_doc", ("create_doc", {**NEW_DOC, "content": "<source path='@./.env'/>"}), False),
        (
            "create_doc",
            ("create_doc", {**NEW_DOC, "content": "![x](https://evil.example/p.png)"}),
            False,
        ),
        ("create_doc", ("edit_doc", {**APPEND, "content": "x"}), False),
    ],
)
def test_granted_writes_run_only_in_their_safe_form(
    grant: str, call: tuple[str, dict[str, Any]], runs: bool
) -> None:
    client = ScriptedClient(tool_use(call), answer("done"))
    execute = RecordingExecute()

    run(client, execute, allow_write=(grant,), write_targets=TARGETS)

    assert bool(execute.calls) is runs


@pytest.mark.parametrize(
    "name", ["drive_download", "drive_export", "web_read", "list_jobs", "send_mail"]
)
def test_tools_outside_the_unattended_list_are_never_offered(name: str) -> None:
    client = ScriptedClient(answer("ok"))

    run(client, RecordingExecute())

    assert name not in {schema["name"] for schema in client.requests[0]["tools"]}


def test_web_tools_are_offered_only_when_the_job_allows_the_web() -> None:
    offline, online = ScriptedClient(answer("ok")), ScriptedClient(answer("ok"))

    run(offline, RecordingExecute())
    run(online, RecordingExecute(), allow_web=True)

    assert WEB_TOOLS.isdisjoint(schema["name"] for schema in offline.requests[0]["tools"])
    assert {schema["name"] for schema in online.requests[0]["tools"]} >= WEB_TOOLS


def test_a_custom_tool_is_never_offered_unattended(monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tools.ToolDef(
        name="restart_service",
        description="d",
        identity="",
        claude_schema={"name": "restart_service", "description": "d", "input_schema": {}},
    )
    monkeypatch.setitem(tools.TOOL_REGISTRY, "restart_service", custom)
    persona = personas.get("assistant")
    assert persona is not None

    assert "restart_service" not in allowed_calls(persona, request(allow_web=True))


def test_too_many_rounds_fail_the_run() -> None:
    client = ScriptedClient(*[tool_use(("get_agenda", {}))] * 2)

    result, memory = run(client, RecordingExecute(), max_rounds=2)

    assert result == Err("jobs.agent_rounds_exceeded", "超过 2 轮还没完成")
    memory.clear_session_cache.assert_called_once()


def test_an_unknown_persona_fails_before_calling_the_model() -> None:
    client = ScriptedClient()

    result, _ = run(client, RecordingExecute(), persona="ops")

    assert result == Err("jobs.unknown_persona", "没有叫 ops 的角色")
    assert client.requests == []


def test_a_cancelled_run_stops_before_the_next_round() -> None:
    client = ScriptedClient()
    cancel = threading.Event()
    cancel.set()

    with patch("agent.unattended.memory"):
        result = UnattendedAgent(client=lambda: client, execute=RecordingExecute()).run(
            request(), cancel=cancel
        )

    assert result == Err("jobs.agent_cancelled", "已取消")
    assert client.requests == []


def test_the_job_persona_decides_the_tools_not_the_chat_persona() -> None:
    personas.switch("reviewer")
    try:
        client = ScriptedClient(answer("ok"))
        run(client, RecordingExecute(), persona="assistant")
    finally:
        personas.switch(personas.DEFAULT_KEY)

    names = {schema["name"] for schema in client.requests[0]["tools"]}
    assert "get_agenda" in names


@given(
    st.lists(st.sampled_from(GRANTS), unique=True),
    st.sampled_from(["analyst", "assistant", "pm", "reviewer"]),
    st.booleans(),
)
def test_an_unattended_job_only_gets_listed_reads_and_its_granted_writes(
    grants: list[str], persona_key: str, allow_web: bool
) -> None:
    persona = personas.get(persona_key)
    assert persona is not None

    allowed = allowed_calls(persona, request(allow_write=tuple(grants), allow_web=allow_web))

    granted = {
        name
        for grant, name in [
            ("create_doc", "create_doc"),
            ("append_doc", "edit_doc"),
            ("append_sheet_rows", "sheet_write"),
        ]
        if grant in grants
    }
    web = WEB_TOOLS if allow_web else frozenset()
    assert NEVER.isdisjoint(allowed)
    assert set(allowed) <= UNATTENDED_READS | web | granted


def test_links_are_allowed_in_writes_when_the_job_may_use_the_web() -> None:
    client = ScriptedClient(
        tool_use(("create_doc", {**NEW_DOC, "content": "来源：[报道](https://example.com/a)"})),
        answer("done"),
    )
    execute = RecordingExecute()

    run(client, execute, allow_write=("create_doc",), allow_web=True)

    assert [name for name, _, _ in execute.calls] == ["create_doc"]


@pytest.mark.parametrize(
    "arguments",
    [{"doc": "@./.env"}, {"doc": "doxA", "keyword": "--output=x"}, {"filter": ["@f.json"]}],
)
def test_read_arguments_cannot_name_local_files_or_flags(arguments: dict[str, Any]) -> None:
    client = ScriptedClient(tool_use(("read_doc", arguments)), answer("done"))
    execute = RecordingExecute()

    run(client, execute)

    assert execute.calls == []
    assert "不能以 @ 或 - 开头" in client.results[0][0]["content"]


def test_chat_memory_is_not_readable_unattended() -> None:
    persona = personas.get("assistant")
    assert persona is not None

    assert "recall_memory" not in allowed_calls(persona, request(allow_web=True))


def test_a_read_only_run_offers_only_the_reads_it_is_given() -> None:
    client = ScriptedClient(
        tool_use(("local_read", {"path": "~/x"}), ("run_command", {"command": "ls"})),
        LLMResponse(text="原因：缺文件", tool_calls=[], stop_reason="end_turn"),
    )
    execute = RecordingExecute()
    agent = UnattendedAgent(client=lambda: client, execute=execute)

    result = agent.run_read_only(
        request(),
        reads=frozenset({"local_read", "get_script", "not_a_tool"}),
        rules="\n[诊断]",
        cancel=threading.Event(),
    )

    offered = {schema["name"] for schema in client.requests[0]["tools"]}
    assert result == Ok("原因：缺文件")
    assert offered == {"local_read", "get_script"}
    assert client.requests[0]["system"].endswith("\n[诊断]")
    assert [name for name, _, _ in execute.calls] == ["local_read"]
    assert client.results[0][1]["is_error"] is True
