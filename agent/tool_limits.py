from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

LIMIT_IDLE = timedelta(minutes=30)
FILE_MODE = 0o600

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolLimit:
    tools: frozenset[str]
    purpose: str
    expires_at: datetime
    job_id: str = ""


class ChatToolLimits:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime],
        idle: timedelta = LIMIT_IDLE,
        path: Path | None = None,
    ) -> None:
        self._clock = clock
        self._idle = idle
        self._path = path
        self._lock = threading.Lock()
        self._by_chat: dict[str, ToolLimit] = _load(path) if path is not None else {}

    def impose(
        self, chat_id: str, tools: frozenset[str], *, purpose: str, job_id: str = ""
    ) -> ToolLimit:
        limit = ToolLimit(tools, purpose, self._clock() + self._idle, job_id)
        with self._lock:
            self._by_chat[chat_id] = limit
            self._save()
        return limit

    def for_turn(self, chat_id: str) -> ToolLimit | None:
        now = self._clock()
        with self._lock:
            limit = self._by_chat.get(chat_id)
            if limit is None:
                return None
            renewed = ToolLimit(limit.tools, limit.purpose, now + self._idle, limit.job_id)
            self._by_chat[chat_id] = renewed
            self._save()
            return renewed

    def holds(self, chat_id: str) -> bool:
        with self._lock:
            return chat_id in self._by_chat

    def close_if_idle(self, chat_id: str) -> bool:
        now = self._clock()
        with self._lock:
            limit = self._by_chat.get(chat_id)
            if limit is None or now < limit.expires_at:
                return False
            del self._by_chat[chat_id]
            self._save()
            return True

    def lift(self, chat_id: str) -> bool:
        with self._lock:
            lifted = self._by_chat.pop(chat_id, None) is not None
            if lifted:
                self._save()
            return lifted

    def _save(self) -> None:
        if self._path is None:
            return
        records = {chat_id: _record(limit) for chat_id, limit in self._by_chat.items()}
        try:
            _write_atomically(self._path, records)
        except OSError as error:
            logger.error("agent.tool_limits_unsaved path=%s error=%s", self._path, error)


def _write_atomically(path: Path, records: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tool_limits.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(records, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, FILE_MODE)
        os.replace(temporary, path)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise


def _record(limit: ToolLimit) -> dict[str, object]:
    return {
        "tools": sorted(limit.tools),
        "purpose": limit.purpose,
        "expires_at": limit.expires_at.isoformat(),
        "job_id": limit.job_id,
    }


def _load(path: Path) -> dict[str, ToolLimit]:
    if not path.exists():
        return {}
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
        return {str(chat_id): _limit(record) for chat_id, record in records.items()}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        logger.error("agent.tool_limits_unreadable path=%s error=%s", path, error)
        return {}


def _limit(record: Mapping[str, object]) -> ToolLimit:
    tools = record["tools"]
    if not isinstance(tools, list):
        raise TypeError("tools is not a list")
    return ToolLimit(
        tools=frozenset(str(name) for name in tools),
        purpose=str(record["purpose"]),
        expires_at=datetime.fromisoformat(str(record["expires_at"])),
        job_id=str(record.get("job_id", "")),
    )


class _Installed:
    limits: ChatToolLimits | None = None


def install(limits: ChatToolLimits | None) -> None:
    _Installed.limits = limits


def installed() -> ChatToolLimits | None:
    return _Installed.limits
