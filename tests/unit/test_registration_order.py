from __future__ import annotations

from pathlib import Path

import bot
import tools
import workflows

GOLDEN_DIR = Path(__file__).parent / "golden"


def read_golden(filename: str) -> list[str]:
    return (GOLDEN_DIR / filename).read_text(encoding="utf-8").splitlines()


def test_tool_registration_order_matches_golden() -> None:
    assert callable(bot.main)
    assert list(tools.TOOL_REGISTRY) == read_golden("tool_registration_order.golden")


def test_workflow_registration_order_matches_golden() -> None:
    names = [workflow.name for workflow in workflows._REGISTRY.values()]
    assert names == read_golden("workflow_registration_order.golden")
