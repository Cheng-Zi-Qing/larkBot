from __future__ import annotations

import hashlib
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from jobs.model import Alert
from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

SEND_TIMEOUT_SECONDS = 15
MAX_IDEMPOTENCY_KEY_LENGTH = 50
STDERR_EXCERPT_CHARS = 200
LARK_CLI = "lark-cli"
TEXT_FALLBACK_SUFFIX = ":text"

logger = logging.getLogger(__name__)

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


class Delivery(Enum):
    SENT = "sent"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class _Outcome:
    delivery: Delivery
    detail: str = ""


class LarkCliNotifier:
    def __init__(self, owner_open_id: str, *, run: CommandExecutor = subprocess.run) -> None:
        self._owner_open_id = owner_open_id
        self._run = run

    def send(self, alert: Alert) -> Result[None]:
        if alert.card_json is None:
            return _as_result(self._deliver(_text_payload(alert.text), key=alert.idempotency_key))
        outcome = self._deliver(_card_payload(alert.card_json), key=alert.idempotency_key)
        if outcome.delivery is not Delivery.REJECTED:
            return _as_result(outcome)
        logger.warning("jobs.card_send_failed kind=%s detail=%s", alert.kind.value, outcome.detail)
        return _as_result(
            self._deliver(
                _text_payload(alert.text), key=f"{alert.idempotency_key}{TEXT_FALLBACK_SUFFIX}"
            )
        )

    def _deliver(self, payload: list[str], *, key: str) -> _Outcome:
        argv = [
            LARK_CLI,
            "im",
            "+messages-send",
            "--as",
            "bot",
            "--user-id",
            self._owner_open_id,
            *payload,
            "--idempotency-key",
            _fit_key(key),
        ]
        try:
            completed = self._run(
                argv, capture_output=True, text=True, timeout=SEND_TIMEOUT_SECONDS, check=False
            )
        except subprocess.TimeoutExpired as error:
            return _Outcome(Delivery.UNKNOWN, f"{type(error).__name__}: {error}")
        except (OSError, ValueError) as error:
            return _Outcome(Delivery.REJECTED, f"{type(error).__name__}: {error}")
        if completed.returncode != 0:
            return _Outcome(Delivery.REJECTED, completed.stderr[:STDERR_EXCERPT_CHARS])
        return _Outcome(Delivery.SENT)


def _as_result(outcome: _Outcome) -> Result[None]:
    if outcome.delivery is Delivery.SENT:
        return Ok(None)
    return Err("jobs.notify_failed", outcome.detail)


def _text_payload(text: str) -> list[str]:
    return ["--text", literal_value(text)]


def _card_payload(card_json: str) -> list[str]:
    return ["--msg-type", "interactive", "--content", card_json]


def _fit_key(key: str) -> str:
    if len(key) <= MAX_IDEMPOTENCY_KEY_LENGTH:
        return key
    return hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()
