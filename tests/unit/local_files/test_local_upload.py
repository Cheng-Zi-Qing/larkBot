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
    (root / "Pictures").mkdir()
    (root / ".ssh").mkdir()
    (root / "Pictures" / "chart.png").write_bytes(b"\x89PNG\0\0data")
    (root / ".ssh" / "id_rsa").write_text("PRIVATE\n", encoding="utf-8")
    (root / "Pictures" / "key.png").symlink_to(root / ".ssh" / "id_rsa")
    (root / "Pictures" / "pasted.txt").write_bytes(
        b"notes\n-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n"
    )
    return root


def access_for(home: Path) -> LocalAccess:
    return LocalAccess(home=home, roots=(home,), private_paths=())


def error_code(result: object) -> str:
    assert isinstance(result, Err)
    return str(result.code)


def test_an_absolute_path_to_a_plain_file_can_be_uploaded(home: Path) -> None:
    path = home / "Pictures" / "chart.png"

    assert reader.check_upload(access_for(home), str(path)) == Ok(path)


@pytest.mark.parametrize("path_text", ["", "~/Pictures/chart.png", "Pictures/chart.png"])
def test_an_upload_path_must_be_absolute(home: Path, path_text: str) -> None:
    assert error_code(reader.check_upload(access_for(home), path_text)) == "local.not_absolute"


def test_a_link_into_a_secret_folder_is_refused(home: Path) -> None:
    path = home / "Pictures" / "key.png"

    assert error_code(reader.check_upload(access_for(home), str(path))) == "local.denied"


def test_a_file_holding_a_private_key_is_refused(home: Path) -> None:
    path = home / "Pictures" / "pasted.txt"

    assert error_code(reader.check_upload(access_for(home), str(path))) == "local.denied"


def test_a_hard_linked_file_is_refused(home: Path) -> None:
    os.link(home / "Pictures" / "chart.png", home / "Pictures" / "twin.png")

    path = home / "Pictures" / "twin.png"
    assert error_code(reader.check_upload(access_for(home), str(path))) == "local.denied"


def test_a_folder_or_a_missing_file_is_refused(home: Path) -> None:
    access = access_for(home)

    assert error_code(reader.check_upload(access, str(home / "Pictures"))) == "local.not_a_file"
    assert error_code(reader.check_upload(access, str(home / "nope.png"))) == "local.not_found"


def test_a_file_outside_the_roots_is_refused(
    home: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere").resolve() / "a.png"
    elsewhere.write_bytes(b"png")

    assert (
        error_code(reader.check_upload(access_for(home), str(elsewhere))) == "local.outside_roots"
    )


def test_a_file_too_large_to_upload_is_refused(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "MAX_UPLOAD_BYTES", 4)

    path = home / "Pictures" / "chart.png"
    assert error_code(reader.check_upload(access_for(home), str(path))) == "local.too_large"


@pytest.mark.parametrize("suffix", [" ", "\n", "\u200b", "\t"])
def test_a_path_with_padding_or_hidden_characters_is_refused(home: Path, suffix: str) -> None:
    path = f"{home / 'Pictures' / 'chart.png'}{suffix}"

    assert error_code(reader.check_upload(access_for(home), path)) == "local.hidden_characters"


def test_a_gpg_private_key_is_refused(home: Path) -> None:
    path = home / "Pictures" / "secret-key.asc"
    path.write_bytes(b"-----BEGIN PGP PRIVATE KEY BLOCK-----\nabc\n")

    assert error_code(reader.check_upload(access_for(home), str(path))) == "local.denied"
