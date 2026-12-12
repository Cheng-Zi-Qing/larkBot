from __future__ import annotations

import json
import logging
import subprocess
from typing import Any
from unittest.mock import MagicMock, patch

import anthropic
import httpx2
import pytest

import llm
from bot import self_check
from bot.self_check import CheckFailure, lark_identities, llm_reachable, report, run_checks
from shared.result import Err, Ok


class StatusCli:
    def __init__(self, stdout: str, *, stderr: str = "", error: Exception | None = None) -> None:
        self.calls: list[list[str]] = []
        self._stdout = stdout
        self._stderr = stderr
        self._error = error

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if self._error is not None:
            raise self._error
        return subprocess.CompletedProcess(argv, 0, stdout=self._stdout, stderr=self._stderr)


def identities(bot: dict[str, object] | None, user: dict[str, object] | None) -> str:
    found = {name: value for name, value in (("bot", bot), ("user", user)) if value is not None}
    return json.dumps({"identities": found})


READY = {"available": True, "message": "ready"}


def test_both_identities_ready_pass() -> None:
    run = StatusCli(identities(READY, READY))

    assert lark_identities(run) == []
    assert run.calls == [["lark-cli", "auth", "status", "--json", "--verify"]]


def test_an_unavailable_user_identity_is_reported_with_its_message() -> None:
    expired = {"available": False, "message": "User identity: token expired"}

    failures = lark_identities(StatusCli(identities(READY, expired)))

    assert failures == [CheckFailure("lark_cli.user", "User identity: token expired")]


def test_a_missing_identity_is_reported() -> None:
    assert lark_identities(StatusCli(identities(READY, None))) == [
        CheckFailure("lark_cli.user", "没有这个身份")
    ]


@pytest.mark.parametrize("stdout", ["not json", "[]", '{"identities": []}'])
def test_unreadable_status_fails_the_check(stdout: str) -> None:
    failures = lark_identities(StatusCli(stdout, stderr="boom"))

    assert failures
    assert all(failure.check.startswith("lark_cli") for failure in failures)


@pytest.mark.parametrize(
    "error", [OSError("no lark-cli"), subprocess.TimeoutExpired(["lark-cli"], 30)]
)
def test_a_cli_that_cannot_run_fails_the_check(error: Exception) -> None:
    [failure] = lark_identities(StatusCli("", error=error))

    assert failure.check == "lark_cli"


def test_llm_errors_fail_the_llm_check() -> None:
    assert llm_reachable(lambda: Err("llm.unreachable", "401")) == [
        CheckFailure("llm", "llm.unreachable: 401")
    ]
    assert llm_reachable(lambda: Ok(None)) == []


def test_the_llm_probe_turns_api_errors_into_err() -> None:
    client = MagicMock()
    client.chat.side_effect = anthropic.AuthenticationError(
        "bad key",
        response=httpx2.Response(401, request=httpx2.Request("POST", "https://api.test")),
        body=None,
    )

    with patch.object(llm, "get_client", return_value=client):
        outcome = llm.probe()

    assert isinstance(outcome, Err)
    assert outcome.code == "llm.unreachable"


def test_the_llm_probe_passes_when_the_model_answers() -> None:
    with patch.object(llm, "get_client", return_value=MagicMock()):
        assert llm.probe() == Ok(None)


def test_a_crashing_check_counts_as_a_failure(caplog: pytest.LogCaptureFixture) -> None:
    def broken() -> list[CheckFailure]:
        raise TypeError("bad timeout")

    with caplog.at_level(logging.ERROR):
        failures = run_checks([broken, lambda: [CheckFailure("llm", "down")]])

    assert [failure.check for failure in failures] == ["broken", "llm"]
    assert "bot.self_check_crashed" in caplog.text


def test_failures_are_logged_and_sent_as_one_alert(caplog: pytest.LogCaptureFixture) -> None:
    alerts: list[str] = []
    failures = [CheckFailure("lark_cli.user", "expired"), CheckFailure("llm", "401")]

    with caplog.at_level(logging.ERROR):
        report(failures, alert=alerts.append)

    [text] = alerts
    assert "lark_cli.user：expired" in text
    assert "llm：401" in text
    assert caplog.text.count("bot.self_check_failed") == 2


def test_a_clean_check_sends_nothing(caplog: pytest.LogCaptureFixture) -> None:
    alerts: list[str] = []

    with caplog.at_level(logging.INFO):
        self_check.run_once(alert=alerts.append, checks=[lambda: []])

    assert alerts == []
    assert "bot.self_check_passed" in caplog.text
