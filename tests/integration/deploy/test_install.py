from __future__ import annotations

import os
import re
import signal
import sys
import time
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
    assert "有哪些定时任务" in outcome.output
    assert re.search(r"(?<![\w/])/jobs\b", outcome.output) is None


def test_install_can_be_repeated(world: DeployWorld) -> None:
    assert world.run("install.sh").returncode == 0

    again = world.run("install.sh")

    assert again.returncode == 0, again.output
    assert calls_starting_with(again.calls, "launchctl bootstrap") != []


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_until_dead(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.05)
    return False


def start_fake_bot(world: DeployWorld) -> tuple[int, int]:
    pid = world.spawn_orphan(f'cd "{world.repo}" && exec "{world.repo}/.venv/bin/python" -m bot')
    deadline = time.monotonic() + 10
    child = 0
    while time.monotonic() < deadline and not child:
        found, output = execute(["/usr/bin/pgrep", "-P", str(pid)], cwd=world.repo, environment={})
        child = int(output.split()[0]) if found == 0 and output.split() else 0
        time.sleep(0.05)
    assert child, "fake bot never started its lark-cli child"
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(pid), encoding="utf-8")
    return pid, child


def test_the_ctl_started_bot_and_its_lark_cli_child_are_stopped_before_the_agent_starts(
    world: DeployWorld,
) -> None:
    pid, child = start_fake_bot(world)
    bystander = world.spawn_orphan("exec -a 'lark-cli event consume' /bin/sleep 120")
    try:
        outcome = world.run("install.sh")
        assert outcome.returncode == 0, outcome.output
        assert wait_until_dead(pid)
        assert wait_until_dead(child)
        assert is_alive(bystander)
        assert not (world.repo / "run" / "bot.pid").exists()
    finally:
        for leftover in (pid, child, bystander):
            if is_alive(leftover):
                os.kill(leftover, signal.SIGKILL)


def test_a_pid_file_pointing_at_an_unrelated_process_is_left_alone(world: DeployWorld) -> None:
    unrelated = world.spawn_orphan("exec /bin/sleep 120")
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(unrelated), encoding="utf-8")
    try:
        outcome = world.run("install.sh")

        assert outcome.returncode == 0, outcome.output
        assert is_alive(unrelated)
        assert "不会动它" in outcome.output
    finally:
        os.kill(unrelated, signal.SIGKILL)


def test_a_stale_pid_file_does_not_stop_anything(world: DeployWorld) -> None:
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text("999999", encoding="utf-8")

    outcome = world.run("install.sh")

    assert outcome.returncode == 0, outcome.output


def test_dry_run_never_touches_the_pid_file(world: DeployWorld) -> None:
    unrelated = world.spawn_orphan("exec /bin/sleep 120")
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(unrelated), encoding="utf-8")
    try:
        outcome = world.run("install.sh", "--dry-run")

        assert outcome.returncode == 0, outcome.output
        assert outcome.calls == []
        assert (world.repo / "run" / "bot.pid").exists()
    finally:
        os.kill(unrelated, signal.SIGKILL)


def test_a_failing_startup_self_check_stops_before_anything_is_changed(
    world: DeployWorld,
) -> None:
    unrelated = world.spawn_orphan("exec /bin/sleep 120")
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(unrelated), encoding="utf-8")
    try:
        (world.repo / "config_fail").write_text("HEALTHCHECK_URL bad", encoding="utf-8")
        outcome = world.run("install.sh")

        assert outcome.returncode == 3
        assert "HEALTHCHECK_URL bad" in outcome.output
        assert calls_starting_with(outcome.calls, "launchctl") == []
        assert not world.installed_plist().exists()
        assert (world.repo / "run" / "bot.pid").exists()
    finally:
        os.kill(unrelated, signal.SIGKILL)


def test_the_agent_path_includes_where_the_tools_were_found(world: DeployWorld) -> None:
    outcome = world.run("install.sh", "--dry-run")

    path_line = next(line for line in outcome.output.splitlines() if "/opt/homebrew/bin" in line)
    assert str(world.bin) in path_line
    assert path_line.count(str(world.bin)) == 1


def test_the_plist_gives_launchd_a_minute_to_stop_the_bot(world: DeployWorld) -> None:
    outcome = world.run("install.sh", "--dry-run")

    assert "<key>ExitTimeOut</key>\n    <integer>60</integer>" in outcome.output


def test_the_old_agent_must_be_gone_before_bootstrap(world: DeployWorld) -> None:
    outcome = world.run("install.sh")

    bootout = outcome.calls.index(f"launchctl bootout {DOMAIN}/{LABEL}")
    polls = [
        i for i, call in enumerate(outcome.calls) if call == f"launchctl print {DOMAIN}/{LABEL}"
    ]
    bootstrap = next(i for i, call in enumerate(outcome.calls) if "launchctl bootstrap" in call)
    assert any(bootout < poll < bootstrap for poll in polls)


def test_the_plist_is_checked_before_anything_is_stopped(world: DeployWorld) -> None:
    unrelated = world.spawn_orphan("exec /bin/sleep 120")
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(unrelated), encoding="utf-8")
    world.remove_fake("lark-cli")
    try:
        outcome = world.run("install.sh")

        assert outcome.returncode == 1
        assert (world.repo / "run" / "bot.pid").exists()
    finally:
        os.kill(unrelated, signal.SIGKILL)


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


def test_the_local_change_guard_only_suggests_the_extension_directories(
    world: DeployWorld,
) -> None:
    (world.repo / "pyproject.toml").write_text("[project]\nname='changed'\n", encoding="utf-8")

    outcome = world.run("install.sh")

    assert "tools_custom/" in outcome.output
    assert "提交" not in outcome.output


def kill_if_alive(*pids: int) -> None:
    for pid in pids:
        if is_alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_a_bot_started_through_a_symlinked_path_is_still_recognised_and_stopped(
    world: DeployWorld,
) -> None:
    alias = world.root / "alias"
    alias.symlink_to(world.repo)
    pid = world.spawn_orphan(f'cd "{alias}" && exec "{alias}/.venv/bin/python" -m bot')
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(pid), encoding="utf-8")
    try:
        await_bot_command(pid)

        outcome = world.run("install.sh")

        assert outcome.returncode == 0, outcome.output
        assert wait_until_dead(pid)
    finally:
        kill_if_alive(pid)


def await_bot_command(pid: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if command_of(pid).endswith(" -m bot"):
            return
        time.sleep(0.05)
    raise AssertionError(f"process {pid} never became a python -m bot: {command_of(pid)!r}")


def command_of(pid: int) -> str:
    _, output = execute(
        ["/bin/ps", "-o", "command=", "-p", str(pid)], cwd=Path("/"), environment={}
    )
    return output.strip()


def test_a_bot_from_another_checkout_stops_the_install_with_exit_4(
    world: DeployWorld, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere"
    (other / ".venv" / "bin").mkdir(parents=True)
    (other / ".venv" / "bin" / "python").symlink_to(world.repo / ".venv" / "bin" / "python")
    (other / "bot").mkdir()
    (other / "bot" / "__main__.py").write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    pid = world.spawn_orphan(f'cd "{other}" && exec "{other}/.venv/bin/python" -m bot')
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(pid), encoding="utf-8")
    try:
        await_bot_command(pid)

        outcome = world.run("install.sh")

        assert outcome.returncode == 4
        assert str(pid) in outcome.output
        assert "kill" in outcome.output
        assert is_alive(pid)
        assert calls_starting_with(outcome.calls, "launchctl bootstrap") == []
    finally:
        kill_if_alive(pid)


def test_a_bot_still_running_in_this_checkout_blocks_the_bootstrap(world: DeployWorld) -> None:
    pid = world.spawn_orphan(f'cd "{world.repo}" && exec "{world.repo}/.venv/bin/python" -m bot')
    try:
        await_bot_command(pid)

        outcome = world.run("install.sh")

        assert outcome.returncode == 4
        assert str(pid) in outcome.output
        assert calls_starting_with(outcome.calls, "launchctl bootstrap") == []
        assert is_alive(pid)
    finally:
        kill_if_alive(pid)


def test_the_self_check_does_not_see_variables_exported_only_in_the_shell(
    world: DeployWorld,
) -> None:
    outcome = world.run("install.sh", extra_env={"LEAKY_KEY": "1"})

    assert outcome.returncode == 0, outcome.output


def start_framework_style_bot(world: DeployWorld, *, cwd: Path) -> int:
    framework = world.root / "Frameworks" / "Python.app" / "Contents" / "MacOS" / "Python"
    framework.parent.mkdir(parents=True, exist_ok=True)
    if not framework.exists():
        framework.symlink_to(os.path.realpath(sys.executable))
    relaunch = f"import os; os.execv({str(framework)!r}, [{str(framework)!r}, '-m', 'bot'])"
    pid = world.spawn_orphan(f'cd "{cwd}" && exec "{world.repo}/.venv/bin/python" -c "{relaunch}"')
    await_bot_command(pid)
    assert not command_of(pid).startswith(str(world.repo)), command_of(pid)
    return pid


def test_a_bot_whose_interpreter_path_differs_from_the_venv_is_stopped(world: DeployWorld) -> None:
    pid = start_framework_style_bot(world, cwd=world.repo)
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(pid), encoding="utf-8")
    try:
        outcome = world.run("install.sh")

        assert outcome.returncode == 0, outcome.output
        assert wait_until_dead(pid)
    finally:
        kill_if_alive(pid)


def test_a_framework_style_bot_from_another_checkout_exits_4(
    world: DeployWorld, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere"
    (other / "bot").mkdir(parents=True)
    (other / "bot" / "__main__.py").write_text("import time\ntime.sleep(120)\n", encoding="utf-8")
    pid = start_framework_style_bot(world, cwd=other)
    (world.repo / "run").mkdir()
    (world.repo / "run" / "bot.pid").write_text(str(pid), encoding="utf-8")
    try:
        outcome = world.run("install.sh")

        assert outcome.returncode == 4
        assert is_alive(pid)
    finally:
        kill_if_alive(pid)


def test_a_framework_style_bot_in_this_checkout_blocks_the_bootstrap(world: DeployWorld) -> None:
    pid = start_framework_style_bot(world, cwd=world.repo)
    try:
        outcome = world.run("install.sh")

        assert outcome.returncode == 4
        assert calls_starting_with(outcome.calls, "launchctl bootstrap") == []
    finally:
        kill_if_alive(pid)
