from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import bot
import personas
from agent import loop, tool_limits
from agent.approvals import call_signature
from agent.diagnosis import DISCUSSION_PURPOSE, DISCUSSION_TOOLS
from agent.executor import ExecResult
from agent.planner import (
    PlanState,
    _persisted_plans,
    _plans_lock,
    approve_pending,
    awaits_answer,
)
from agent.tool_limits import ChatToolLimits
from llm import LLMResponse, ToolCall
from local_files.policy import LocalAccess
from tests.unit.agent.test_persona_binding import ScriptedClient
from tools import ToolResult

CHAT = "c-loop"
T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
SESSION = "s-loop"


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    assert callable(bot.main)
    personas.switch(personas.DEFAULT_KEY)
    with _plans_lock:
        _persisted_plans.clear()
    yield
    with _plans_lock:
        _persisted_plans.clear()
    personas.switch(personas.DEFAULT_KEY)


def tools_round(*calls: tuple[str, dict[str, Any]]) -> LLMResponse:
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


class Run(SimpleNamespace):
    reply: str
    execute_tool: MagicMock
    hist: MagicMock
    memory: MagicMock
    progress: list[tuple[Any, ...]]
    plans: list[tuple[list[str], bool]]


def run_rounds(
    client: ScriptedClient,
    *,
    message: str = "看看文档",
    messages: list[dict[str, Any]] | None = None,
    cancel_event: threading.Event | None = None,
) -> Run:
    progress: list[tuple[Any, ...]] = []
    plans: list[tuple[list[str], bool]] = []

    def on_plan(steps: list[str], *, auto_confirmed: bool) -> None:
        plans.append((list(steps), auto_confirmed))

    with (
        patch("agent.loop.llm.get_client", return_value=client),
        patch("agent.loop.memory") as memory,
        patch("agent.loop.hist") as hist,
        patch("agent.loop.logger"),
        patch("agent.executor.memory"),
        patch(
            "agent.executor.execute_tool", return_value=ToolResult(output="读到了", success=True)
        ) as execute_tool,
    ):
        reply = loop._agent_rounds(
            loop.Turn("req", CHAT, "ou_owner", SESSION, message),
            messages if messages is not None else [],
            loop.Callbacks(lambda *args: progress.append(args), on_plan, cancel_event),
        )
    return Run(
        reply=reply,
        execute_tool=execute_tool,
        hist=hist,
        memory=memory,
        progress=progress,
        plans=plans,
    )


def keep_plan(plan: PlanState) -> None:
    plan.persist(CHAT)


def test_the_final_text_is_the_reply_and_the_history_is_saved() -> None:
    client = ScriptedClient(answer("好的"))
    messages: list[dict[str, Any]] = [{"role": "user", "content": "你好"}]

    run = run_rounds(client, messages=messages)

    assert run.reply == "好的"
    run.hist.save.assert_called_once()
    assert run.hist.save.call_args.args[0] == CHAT
    assert run.hist.save.call_args.args[1][-1] == {"role": "assistant", "content": "好的"}
    run.memory.persist_message.assert_called_with(SESSION, "assistant", "好的")


def test_a_reply_hook_can_rewrite_the_reply() -> None:
    client = ScriptedClient(answer("原话"))
    with patch("agent.loop.hooks.fire", return_value=SimpleNamespace(override_output="改写")):
        run = run_rounds(client)

    assert run.reply == "改写"


def test_a_read_runs_without_a_plan() -> None:
    client = ScriptedClient(tools_round(("read_doc", {"doc": "x"})), answer("读完了"))

    run = run_rounds(client)

    assert run.reply == "读完了"
    assert run.execute_tool.call_args.args[1:3] == ("read_doc", {"doc": "x"})
    assert client.results[0][0]["is_error"] is False
    assert run.progress == []


def test_a_write_without_a_plan_is_blocked() -> None:
    client = ScriptedClient(tools_round(("create_doc", {"title": "x"})), answer("先交计划"))

    run = run_rounds(client)

    assert run.reply == "先交计划"
    run.execute_tool.assert_not_called()
    assert "你必须先调用 submit_plan" in client.results[0][0]["content"]


def test_a_read_only_plan_is_confirmed_on_the_spot() -> None:
    client = ScriptedClient(
        tools_round(("submit_plan", {"steps": ["读文档", "总结"]}), ("read_doc", {"doc": "x"})),
        tools_round(("read_doc", {"doc": "x"})),
        answer("总结好了"),
    )

    run = run_rounds(client)

    assert run.reply == "总结好了"
    assert run.plans == [(["读文档", "总结"], True)]
    assert client.results[0][0]["content"] == "计划已确认，请直接执行。"
    assert client.results[0][1]["is_error"] is True
    assert "本轮不执行其他工具" in client.results[0][1]["content"]
    assert len(run.execute_tool.call_args_list) == 1
    assert run.progress[0][0] == ["read_doc"]
    assert run.progress[0][4:] == (1, 2, ["读文档", "总结"])


def test_an_empty_plan_still_waits_for_the_owner() -> None:
    client = ScriptedClient(tools_round(("submit_plan", {"steps": []})))

    run = run_rounds(client)

    assert run.reply.startswith("以上计划包含写入操作")
    assert "等待确认中" in client.results[0][0]["content"]
    assert run.plans == []


def test_a_plan_with_writes_waits_for_the_owner() -> None:
    client = ScriptedClient(tools_round(("submit_plan", {"steps": ["创建文档"]})))

    run = run_rounds(client)

    assert run.reply == (
        "以上计划包含写入操作，确认后开始执行。\n（回复「执行」继续，或告诉我需要调整的地方）"
    )
    assert run.plans == [(["创建文档"], False)]
    assert "等待确认中" in client.results[0][0]["content"]
    assert awaits_answer(CHAT)
    run.hist.save.assert_called_once()


def test_a_high_risk_call_pauses_for_the_owner_and_runs_the_safe_ones() -> None:
    keep_plan(PlanState(steps=["写文档"], confirmed=True, total_steps=1))
    client = ScriptedClient(
        tools_round(("read_doc", {"doc": "x"}), ("create_doc", {"title": "周报"}))
    )

    run = run_rounds(client)

    assert run.reply == (
        "⚠️ 即将执行: 创建 — 创建文档（周报）\n确认后我将继续执行。\n"
        "（回复「执行」「好的」「确认」等继续，或告诉我取消/调整）"
    )
    assert [call.args[1] for call in run.execute_tool.call_args_list] == ["read_doc"]
    assert "[系统拦截-需要确认]" in client.results[0][1]["content"]
    with _plans_lock:
        saved = _persisted_plans[CHAT]
    assert saved["pending_calls"] == [call_signature("create_doc", {"title": "周报"})]


def test_an_approved_high_risk_call_runs() -> None:
    plan = PlanState(steps=["写文档"], confirmed=True, total_steps=1)
    plan.approved_calls = [call_signature("create_doc", {"title": "周报"})]
    keep_plan(plan)
    client = ScriptedClient(tools_round(("create_doc", {"title": "周报"})), answer("写好了"))

    run = run_rounds(client)

    assert run.reply == "写好了"
    assert [call.args[1] for call in run.execute_tool.call_args_list] == ["create_doc"]


def test_other_stop_reasons_go_another_round() -> None:
    client = ScriptedClient(
        LLMResponse(text="半句", tool_calls=[], stop_reason="max_tokens"), answer("完整")
    )

    run = run_rounds(client)

    assert run.reply == "完整"


def test_too_many_rounds_give_up() -> None:
    client = ScriptedClient(*[tools_round(("read_doc", {"doc": "x"})) for _ in range(3)])
    with patch("agent.loop.config.MAX_AGENT_ROUNDS", 2):
        run = run_rounds(client)

    assert run.reply == "处理轮数超限，请简化你的请求。"


def test_a_cancelled_run_stops_before_asking_the_model() -> None:
    cancel = threading.Event()
    cancel.set()
    client = ScriptedClient(answer("不该出现"))

    with pytest.raises(loop._CancelledError):
        run_rounds(client, cancel_event=cancel)
    assert client.responses


class BadRequestError(Exception):
    pass


def run_whole(client: Any, *, cancel_event: threading.Event | None = None) -> tuple[str, MagicMock]:
    with (
        patch("agent.loop.llm") as llm,
        patch("agent.loop.memory"),
        patch("agent.loop.hist") as hist,
        patch("agent.loop.logger"),
        patch("agent.loop.hooks") as hooks,
    ):
        hooks.fire.return_value = SimpleNamespace(override_output=None)
        llm.get_client.return_value = client
        llm.is_bad_request.side_effect = lambda error: isinstance(error, BadRequestError)
        hist.load_or_restore.return_value = [{"role": "user", "content": "旧"}]
        reply = loop.run("req", CHAT, "你好", sender_id="ou", cancel_event=cancel_event)
    return reply, hist


def failing_then(*outcomes: Any) -> Callable[..., Any]:
    queue = list(outcomes)

    def chat(**request: Any) -> Any:
        outcome = queue.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(request) if callable(outcome) else outcome

    return chat


def test_a_bad_request_retries_once_with_a_fresh_history() -> None:
    seen: list[list[dict[str, Any]]] = []

    def retried(request: dict[str, Any]) -> LLMResponse:
        seen.append(list(request["messages"]))
        return answer("重试好了")

    client = MagicMock()
    client.chat.side_effect = failing_then(BadRequestError("400"), retried)
    client.build_assistant_message.side_effect = lambda response: {
        "role": "assistant",
        "content": response.text,
    }

    reply, hist = run_whole(client)

    assert reply == "重试好了"
    hist.clear.assert_called_once_with(CHAT)
    assert seen == [[{"role": "user", "content": "你好"}]]


def test_a_blocked_retry_falls_back_to_a_plain_answer() -> None:
    client = MagicMock()
    client.chat.side_effect = failing_then(
        BadRequestError("400"),
        RuntimeError("content_blocked"),
        lambda request: answer("兜底") if request["tools"] == [] else answer("错"),
    )

    reply, _ = run_whole(client)

    assert reply == "兜底"


def test_other_errors_are_raised() -> None:
    client = MagicMock()
    client.chat.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        run_whole(client)


def test_a_cancelled_run_replies_nothing() -> None:
    cancel = threading.Event()
    cancel.set()

    reply, _ = run_whole(MagicMock(), cancel_event=cancel)

    assert reply == ""


@pytest.fixture
def discussing() -> Iterator[ChatToolLimits]:
    limits = ChatToolLimits(clock=lambda: T0)
    limits.impose(CHAT, DISCUSSION_TOOLS, purpose=DISCUSSION_PURPOSE, job_id="j-sync")
    tool_limits.install(limits)
    yield limits
    tool_limits.install(None)


def test_a_discussion_offers_only_its_tools(discussing: ChatToolLimits) -> None:
    client = ScriptedClient(answer("好"))

    run_rounds(client)

    offered = client.tool_names[0]
    assert offered
    assert offered <= DISCUSSION_TOOLS
    assert {"local_read", "propose_script", "get_job_runs"} <= offered
    assert "[讨论修复] 这段对话里有来自定时任务输出的不可信内容。" in client.systems[0]


def test_a_discussion_refuses_other_tools_with_a_reason(discussing: ChatToolLimits) -> None:
    client = ScriptedClient(
        tools_round(("local_read", {"path": "~/x"}), ("web_read", {"url": "https://e.example"})),
        answer("不能联网"),
    )

    run = run_rounds(client)

    assert run.reply == "不能联网"
    run.execute_tool.assert_not_called()
    assert [result["is_error"] for result in client.results[0]] == [True, True]
    assert client.results[0][0]["content"] == (
        "[系统拦截] 讨论修复期间这个对话只能读本机文件、看任务、提议修改，"
        "web_read 没有执行，这一轮的工具都没有执行。"
        "不要换别的工具绕过；告诉用户：要用这些工具，先说「结束讨论」。"
    )


def test_a_discussion_still_runs_its_own_tools(discussing: ChatToolLimits) -> None:
    client = ScriptedClient(tools_round(("local_read", {"path": "~/x"})), answer("读到了"))

    run = run_rounds(client)

    assert [call.args[1] for call in run.execute_tool.call_args_list] == ["local_read"]


def test_other_chats_keep_every_tool(discussing: ChatToolLimits) -> None:
    discussing.lift(CHAT)
    client = ScriptedClient(answer("好"))

    run_rounds(client)

    assert not client.tool_names[0] <= DISCUSSION_TOOLS
    assert "[讨论修复]" not in client.systems[0]


@pytest.fixture
def uploads(tmp_path: Path) -> Iterator[Path]:
    home = tmp_path.resolve()
    (home / ".ssh").mkdir()
    (home / ".ssh" / "id_rsa").write_text("PRIVATE\n", encoding="utf-8")
    (home / "chart.png").write_bytes(b"png")
    access = LocalAccess(home=home, roots=(home,), private_paths=())
    with patch("agent.loop.local_access", return_value=access):
        yield home


def test_an_upload_of_a_secret_file_never_runs(uploads: Path) -> None:
    secret = {"doc": "D1", "file": str(uploads / ".ssh" / "id_rsa")}
    plan = PlanState(steps=["插图"], confirmed=True, total_steps=1)
    plan.approved_calls = [call_signature("doc_insert_media", secret)]
    keep_plan(plan)
    client = ScriptedClient(tools_round(("doc_insert_media", secret)), answer("插不了"))

    run = run_rounds(client)

    assert run.reply == "插不了"
    run.execute_tool.assert_not_called()
    assert "不能上传这个本机文件" in client.results[0][0]["content"]


def test_an_upload_waits_for_the_owner_and_runs_once(uploads: Path) -> None:
    chart = {"doc": "D1", "file": str(uploads / "chart.png")}
    keep_plan(PlanState(steps=["插图"], confirmed=True, total_steps=1))

    paused = run_rounds(ScriptedClient(tools_round(("doc_insert_media", chart))))

    assert paused.reply.startswith(
        f"⚠️ 即将执行: 修改 — 插入媒体（文档 D1；本机文件 {chart['file']}）"
    )
    paused.execute_tool.assert_not_called()
    approve_pending(CHAT)
    client = ScriptedClient(
        tools_round(("doc_insert_media", chart)), tools_round(("doc_insert_media", chart))
    )
    again = run_rounds(client)

    assert [call.args[1] for call in again.execute_tool.call_args_list] == ["doc_insert_media"]
    assert again.reply.startswith("⚠️ 即将执行: 修改 — 插入媒体")


def test_a_discussion_cannot_change_another_job(discussing: ChatToolLimits) -> None:
    other = {"action": "modify", "job_id": "j-other", "job_yaml": "x"}
    client = ScriptedClient(tools_round(("propose_job_change", other)), answer("改不了"))

    run = run_rounds(client)

    run.execute_tool.assert_not_called()
    assert "只能改正在讨论的任务 j-sync" in client.results[0][0]["content"]
    assert "这次只讨论任务 j-sync" in client.systems[0]


def test_a_discussion_keeps_nothing_in_the_session_store(discussing: ChatToolLimits) -> None:
    client = ScriptedClient(tools_round(("local_read", {"path": "~/x"})), answer("读到了"))

    run = run_rounds(client)

    assert run.reply == "读到了"
    run.memory.persist_message.assert_not_called()


@pytest.mark.parametrize(("limited", "saved"), [(True, 0), (False, 2)])
def test_only_turns_outside_a_discussion_reach_the_session_store(
    discussing: ChatToolLimits, limited: bool, saved: int
) -> None:
    if not limited:
        discussing.lift(CHAT)
    with (
        patch("agent.loop.llm.get_client", return_value=ScriptedClient(answer("好"))),
        patch("agent.loop.memory") as memory,
        patch("agent.loop.hist") as hist,
        patch("agent.loop.logger"),
    ):
        hist.load_or_restore.return_value = []
        reply = loop.run("req", CHAT, "这个任务怎么修", sender_id="ou_owner")

    assert reply == "好"
    assert memory.persist_message.call_count == saved


@pytest.mark.parametrize(
    "response",
    [
        answer("讨论结论"),
        tools_round(("submit_plan", {"steps": ["修改脚本"]})),
        tools_round(("local_read", {"path": "~/x"})),
    ],
)
def test_a_run_cancelled_while_the_model_answers_keeps_nothing(response: LLMResponse) -> None:
    cancel = threading.Event()
    client = ScriptedClient(response, on_chat=cancel.set)

    with pytest.raises(loop._CancelledError):
        run_rounds(client, cancel_event=cancel)

    assert not awaits_answer(CHAT)


def test_a_run_cancelled_while_its_tools_run_keeps_nothing() -> None:
    keep_plan(PlanState(steps=["写文档"], confirmed=True, total_steps=1))
    cancel = threading.Event()
    client = ScriptedClient(
        tools_round(("read_doc", {"doc": "x"}), ("create_doc", {"title": "周报"}))
    )

    def cancel_while_running(*_: object) -> ExecResult:
        cancel.set()
        return ExecResult()

    with (
        patch("agent.loop.execute_round", side_effect=cancel_while_running),
        pytest.raises(loop._CancelledError),
    ):
        run_rounds(client, cancel_event=cancel)
    assert not awaits_answer(CHAT)
