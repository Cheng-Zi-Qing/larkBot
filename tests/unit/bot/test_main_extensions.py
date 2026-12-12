from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

import bot
import bot.consumer
import bot.jobs_runtime
import bot.router
import config
import hooks
import tools
from tests.fakes.consumer import lines_then_sigterm

main: Callable[[], None] = bot.main


@pytest.fixture
def quiet_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    custom_dir = tmp_path / "tools_custom"
    custom_dir.mkdir()
    monkeypatch.setattr(tools, "TOOL_REGISTRY", dict(tools.TOOL_REGISTRY))
    monkeypatch.setattr(config, "TOOLS_CUSTOM_DIR", custom_dir)
    monkeypatch.setattr(config, "validate", lambda: None)
    monkeypatch.setattr(hooks, "load_custom_hooks", lambda: None)
    monkeypatch.setattr(bot.jobs_runtime, "install_sigterm_handler", lambda: None)
    monkeypatch.setattr(
        bot.jobs_runtime, "start_jobs_runtime", lambda env: SimpleNamespace(shutdown=lambda: None)
    )
    monkeypatch.setattr(
        bot.consumer, "start_event_consumer", lambda: SimpleNamespace(stdout=lines_then_sigterm())
    )
    monkeypatch.setattr(bot.consumer, "shutdown_consumer", lambda proc: None)
    monkeypatch.setattr(bot.router, "shutdown", lambda: None)
    return custom_dir


def test_startup_registers_custom_tools_after_the_builtin_ones(quiet_main: Path) -> None:
    builtin_names = list(tools.TOOL_REGISTRY)
    (quiet_main / "wrapper.py").write_text(
        "import tools\n"
        "tools.register(tools.ToolDef(name='wrapped', description='d', identity='',"
        " claude_schema={'name': 'wrapped', 'description': 'd',"
        " 'input_schema': {'type': 'object'}}))\n",
        encoding="utf-8",
    )

    main()

    assert list(tools.TOOL_REGISTRY) == [*builtin_names, "wrapped"]


def test_startup_survives_a_broken_custom_tool(quiet_main: Path) -> None:
    (quiet_main / "broken.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")

    main()
