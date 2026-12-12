from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import config
from agent.history import history
from agent.planner import _persisted_plans, _plans_lock
from bot import router, transport

CHAT = "c-plan"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", "ou_owner")
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()
    with _plans_lock:
        _persisted_plans.clear()
    history.pop(CHAT, None)
    yield
    with _plans_lock:
        _persisted_plans.clear()
    history.pop(CHAT, None)


def pending_plan() -> None:
    with _plans_lock:
        _persisted_plans[CHAT] = {"steps": ["写文档"], "total_steps": 1, "confirmed": False}
    history[CHAT] = [{"role": "user", "content": "帮我写周报"}]


def content_of(call: Any) -> object:
    return call.kwargs.get("content", call.args[3] if len(call.args) > 3 else None)


def send(content: str, message_id: str) -> None:
    event: dict[str, Any] = {
        "chat_id": CHAT,
        "sender_id": "ou_owner",
        "content": content,
        "message_id": message_id,
    }
    router.handle_message(event)


def test_a_confirmation_resumes_the_plan_with_history() -> None:
    pending_plan()

    with patch.object(router, "_run_task") as run_task, patch.object(router, "send_reply"):
        send("好的，执行吧", "m-plan-1")

    assert _persisted_plans[CHAT]["confirmed"] is True
    assert run_task.call_count == 1
    assert run_task.call_args.kwargs["clear_history"] is False
    assert content_of(run_task.call_args) == "好的，执行吧"


def test_a_cancellation_drops_the_plan_and_history() -> None:
    pending_plan()

    with patch.object(router, "_run_task") as run_task, patch.object(router, "send_reply") as reply:
        send("算了", "m-plan-2")

    assert CHAT not in _persisted_plans
    assert CHAT not in history
    run_task.assert_not_called()
    assert "已取消计划" in reply.call_args[0][1]


def test_anything_else_replans_with_the_original_request() -> None:
    pending_plan()

    with patch.object(router, "_run_task") as run_task, patch.object(router, "send_reply") as reply:
        send("第二步改成发邮件", "m-plan-3")

    assert CHAT not in _persisted_plans
    assert "收到调整要求" in reply.call_args[0][1]
    assert content_of(run_task.call_args) == "帮我写周报\n\n[补充要求] 第二步改成发邮件"


def test_a_stranger_is_rejected_before_anything_happens() -> None:
    pending_plan()

    with patch.object(router, "_run_task") as run_task:
        router.handle_message(
            {"chat_id": CHAT, "sender_id": "ou_x", "content": "执行", "message_id": "m-plan-4"}
        )

    run_task.assert_not_called()
    assert _persisted_plans[CHAT]["confirmed"] is False


def test_the_routing_hint_is_appended_to_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "detect_persona_routing", lambda content: "pm")
    monkeypatch.setitem(config.PERSONAS, "pm", {"name": "产品经理"})
    reply = MagicMock()

    with patch("agent.run", return_value="答复"), patch.object(router, "send_reply", reply):
        router._process_message("req", CHAT, "ou_owner", content="竞品分析", message_id="m")

    assert reply.call_args[0][1].startswith("答复\n\n💡")
