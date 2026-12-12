"""bot/transport.py — 消息传输层：发送回复 + 消息去重。"""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from collections.abc import Callable
from enum import Enum

from shared.lark_cli import literal_value

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]

LARK_CLI = "lark-cli"
SEND_TIMEOUT_SECONDS = 15
STDERR_EXCERPT_CHARS = 200
DEDUP_CAPACITY = 500

logger = logging.getLogger(__name__)

_seen_messages: dict[str, float] = {}
_seen_lock = threading.Lock()


class Delivery(Enum):
    SENT = "sent"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


def send_reply(
    chat_id: str, text: str, reply_to: str | None = None, *, run: CommandExecutor | None = None
) -> None:
    executor = run or subprocess.run
    target = _target(chat_id, reply_to)
    value = literal_value(text)
    if _deliver(executor, [*target, "--markdown", value]) is Delivery.REJECTED:
        _deliver(executor, [*target, "--text", value])


def dedup_check(message_id: str) -> bool:
    """Return True if this message_id was already seen (duplicate)."""
    if not message_id:
        return False
    now = time.time()
    with _seen_lock:
        if len(_seen_messages) > DEDUP_CAPACITY:
            _seen_messages.clear()
        if message_id in _seen_messages:
            return True
        _seen_messages[message_id] = now
    return False


def _target(chat_id: str, reply_to: str | None) -> list[str]:
    if reply_to:
        return [LARK_CLI, "im", "+messages-reply", "--as", "bot", "--message-id", reply_to]
    return [LARK_CLI, "im", "+messages-send", "--as", "bot", "--chat-id", chat_id]


def _deliver(executor: CommandExecutor, argv: list[str]) -> Delivery:
    try:
        completed = executor(
            argv, capture_output=True, text=True, timeout=SEND_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired as error:
        logger.warning("bot.reply_send_failed error=%s", f"{type(error).__name__}: {error}")
        return Delivery.UNKNOWN
    except (OSError, ValueError) as error:
        logger.warning("bot.reply_send_failed error=%s", f"{type(error).__name__}: {error}")
        return Delivery.REJECTED
    if completed.returncode != 0:
        logger.warning(
            "bot.reply_send_failed returncode=%s stderr=%s",
            completed.returncode,
            (completed.stderr or "")[:STDERR_EXCERPT_CHARS],
        )
        return Delivery.REJECTED
    return Delivery.SENT
