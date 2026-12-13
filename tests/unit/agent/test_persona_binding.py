from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import bot
import personas
from agent import loop
from llm import LLMResponse, ToolCall


@pytest.fixture(autouse=True)
def default_persona() -> Iterator[None]:
    assert callable(bot.main)
    personas.switch(personas.DEFAULT_KEY)
    yield
    personas.switch(personas.DEFAULT_KEY)


class ScriptedClient:
    def __init__(self, *responses: LLMResponse, on_chat: Any = None) -> None:
        self.responses = list(responses)
        self.tool_names: list[set[str]] = []
        self.systems: list[str] = []
        self.results: list[list[dict[str, Any]]] = []
        self.on_chat = on_chat

    def chat(self, **request: Any) -> LLMResponse:
        self.tool_names.append({tool["name"] for tool in request["tools"]})
        self.systems.append(request["system"])
        if self.on_chat:
            self.on_chat()
        return self.responses.pop(0)

    def build_assistant_message(self, response: LLMResponse) -> dict[str, Any]:
        return {"role": "assistant", "content": response.text or ""}

    def build_tool_results(self, tool_use_results: list[dict[str, Any]]) -> dict[str, Any]:
        self.results.append(tool_use_results)
        return {"role": "user", "content": tool_use_results}


def run_rounds(client: ScriptedClient) -> tuple[str, MagicMock]:
    with (
        patch("agent.loop.llm.get_client", return_value=client),
        patch("agent.loop.memory"),
        patch("agent.loop.hist"),
        patch("agent.loop.logger"),
        patch("agent.executor.execute_tool") as execute_tool,
    ):
        turn = loop.Turn("req", "chat-binding", "ou_x", "s", "看看今天的日程")
        reply = loop._agent_rounds(turn, [])
    return reply, execute_tool


def test_a_call_to_a_tool_the_run_did_not_load_is_refused() -> None:
    personas.switch("reviewer")
    client = ScriptedClient(
        LLMResponse(
            text=None,
            tool_calls=[ToolCall(id="t1", name="get_agenda", input={})],
            stop_reason="tool_use",
        ),
        LLMResponse(text="审阅角色查不了日程", tool_calls=[], stop_reason="end_turn"),
    )

    reply, execute_tool = run_rounds(client)

    assert reply == "审阅角色查不了日程"
    execute_tool.assert_not_called()
    assert client.results[0][0]["is_error"] is True
    assert "当前角色没有加载 get_agenda" in client.results[0][0]["content"]


def test_a_persona_switch_during_a_run_does_not_change_its_tools_or_prompt() -> None:
    personas.switch("reviewer")
    client = ScriptedClient(
        LLMResponse(
            text=None,
            tool_calls=[ToolCall(id="t1", name="get_agenda", input={})],
            stop_reason="tool_use",
        ),
        LLMResponse(text="好", tool_calls=[], stop_reason="end_turn"),
        on_chat=lambda: personas.switch("assistant"),
    )

    run_rounds(client)

    assert client.tool_names[0] == client.tool_names[1]
    assert "get_agenda" not in client.tool_names[1]
    assert client.systems[0] == client.systems[1]
    assert "[工具范围]" in client.systems[1]
