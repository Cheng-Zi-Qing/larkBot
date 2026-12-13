from __future__ import annotations

import os
from pathlib import Path

import pytest

from jobs import store as store_module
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


THREE_JOBS = """\
# keep this comment
timezone: Asia/Shanghai
jobs:
  - id: alpha
    name: Alpha  # trailing note
    type: command
    schedule: "0 * * * *"
    command: ["echo", "hi"]

  # second job
  - id: beta
    name: Beta
    type: command
    schedule: "every 15m"
    shell: "echo beta"

  # third job
  - id: gamma
    name: Gamma
    type: command
    schedule: "every 1h"
    shell: "echo gamma"
"""


def test_remove_takes_out_only_that_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, THREE_JOBS, mtime=1_000_000_000)
    store, errors = build_store(path)

    removed = store.remove("beta")

    assert isinstance(removed, Ok)
    assert [job.id for job in store.current().jobs] == ["alpha", "gamma"]
    text = path.read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "name: Alpha  # trailing note" in text
    assert "# third job" in text
    assert "  - id: gamma\n    name: Gamma\n" in text
    assert errors == []


def test_the_removed_snippet_can_be_pasted_back(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, THREE_JOBS, mtime=1_000_000_000)
    store, _ = build_store(path)

    removed = store.remove("beta")

    assert isinstance(removed, Ok)
    assert removed.value.startswith("  - id: beta\n")
    restored = path.read_text(encoding="utf-8").rstrip("\n") + "\n" + removed.value
    write(path, restored, mtime=2_000_000_000)
    assert sorted(job.id for job in store.current().jobs) == ["alpha", "beta", "gamma"]


def test_removing_the_last_job_leaves_a_valid_empty_list(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, errors = build_store(path)

    store.remove("alpha")
    store.remove("beta")

    assert store.current().jobs == ()
    assert errors == []


def test_removing_an_unknown_job_changes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    removed = store.remove("nope")

    assert isinstance(removed, Err)
    assert removed.code == "jobs.unknown_job"
    assert path.read_text(encoding="utf-8") == VALID


def test_removing_from_a_missing_file_is_an_unknown_job(tmp_path: Path) -> None:
    store, _ = build_store(tmp_path / "jobs.yaml")

    removed = store.remove("alpha")

    assert isinstance(removed, Err)
    assert removed.code == "jobs.unknown_job"


def test_removing_the_last_job_drops_its_own_comment(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, THREE_JOBS, mtime=1_000_000_000)
    store, _ = build_store(path)

    store.remove("gamma")

    text = path.read_text(encoding="utf-8")
    assert "# third job" not in text
    assert "# second job" in text
    assert text.endswith('shell: "echo beta"\n')


def test_removing_the_first_job_keeps_the_next_jobs_comment(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, THREE_JOBS, mtime=1_000_000_000)
    store, _ = build_store(path)

    store.remove("alpha")

    text = path.read_text(encoding="utf-8")
    assert "# trailing note" not in text
    assert text.index("# second job") < text.index("- id: beta")
    assert text.index("# third job") < text.index("- id: gamma")


def test_an_end_of_line_comment_stays_with_its_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(
        path,
        THREE_JOBS.replace('shell: "echo beta"', 'shell: "echo beta"  # beta note'),
        mtime=1_000_000_000,
    )
    store, _ = build_store(path)

    removed = store.remove("beta")

    assert isinstance(removed, Ok)
    assert "# beta note" in removed.value
    assert "# third job" not in removed.value
    text = path.read_text(encoding="utf-8")
    assert "# beta note" not in text
    assert text.index("# third job") < text.index("- id: gamma")


def test_removing_the_first_job_drops_the_comment_above_it(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(
        path,
        THREE_JOBS.replace(
            "jobs:\n  - id: alpha", "jobs:  # all jobs\n\n  # first job\n  - id: alpha"
        ),
        mtime=1_000_000_000,
    )
    store, errors = build_store(path)

    store.remove("alpha")

    text = path.read_text(encoding="utf-8")
    assert "# first job" not in text
    assert "jobs:  # all jobs\n" in text
    assert text.index("# second job") < text.index("- id: beta")
    assert [job.id for job in store.current().jobs] == ["beta", "gamma"]
    assert errors == []


def test_removing_the_only_job_with_a_trailing_comment_keeps_the_file_valid(
    tmp_path: Path,
) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID.split("\n  # second job", maxsplit=1)[0] + "\n# tail\n", mtime=1_000_000_000)
    store, errors = build_store(path)

    removed = store.remove("alpha")

    assert isinstance(removed, Ok)
    assert store.current().jobs == ()
    assert errors == []


NESTED = """\
jobs:
  - id: alpha
    name: Alpha
    type: command
    schedule: "0 * * * *"
    command:
      - echo
      - a   # eol a

  # about beta
  - id: beta
    name: Beta
    type: command
    schedule: "every 15m"
    shell: "echo beta"
    env:
      X: "1"

  # about gamma
  - id: gamma
    name: Gamma
    type: command
    schedule: "every 1h"
    shell: "echo gamma"
"""


def test_a_comment_after_a_nested_value_moves_with_its_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, NESTED, mtime=1_000_000_000)
    store, errors = build_store(path)

    store.remove("beta")

    text = path.read_text(encoding="utf-8")
    assert "# about beta" not in text
    assert "# eol a" in text
    assert text.index("# about gamma") < text.index("- id: gamma")
    assert [job.id for job in store.current().jobs] == ["alpha", "gamma"]
    assert errors == []


def test_removing_the_last_job_after_a_nested_value_drops_its_comment(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, NESTED.split("\n  # about gamma", maxsplit=1)[0] + "\n", mtime=1_000_000_000)
    store, _ = build_store(path)

    store.remove("beta")

    text = path.read_text(encoding="utf-8")
    assert "# about beta" not in text
    assert text.rstrip().endswith("- a   # eol a")


def test_a_rewrite_that_would_not_parse_is_not_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)
    monkeypatch.setattr(store_module, "parse_jobs_file", lambda text: Err("jobs.invalid_yaml", "x"))

    removed = store.remove("alpha")

    assert isinstance(removed, Err)
    assert removed.code == "jobs.rewrite_invalid"
    assert path.read_text(encoding="utf-8") == VALID


GAMMA = """\
id: gamma
name: Gamma
type: command
schedule: "*/5 * * * *"
command: ["echo", "gamma"]
"""


def test_adding_a_job_appends_it_and_keeps_comments(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    assert store.add(GAMMA) == Ok(None)

    text = path.read_text(encoding="utf-8")
    assert [job.id for job in store.current().jobs] == ["alpha", "beta", "gamma"]
    assert "# keep this comment" in text
    assert "# second job" in text
    assert "name: Alpha  # trailing note" in text
    assert "  - id: gamma\n    name: Gamma\n" in text


def test_adding_to_a_missing_file_creates_it(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    store, _ = build_store(path)

    assert store.add(f"- {GAMMA.replace(chr(10), chr(10) + '  ').rstrip()}\n") == Ok(None)

    assert [job.id for job in store.current().jobs] == ["gamma"]


def test_adding_an_existing_id_or_an_invalid_job_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    duplicate = store.add(GAMMA.replace("gamma", "alpha"))
    invalid = store.add(GAMMA.replace('"*/5 * * * *"', "sometimes"))
    not_a_job = store.add("- a\n- b\n")

    assert isinstance(duplicate, Err)
    assert duplicate.code == "jobs.job_exists"
    assert isinstance(invalid, Err)
    assert invalid.code == "jobs.rewrite_invalid"
    assert isinstance(not_a_job, Err)
    assert not_a_job.code == "jobs.not_a_job"
    assert path.read_text(encoding="utf-8") == VALID


def test_replacing_a_job_returns_the_old_entry_and_keeps_the_rest(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    previous = store.replace("beta", GAMMA.replace("gamma", "beta").replace("Gamma", "Beta 2"))

    assert isinstance(previous, Ok)
    assert "shell: echo beta" in previous.value or 'shell: "echo beta"' in previous.value
    text = path.read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "name: Alpha  # trailing note" in text
    assert [job.name for job in store.current().jobs] == ["Alpha", "Beta 2"]


def test_replacing_refuses_a_new_id_an_unknown_job_and_an_invalid_job(tmp_path: Path) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, VALID, mtime=1_000_000_000)
    store, _ = build_store(path)

    renamed = store.replace("beta", GAMMA)
    unknown = store.replace("ghost", GAMMA.replace("gamma", "ghost"))
    invalid = store.replace("beta", GAMMA.replace("gamma", "beta").replace("command:", "cmd:"))

    assert [(r.code if isinstance(r, Err) else "ok") for r in (renamed, unknown, invalid)] == [
        "jobs.id_changed",
        "jobs.unknown_job",
        "jobs.rewrite_invalid",
    ]
    assert path.read_text(encoding="utf-8") == VALID


@pytest.mark.parametrize("text", ["", "# my jobs\n", "jobs:\n"])
def test_adding_to_an_empty_file_keeps_its_comments(tmp_path: Path, text: str) -> None:
    path = tmp_path / "jobs.yaml"
    write(path, text, mtime=1_000_000_000)
    store, _ = build_store(path)

    assert store.add(GAMMA) == Ok(None)

    assert [job.id for job in store.current().jobs] == ["gamma"]
    assert path.read_text(encoding="utf-8").startswith(text.strip("\n").removesuffix("jobs:"))
