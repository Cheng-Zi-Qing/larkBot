from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

import config
from agent import tool_limits
from agent.diagnosis import DISCUSSION_TOOLS
from agent.tool_limits import ChatToolLimits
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
