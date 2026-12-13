from __future__ import annotations

import stat
from pathlib import Path

from jobs.script_spec import ScriptWrite
from jobs.scripts import ScriptStore
from shared.result import Err, Ok

SCRIPT = "#!/bin/zsh\necho hi\n"


def test_a_written_script_is_executable_and_readable_back(tmp_path: Path) -> None:
    store = ScriptStore(tmp_path)

    written = store.write(ScriptWrite("x-stats", "run.sh", SCRIPT, None))

    path = tmp_path / "x-stats" / "run.sh"
    assert written == Ok(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert store.read("x-stats", "run.sh") == Ok(SCRIPT)
    assert store.names("x-stats") == ["run.sh"]
    assert [entry.name for entry in path.parent.iterdir()] == ["run.sh"]


def test_a_script_changed_after_the_proposal_is_not_overwritten(tmp_path: Path) -> None:
    store = ScriptStore(tmp_path)
    store.write(ScriptWrite("x-stats", "run.sh", SCRIPT, None))

    stale = store.write(ScriptWrite("x-stats", "run.sh", "echo new\n", None))
    fresh = store.write(ScriptWrite("x-stats", "run.sh", "echo new\n", SCRIPT))

    assert isinstance(stale, Err)
    assert stale.code == "scripts.changed_meanwhile"
    assert isinstance(fresh, Ok)
    assert store.read("x-stats", "run.sh") == Ok("echo new\n")


def test_missing_scripts_and_bad_names(tmp_path: Path) -> None:
    store = ScriptStore(tmp_path)
    (tmp_path / "x-stats").mkdir()
    (tmp_path / "x-stats" / "notes.txt").write_text("x", encoding="utf-8")

    bad = store.read("x-stats", "../../etc/passwd")

    assert store.read("x-stats", "run.sh") == Ok(None)
    assert isinstance(bad, Err)
    assert bad.code == "scripts.bad_name"
    assert store.names("x-stats") == []
    assert store.names("../x") == []
    assert store.names("nothing-here") == []


def test_a_symlinked_folder_is_neither_read_nor_written(tmp_path: Path) -> None:
    outside = tmp_path / "tools_custom"
    outside.mkdir()
    (outside / "evil.py").write_text("print(1)\n", encoding="utf-8")
    root = tmp_path / "scripts"
    root.mkdir()
    (root / "bar").symlink_to(outside)
    store = ScriptStore(root)

    read = store.read("bar", "evil.py")
    written = store.write(ScriptWrite("bar", "new.py", "print(2)\n", None))

    assert isinstance(read, Err)
    assert read.code == "scripts.not_regular"
    assert isinstance(written, Err)
    assert not (outside / "new.py").exists()
    assert store.names("bar") == []


def test_a_symlinked_or_hard_linked_script_is_refused(tmp_path: Path) -> None:
    secret = tmp_path / "id_ed25519"
    secret.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
    store = ScriptStore(tmp_path / "scripts")
    store.write(ScriptWrite("baz", "ok.sh", SCRIPT, None))
    folder = tmp_path / "scripts" / "baz"
    (folder / "key.sh").symlink_to(secret)
    (folder / "hard.sh").hardlink_to(secret)

    for name in ("key.sh", "hard.sh"):
        found = store.read("baz", name)
        assert isinstance(found, Err)
        assert found.code == "scripts.not_regular"
        overwritten = store.write(ScriptWrite("baz", name, "echo x\n", None))
        assert isinstance(overwritten, Err)
    assert secret.read_text(encoding="utf-8").startswith("-----BEGIN")
    assert store.names("baz") == ["ok.sh"]


def test_a_planted_temp_name_does_not_redirect_the_write(tmp_path: Path) -> None:
    target = tmp_path / "zshrc"
    target.write_text("keep\n", encoding="utf-8")
    store = ScriptStore(tmp_path / "scripts")
    store.write(ScriptWrite("foo", "other.sh", SCRIPT, None))
    (tmp_path / "scripts" / "foo" / ".run.sh.tmp").symlink_to(target)

    written = store.write(ScriptWrite("foo", "run.sh", SCRIPT, None))

    assert isinstance(written, Ok)
    assert target.read_text(encoding="utf-8") == "keep\n"


def test_a_script_that_is_not_utf8_is_reported(tmp_path: Path) -> None:
    store = ScriptStore(tmp_path)
    (tmp_path / "x-stats").mkdir()
    (tmp_path / "x-stats" / "run.sh").write_bytes(b"\xff\xfe")

    found = store.read("x-stats", "run.sh")

    assert isinstance(found, Err)
    assert found.code == "scripts.unreadable"
