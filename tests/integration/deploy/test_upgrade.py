from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.integration.deploy.harness import DeployWorld

KICKSTART = f"launchctl kickstart -k gui/{os.getuid()}/com.larkbot.agent"


@pytest.fixture
def world(tmp_path: Path) -> DeployWorld:
    return DeployWorld(tmp_path)


def publish_commit_upstream(world: DeployWorld, root: Path) -> str:
    origin = root / "origin.git"
    world.git("clone", "-q", "--bare", str(world.repo), str(origin), cwd=root)
    world.git("remote", "add", "origin", str(origin))
    world.git("fetch", "-q", "origin")
    world.git("branch", "-q", "--set-upstream-to=origin/main", "main")
    clone = root / "clone"
    world.git("clone", "-q", str(origin), str(clone), cwd=root)
    (clone / "NEW.md").write_text("new", encoding="utf-8")
    world.git("add", "NEW.md", cwd=clone)
    world.git("commit", "-q", "-m", "upstream change", cwd=clone)
    world.git("push", "-q", "origin", "main", cwd=clone)
    return world.git("rev-parse", "HEAD", cwd=clone).strip()


def test_local_changes_block_the_upgrade_before_anything_is_pulled(
    world: DeployWorld, tmp_path: Path
) -> None:
    upstream_head = publish_commit_upstream(world, tmp_path)
    local_head = world.git("rev-parse", "HEAD").strip()
    (world.repo / "pyproject.toml").write_text("[project]\nname='local'\n", encoding="utf-8")

    outcome = world.run("upgrade.sh")

    assert outcome.returncode == 2
    assert "pyproject.toml" in outcome.output
    assert world.git("rev-parse", "HEAD").strip() == local_head != upstream_head
    assert outcome.calls == []


def test_a_clean_checkout_is_pulled_synced_and_restarted(
    world: DeployWorld, tmp_path: Path
) -> None:
    upstream_head = publish_commit_upstream(world, tmp_path)

    outcome = world.run("upgrade.sh")

    assert outcome.returncode == 0, outcome.output
    assert world.git("rev-parse", "HEAD").strip() == upstream_head
    assert outcome.calls.index("uv sync --frozen") < outcome.calls.index(KICKSTART)


def test_a_failed_pull_does_not_restart_the_agent(world: DeployWorld) -> None:
    outcome = world.run("upgrade.sh")

    assert outcome.returncode != 0
    assert KICKSTART not in outcome.calls
    assert "git pull" in outcome.output


def test_an_agent_that_is_not_installed_points_to_install(
    world: DeployWorld, tmp_path: Path
) -> None:
    publish_commit_upstream(world, tmp_path)
    world.install_fake("launchctl", extra='if [ "$1" = kickstart ]; then exit 113; fi\n')

    outcome = world.run("upgrade.sh")

    assert outcome.returncode != 0
    assert "install.sh" in outcome.output


def test_a_detached_head_is_reported_with_the_way_out(world: DeployWorld) -> None:
    world.git("checkout", "-q", "--detach")

    outcome = world.run("upgrade.sh")

    assert outcome.returncode != 0
    assert "git switch main" in outcome.output
    assert outcome.calls == []
