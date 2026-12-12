from __future__ import annotations

import sys
import threading
import time

import pytest

import tools
from shared import cancellation

SLOW_TOOL = "test_slow_tool"


@pytest.fixture
def slow_tool(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setitem(
        tools.TOOL_REGISTRY,
        SLOW_TOOL,
        tools.ToolDef(
            name=SLOW_TOOL,
            description="sleeps",
            identity="",
            claude_schema={"name": SLOW_TOOL, "description": "sleeps", "input_schema": {}},
            build_command=lambda _: [sys.executable, "-c", "import time; time.sleep(30)"],
        ),
    )
    return SLOW_TOOL


def test_a_cancelled_task_stops_its_running_tool(slow_tool: str) -> None:
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()

    with cancellation.bound(cancel):
        result = tools.execute_tool("req_cancel", slow_tool, {})

    assert result.success is False
    assert result.output == "Tool call cancelled"
    assert time.monotonic() - started < 10
