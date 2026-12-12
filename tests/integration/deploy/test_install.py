from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.integration.deploy.harness import DeployWorld, execute

LABEL = "com.larkbot.agent"
DOMAIN = f"gui/{os.getuid()}"


@pytest.fixture
def world(tmp_path: Path) -> DeployWorld:
    return DeployWorld(tmp_path)


def lint_plist(plist: Path) -> None:
    returncode, output = execute(
        ["/usr/bin/plutil", "-lint", str(plist)], cwd=plist.parent, environment={}
    )
    assert returncode == 0, output


def calls_starting_with(calls: list[str], prefix: str) -> list[str]:
    return [call for call in calls if call.startswith(prefix)]


def test_tracked_file_changes_block_the_install_and_are_listed(world: DeployWorld) -> None:
    (world.repo / "pyproject.toml").write_text("[project]\nname='changed'\n", encoding="utf-8")

    outcome = world.run("install.sh")

    assert outcome.returncode == 2
    assert "pyproject.toml" in outcome.output
    assert "tools_custom/" in outcome.output
    assert outcome.calls == []
    assert not world.installed_plist().exists()


def test_untracked_files_do_not_block_the_install(world: DeployWorld) -> None:
    (world.repo / "tools_custom").mkdir()
    (world.repo / "tools_custom" / "mine.py").write_text("x = 1\n", encoding="utf-8")
    (world.repo / "data").mkdir()
    (world.repo / "data" / "memory.db").write_text("", encoding="utf-8")
    (world.repo / "notes.txt").write_text("untracked", encoding="utf-8")

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 0, outcome.output


def test_a_missing_owner_open_id_stops_the_install(world: DeployWorld) -> None:
    world.write_env("LLM_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-ant-real\n")

    outcome = world.run("install.sh")

    assert outcome.returncode == 3
    assert "OWNER_OPEN_ID" in outcome.output
    assert calls_starting_with(outcome.calls, "launchctl") == []


def test_every_missing_setting_is_listed_at_once(world: DeployWorld) -> None:
    world.write_env("LLM_PROVIDER=openai\n")

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 3
    assert "OWNER_OPEN_ID" in outcome.output
    assert "OPENAI_API_KEY" in outcome.output
    assert "ANTHROPIC_API_KEY" not in outcome.output


def test_example_placeholders_count_as_missing(world: DeployWorld) -> None:
    world.write_env("OWNER_OPEN_ID=ou_xxx\nANTHROPIC_API_KEY=sk-ant-xxx\n")

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 3
    assert "OWNER_OPEN_ID" in outcome.output
    assert "ANTHROPIC_API_KEY" in outcome.output


def test_a_missing_env_file_is_reported(world: DeployWorld) -> None:
    (world.repo / ".env").unlink()

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 3
    assert ".env" in outcome.output


def test_dry_run_renders_a_valid_plist_and_touches_nothing(
    world: DeployWorld, tmp_path: Path
) -> None:
    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 0, outcome.output
    assert outcome.calls == []
    assert not world.installed_plist().exists()
    rendered = tmp_path / "rendered.plist"
    rendered.write_text(outcome.output[outcome.output.index("<?xml") :], encoding="utf-8")
    text = rendered.read_text(encoding="utf-8")
    assert "__REPO__" not in text
    assert "__HOME__" not in text
    assert f"{world.repo}/.venv/bin/python" in text
    assert f"{world.home}/Library/Logs/larkbot.log" in text
    lint_plist(rendered)


def test_install_registers_the_agent_after_syncing_and_replacing_the_old_one(
    world: DeployWorld,
) -> None:
    outcome = world.run("install.sh")

    assert outcome.returncode == 0, outcome.output
    plist = world.installed_plist()
    lint_plist(plist)
    text = plist.read_text(encoding="utf-8")
    assert "__REPO__" not in text
    assert "__HOME__" not in text
    assert f"{world.repo}/.venv/bin/python" in text
    sync = outcome.calls.index("uv sync --frozen")
    bootout = outcome.calls.index(f"launchctl bootout {DOMAIN}/{LABEL}")
    bootstrap = outcome.calls.index(f"launchctl bootstrap {DOMAIN} {plist}")
    assert sync < bootout < bootstrap
    assert "/jobs" in outcome.output


def test_install_can_be_repeated(world: DeployWorld) -> None:
    assert world.run("install.sh").returncode == 0

    again = world.run("install.sh")

    assert again.returncode == 0, again.output
    assert calls_starting_with(again.calls, "launchctl bootstrap") != []


def test_a_running_ctl_started_bot_is_stopped_before_the_agent_starts(world: DeployWorld) -> None:
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(os.getpid()), encoding="utf-8")

    outcome = world.run("install.sh")

    assert outcome.returncode == 0, outcome.output
    stop = outcome.calls.index("fake-ctl stop")
    bootstrap = next(i for i, call in enumerate(outcome.calls) if "launchctl bootstrap" in call)
    assert stop < bootstrap


def test_a_stale_pid_file_does_not_trigger_a_stop(world: DeployWorld) -> None:
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text("999999", encoding="utf-8")

    outcome = world.run("install.sh")

    assert outcome.returncode == 0, outcome.output
    assert "fake-ctl stop" not in outcome.calls


def test_dry_run_never_stops_a_running_bot(world: DeployWorld) -> None:
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(os.getpid()), encoding="utf-8")

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 0, outcome.output
    assert outcome.calls == []


@pytest.mark.parametrize("tool", ["uv", "lark-cli"])
def test_a_missing_required_tool_stops_the_install(world: DeployWorld, tool: str) -> None:
    world.remove_fake(tool)

    outcome = world.run("install.sh")

    assert outcome.returncode == 1
    assert tool in outcome.output
    assert calls_starting_with(outcome.calls, "launchctl") == []


def test_a_missing_node_only_warns(world: DeployWorld) -> None:
    world.remove_fake("node")

    outcome = world.run("install.sh", "--dry-run")

    assert outcome.returncode == 0, outcome.output
    assert "node" in outcome.output


def test_a_missing_jobs_file_is_pointed_out_but_not_created(world: DeployWorld) -> None:
    outcome = world.run("install.sh", "--dry-run")

    assert "data/jobs.yaml" in outcome.output
    assert not (world.repo / "data" / "jobs.yaml").exists()


def test_an_unknown_option_is_rejected(world: DeployWorld) -> None:
    outcome = world.run("install.sh", "--bogus")

    assert outcome.returncode == 64
    assert "--dry-run" in outcome.output
