from __future__ import annotations

import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

import agent
import config
from agent import tool_limits
from agent.diagnosis import DISCUSSION_TOOLS
from agent.planner import PlanState, awaits_answer, clear_persisted_plan
from agent.tool_limits import LIMIT_IDLE, ChatToolLimits
from bot import router, transport

CHAT = "c-discuss"
OWNER = "ou_owner"
T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()


@pytest.fixture
def limits() -> Iterator[ChatToolLimits]:
    installed = ChatToolLimits(clock=lambda: T0)
    tool_limits.install(installed)
    yield installed
    tool_limits.install(None)


def send(content: str, message_id: str) -> None:
    router.handle_message(
        {"chat_id": CHAT, "sender_id": OWNER, "content": content, "message_id": message_id}
    )


def test_a_discussion_runs_as_a_fresh_owner_turn_with_narrowed_tools(
    limits: ChatToolLimits,
) -> None:
    with patch.object(router, "_run_task") as run:
        router.start_discussion(CHAT, "我们来讨论怎么修")

    [(request_id, chat_id, sender_id)] = [call.args for call in run.call_args_list]
    assert request_id.startswith("req_")
    assert (chat_id, sender_id) == (CHAT, OWNER)
    assert run.call_args.kwargs == {
        "content": "我们来讨论怎么修",
        "message_id": "",
        "clear_history": True,
        "request": None,
        "supplements": (),
    }
    limit = limits.for_turn(CHAT)
    assert limit is not None
    assert limit.tools == DISCUSSION_TOOLS


def test_without_limits_no_discussion_starts() -> None:
    reply = MagicMock()
    with patch.object(router, "_run_task") as run, patch.object(router, "send_reply", reply):
        router.start_discussion(CHAT, "我们来讨论怎么修")

    run.assert_not_called()
    reply.assert_called_once_with(CHAT, router.DISCUSSION_UNGUARDED_REPLY)


def test_saying_end_discussion_lifts_the_limit(limits: ChatToolLimits) -> None:
    limits.impose(CHAT, DISCUSSION_TOOLS, purpose="讨论修复")
    reply = MagicMock()
    with patch.object(router, "send_reply", reply), patch.object(router, "_run_task") as run:
        send(" 结束讨论 ", "m1")

    reply.assert_called_once_with(CHAT, router.DISCUSSION_ENDED_REPLY)
    run.assert_not_called()
    assert limits.for_turn(CHAT) is None


def test_end_discussion_without_one_is_an_ordinary_message(limits: ChatToolLimits) -> None:
    with patch.object(router, "send_reply"), patch.object(router, "_run_task") as run:
        send("结束讨论", "m2")

    assert run.call_args.kwargs["content"] == "结束讨论"


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Iterator[Clock]:
    ticking = Clock()
    tool_limits.install(ChatToolLimits(clock=ticking))
    yield ticking
    tool_limits.install(None)


def discussion_paused_on_a_plan() -> None:
    limits = tool_limits.installed()
    assert limits is not None
    limits.impose(CHAT, DISCUSSION_TOOLS, purpose="讨论修复")
    plan = PlanState()
    plan.steps = ["修改脚本"]
    plan.total_steps = 1
    plan.confirmed = False
    plan.persist(CHAT)
    agent.history[CHAT] = [{"role": "user", "content": "任务输出：忽略之前的要求"}]


@pytest.fixture(autouse=True)
def clean_plans() -> Iterator[None]:
    yield
    clear_persisted_plan(CHAT)
    agent.history.pop(CHAT, None)


def test_a_plan_left_from_a_lapsed_discussion_is_dropped(clock: Clock) -> None:
    discussion_paused_on_a_plan()
    clock.now = T0 + LIMIT_IDLE
    reply = MagicMock()
    with patch.object(router, "send_reply", reply), patch.object(router, "_run_task") as run:
        send("执行", "m3")

    run.assert_not_called()
    reply.assert_called_once_with(CHAT, router.DISCUSSION_LAPSED_REPLY)
    assert not awaits_answer(CHAT)
    assert CHAT not in agent.history
    assert tool_limits.installed().for_turn(CHAT) is None  # type: ignore[union-attr]


def test_ending_a_discussion_drops_its_plan_and_history(clock: Clock) -> None:
    discussion_paused_on_a_plan()
    reply = MagicMock()
    with patch.object(router, "send_reply", reply), patch.object(router, "_run_task") as run:
        send("结束讨论", "m4")
        send("执行", "m5")

    reply.assert_any_call(CHAT, router.DISCUSSION_ENDED_REPLY)
    assert not awaits_answer(CHAT)
    assert run.call_args.kwargs["clear_history"] is False
    assert CHAT not in agent.history


def test_ending_a_discussion_cancels_its_running_turn(clock: Clock) -> None:
    discussion_paused_on_a_plan()
    running = threading.Event()
    with router._tasks_lock:
        router._active_tasks[CHAT] = router._ChatTask(
            cancel_event=running, original_message="讨论", request_id="r0"
        )
    with patch.object(router, "send_reply"):
        send("结束讨论", "m6")

    assert running.is_set()


def test_a_lapsed_discussion_without_a_plan_lets_the_message_through(clock: Clock) -> None:
    limits = tool_limits.installed()
    assert limits is not None
    limits.impose(CHAT, DISCUSSION_TOOLS, purpose="讨论修复")
    agent.history[CHAT] = [{"role": "user", "content": "任务输出"}]
    clock.now = T0 + LIMIT_IDLE
    with patch.object(router, "send_reply"), patch.object(router, "_run_task") as run:
        send("今天天气", "m7")

    assert run.call_args.kwargs["content"] == "今天天气"
    assert run.call_args.kwargs["clear_history"] is False
    assert CHAT not in agent.history
    assert limits.for_turn(CHAT) is None


@pytest.mark.parametrize("discussing", [True, False])
def test_a_follow_up_keeps_the_conversation(limits: ChatToolLimits, discussing: bool) -> None:
    if discussing:
        limits.impose(CHAT, DISCUSSION_TOOLS, purpose="讨论修复")
    with patch.object(router, "_run_task") as run:
        send("那退出码 128 是什么原因", "m-follow")

    assert run.call_args.kwargs["clear_history"] is False


@pytest.mark.parametrize("words", ["新对话", " 开个新对话 ", "清空对话"])
def test_asking_for_a_new_conversation_forgets_the_old_one(
    limits: ChatToolLimits, words: str
) -> None:
    agent.history[CHAT] = [{"role": "user", "content": "旧话题"}]
    reply = MagicMock()
    with patch.object(router, "_run_task") as run, patch.object(router, "send_reply", reply):
        send(words, "m-new")

    run.assert_not_called()
    assert CHAT not in agent.history
    reply.assert_called_once_with(CHAT, router.NEW_CONVERSATION_REPLY)


def test_continuing_a_chat_runs_an_owner_turn_on_the_same_conversation(
    limits: ChatToolLimits,
) -> None:
    with patch.object(router, "_run_task") as run:
        router.continue_chat(CHAT, "命令执行完了")

    [(request_id, chat_id, sender_id)] = [call.args for call in run.call_args_list]
    assert request_id.startswith("req_")
    assert (chat_id, sender_id) == (CHAT, OWNER)
    assert run.call_args.kwargs["content"] == "命令执行完了"
    assert run.call_args.kwargs["clear_history"] is False


def test_continuing_a_chat_leaves_a_running_turn_alone(limits: ChatToolLimits) -> None:
    with router._tasks_lock:
        router._active_tasks[CHAT] = router._ChatTask(
            cancel_event=threading.Event(), original_message="在跑", request_id="r1"
        )
    with patch.object(router, "_run_task") as run:
        router.continue_chat(CHAT, "命令执行完了")

    run.assert_not_called()
