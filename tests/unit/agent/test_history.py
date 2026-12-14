from __future__ import annotations

import importlib
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest

hist = importlib.import_module("agent.history")

CHAT = "c-history"
Message = dict[str, Any]


@pytest.fixture(autouse=True)
def empty() -> Iterator[None]:
    hist.history.pop(CHAT, None)
    yield
    hist.history.pop(CHAT, None)


def test_an_empty_chat_is_restored_from_the_session_store() -> None:
    stored = [{"role": "user", "content": "你好"}]
    with patch("agent.history.memory.load_session_messages", return_value=stored) as load:
        restored = hist.load_or_restore(CHAT, "s1", False)

    load.assert_called_once_with("s1")
    assert restored == stored
    assert hist.history[CHAT] == stored


def test_a_chat_in_memory_is_not_reloaded_and_the_caller_gets_a_copy() -> None:
    hist.history[CHAT] = [{"role": "user", "content": "在内存里"}]
    with patch("agent.history.memory.load_session_messages") as load:
        restored = hist.load_or_restore(CHAT, "s1", False)
        restored.append({"role": "user", "content": "调用方加的"})

    load.assert_not_called()
    assert hist.history[CHAT] == [{"role": "user", "content": "在内存里"}]


def test_a_rotated_session_reloads_from_the_new_session() -> None:
    hist.history[CHAT] = [{"role": "user", "content": "旧的"}]
    with patch("agent.history.memory.load_session_messages", return_value=[]):
        assert hist.load_or_restore(CHAT, "s2", True) == []


def test_saving_keeps_every_message() -> None:
    messages = [{"role": "user", "content": str(index)} for index in range(500)]

    hist.save(CHAT, messages)

    assert hist.history[CHAT] == messages


def test_clearing_empties_the_chat() -> None:
    hist.history[CHAT] = [{"role": "user", "content": "x"}]

    hist.clear(CHAT)

    assert hist.history[CHAT] == []


def test_restored_history_keeps_only_words() -> None:
    stored: list[Message] = [
        {"role": "user", "content": "读周报"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1"}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1"}]},
        {
            "role": "assistant",
            "content": [{"type": "text", "text": "要点是 A"}, {"type": "tool_use", "id": "t2"}],
        },
        {"role": "assistant", "content": [{"type": "text", "text": ""}]},
        {"role": "user", "content": [{"type": "text", "text": "好"}]},
        {"role": "assistant", "content": "收到"},
        {"role": "system", "content": "不算"},
    ]

    assert hist.sanitize_messages(stored) == [
        {"role": "user", "content": "读周报"},
        {"role": "assistant", "content": [{"type": "text", "text": "要点是 A"}]},
        {"role": "user", "content": [{"type": "text", "text": "好"}]},
        {"role": "assistant", "content": "收到"},
    ]
