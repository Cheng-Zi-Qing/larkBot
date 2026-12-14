from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

import memory

Message = dict[str, Any]

history: dict[str, list[Message]] = defaultdict(list)
_history_lock = threading.Lock()


def sanitize_messages(messages: list[Message]) -> list[Message]:
    clean: list[Message] = []
    for message in messages:
        kept = _words_of(message)
        if kept is not None:
            clean.append(kept)
    return clean


def _words_of(message: Message) -> Message | None:
    role = message.get("role", "")
    content = message.get("content", "")
    if role == "assistant" and isinstance(content, list):
        words = [block for block in content if _is_text(block) and block.get("text")]
        return {"role": "assistant", "content": words} if words else None
    if role == "user" and isinstance(content, list):
        return None if any(_is_tool_result(block) for block in content) else message
    return message if role in ("user", "assistant") else None


def _is_text(block: object) -> bool:
    return isinstance(block, dict) and block.get("type") == "text"


def _is_tool_result(block: object) -> bool:
    return isinstance(block, dict) and block.get("type") == "tool_result"


def load_or_restore(chat_id: str, session_id: str, rotated: bool) -> list[Message]:
    with _history_lock:
        if rotated:
            history[chat_id] = []
        if not history.get(chat_id):
            history[chat_id] = sanitize_messages(memory.load_session_messages(session_id))
        return list(history.get(chat_id, []))


def save(chat_id: str, messages: list[Message]) -> None:
    with _history_lock:
        history[chat_id] = messages


def clear(chat_id: str) -> None:
    with _history_lock:
        history[chat_id] = []
