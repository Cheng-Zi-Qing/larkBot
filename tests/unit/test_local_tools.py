from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

import bot
import config
import local_tools
import tools
from bot import job_control
from tests.unit.bot.test_job_control import CHAT, Rig, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import header_of


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path.resolve()
    (root / "proj").mkdir()
    (root / "proj" / "run.sh").write_text("echo ok\n", encoding="utf-8")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: root))
    monkeypatch.setattr(config, "LOCAL_READ_ROOTS", (root,))
    monkeypatch.setattr(config, "LOCAL_PRIVATE_PATHS", ())
    return root


@pytest.fixture
def installed(rig: Rig) -> Iterator[Rig]:  # noqa: F811
    job_control.install(rig.control)
    yield rig
    job_control.install(None)


def call(name: str, tool_input: dict[str, object]) -> tools.ToolResult:
    assert callable(bot.main)
    return tools.execute_tool("req-1", name, tool_input, CHAT)


def test_local_tools_read_through_the_registry(home: Path) -> None:
    listed = call("local_list", {"path": "~/proj"})
    found = call("local_search", {"name_glob": "*.sh"})
    read = call("local_read", {"path": "proj/run.sh", "max_lines": 1})

    assert listed.output.endswith("run.sh  8 字节")
    assert found.output == str(home / "proj" / "run.sh")
    assert read.output.endswith("1\techo ok")


def test_a_refused_path_is_an_error_with_its_code(home: Path) -> None:
    result = call("local_read", {"path": "/etc/hosts"})

    assert result.success is False
    assert "local.outside_roots" in result.output


def test_run_command_proposes_with_the_chat_of_the_request(home: Path, installed: Rig) -> None:
    result = call("run_command", {"command": "echo hi", "cwd": "~/proj"})

    assert result.success is True
    assert "还没有执行" in result.output
    assert installed.channel.sent[-1][0] == CHAT
    assert header_of(installed.last_sent())[0] == "确认执行这条命令？"


def test_run_command_refuses_a_private_directory(home: Path, installed: Rig) -> None:
    (home / ".ssh").mkdir()

    result = call("run_command", {"command": "ls", "cwd": "~/.ssh"})

    assert result.success is False
    assert "local.denied" in result.output
    assert installed.channel.sent == []


def test_without_confirmations_nothing_can_run(home: Path) -> None:
    job_control.install(None)

    assert call("run_command", {"command": "ls", "cwd": "~"}).output == local_tools.DISABLED_REPLY
    assert call("get_command_results", {}).output == local_tools.DISABLED_REPLY
