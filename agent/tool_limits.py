from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

LIMIT_IDLE = timedelta(minutes=30)


@dataclass(frozen=True)
class ToolLimit:
    tools: frozenset[str]
    purpose: str
    expires_at: datetime


class ChatToolLimits:
    def __init__(self, *, clock: Callable[[], datetime], idle: timedelta = LIMIT_IDLE) -> None:
        self._clock = clock
        self._idle = idle
        self._lock = threading.Lock()
        self._by_chat: dict[str, ToolLimit] = {}

    def impose(self, chat_id: str, tools: frozenset[str], *, purpose: str) -> ToolLimit:
        limit = ToolLimit(tools=tools, purpose=purpose, expires_at=self._clock() + self._idle)
        with self._lock:
            self._by_chat[chat_id] = limit
        return limit

    def for_turn(self, chat_id: str) -> ToolLimit | None:
        now = self._clock()
        with self._lock:
            limit = self._by_chat.get(chat_id)
            if limit is None:
                return None
            renewed = ToolLimit(limit.tools, limit.purpose, now + self._idle)
            self._by_chat[chat_id] = renewed
            return renewed

    def close_if_idle(self, chat_id: str) -> bool:
        now = self._clock()
        with self._lock:
            limit = self._by_chat.get(chat_id)
            if limit is None or now < limit.expires_at:
                return False
            del self._by_chat[chat_id]
            return True

    def lift(self, chat_id: str) -> bool:
        with self._lock:
            return self._by_chat.pop(chat_id, None) is not None


class _Installed:
    limits: ChatToolLimits | None = None


def install(limits: ChatToolLimits | None) -> None:
    _Installed.limits = limits


def installed() -> ChatToolLimits | None:
    return _Installed.limits
