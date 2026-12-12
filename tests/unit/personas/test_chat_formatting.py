from __future__ import annotations

import pytest

import personas


@pytest.mark.parametrize("persona_key", ["assistant", "analyst", "pm", "reviewer"])
def test_every_persona_formats_chat_replies_for_lark(persona_key: str) -> None:
    prompt = personas.build_system_prompt(persona_key)

    assert "先给结论" in prompt
    assert "聊天回复不用表格" in prompt
