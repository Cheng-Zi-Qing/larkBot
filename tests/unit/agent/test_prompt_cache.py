from __future__ import annotations

from typing import Any

import pytest

import config
from agent.prompt_cache import with_cache_breakpoint
from llm import CACHE_CONTROL

CLAUDE = "claude-opus-5-5"


@pytest.fixture(autouse=True)
def anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(config, "LLM_PROMPT_CACHE", True)


def test_a_question_becomes_a_cached_text_block() -> None:
    earlier = {"role": "assistant", "content": "好"}
    messages = [earlier, {"role": "user", "content": "再说说"}]

    marked = with_cache_breakpoint(messages, model=CLAUDE)

    assert marked == [
        earlier,
        {
            "role": "user",
            "content": [{"type": "text", "text": "再说说", "cache_control": CACHE_CONTROL}],
        },
    ]
    assert messages[1] == {"role": "user", "content": "再说说"}


def test_only_the_last_tool_result_carries_the_breakpoint() -> None:
    first = {"type": "tool_result", "tool_use_id": "t1", "content": "a"}
    last = {"type": "tool_result", "tool_use_id": "t2", "content": "b"}
    messages = [{"role": "user", "content": [first, last]}]

    [marked] = with_cache_breakpoint(messages, model=CLAUDE)

    assert marked["content"] == [first, {**last, "cache_control": CACHE_CONTROL}]
    assert "cache_control" not in last


@pytest.mark.parametrize(
    ("provider", "enabled", "model"),
    [
        ("openai", True, CLAUDE),
        ("anthropic", False, CLAUDE),
        ("anthropic", True, "deepseek-chat"),
    ],
)
def test_nothing_is_marked_where_caching_does_not_apply(
    monkeypatch: pytest.MonkeyPatch, provider: str, enabled: bool, model: str
) -> None:
    monkeypatch.setattr(config, "LLM_PROVIDER", provider)
    monkeypatch.setattr(config, "LLM_PROMPT_CACHE", enabled)
    messages = [{"role": "user", "content": "你好"}]

    assert with_cache_breakpoint(messages, model=model) == messages


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [{"role": "assistant", "content": "好"}],
        [{"role": "user", "content": []}],
    ],
)
def test_nothing_to_mark_is_left_alone(messages: list[dict[str, Any]]) -> None:
    assert with_cache_breakpoint(messages, model=CLAUDE) == messages
