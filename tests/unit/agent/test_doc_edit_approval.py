from __future__ import annotations

from types import SimpleNamespace

import pytest

import bot
from agent.gate import RoundType, classify_round
from agent.planner import PlanState


def call(name: str, arguments: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(id="t1", name=name, input=arguments)


def confirmed_plan() -> PlanState:
    return PlanState(steps=["改文档"], confirmed=True, total_steps=1)


@pytest.mark.parametrize(
    ("tool_name", "arguments", "disposition"),
    [
        (
            "edit_doc",
            {"doc": "d", "command": "block_replace", "block_id": "b", "content": "x"},
            RoundType.TOOL_EXEC,
        ),
        ("edit_doc", {"doc": "d", "command": "append", "content": "x"}, RoundType.TOOL_EXEC),
        ("edit_doc", {"doc": "d", "command": "APPEND", "content": "x"}, RoundType.HITL_PAUSE),
        ("undo_doc_edit", {}, RoundType.TOOL_EXEC),
        ("edit_doc", {"doc": "d", "command": "overwrite", "content": "x"}, RoundType.HITL_PAUSE),
        (
            "edit_doc",
            {"doc": "d", "command": "block_delete", "block_id": "b"},
            RoundType.HITL_PAUSE,
        ),
        ("doc_revert", {"doc": "d", "history_version_id": "3"}, RoundType.HITL_PAUSE),
    ],
)
def test_reversible_doc_edits_run_without_a_second_confirmation(
    tool_name: str, arguments: dict[str, str], disposition: RoundType
) -> None:
    assert callable(bot.main)

    assert classify_round([call(tool_name, arguments)], confirmed_plan(), set(), []) is disposition
