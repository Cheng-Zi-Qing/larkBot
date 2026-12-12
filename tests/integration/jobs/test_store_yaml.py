from __future__ import annotations

import os
from pathlib import Path

from jobs.store import YamlJobsStore
from shared.result import Err, Ok

VALID = """\
# keep this comment
timezone: Asia/Shanghai
jobs:
  - id: alpha
    name: Alpha  # trailing note
    type: command
    schedule: "0 * * * *"
    command: ["echo", "hi"]
    enabled: true

  # second job
  - id: beta
    name: Beta
    type: command
    schedule: "every 15m"
    shell: "echo beta"
"""

INVALID = """\
jobs:
  - id: Bad Id
    name: x
    type: command
    schedule: "* * * * *"
    command: [a]
"""


def write(path: Path, text: str, *, mtime: int) -> None:
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(mtime, mtime))


def build_store(path: Path) -> tuple[YamlJobsStore, list[Err]]:
    errors: list[Err] = []
    return YamlJobsStore(path, on_invalid=errors.append), errors


def test_missing_file_means_no_jobs(tmp_path: Path) -> None:
    store, errors = build_store(tmp_path / "jobs.yaml")

    assert store.current().jobs == ()
    assert errors == []


def test_valid_file_is_loaded(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    assert [job.id for job in store.current().jobs] == ["alpha", "beta"]


def test_edits_are_picked_up_when_the_file_changes(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)
    store.current()

    write(path, VALID.replace("beta", "gamma"), mtime=2_000_000_000)

    assert [job.id for job in store.current().jobs] == ["alpha", "gamma"]


def test_invalid_edit_keeps_the_last_good_config_and_reports_once(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, errors = build_store(path)
    store.current()

    write(path, INVALID, mtime=2_000_000_000)

    assert [job.id for job in store.current().jobs] == ["alpha", "beta"]
    assert [job.id for job in store.current().jobs] == ["alpha", "beta"]
    assert len(errors) == 1
    assert errors[0].code == "jobs.invalid_spec"

    write(path, INVALID, mtime=3_000_000_000)
    store.current()

    assert len(errors) == 2


def test_invalid_first_load_reports_and_yields_no_jobs(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, INVALID, mtime=1_000_000_000)
    store, errors = build_store(path)

    assert store.current().jobs == ()
    assert len(errors) == 1


def test_fixing_the_file_recovers(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, INVALID, mtime=1_000_000_000)
    store, _ = build_store(path)
    store.current()

    write(path, VALID, mtime=2_000_000_000)

    assert len(store.current().jobs) == 2


def test_set_enabled_rewrites_only_the_flag_and_keeps_comments(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    result = store.set_enabled("alpha", enabled=False)

    assert result == Ok(None)
    text = path.read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "# trailing note" in text
    assert "# second job" in text
    assert text == VALID.replace("enabled: true", "enabled: false")
    assert store.current().jobs[0].enabled is False


def test_set_enabled_adds_the_flag_when_missing(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    store.set_enabled("beta", enabled=False)

    assert [job.enabled for job in store.current().jobs] == [True, False]


def test_set_enabled_on_unknown_job_leaves_the_file_alone(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    result = store.set_enabled("ghost", enabled=False)

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"
    assert path.read_text(encoding="utf-8") == VALID


def test_set_enabled_without_a_file_is_an_error(tmp_path: Path) -> None:
    store, _ = build_store(tmp_path / "jobs.yaml")

    result = store.set_enabled("alpha", enabled=False)

    assert isinstance(result, Err)
    assert result.code == "jobs.unknown_job"


def test_set_enabled_leaves_no_temporary_files(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    store.set_enabled("alpha", enabled=False)

    assert [entry.name for entry in tmp_path.iterdir()] == ["jobs.yaml"]


def test_set_enabled_keeps_the_file_permissions(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    path.chmod(0o640)
    store, _ = build_store(path)

    store.set_enabled("alpha", enabled=False)

    assert path.stat().st_mode & 0o777 == 0o640


def test_emptying_a_file_that_had_jobs_is_reported_and_ignored(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, errors = build_store(path)
    store.current()

    write(path, "", mtime=2_000_000_000)

    assert [job.id for job in store.current().jobs] == ["alpha", "beta"]
    assert store.current().jobs[0].id == "alpha"
    assert [error.code for error in errors] == ["jobs.empty_file"]


def test_an_empty_file_without_a_previous_config_is_just_no_jobs(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, "", mtime=1_000_000_000)
    store, errors = build_store(path)

    assert store.current().jobs == ()
    assert errors == []


def test_errors_say_whether_a_previous_config_is_still_in_use(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, INVALID, mtime=1_000_000_000)
    store, errors = build_store(path)
    store.current()
    write(path, VALID, mtime=2_000_000_000)
    store.current()
    write(path, INVALID, mtime=3_000_000_000)
    store.current()

    assert [getattr(error, "kept_previous", None) for error in errors] == [False, True]
