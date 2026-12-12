from __future__ import annotations

import config


def test_the_anthropic_default_is_the_current_sonnet() -> None:
    assert config._DEFAULT_MODELS["anthropic"] == "claude-sonnet-5-5"


def test_the_openai_default_is_unchanged() -> None:
    assert config._DEFAULT_MODELS["openai"] == "gpt-4o"
