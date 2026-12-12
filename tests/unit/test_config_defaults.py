from __future__ import annotations

from pathlib import Path

import config


def test_the_anthropic_default_is_the_current_sonnet() -> None:
    assert config._DEFAULT_MODELS["anthropic"] == "claude-sonnet-5-5"


def test_the_openai_default_is_unchanged() -> None:
    assert config._DEFAULT_MODELS["openai"] == "gpt-4o"


def test_extension_locations_default_to_the_gitignored_directories() -> None:
    assert Path("./tools_custom") == config.TOOLS_CUSTOM_DIR
    assert Path("./personas_custom/rules.md") == config.PERSONA_RULES_FILE
