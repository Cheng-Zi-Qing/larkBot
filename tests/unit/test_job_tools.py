from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

import bot
import job_tools
import tools
from bot import job_control
from tests.unit.bot.test_job_control import CHAT, Rig, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import header_of

assert callable(bot.main)

type ToolFunction = Callable[[dict[str, Any], dict[str, Any] | None], str]

JOB_TOOLS = ("list_jobs", "get_job_runs", "propose_job_change")


FUNCTIONS: dict[str, ToolFunction] = {
    "list_jobs": job_tools.list_jobs,
    "get_job_runs": job_tools.get_job_runs,
    "propose_job_change": job_tools.propose_job_change,
}


def call(name: str, tool_input: dict[str, Any]) -> str:
    return FUNCTIONS[name](tool_input, {"chat_id": CHAT})


def test_the_registry_runs_these_functions() -> None:
    for name, function in FUNCTIONS.items():
        assert id(tools.TOOL_REGISTRY[name].python_func) == id(function)


@pytest.fixture
def installed(rig: Rig) -> Iterator[Rig]:  # noqa: F811
    job_control.install(rig.control)
    yield rig
    job_control.install(None)


def test_job_tools_are_read_only_so_they_never_need_a_plan() -> None:
    for name in JOB_TOOLS:
        assert tools.TOOL_REGISTRY[name].category == "read"
        assert tools.TOOL_REGISTRY[name].label


def test_list_jobs_sends_the_list_card(installed: Rig) -> None:
    reply = call("list_jobs", {})

    assert header_of(installed.last_sent())[0] == "定时任务"
    assert "a（Alpha）" in reply


def test_get_job_runs_with_and_without_a_job(installed: Rig) -> None:
    call("get_job_runs", {"job_id": "a"})
    assert header_of(installed.last_sent())[0] == "Alpha"

    call("get_job_runs", {})
    assert header_of(installed.last_sent())[0] == "最近 1 天的运行"


def test_get_job_runs_with_a_run_returns_its_detail_without_a_card(installed: Rig) -> None:
    sent_before = len(installed.channel.sent)

    reply = call("get_job_runs", {"job_id": "a", "run_id": "run-404"})
    ignored = call("get_job_runs", {"run_id": "run-404"})

    assert "run-404" in reply
    assert len(installed.channel.sent) == sent_before + 1
    assert header_of(installed.last_sent())[0] == "最近 1 天的运行"
    assert "run-404" not in ignored


def test_propose_job_change_only_proposes(installed: Rig) -> None:
    reply = call("propose_job_change", {"action": "delete", "job_id": "a"})

    assert "还没有执行" in reply
    assert installed.job_ids() == ["a", "b"]
    assert header_of(installed.last_sent())[0] == "确认删除：Alpha？"


@pytest.mark.parametrize(
    "tool_input", [{"action": "explode", "job_id": "a"}, {"action": "delete"}, {}]
)
def test_propose_job_change_rejects_bad_input(installed: Rig, tool_input: dict[str, Any]) -> None:
    reply = call("propose_job_change", tool_input)

    assert "action" in reply
    assert installed.channel.sent == []


@pytest.mark.parametrize("name", JOB_TOOLS)
def test_job_tools_say_so_when_jobs_are_off(name: str) -> None:
    job_control.install(None)

    assert call(name, {"action": "pause", "job_id": "a"}) == "定时任务没有启用"


def test_propose_job_change_schema_lists_the_changes_and_the_edits() -> None:
    schema = tools.TOOL_REGISTRY["propose_job_change"].claude_schema
    action = schema["input_schema"]["properties"]["action"]

    assert action["enum"] == ["delete", "pause", "resume", "run", "add", "modify"]
    assert schema["input_schema"]["required"] == ["action"]
    assert "job_yaml" in schema["input_schema"]["properties"]


def test_the_tool_proposes_a_new_job_from_yaml(installed: Rig) -> None:
    reply = call(
        "propose_job_change",
        {
            "action": "add",
            "job_yaml": 'id: brief\nname: 早报\ntype: agent\nschedule: "0 8 * * *"\nprompt: x\n',
        },
    )

    assert "还没有生效" in reply
    assert header_of(installed.last_sent())[0] == "确认新增：早报？"


@pytest.mark.parametrize(
    "tool_input",
    [
        {"action": "add"},
        {"action": "add", "job_yaml": "  "},
        {"action": "modify", "job_yaml": "id: a\n"},
        {"action": "delete"},
        {"action": "rename", "job_id": "a"},
    ],
)
def test_the_tool_refuses_incomplete_requests(installed: Rig, tool_input: dict[str, Any]) -> None:
    assert call("propose_job_change", tool_input) == job_tools.BAD_INPUT_REPLY
    assert installed.channel.sent == []
