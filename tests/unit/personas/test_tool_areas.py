from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

import bot
import personas
import tools
import workflows
from personas.base import BASE_RULES, missing_area_hint

KEYS = ["analyst", "assistant", "pm", "reviewer"]


@pytest.fixture(autouse=True)
def default_persona() -> Iterator[None]:
    assert callable(bot.main)
    personas.switch(personas.DEFAULT_KEY)
    yield
    personas.switch(personas.DEFAULT_KEY)


def loaded(key: str) -> set[str]:
    personas.switch(key)
    return {schema["name"] for schema in tools.get_tool_definitions()}


def named_tools(text: str) -> set[str]:
    return {
        name
        for name in tools.TOOL_REGISTRY
        if re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])", text)
    }


def test_tool_names_are_found_next_to_chinese_text() -> None:
    assert named_tools("飞书链接(read_doc读取)，用sheet_read读表") == {"read_doc", "sheet_read"}
    assert named_tools("doc_read_doc") == set()


def test_every_built_in_tool_belongs_to_a_known_area() -> None:
    unknown = {
        name: t.area for name, t in tools.TOOL_REGISTRY.items() if t.area not in tools.TOOL_AREAS
    }
    custom = [name for name, t in tools.TOOL_REGISTRY.items() if t.area == tools.CUSTOM_AREA]

    assert unknown == {}
    assert custom == []


@pytest.mark.parametrize("key", KEYS)
def test_each_persona_names_only_known_areas(key: str) -> None:
    areas = personas.get(key).tool_areas  # type: ignore[union-attr]

    assert areas is not None
    assert areas <= tools.TOOL_AREAS


@pytest.mark.parametrize("key", KEYS)
def test_every_tool_the_shared_rules_name_is_loaded(key: str) -> None:
    assert named_tools(BASE_RULES) <= loaded(key)


@pytest.mark.parametrize("key", KEYS)
def test_every_tool_a_persona_s_prompt_or_workflows_name_is_loaded(key: str) -> None:
    texts = [personas.get(key).prompt]  # type: ignore[union-attr]
    for workflow in workflows._REGISTRY.values():
        if workflow.persona == key:
            texts += [*workflow.steps, *workflow.tools_hint, workflow.output_template or ""]

    assert named_tools("\n".join(texts)) <= loaded(key)


def test_a_persona_s_own_tools_load_only_for_it() -> None:
    own = {name: t.area for name, t in tools.TOOL_REGISTRY.items() if t.area in KEYS}

    assert len(own) >= 6
    assert {name: [key for key in KEYS if name in loaded(key)] for name in own} == {
        name: [owner] for name, owner in own.items()
    }


def test_the_default_persona_keeps_its_everyday_tools() -> None:
    everyday = {
        "get_agenda",
        "send_message",
        "send_mail",
        "create_task",
        "create_slides",
        "meeting_digest",
    }

    assert everyday <= loaded("assistant")


def test_a_custom_tool_loads_for_every_persona(monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tools.ToolDef(
        name="my_custom_tool",
        description="d",
        identity="",
        claude_schema={"name": "my_custom_tool", "description": "d", "input_schema": {}},
    )
    monkeypatch.setitem(tools.TOOL_REGISTRY, "my_custom_tool", custom)

    assert all("my_custom_tool" in loaded(key) for key in KEYS)


def test_a_custom_tool_still_respects_the_persona_s_categories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sender = tools.ToolDef(
        name="my_sender",
        description="d",
        identity="",
        category="communicate",
        claude_schema={"name": "my_sender", "description": "d", "input_schema": {}},
    )
    monkeypatch.setitem(tools.TOOL_REGISTRY, "my_sender", sender)

    assert [key for key in KEYS if "my_sender" in loaded(key)] == ["assistant"]


@pytest.mark.parametrize(
    ("key", "missing"),
    [
        ("analyst", "日历、会议记录、消息、邮件、任务、幻灯片"),
        ("reviewer", "日历、会议记录、消息、邮件、任务、幻灯片、Markdown 云文档"),
        ("pm", "邮件、幻灯片"),
    ],
)
def test_a_narrowed_persona_is_told_what_it_lacks(key: str, missing: str) -> None:
    prompt = personas.build_system_prompt(key)

    assert f"当前角色没有{missing}类工具" in prompt
    assert "切换到助理" in prompt


def test_the_assistant_is_not_told_it_lacks_anything() -> None:
    assert "[工具范围]" not in personas.build_system_prompt("assistant")
    assert missing_area_hint(None) == ""
