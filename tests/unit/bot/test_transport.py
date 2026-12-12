from __future__ import annotations

import json
import logging
import subprocess
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bot import transport
from bot.transport import dedup_check, seen, send_card, send_reply, update_card
from shared.result import Err, Ok

CHAT = "oc_chat"


class ScriptedLarkCli:
    def __init__(self, *returncodes: int, error: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self._returncodes = list(returncodes)
        self._error = error

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if self._error is not None:
            raise self._error
        code = self._returncodes.pop(0) if self._returncodes else 0
        return subprocess.CompletedProcess(argv, code, stdout="", stderr="rejected")


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_a_reply_is_sent_as_markdown_to_the_chat() -> None:
    cli = ScriptedLarkCli(0)

    send_reply(CHAT, "## 结论\n- 一\n- 二", run=cli)

    [argv] = cli.calls
    assert argv[:5] == ["lark-cli", "im", "+messages-send", "--as", "bot"]
    assert flag_value(argv, "--chat-id") == CHAT
    assert flag_value(argv, "--markdown") == "## 结论\n- 一\n- 二"


def test_a_threaded_reply_is_sent_as_markdown_to_the_message() -> None:
    cli = ScriptedLarkCli(0)

    send_reply(CHAT, "好的", "om_1", run=cli)

    [argv] = cli.calls
    assert "+messages-reply" in argv
    assert flag_value(argv, "--message-id") == "om_1"
    assert flag_value(argv, "--markdown") == "好的"


def test_a_rejected_markdown_reply_is_resent_as_plain_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cli = ScriptedLarkCli(1, 0)

    with caplog.at_level(logging.WARNING):
        send_reply(CHAT, "**x**", run=cli)

    _, fallback = cli.calls
    assert flag_value(fallback, "--text") == "**x**"
    assert "bot.reply_send_failed" in caplog.text


def test_a_send_that_raises_is_logged_and_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    cli = ScriptedLarkCli(error=subprocess.TimeoutExpired("lark-cli", 15))

    with caplog.at_level(logging.WARNING):
        send_reply(CHAT, "hi", run=cli)

    assert "bot.reply_send_failed" in caplog.text


def test_a_timed_out_reply_is_not_resent() -> None:
    cli = ScriptedLarkCli(error=subprocess.TimeoutExpired("lark-cli", 15))

    send_reply(CHAT, "hi", run=cli)

    assert len(cli.calls) == 1


def test_a_reply_that_cannot_be_passed_to_the_cli_is_logged_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cli = ScriptedLarkCli(error=ValueError("embedded null byte"))

    with caplog.at_level(logging.WARNING):
        send_reply(CHAT, "a\x00b", run=cli)

    assert "bot.reply_send_failed" in caplog.text


@pytest.mark.parametrize("text", ["@.env", "-", "@/etc/passwd 你好"])
def test_a_reply_is_never_read_as_a_file_or_stdin_by_the_cli(text: str) -> None:
    cli = ScriptedLarkCli(0)

    send_reply(CHAT, text, run=cli)

    sent = flag_value(cli.calls[0], "--markdown")
    assert not sent.startswith(("@", "-"))
    assert sent.strip("\u200b") == text


CARD = {"schema": "2.0", "body": {"elements": [{"tag": "markdown", "content": "你好"}]}}


def test_a_card_is_sent_as_an_interactive_message() -> None:
    cli = ScriptedLarkCli(0)

    sent = send_card(CHAT, CARD, run=cli)

    [argv] = cli.calls
    assert sent is True
    assert argv[:5] == ["lark-cli", "im", "+messages-send", "--as", "bot"]
    assert flag_value(argv, "--chat-id") == CHAT
    assert flag_value(argv, "--msg-type") == "interactive"
    assert json.loads(flag_value(argv, "--content")) == CARD
    assert "你好" in flag_value(argv, "--content")


@pytest.mark.parametrize(
    "cli", [ScriptedLarkCli(1), ScriptedLarkCli(error=subprocess.TimeoutExpired("lark-cli", 15))]
)
def test_a_card_that_did_not_go_out_is_reported(
    cli: ScriptedLarkCli, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        sent = send_card(CHAT, CARD, run=cli)

    assert sent is False
    assert "bot.card_send_failed" in caplog.text


def test_a_card_is_updated_with_the_callback_token() -> None:
    cli = ScriptedLarkCli(0)

    updated = update_card("tok-1", CARD, run=cli)

    [argv] = cli.calls
    assert updated is True
    assert argv[:4] == ["lark-cli", "api", "POST", "/open-apis/interactive/v1/card/update"]
    assert flag_value(argv, "--as") == "bot"
    assert json.loads(flag_value(argv, "--data")) == {"token": "tok-1", "card": CARD}


def test_a_failed_card_update_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        updated = update_card("tok-1", CARD, run=ScriptedLarkCli(1))

    assert updated is False
    assert "bot.card_update_failed" in caplog.text


def test_seen_peeks_without_recording() -> None:
    assert seen("om-peek-1") is False
    assert seen("om-peek-1") is False
    dedup_check("om-peek-1")
    assert seen("om-peek-1") is True
    assert seen("") is False


def test_a_delivered_reply_reports_ok() -> None:
    assert send_reply(CHAT, "hi", run=ScriptedLarkCli(0)) == Ok(None)


def test_a_reply_rejected_in_both_formats_reports_send_failed() -> None:
    sent = send_reply(CHAT, "hi", run=ScriptedLarkCli(1, 1))

    assert isinstance(sent, Err)
    assert sent.code == "transport.send_failed"


def test_a_reply_the_cli_could_not_run_reports_send_failed() -> None:
    sent = send_reply(CHAT, "hi", run=ScriptedLarkCli(error=OSError("no lark-cli")))

    assert isinstance(sent, Err)
    assert sent.code == "transport.send_failed"


class FakeClock:
    def __init__(self) -> None:
        self.seconds = 1000.0

    def __call__(self) -> float:
        return self.seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr(transport._Clock, "now", fake)
    with transport._seen_lock:
        transport._seen_messages.clear()
    return fake


def test_a_redelivered_message_within_the_ttl_is_a_duplicate(clock: FakeClock) -> None:
    assert dedup_check("om_ttl") is False
    clock.seconds += transport.DEDUP_TTL_SECONDS - 1

    assert dedup_check("om_ttl") is True


def test_a_message_id_is_forgotten_after_the_ttl(clock: FakeClock) -> None:
    dedup_check("om_old")
    clock.seconds += transport.DEDUP_TTL_SECONDS

    assert seen("om_old") is False
    assert dedup_check("om_old") is False


def test_overflow_forgets_only_the_oldest_ids(clock: FakeClock) -> None:
    for index in range(transport.DEDUP_CAPACITY + 1):
        dedup_check(f"om_{index}")

    assert seen("om_0") is False
    assert seen("om_1") is True
    assert seen(f"om_{transport.DEDUP_CAPACITY}") is True


@settings(max_examples=50, deadline=None)
@given(st.lists(st.sampled_from([f"om_{i}" for i in range(8)]), max_size=40))
def test_a_message_id_is_reported_new_only_once_within_the_ttl(ids: list[str]) -> None:
    with transport._seen_lock:
        transport._seen_messages.clear()
    reported_new = [message_id for message_id in ids if not dedup_check(message_id)]

    assert sorted(reported_new) == sorted(set(ids))
