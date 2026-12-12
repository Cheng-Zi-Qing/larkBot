"""bot/transport.py — 消息传输层：发送回复 + 消息去重。"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from collections.abc import Callable
from enum import Enum
from typing import Any

from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]
type Card = dict[str, Any]

LARK_CLI = "lark-cli"
SEND_TIMEOUT_SECONDS = 15
STDERR_EXCERPT_CHARS = 200
DEDUP_CAPACITY = 5000
DEDUP_TTL_SECONDS = 6 * 60 * 60
CARD_UPDATE_PATH = "/open-apis/interactive/v1/card/update"
REPLY_FAILED = "bot.reply_send_failed"
CARD_FAILED = "bot.card_send_failed"
UPDATE_FAILED = "bot.card_update_failed"
SEND_FAILED_CODE = "transport.send_failed"

logger = logging.getLogger(__name__)

_seen_messages: dict[str, float] = {}
_seen_lock = threading.Lock()


class _Clock:
    now: Callable[[], float] = time.monotonic


class Delivery(Enum):
    SENT = "sent"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


def send_reply(
    chat_id: str, text: str, reply_to: str | None = None, *, run: CommandExecutor | None = None
) -> Result[None]:
    executor = run or subprocess.run
    target = _target(chat_id, reply_to)
    value = literal_value(text)
    delivery = _deliver(executor, [*target, "--markdown", value])
    if delivery is Delivery.REJECTED:
        delivery = _deliver(executor, [*target, "--text", value])
    if delivery is Delivery.SENT:
        return Ok(None)
    return Err(SEND_FAILED_CODE, f"reply to {chat_id} {delivery.value}")


def send_card(chat_id: str, card: Card, *, run: CommandExecutor | None = None) -> bool:
    argv = [
        *_target(chat_id, None),
        "--msg-type",
        "interactive",
        "--content",
        literal_value(json.dumps(card, ensure_ascii=False)),
    ]
    return _deliver(run or subprocess.run, argv, failure=CARD_FAILED) is Delivery.SENT


def update_card(token: str, card: Card, *, run: CommandExecutor | None = None) -> bool:
    payload = json.dumps({"token": token, "card": card}, ensure_ascii=False)
    argv = [
        LARK_CLI,
        "api",
        "POST",
        CARD_UPDATE_PATH,
        "--as",
        "bot",
        "--data",
        literal_value(payload),
    ]
    return _deliver(run or subprocess.run, argv, failure=UPDATE_FAILED) is Delivery.SENT


class LarkCardChannel:
    def send(self, chat_id: str, card: Card) -> bool:
        return send_card(chat_id, card)

    def update(self, token: str, card: Card) -> bool:
        return update_card(token, card)


def dedup_check(message_id: str) -> bool:
    """Return True if this message_id was already seen (duplicate)."""
    if not message_id:
        return False
    now = _Clock.now()
    with _seen_lock:
        _forget_expired(now)
        if message_id in _seen_messages:
            return True
        _seen_messages[message_id] = now
        while len(_seen_messages) > DEDUP_CAPACITY:
            del _seen_messages[next(iter(_seen_messages))]
    return False


def _forget_expired(now: float) -> None:
    while _seen_messages:
        oldest = next(iter(_seen_messages))
        if now - _seen_messages[oldest] < DEDUP_TTL_SECONDS:
            return
        del _seen_messages[oldest]


def seen(message_id: str) -> bool:
    with _seen_lock:
        _forget_expired(_Clock.now())
        return bool(message_id) and message_id in _seen_messages


def _target(chat_id: str, reply_to: str | None) -> list[str]:
    if reply_to:
        return [LARK_CLI, "im", "+messages-reply", "--as", "bot", "--message-id", reply_to]
    return [LARK_CLI, "im", "+messages-send", "--as", "bot", "--chat-id", chat_id]


def _deliver(
    executor: CommandExecutor, argv: list[str], *, failure: str = REPLY_FAILED
) -> Delivery:
    try:
        completed = executor(
            argv, capture_output=True, text=True, timeout=SEND_TIMEOUT_SECONDS, check=False
        )
    except subprocess.TimeoutExpired as error:
        logger.warning("%s error=%s", failure, f"{type(error).__name__}: {error}")
        return Delivery.UNKNOWN
    except (OSError, ValueError) as error:
        logger.warning("%s error=%s", failure, f"{type(error).__name__}: {error}")
        return Delivery.REJECTED
    if completed.returncode != 0:
        logger.warning(
            "%s returncode=%s stderr=%s",
            failure,
            completed.returncode,
            (completed.stderr or "")[:STDERR_EXCERPT_CHARS],
        )
        return Delivery.REJECTED
    return Delivery.SENT
