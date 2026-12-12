from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import config
import personas
from bot import commands, router, transport

CHAT = "c-persona"
OWNER = "ou_owner"


@pytest.fixture(autouse=True)
def owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)
    with transport._seen_lock:
        transport._seen_messages.clear()
    with router._tasks_lock:
        router._active_tasks.clear()


def send(content: str, message_id: str) -> None:
    router.handle_message(
        {"chat_id": CHAT, "sender_id": OWNER, "content": content, "message_id": message_id}
    )


def test_saying_switch_changes_the_persona_without_running_a_task() -> None:
    reply = MagicMock()
    with patch.object(router, "send_reply", reply), patch.object(router, "_run_task") as run:
        send("切换到产品经理", "m1")

    assert personas.current() == "pm"
    reply.assert_called_once_with(CHAT, "已切换为：产品经理")
    run.assert_not_called()


def test_the_rest_of_a_switch_message_runs_as_a_task() -> None:
    with patch.object(router, "send_reply"), patch.object(router, "_run_task") as run:
        send("切换到产品经理，帮我写个 PRD", "m2")

    assert personas.current() == "pm"
    assert run.call_args.kwargs["content"] == "帮我写个 PRD"


def test_the_routing_hint_asks_for_words_not_a_command() -> None:
    reply = MagicMock()
    with patch("agent.run", return_value="答复"), patch.object(router, "send_reply", reply):
        router._process_message("req", CHAT, OWNER, content="帮我写一份竞品分析", message_id="m")

    text: str = reply.call_args[0][1]
    assert text == "答复\n\n💡 这类问题交给「产品经理」可能更好，说「切换到产品经理」就行"


@pytest.mark.parametrize("command", ["/assis-o", "/assis-o 写个活动方案", "/ops"])
def test_the_retired_persona_is_refused_with_the_list(command: str) -> None:
    reply = MagicMock()
    with patch.object(commands, "send_reply", reply):
        forwarded = commands.handle(command, CHAT, "req")

    text: str = reply.call_args[0][1]
    assert forwarded is None
    assert text.startswith("没有这个角色")
    for name in personas.list_all().values():
        assert name in text
    assert personas.current() == personas.DEFAULT_KEY


def test_the_role_list_names_the_current_persona() -> None:
    personas.switch("reviewer")
    reply = MagicMock()
    with patch.object(commands, "send_reply", reply):
        commands.handle("/role", CHAT, "req")

    text: str = reply.call_args[0][1]
    assert text.startswith("当前角色：严苛审稿人")
    assert "运营" not in text
    assert "/assis-o" not in text
