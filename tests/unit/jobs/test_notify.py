from __future__ import annotations

import subprocess
from typing import Any

from jobs.model import Alert, AlertKind
from jobs.notify import LarkCliNotifier
from shared.result import Err, Ok

OWNER = "ou_owner"


class FakeLarkCli:
    def __init__(
        self, *, returncode: int = 0, stderr: str = "", error: Exception | None = None
    ) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self._returncode = returncode
        self._stderr = stderr
        self._error = error

    def __call__(self, argv: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((argv, options))
        if self._error is not None:
            raise self._error
        return subprocess.CompletedProcess(argv, self._returncode, stdout="", stderr=self._stderr)


def alert(key: str = "job:run-1:failure", text: str = "boom") -> Alert:
    return Alert(kind=AlertKind.FAILURE, job_id="job-a", text=text, idempotency_key=key)


def test_alert_is_sent_to_the_owner_as_the_bot_with_its_idempotency_key() -> None:
    cli = FakeLarkCli()

    result = LarkCliNotifier(OWNER, run=cli).send(alert())

    assert result == Ok(None)
    [(argv, options)] = cli.calls
    assert argv == [
        "lark-cli",
        "im",
        "+messages-send",
        "--as",
        "bot",
        "--user-id",
        OWNER,
        "--text",
        "boom",
        "--idempotency-key",
        "job:run-1:failure",
    ]
    assert options["timeout"] == 15


def test_keys_longer_than_the_cli_limit_are_hashed_to_a_stable_short_key() -> None:
    cli = FakeLarkCli()
    long_key = "job:" + "x" * 80 + ":failure"

    LarkCliNotifier(OWNER, run=cli).send(alert(key=long_key))
    LarkCliNotifier(OWNER, run=cli).send(alert(key=long_key))

    keys = [argv[argv.index("--idempotency-key") + 1] for argv, _ in cli.calls]
    assert keys[0] == keys[1]
    assert len(keys[0]) <= 50
    assert keys[0] != long_key


def test_key_of_exactly_fifty_characters_is_kept() -> None:
    cli = FakeLarkCli()
    key = "k" * 50

    LarkCliNotifier(OWNER, run=cli).send(alert(key=key))

    assert cli.calls[0][0][-1] == key


def test_nonzero_exit_is_a_notify_failure_with_truncated_stderr() -> None:
    cli = FakeLarkCli(returncode=2, stderr="e" * 500)

    result = LarkCliNotifier(OWNER, run=cli).send(alert())

    assert isinstance(result, Err)
    assert result.code == "jobs.notify_failed"
    assert result.message == "e" * 200


def test_timeout_is_a_notify_failure() -> None:
    cli = FakeLarkCli(error=subprocess.TimeoutExpired("lark-cli", 15))

    result = LarkCliNotifier(OWNER, run=cli).send(alert())

    assert isinstance(result, Err)
    assert result.code == "jobs.notify_failed"


def test_missing_cli_is_a_notify_failure() -> None:
    cli = FakeLarkCli(error=FileNotFoundError("lark-cli"))

    result = LarkCliNotifier(OWNER, run=cli).send(alert())

    assert isinstance(result, Err)
    assert result.code == "jobs.notify_failed"
