from __future__ import annotations

import json
import logging
import subprocess
from typing import Any

import pytest

from jobs.model import Alert, AlertKind
from jobs.notify import LarkCliNotifier
from shared.result import Err, Ok

OWNER = "ou_owner"
CARD = {"schema": "2.0", "header": {"title": {"tag": "plain_text", "content": "任务失败"}}}


class ScriptedLarkCli:
    def __init__(self, *returncodes: int) -> None:
        self.calls: list[list[str]] = []
        self._returncodes = list(returncodes)

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        code = self._returncodes.pop(0) if self._returncodes else 0
        return subprocess.CompletedProcess(argv, code, stdout="", stderr="card rejected")


def card_alert(key: str = "job:run-1:failure") -> Alert:
    return Alert(
        kind=AlertKind.FAILURE,
        job_id="job-a",
        text="任务失败 plain",
        idempotency_key=key,
        card_json=json.dumps(CARD, ensure_ascii=False),
    )


def flag_value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_an_alert_with_a_card_is_sent_as_an_interactive_message() -> None:
    cli = ScriptedLarkCli(0)

    result = LarkCliNotifier(OWNER, run=cli).send(card_alert())

    assert result == Ok(None)
    [argv] = cli.calls
    assert flag_value(argv, "--msg-type") == "interactive"
    assert json.loads(flag_value(argv, "--content")) == CARD
    assert flag_value(argv, "--user-id") == OWNER
    assert flag_value(argv, "--idempotency-key") == "job:run-1:failure"
    assert "--text" not in argv


def test_a_rejected_card_falls_back_to_text_under_its_own_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cli = ScriptedLarkCli(1, 0)

    with caplog.at_level(logging.WARNING):
        result = LarkCliNotifier(OWNER, run=cli).send(card_alert())

    assert result == Ok(None)
    _, fallback = cli.calls
    assert flag_value(fallback, "--text") == "任务失败 plain"
    assert flag_value(fallback, "--idempotency-key") == "job:run-1:failure:text"
    assert "jobs.card_send_failed" in caplog.text


def test_the_fallback_key_still_fits_the_cli_limit() -> None:
    cli = ScriptedLarkCli(1, 0)

    LarkCliNotifier(OWNER, run=cli).send(card_alert(key="k" * 50))

    card_key = flag_value(cli.calls[0], "--idempotency-key")
    text_key = flag_value(cli.calls[1], "--idempotency-key")
    assert len(text_key) <= 50
    assert text_key != card_key


def test_when_the_text_fallback_also_fails_the_send_fails() -> None:
    cli = ScriptedLarkCli(1, 1)

    result = LarkCliNotifier(OWNER, run=cli).send(card_alert())

    assert isinstance(result, Err)
    assert result.code == "jobs.notify_failed"


def test_a_timed_out_card_is_not_resent_as_text() -> None:
    cli = ScriptedLarkCli(0)

    def timing_out(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        cli.calls.append(argv)
        raise subprocess.TimeoutExpired("lark-cli", 15)

    result = LarkCliNotifier(OWNER, run=timing_out).send(card_alert())

    assert isinstance(result, Err)
    assert len(cli.calls) == 1


def test_alert_text_is_never_read_as_a_file_by_the_cli() -> None:
    cli = ScriptedLarkCli(0)
    alert = Alert(kind=AlertKind.FAILURE, job_id="job-a", text="@.env", idempotency_key="k")

    LarkCliNotifier(OWNER, run=cli).send(alert)

    assert not flag_value(cli.calls[0], "--text").startswith("@")


def test_a_bad_byte_in_the_alert_is_a_notify_failure_not_an_exception() -> None:
    def rejecting(argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        raise ValueError("embedded null byte")

    alert = Alert(kind=AlertKind.FAILURE, job_id="job-a", text="a\x00b", idempotency_key="k")

    result = LarkCliNotifier(OWNER, run=rejecting).send(alert)

    assert isinstance(result, Err)
    assert result.code == "jobs.notify_failed"
