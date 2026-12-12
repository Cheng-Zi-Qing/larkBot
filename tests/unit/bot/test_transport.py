from __future__ import annotations

import logging
import subprocess
from typing import Any

import pytest

from bot.transport import send_reply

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
