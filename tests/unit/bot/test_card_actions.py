from __future__ import annotations

import io
import json
import logging
from typing import Any

import pytest

from bot.card_actions import CardAction, parse_card_action, start_card_listener

CALLBACK = "tok-1"


def event_line(**overrides: Any) -> str:
    event: dict[str, Any] = {
        "type": "card.action.trigger",
        "event_id": "ev-1",
        "operator_id": "ou_owner",
        "chat_id": "oc_chat",
        "message_id": "om_1",
        "token": CALLBACK,
        "action_tag": "button",
        "action_value": json.dumps({"op": "pause", "job_id": "a", "view": "list"}),
    }
    event.update(overrides)
    return json.dumps(event)


def test_a_button_click_is_parsed() -> None:
    assert parse_card_action(event_line()) == CardAction(
        event_id="ev-1",
        operator_id="ou_owner",
        chat_id="oc_chat",
        token=CALLBACK,
        value={"op": "pause", "job_id": "a", "view": "list"},
    )


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        "[]",
        event_line(action_value="not json"),
        event_line(action_value=json.dumps(["op"])),
        event_line(action_value=json.dumps({"op": 1})),
        event_line(event_id=""),
        event_line(operator_id=None),
        event_line(chat_id=""),
    ],
)
def test_anything_malformed_is_dropped_and_logged(
    line: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        assert parse_card_action(line) is None

    assert "bot.card_action_invalid" in caplog.text


def test_a_missing_token_is_allowed() -> None:
    action = parse_card_action(event_line(token=None))

    assert action is not None
    assert action.token == ""


class FakeProcess:
    def __init__(self, lines: list[str]) -> None:
        self.stdout = io.StringIO("".join(f"{line}\n" for line in lines))
        self.pid = 4242
        self.waited = False

    def wait(self, timeout: float | None = None) -> int:
        self.waited = True
        return 0

    def kill(self) -> None:
        self.waited = True


def test_the_listener_hands_every_valid_click_to_the_handler() -> None:
    process = FakeProcess([event_line(), "", "garbage", event_line(event_id="ev-2")])
    spawned: list[tuple[str, ...]] = []
    seen: list[str] = []

    def spawn(argv: tuple[str, ...], **options: Any) -> FakeProcess:
        spawned.append(argv)
        return process

    listener = start_card_listener(lambda action: seen.append(action.event_id), spawn=spawn)

    assert listener is not None
    listener.join()
    assert seen == ["ev-1", "ev-2"]
    assert spawned == [("lark-cli", "event", "consume", "card.action.trigger", "--as", "bot")]


def test_a_failing_handler_does_not_stop_the_listener(caplog: pytest.LogCaptureFixture) -> None:
    process = FakeProcess([event_line(), event_line(event_id="ev-2")])
    seen: list[str] = []

    def handle(action: CardAction) -> None:
        seen.append(action.event_id)
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR):
        listener = start_card_listener(handle, spawn=lambda argv, **options: process)
        assert listener is not None
        listener.join()

    assert seen == ["ev-1", "ev-2"]
    assert "bot.card_action_failed" in caplog.text


def test_a_listener_that_cannot_start_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    def spawn(argv: tuple[str, ...], **options: Any) -> FakeProcess:
        raise FileNotFoundError("lark-cli")

    with caplog.at_level(logging.WARNING):
        assert start_card_listener(lambda action: None, spawn=spawn) is None

    assert "bot.card_listener_failed" in caplog.text


def test_a_listener_that_ends_says_so(caplog: pytest.LogCaptureFixture) -> None:
    process = FakeProcess([event_line()])

    with caplog.at_level(logging.WARNING):
        listener = start_card_listener(lambda action: None, spawn=lambda argv, **options: process)
        assert listener is not None
        listener.join()

    assert "bot.card_listener_exited pid=4242 returncode=0" in caplog.text
    assert process.waited is True
