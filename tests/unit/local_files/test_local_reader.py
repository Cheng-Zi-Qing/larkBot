from __future__ import annotations

import os
from pathlib import Path

import pytest

from local_files import reader
from local_files.policy import LocalAccess
from shared.result import Err, Ok


@pytest.fixture
def home(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    project = root / "Workspace" / "x-stats"
    (project / "node_modules" / "lib").mkdir(parents=True)
    (project / "scripts").mkdir()
    (root / ".ssh").mkdir()
    (project / "sync.mjs").write_text("const LIMIT = 300\nfetchStats(LIMIT)\n", encoding="utf-8")
    (project / "scripts" / "refresh.sh").write_text("node sync.mjs\n", encoding="utf-8")
    (project / "node_modules" / "lib" / "fetch.js").write_text("fetchStats\n", encoding="utf-8")
    (project / ".env").write_text("TOKEN=fetchStats-secret\n", encoding="utf-8")
    (project / "logo.png").write_bytes(b"\x89PNG\0\0data")
    (root / ".ssh" / "id_rsa").write_text("PRIVATE\n", encoding="utf-8")
    (project / "key-link.txt").symlink_to(root / ".ssh" / "id_rsa")
    return root


def access_for(home: Path) -> LocalAccess:
    return LocalAccess(home=home, roots=(home,), private_paths=())


def ok_text(result: object) -> str:
    assert isinstance(result, Ok)
    assert isinstance(result.value, str)
    return result.value


def error_code(result: object) -> str:
    assert isinstance(result, Err)
    return result.code


def test_listing_shows_folders_first_and_hides_secrets(home: Path) -> None:
    text = ok_text(reader.list_directory(access_for(home), "Workspace/x-stats"))

    assert text.splitlines()[1:3] == ["node_modules/", "scripts/"]
    assert "sync.mjs  36 字节" in text
    assert ".env" not in text
    assert "key-link.txt" not in text
    assert "另有 2 项可能含密钥或凭据，不显示" in text


def test_search_by_name_and_by_content_skips_secrets_and_dependencies(home: Path) -> None:
    access = access_for(home)

    by_name = ok_text(reader.search(access, "~/Workspace", name_glob="*.SH"))
    by_content = ok_text(reader.search(access, str(home), contains="fetchstats"))

    assert by_name == str(home / "Workspace" / "x-stats" / "scripts" / "refresh.sh")
    assert by_content == f"{home / 'Workspace' / 'x-stats' / 'sync.mjs'}:2: fetchStats(LIMIT)"


def test_a_search_needs_something_to_look_for(home: Path) -> None:
    assert error_code(reader.search(access_for(home), "~")) == "local.empty_search"
    assert ok_text(reader.search(access_for(home), "~", name_glob="*.go")) == "没有找到"


def test_reading_numbers_the_lines_and_can_start_later(home: Path) -> None:
    access = access_for(home)
    path = str(home / "Workspace" / "x-stats" / "sync.mjs")

    whole = ok_text(reader.read_file(access, path))
    tail = ok_text(reader.read_file(access, path, start_line=2, max_lines=5))

    assert whole.endswith("（第 1 到 2 行，共 2 行）\n1\tconst LIMIT = 300\n2\tfetchStats(LIMIT)")
    assert tail.endswith("（第 2 到 2 行，共 2 行）\n2\tfetchStats(LIMIT)")


@pytest.mark.parametrize(
    ("path", "code"),
    [
        ("Workspace/x-stats/.env", "local.denied"),
        ("Workspace/x-stats/key-link.txt", "local.denied"),
        ("Workspace/x-stats/logo.png", "local.not_text"),
        ("Workspace/x-stats/missing.txt", "local.not_found"),
        ("Workspace/x-stats", "local.not_a_file"),
        ("/etc/hosts", "local.outside_roots"),
    ],
)
def test_reading_refuses_secrets_binaries_and_strangers(home: Path, path: str, code: str) -> None:
    assert error_code(reader.read_file(access_for(home), path)) == code


def test_listing_a_file_is_refused(home: Path) -> None:
    result = reader.list_directory(access_for(home), "Workspace/x-stats/sync.mjs")

    assert error_code(result) == "local.not_a_directory"


def test_a_different_spelling_of_a_private_folder_is_refused(home: Path) -> None:
    access = access_for(home)

    for path in ("~/.SSH/id_rsa", "~/.\u017f\u017fh/id_rsa"):
        assert error_code(reader.read_file(access, path)) == "local.denied"


def test_a_hard_link_to_a_key_is_refused(home: Path) -> None:
    (home / "notes.txt").hardlink_to(home / ".ssh" / "id_rsa")

    assert error_code(reader.read_file(access_for(home), "notes.txt")) == "local.denied"


def test_a_renamed_private_key_is_refused(home: Path) -> None:
    (home / "key.txt").write_text(
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----\n",
        encoding="utf-8",
    )

    assert error_code(reader.read_file(access_for(home), "key.txt")) == "local.denied"
    assert ok_text(reader.search(access_for(home), "~", contains="abc")) == "没有找到"


def test_pipes_are_skipped_instead_of_blocking(home: Path) -> None:
    os.mkfifo(home / "Workspace" / "x-stats" / "pipe")

    found = ok_text(reader.search(access_for(home), "~/Workspace", contains="LIMIT"))
    read = reader.read_file(access_for(home), "Workspace/x-stats/pipe")

    assert found.splitlines()[0].endswith("sync.mjs:1: const LIMIT = 300")
    assert error_code(read) == "local.not_a_file"


def test_a_search_over_too_many_entries_says_it_stopped(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_SEARCH_ENTRIES", 3)

    text = ok_text(reader.search(access_for(home), "~", name_glob="*.mjs"))

    assert text.endswith(reader.SEARCH_CUT_NOTE)
