from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from local_files.policy import PRIVATE_DIRS, LocalAccess

HOME = Path("/Users/me")
PROJECT = HOME / "Workspace" / "larkBot"
ACCESS = LocalAccess(
    home=HOME, roots=(HOME,), private_paths=(PROJECT / "data", PROJECT / "logs", PROJECT / ".env")
)


@pytest.mark.parametrize(
    "path",
    [
        HOME,
        HOME / "Workspace" / "x-stats" / "sync.mjs",
        HOME / "Workspace" / "app" / ".config" / "settings.json",
        HOME / "Documents" / "library" / "notes.md",
        HOME / "Workspace" / "app" / "docs" / "environment.md",
        PROJECT / "jobs" / "spec.py",
    ],
)
def test_ordinary_files_under_home_are_readable(path: Path) -> None:
    assert ACCESS.refusal(path) is None


@pytest.mark.parametrize(
    "path",
    [
        HOME / ".ssh" / "config",
        HOME / ".config" / "gh" / "hosts.yml",
        HOME / ".lark-cli" / "config.json",
        HOME / "Library" / "Keychains" / "login.keychain-db",
        HOME / ".Trash" / "old.txt",
        HOME / ".local" / "share" / "keyrings",
        HOME / "Workspace" / "app" / ".env",
        HOME / "Workspace" / "app" / ".env.production",
        HOME / "Workspace" / "app" / ".ENV",
        HOME / "Workspace" / "app" / ".git" / "config",
        HOME / "Workspace" / "app" / "certs" / "server.pem",
        HOME / "Workspace" / "app" / "id_ed25519.pub",
        HOME / "Workspace" / "app" / "credentials.json",
        HOME / ".zsh_history",
        HOME / ".npmrc",
        PROJECT / "data" / "memory.db",
        PROJECT / "logs" / "bot.log",
        PROJECT / ".env",
    ],
)
def test_secrets_and_credentials_are_refused(path: Path) -> None:
    refusal = ACCESS.refusal(path)

    assert refusal is not None
    assert refusal.code == "local.denied"
    assert ACCESS.hides(path) is True


@pytest.mark.parametrize("path", [Path("/etc/passwd"), Path("/Users/other/a.txt"), Path("/")])
def test_paths_outside_the_roots_are_refused(path: Path) -> None:
    refusal = ACCESS.refusal(path)

    assert refusal is not None
    assert refusal.code == "local.outside_roots"
    assert str(path) in refusal.message


@given(
    before=st.lists(st.sampled_from(["Workspace", "app", "src", "a b"]), max_size=3),
    private=st.sampled_from(sorted(PRIVATE_DIRS)),
    after=st.lists(st.sampled_from(["x", "y.txt", "z"]), max_size=3),
    upper=st.booleans(),
)
def test_anything_inside_a_private_directory_is_refused(
    before: list[str], private: str, after: list[str], upper: bool
) -> None:
    name = private.upper() if upper else private
    path = HOME.joinpath(*before, name, *after)

    assert ACCESS.hides(path) is True


@pytest.mark.parametrize(
    "path",
    [
        HOME / ".\u017f\u017fh" / "config",
        HOME / ".SSH" / "github",
        HOME / "Workspace" / "app" / ".GIT" / "config",
        HOME / "Workspace" / "app" / "credential\u017f.json",
        HOME / "Workspace" / "LarkBot" / "LOGS" / "tool_calls.jsonl",
        HOME / "workspace" / "larkbot" / "Data" / "jobs.yaml",
        HOME / ".zsh_sessions" / "A1.history",
        HOME / ".zshrc",
        HOME / ".claude.json",
        HOME / ".m2" / "settings.xml",
        HOME / "Workspace" / "app" / ".envrc",
        HOME / "Workspace" / "app" / ".claude" / "settings.local.json",
        HOME / "Workspace" / "infra" / "prod.tfvars",
        HOME / "Downloads" / "office.ovpn",
        HOME / "Downloads" / "my-service-account-123.json",
    ],
)
def test_case_and_unicode_spellings_and_dotfiles_are_refused(path: Path) -> None:
    refusal = ACCESS.refusal(path)

    assert refusal is not None
    assert refusal.code == "local.denied"


def test_roots_outside_home_give_nothing() -> None:
    wide = LocalAccess(home=HOME, roots=(Path("/"),), private_paths=())

    refusal = wide.refusal(Path("/Volumes/Backup/Users/me/.ssh/id_rsa"))

    assert refusal is not None
    assert refusal.code == "local.outside_roots"


@pytest.mark.parametrize(
    ("path", "points_at_tools"),
    [
        (PROJECT / "data" / "jobs.yaml", True),
        (PROJECT / ".env", True),
        (HOME / ".ssh" / "config", False),
    ],
)
def test_a_refusal_of_larkbot_s_own_data_names_the_tools_to_use(
    path: Path, points_at_tools: bool
) -> None:
    refusal = ACCESS.refusal(path)

    assert refusal is not None
    assert refusal.message.startswith(f"{path} 可能有密钥或登录凭据，不能读")
    assert ("list_jobs" in refusal.message) is points_at_tools
    assert ("get_job_runs" in refusal.message) is points_at_tools
