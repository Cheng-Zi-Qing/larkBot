from __future__ import annotations

import hashlib
import logging
import subprocess
from collections.abc import Callable

from jobs.model import Alert
from shared.result import Err, Ok, Result

SEND_TIMEOUT_SECONDS = 15
MAX_IDEMPOTENCY_KEY_LENGTH = 50
STDERR_EXCERPT_CHARS = 200
LARK_CLI = "lark-cli"
TEXT_FALLBACK_SUFFIX = ":text"

logger = logging.getLogger(__name__)

type CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


class LarkCliNotifier:
    def __init__(self, owner_open_id: str, *, run: CommandExecutor = subprocess.run) -> None:
        self._owner_open_id = owner_open_id
        self._run = run

    def send(self, alert: Alert) -> Result[None]:
        if alert.card_json is None:
            return self._deliver(_text_payload(alert.text), key=alert.idempotency_key)
        sent = self._deliver(_card_payload(alert.card_json), key=alert.idempotency_key)
        if isinstance(sent, Ok):
            return sent
        logger.warning("jobs.card_send_failed kind=%s code=%s", alert.kind.value, sent.code)
        return self._deliver(
            _text_payload(alert.text), key=f"{alert.idempotency_key}{TEXT_FALLBACK_SUFFIX}"
        )

    def _deliver(self, payload: list[str], *, key: str) -> Result[None]:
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
        except (subprocess.TimeoutExpired, OSError) as error:
            return Err("jobs.notify_failed", f"{type(error).__name__}: {error}")
        if completed.returncode != 0:
            return Err("jobs.notify_failed", completed.stderr[:STDERR_EXCERPT_CHARS])
        return Ok(None)


def _text_payload(text: str) -> list[str]:
    return ["--text", text]


def _card_payload(card_json: str) -> list[str]:
    return ["--msg-type", "interactive", "--content", card_json]


def _fit_key(key: str) -> str:
    if len(key) <= MAX_IDEMPOTENCY_KEY_LENGTH:
        return key
    return hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()
