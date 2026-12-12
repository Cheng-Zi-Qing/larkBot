from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import IO, Any, Protocol

LISTENER_ARGV = ("lark-cli", "event", "consume", "card.action.trigger", "--as", "bot")
STOP_TIMEOUT_SECONDS = 10
LINE_EXCERPT_CHARS = 200
REQUIRED_FIELDS = ("event_id", "operator_id", "chat_id")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CardAction:
    event_id: str
    operator_id: str
    chat_id: str
    token: str
    value: dict[str, str]


def parse_card_action(line: str) -> CardAction | None:
    event = _json_object(line)
    value = _json_object(event.get("action_value")) if event else None
    fields = [event.get(name) if event else None for name in REQUIRED_FIELDS]
    texts_only = value is not None and all(isinstance(item, str) for item in value.values())
    if value is None or not texts_only or not all(isinstance(f, str) and f for f in fields):
        logger.warning("bot.card_action_invalid line=%s", line[:LINE_EXCERPT_CHARS])
        return None
    event_id, operator_id, chat_id = (str(field) for field in fields)
    token = event.get("token") if event else None
    return CardAction(
        event_id=event_id,
        operator_id=operator_id,
        chat_id=chat_id,
        token=token if isinstance(token, str) else "",
        value={str(key): str(item) for key, item in value.items()},
    )


class ListenerProcess(Protocol):
    @property
    def stdout(self) -> IO[str] | None: ...

    @property
    def pid(self) -> int: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def kill(self) -> None: ...


type Spawn = Callable[..., ListenerProcess]


class CardListener:
    def __init__(self, process: ListenerProcess, thread: threading.Thread) -> None:
        self._process = process
        self._thread = thread

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def stop(self) -> None:
        self._signal_group(signal.SIGTERM)
        try:
            self._process.wait(timeout=STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            self._signal_group(signal.SIGKILL)
            try:
                self._process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                logger.warning("bot.card_listener_stop_failed pid=%s", self._process.pid)

    def _signal_group(self, signal_number: int) -> None:
        try:
            os.killpg(os.getpgid(self._process.pid), signal_number)
        except OSError:
            logger.warning("bot.card_listener_stop_failed pid=%s", self._process.pid)


def start_card_listener(
    on_action: Callable[[CardAction], None], *, spawn: Spawn = subprocess.Popen
) -> CardListener | None:
    try:
        process = spawn(
            LISTENER_ARGV,
            stdout=subprocess.PIPE,
            stdin=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
    except OSError as error:
        logger.warning("bot.card_listener_failed error=%s", error)
        return None
    thread = threading.Thread(
        target=_pump, args=(process, on_action), name="card-actions", daemon=True
    )
    thread.start()
    logger.info("bot.card_listener_started pid=%s", process.pid)
    return CardListener(process, thread)


def _pump(process: ListenerProcess, on_action: Callable[[CardAction], None]) -> None:
    _handle_lines(process.stdout, on_action)
    logger.warning(
        "bot.card_listener_exited pid=%s returncode=%s",
        process.pid,
        process.wait(timeout=STOP_TIMEOUT_SECONDS),
    )


def _handle_lines(stream: IO[str] | None, on_action: Callable[[CardAction], None]) -> None:
    for line in stream or ():
        action = parse_card_action(line.strip()) if line.strip() else None
        if action is None:
            continue
        try:
            on_action(action)
        except Exception:
            logger.exception("bot.card_action_failed event_id=%s", action.event_id)


def _json_object(text: object) -> dict[str, Any] | None:
    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None
