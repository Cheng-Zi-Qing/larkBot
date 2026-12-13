from __future__ import annotations

from unittest.mock import patch

import agent
from agent import loop
from llm import LLMResponse
from tests.unit.agent.test_persona_binding import ScriptedClient

CHAT = "c-wiring"


def test_a_finished_turn_lands_in_the_shared_chat_history() -> None:
    client = ScriptedClient(LLMResponse(text="好的", tool_calls=[], stop_reason="end_turn"))
    agent.history.pop(CHAT, None)

    with (
        patch("agent.loop.llm.get_client", return_value=client),
        patch("agent.loop.memory"),
        patch("agent.loop.logger"),
    ):
        reply = loop._agent_rounds(loop.Turn("req", CHAT, "ou_owner", "s-wiring", "你好"), [])

    assert reply == "好的"
    assert agent.history[CHAT][-1] == {"role": "assistant", "content": "好的"}
    agent.history.pop(CHAT, None)
