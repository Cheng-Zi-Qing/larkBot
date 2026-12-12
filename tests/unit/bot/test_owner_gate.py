from __future__ import annotations

import json
from itertools import count
from pathlib import Path
from unittest.mock import patch

import pytest

import config
from bot import jobs_commands
from bot.router import handle_message

OWNER = "ou_owner"
STRANGER = "ou_stranger"


@pytest.fixture(autouse=True)
def owner_and_log_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(config, "OWNER_OPEN_ID", OWNER)
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    jobs_commands.install(None)


MESSAGE_IDS = count(1)


def event(sender_id: str, content: str) -> dict[str, str]:
    message_id = f"gate-{next(MESSAGE_IDS)}"
    return {"chat_id": "c1", "sender_id": sender_id, "content": content, "message_id": message_id}


def rejection_log_lines(log_dir: Path) -> list[dict[str, str]]:
    lines = [
        json.loads(line)
        for path in log_dir.glob("errors.*.jsonl")
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    return [line for line in lines if line["error_type"] == "bot.sender_rejected"]


def test_messages_from_strangers_never_reach_commands_or_the_agent(tmp_path: Path) -> None:
    with (
        patch("bot.commands.send_reply") as command_reply,
        patch("bot.router.send_reply") as router_reply,
        patch("bot.router._run_task") as run_task,
    ):
        handle_message(event(STRANGER, "/ping"))
        handle_message(event(STRANGER, "/run job-a"))
        handle_message(event(STRANGER, "帮我查日程"))

    command_reply.assert_not_called()
    router_reply.assert_not_called()
    run_task.assert_not_called()
    assert len(rejection_log_lines(tmp_path)) == 3


def test_rejection_is_logged_with_the_stranger_id(tmp_path: Path) -> None:
    handle_message(event(STRANGER, "hello"))

    [entry] = rejection_log_lines(tmp_path)
    assert STRANGER in entry["lark_cli_stderr"]


def test_events_without_a_sender_are_rejected(tmp_path: Path) -> None:
    with patch("bot.router._run_task") as run_task:
        handle_message({"chat_id": "c1", "content": "hello", "message_id": "gate-none"})

    run_task.assert_not_called()
    assert len(rejection_log_lines(tmp_path)) == 1


def test_owner_commands_are_handled() -> None:
    with patch("bot.commands.send_reply") as command_reply:
        handle_message(event(OWNER, "/ping"))

    command_reply.assert_called_once_with("c1", "pong")


def test_owner_chat_messages_start_a_task() -> None:
    with patch("bot.router._run_task") as run_task:
        handle_message(event(OWNER, "帮我查日程"))

    run_task.assert_called_once()


def test_persona_command_with_text_keeps_the_owner_as_sender() -> None:
    with patch("bot.commands.send_reply"), patch("bot.router._run_task") as run_task:
        handle_message(event(OWNER, "/assis-p 查日程"))

    run_task.assert_called_once()


def test_jobs_commands_answer_disabled_when_the_scheduler_is_off() -> None:
    with patch("bot.commands.send_reply") as command_reply:
        handle_message(event(OWNER, "/jobs"))

    command_reply.assert_called_once_with("c1", "定时任务未启用")
