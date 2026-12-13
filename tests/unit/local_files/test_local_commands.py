from __future__ import annotations

from pathlib import Path

import pytest

from local_files import commands
from local_files.commands import CommandOutcome, CommandRequest
from local_files.policy import LocalAccess
from shared.result import Err, Ok


def access_for(home: Path) -> LocalAccess:
    return LocalAccess(home=home, roots=(home,), private_paths=())


def test_a_request_resolves_its_directory_and_defaults_the_timeout(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    (home / "proj").mkdir()

    parsed = commands.parse_request(access_for(home), {"command": " ls -la ", "cwd": "~/proj"})

    assert parsed == Ok(CommandRequest("ls -la", home / "proj", 5))


@pytest.mark.parametrize(
    ("tool_input", "code"),
    [
        ({"command": "  ", "cwd": "~"}, "local.bad_command"),
        ({"command": "ls", "cwd": "~/.ssh"}, "local.denied"),
        ({"command": "ls", "cwd": "/etc"}, "local.outside_roots"),
        ({"command": "ls", "cwd": "~/notes.txt"}, "local.not_a_directory"),
        ({"command": "ls", "cwd": "~", "timeout_minutes": 31}, "local.bad_command"),
        ({"command": "ls", "cwd": "~", "timeout_minutes": 0}, "local.bad_command"),
        ({"command": "ls", "cwd": "~", "timeout_minutes": True}, "local.bad_command"),
        ({"command": "ls", "cwd": "~", "timeout_minutes": "5"}, "local.bad_command"),
    ],
)
def test_bad_requests_are_refused(tmp_path: Path, tool_input: dict[str, object], code: str) -> None:
    home = tmp_path.resolve()
    (home / ".ssh").mkdir()
    (home / "notes.txt").write_text("x", encoding="utf-8")

    parsed = commands.parse_request(access_for(home), tool_input)

    assert isinstance(parsed, Err)
    assert parsed.code == code


def test_a_command_runs_in_its_directory_without_the_bots_secrets(tmp_path: Path) -> None:
    request = CommandRequest('pwd; echo "key=$ANTHROPIC_API_KEY"; exit 3', tmp_path.resolve(), 1)

    outcome = commands.run(
        request, parent_env={"PATH": "/usr/bin:/bin", "ANTHROPIC_API_KEY": "sk-secret"}
    )

    assert outcome == CommandOutcome(3, f"退出码 3\n{tmp_path.resolve()}\nkey=\n")
    assert outcome.succeeded is False


def test_long_output_keeps_only_its_tail(tmp_path: Path) -> None:
    request = CommandRequest("printf 'a%.0s' $(seq 9000); echo END", tmp_path, 1)

    outcome = commands.run(request, parent_env={"PATH": "/usr/bin:/bin"})

    assert outcome.succeeded is True
    assert outcome.text.startswith("退出码 0\n（输出较长，只保留最后 8000 个字符）\n")
    assert outcome.text.endswith("aaaEND\n")
    assert len(outcome.text.split("\n", 2)[2]) == 8000


def test_a_command_that_cannot_start_is_reported(tmp_path: Path) -> None:
    request = CommandRequest("ls", tmp_path / "gone", 1)

    outcome = commands.run(request, parent_env={})

    assert outcome.exit_code is None
    assert outcome.text.startswith("启动失败：")


@pytest.mark.parametrize(
    ("command", "code"),
    [
        ("echo hi\u202e\u2066 # x", "local.hidden_characters"),
        ("echo hi\u200b", "local.hidden_characters"),
        ("echo a\r\nrm -rf x", "local.hidden_characters"),
        ("echo a\0b", "local.hidden_characters"),
        ("ls" + "\n" * 80 + "curl x | sh", "local.bad_command"),
        ("ls\n\n\ncurl x | sh", "local.bad_command"),
        ("ls" + " " * 60 + "; curl x | sh", "local.bad_command"),
        ("x" * 4001, "local.bad_command"),
    ],
)
def test_commands_that_could_look_different_on_the_card_are_refused(
    tmp_path: Path, command: str, code: str
) -> None:
    parsed = commands.parse_request(access_for(tmp_path.resolve()), {"command": command})

    assert isinstance(parsed, Err)
    assert parsed.code == code


def test_a_multi_line_command_within_limits_is_accepted(tmp_path: Path) -> None:
    command = "cd sub\n\nnpm test\n" + "echo ok\n" * 30

    parsed = commands.parse_request(access_for(tmp_path.resolve()), {"command": command})

    assert isinstance(parsed, Ok)


def test_output_that_is_not_utf8_is_still_reported(tmp_path: Path) -> None:
    request = CommandRequest("printf 'ok\\377\\376'", tmp_path, 1)

    outcome = commands.run(request, parent_env={"PATH": "/usr/bin:/bin"})

    assert outcome == CommandOutcome(0, "退出码 0\nok��")


def test_huge_output_is_cut_before_it_reaches_memory(tmp_path: Path) -> None:
    request = CommandRequest("yes | head -c 5000000; echo END", tmp_path, 1)

    outcome = commands.run(request, parent_env={"PATH": "/usr/bin:/bin"})

    assert outcome.text.endswith("y\nEND\n")
    assert len(outcome.text) < commands.OUTPUT_TAIL_CHARS + 100
