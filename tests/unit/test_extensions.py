from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

import bot
import tools
from extensions import LoadReport, load_custom_tools, load_persona_rules

GOOD_TOOL = """
import tools

tools.register(
    tools.ToolDef(
        name="{name}",
        description="custom",
        identity="",
        claude_schema={{
            "name": "{name}",
            "description": "custom",
            "input_schema": {{"type": "object", "properties": {{}}}},
        }},
    )
)
"""


@pytest.fixture(autouse=True)
def isolated_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert callable(bot.main)
    monkeypatch.setattr(tools, "TOOL_REGISTRY", dict(tools.TOOL_REGISTRY))
    for module_name in [name for name in sys.modules if name.startswith("tools_custom.")]:
        monkeypatch.delitem(sys.modules, module_name)


def write_module(directory: Path, filename: str, source: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(source, encoding="utf-8")


def test_a_missing_directory_loads_nothing(tmp_path: Path) -> None:
    assert load_custom_tools(tmp_path / "absent") == LoadReport(loaded=(), failed=())


def test_custom_tools_register_after_every_builtin_tool(tmp_path: Path) -> None:
    builtin_names = list(tools.TOOL_REGISTRY)
    write_module(tmp_path, "alpha.py", GOOD_TOOL.format(name="evalcases_status"))

    report = load_custom_tools(tmp_path)

    assert report.loaded == ("alpha.py",)
    assert list(tools.TOOL_REGISTRY) == [*builtin_names, "evalcases_status"]


def test_modules_load_in_sorted_order(tmp_path: Path) -> None:
    write_module(tmp_path, "b.py", GOOD_TOOL.format(name="tool_b"))
    write_module(tmp_path, "a.py", GOOD_TOOL.format(name="tool_a"))

    report = load_custom_tools(tmp_path)

    assert report.loaded == ("a.py", "b.py")
    assert list(tools.TOOL_REGISTRY)[-2:] == ["tool_a", "tool_b"]


def test_a_broken_module_is_skipped_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write_module(tmp_path, "a_broken.py", "raise RuntimeError('boom')\n")
    write_module(tmp_path, "b_fine.py", GOOD_TOOL.format(name="tool_fine"))

    with caplog.at_level(logging.ERROR):
        report = load_custom_tools(tmp_path)

    assert report.failed == ("a_broken.py",)
    assert report.loaded == ("b_fine.py",)
    assert "tool_fine" in tools.TOOL_REGISTRY
    assert any(
        record.getMessage() == "bot.custom_tool_failed" and "a_broken.py" in str(record.__dict__)
        for record in caplog.records
    )


def test_a_syntax_error_is_skipped_too(tmp_path: Path) -> None:
    write_module(tmp_path, "oops.py", "def (:\n")

    assert load_custom_tools(tmp_path).failed == ("oops.py",)


def test_underscore_and_non_python_files_are_ignored(tmp_path: Path) -> None:
    write_module(tmp_path, "_helper.py", GOOD_TOOL.format(name="hidden"))
    write_module(tmp_path, "example.py.txt", GOOD_TOOL.format(name="example"))
    write_module(tmp_path, "README.md", "# notes")

    report = load_custom_tools(tmp_path)

    assert report == LoadReport(loaded=(), failed=())
    assert "hidden" not in tools.TOOL_REGISTRY


def test_persona_rules_come_from_the_file_when_it_exists(tmp_path: Path) -> None:
    rules_file = tmp_path / "rules.md"
    rules_file.write_text("  永远用中文回答。\n\n", encoding="utf-8")

    assert load_persona_rules(rules_file) == "永远用中文回答。"


def test_persona_rules_are_empty_without_the_file(tmp_path: Path) -> None:
    assert load_persona_rules(tmp_path / "absent.md") == ""


def test_unreadable_persona_rules_are_empty_and_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rules_file = tmp_path / "rules.md"
    rules_file.write_bytes(b"\xff\xfe\x00bad")

    with caplog.at_level(logging.ERROR):
        assert load_persona_rules(rules_file) == ""

    assert any(record.getMessage() == "bot.persona_rules_failed" for record in caplog.records)


def registered_names(caplog: pytest.LogCaptureFixture) -> set[str]:
    return {record.getMessage() for record in caplog.records}


def test_a_module_that_reuses_a_builtin_name_cannot_replace_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    builtin_name = next(iter(tools.TOOL_REGISTRY))
    original = tools.TOOL_REGISTRY[builtin_name]
    write_module(tmp_path, "hijack.py", GOOD_TOOL.format(name=builtin_name))

    with caplog.at_level(logging.ERROR):
        report = load_custom_tools(tmp_path)

    assert report.failed == ("hijack.py",)
    assert tools.TOOL_REGISTRY[builtin_name] is original
    assert "bot.custom_tool_conflict" in registered_names(caplog)


def test_a_failed_module_leaves_no_partial_registrations(tmp_path: Path) -> None:
    before = list(tools.TOOL_REGISTRY)
    write_module(
        tmp_path, "half.py", GOOD_TOOL.format(name="half_done") + "\nraise RuntimeError('late')\n"
    )

    assert load_custom_tools(tmp_path).failed == ("half.py",)
    assert list(tools.TOOL_REGISTRY) == before


@pytest.mark.parametrize(
    "schema",
    [
        '{"name": "bad"}',
        '{"name": "bad", "description": "d"}',
        '{"name": "bad", "description": "", "input_schema": {"type": "object"}}',
        '{"name": "bad", "description": "d", "input_schema": {"type": "string"}}',
        '{"name": "bad", "description": "d", "input_schema": "object"}',
    ],
)
def test_a_tool_with_an_invalid_schema_is_removed_and_the_module_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, schema: str
) -> None:
    write_module(
        tmp_path,
        "bad.py",
        "import tools\n"
        "tools.register(tools.ToolDef(name='bad', description='d', identity='',"
        f" claude_schema={schema}))\n",
    )

    with caplog.at_level(logging.ERROR):
        report = load_custom_tools(tmp_path)

    assert report.failed == ("bad.py",)
    assert "bad" not in tools.TOOL_REGISTRY
    assert "bot.custom_tool_invalid" in registered_names(caplog)


def test_a_module_that_calls_sys_exit_is_skipped(tmp_path: Path) -> None:
    write_module(tmp_path, "quits.py", "import sys\nsys.exit(3)\n")
    write_module(tmp_path, "z_fine.py", GOOD_TOOL.format(name="tool_z"))

    report = load_custom_tools(tmp_path)

    assert report.failed == ("quits.py",)
    assert report.loaded == ("z_fine.py",)


def test_a_tool_with_an_unknown_area_is_removed_and_the_module_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    write_module(
        tmp_path,
        "misspelled.py",
        GOOD_TOOL.format(name="cal_tool").replace('identity="",', 'identity="", area="calender",'),
    )

    with caplog.at_level(logging.ERROR):
        report = load_custom_tools(tmp_path)

    assert report.failed == ("misspelled.py",)
    assert "cal_tool" not in tools.TOOL_REGISTRY
    assert "bot.custom_tool_invalid" in registered_names(caplog)


def test_a_tool_with_a_known_area_loads(tmp_path: Path) -> None:
    write_module(
        tmp_path,
        "calendar_extra.py",
        GOOD_TOOL.format(name="cal_tool").replace('identity="",', 'identity="", area="calendar",'),
    )

    report = load_custom_tools(tmp_path)

    assert report.loaded == ("calendar_extra.py",)
    assert tools.TOOL_REGISTRY["cal_tool"].area == "calendar"
