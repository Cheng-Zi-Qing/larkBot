from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SYSTEM_PATH = "/usr/bin:/bin"
GIT = "/usr/bin/git"
BASH = "/bin/bash"
GOOD_ENV = "OWNER_OPEN_ID=ou_real_owner\nLLM_PROVIDER=anthropic\nANTHROPIC_API_KEY=sk-ant-real\n"
PLIST_NAME = "com.larkbot.agent.plist"
RECORDER = '#!/bin/bash\necho "{name} $*" >> "$CALLS_LOG"\n{extra}'
LAUNCHCTL_EXTRA = 'if [ "$1" = "print" ]; then echo "state = running"; fi\n'


@dataclass(frozen=True)
class Outcome:
    returncode: int
    output: str
    calls: list[str]


async def _execute(argv: list[str], cwd: Path, environment: dict[str, str]) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    return process.returncode or 0, output.decode("utf-8")


def execute(argv: list[str], *, cwd: Path, environment: dict[str, str]) -> tuple[int, str]:
    return asyncio.run(_execute(argv, cwd, environment))


class DeployWorld:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.repo = root / "repo"
        self.home = root / "home"
        self.bin = root / "bin"
        self.calls_log = root / "calls.log"
        self.bin.mkdir()
        self.home.mkdir()
        self.calls_log.touch()
        self._build_repo()
        self.install_fake("uv")
        self.install_fake("lark-cli")
        self.install_fake("node")
        self.install_fake("launchctl", extra=LAUNCHCTL_EXTRA)
        self.install_fake("fake-ctl")

    def install_fake(self, name: str, *, extra: str = "") -> None:
        fake = self.bin / name
        fake.write_text(RECORDER.format(name=name, extra=extra), encoding="utf-8")
        fake.chmod(0o755)

    def remove_fake(self, name: str) -> None:
        (self.bin / name).unlink()

    def write_env(self, content: str) -> None:
        (self.repo / ".env").write_text(content, encoding="utf-8")

    def git(self, *arguments: str, cwd: Path | None = None) -> str:
        returncode, output = execute(
            [GIT, *arguments], cwd=cwd or self.repo, environment=self._git_env()
        )
        assert returncode == 0, output
        return output

    def run(self, script: str, *arguments: str, extra_env: dict[str, str] | None = None) -> Outcome:
        self.calls_log.write_text("", encoding="utf-8")
        environment = {
            "PATH": f"{self.bin}:{SYSTEM_PATH}",
            "HOME": str(self.home),
            "CALLS_LOG": str(self.calls_log),
            "LARKBOT_CTL": str(self.bin / "fake-ctl"),
            "LARKBOT_LAUNCHD_SETTLE_SECONDS": "0",
            **(extra_env or {}),
        }
        returncode, output = execute(
            [BASH, str(self.repo / "deploy" / script), *arguments],
            cwd=self.repo,
            environment=environment,
        )
        calls = self.calls_log.read_text(encoding="utf-8").splitlines()
        return Outcome(returncode, output, calls)

    def installed_plist(self) -> Path:
        return self.home / "Library" / "LaunchAgents" / PLIST_NAME

    def _build_repo(self) -> None:
        self.repo.mkdir()
        shutil.copytree(PROJECT_ROOT / "deploy", self.repo / "deploy")
        (self.repo / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text(".env\ndata/\ntools_custom/*\n", encoding="utf-8")
        self.write_env(GOOD_ENV)
        self.git("init", "-q", "-b", "main")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")

    def _git_env(self) -> dict[str, str]:
        return {
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.com",
        }
