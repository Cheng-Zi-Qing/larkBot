from __future__ import annotations

from pathlib import Path

from jobs.settings import DEFAULT_MAX_WORKERS, load_settings
from shared.result import Err, Ok


def test_owner_open_id_is_required() -> None:
    result = load_settings({})

    assert isinstance(result, Err)
    assert result.code == "jobs.owner_open_id_missing"


def test_blank_owner_open_id_counts_as_missing() -> None:
    result = load_settings({"OWNER_OPEN_ID": "   "})

    assert isinstance(result, Err)
    assert result.code == "jobs.owner_open_id_missing"


def test_defaults_apply_when_only_the_owner_is_given() -> None:
    result = load_settings({"OWNER_OPEN_ID": "ou_me"})

    assert isinstance(result, Ok)
    settings = result.value
    assert settings.owner_open_id == "ou_me"
    assert settings.jobs_file == Path("./data/jobs.yaml")
    assert settings.db_path == Path("./data/jobs.db")
    assert settings.log_dir == Path("./data/job-logs")
    assert settings.max_workers == DEFAULT_MAX_WORKERS == 4


def test_every_setting_can_be_overridden() -> None:
    result = load_settings(
        {
            "OWNER_OPEN_ID": "ou_me",
            "JOBS_FILE": "/etc/jobs.yaml",
            "JOBS_DB_PATH": "/var/jobs.db",
            "JOBS_LOG_DIR": "/var/logs",
            "JOBS_MAX_WORKERS": "9",
        }
    )

    assert isinstance(result, Ok)
    assert result.value.jobs_file == Path("/etc/jobs.yaml")
    assert result.value.db_path == Path("/var/jobs.db")
    assert result.value.log_dir == Path("/var/logs")
    assert result.value.max_workers == 9


def test_worker_count_must_be_a_positive_integer() -> None:
    for bad in ("zero", "0", "-2"):
        result = load_settings({"OWNER_OPEN_ID": "ou_me", "JOBS_MAX_WORKERS": bad})

        assert isinstance(result, Err)
        assert result.code == "jobs.invalid_setting"
        assert "JOBS_MAX_WORKERS" in result.message
