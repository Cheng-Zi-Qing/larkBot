from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

import bot
import personas
import tools
import workflows

GOLDEN = Path(__file__).parents[1] / "golden" / "persona_capabilities.json"
KEPT = ["analyst", "assistant", "pm", "reviewer"]
SLASH_COMMAND = re.compile(r"(?<![\w/])/(assis(-[a-z])?|analyst|pm|ops|reviewer|assistant)\b")


@pytest.fixture(autouse=True)
def default_persona() -> Iterator[None]:
    personas.switch(personas.DEFAULT_KEY)
    yield
    personas.switch(personas.DEFAULT_KEY)


def test_only_the_four_kept_personas_remain() -> None:
    assert sorted(personas.list_all()) == KEPT
    assert personas.get("ops") is None


@pytest.mark.parametrize("key", KEPT)
def test_each_persona_keeps_its_tools_and_workflows(key: str) -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))[key]
    assert callable(bot.main)

    personas.switch(key)

    assert [schema["name"] for schema in tools.get_tool_definitions()] == golden["tools"]
    assert (
        sorted(
            workflow_id
            for workflow_id, workflow in workflows._REGISTRY.items()
            if workflow.persona == key
        )
        == golden["workflows"]
    )


def test_no_workflow_or_tool_belongs_to_the_retired_persona() -> None:
    assert all(workflow.persona in KEPT for workflow in workflows._REGISTRY.values())
    assert "content_research_brief" not in tools.TOOL_REGISTRY
    assert "campaign_tracker" not in tools.TOOL_REGISTRY


@pytest.mark.parametrize("key", KEPT)
def test_no_persona_prompt_tells_the_owner_to_type_a_command(key: str) -> None:
    prompt = personas.build_system_prompt(key)

    assert SLASH_COMMAND.findall(prompt) == []
    assert "ops" not in re.findall(r"[a-z]+", prompt.split("[跨角色协作]")[1])


def test_switching_changes_the_current_persona_and_its_prompt() -> None:
    switched = personas.switch("pm")

    assert switched is not None
    assert switched is personas.get("pm")
    assert personas.current() == "pm"
    assert personas.system_prompt().startswith(switched.prompt)


def test_an_unknown_key_leaves_the_persona_alone() -> None:
    assert personas.switch("ops") is None
    assert personas.current() == personas.DEFAULT_KEY


@pytest.mark.parametrize(
    ("message", "key", "remainder"),
    [
        ("切换到产品经理", "pm", ""),
        ("切换到「产品经理」吧", "pm", ""),
        ("换成审稿人", "reviewer", ""),
        ("切到 分析师 角色", "analyst", ""),
        ("改用市场分析师模式。", "analyst", ""),
        ("换成审稿人角色吧", "reviewer", ""),
        ("切换到管家", "assistant", ""),
        ("切换到PM，帮我写个 PRD", "pm", "帮我写个 PRD"),
        ("换成产品经理：对比一下 Notion 和飞书", "pm", "对比一下 Notion 和飞书"),
    ],
)
def test_a_switch_request_names_the_persona(message: str, key: str, remainder: str) -> None:
    parsed = personas.parse_switch_request(message)

    assert parsed is not None
    assert (parsed[0].key, parsed[1]) == (key, remainder)


@pytest.mark.parametrize(
    "message",
    ["切换到运营", "帮我切换到产品经理的视角写一段", "产品经理怎么看", "换成英文回复", "切换到"],
)
def test_other_messages_are_not_switch_requests(message: str) -> None:
    assert personas.parse_switch_request(message) is None


@given(st.text(max_size=40))
def test_text_without_a_switch_word_is_never_a_switch_request(text: str) -> None:
    if any(text.strip().startswith(prefix) for prefix in personas.SWITCH_PREFIXES):
        return
    assert personas.parse_switch_request(text) is None


def test_routing_suggests_another_persona_by_name() -> None:
    suggested = personas.routing_suggestion("帮我写一份竞品分析")

    assert suggested is personas.get("pm")
    personas.switch("pm")
    assert personas.routing_suggestion("帮我写一份竞品分析") is None
