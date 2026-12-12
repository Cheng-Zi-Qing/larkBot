from __future__ import annotations

from pathlib import Path

from jobs.spec import parse_jobs_file
from shared.result import Ok

EXAMPLE = Path(__file__).resolve().parents[3] / "data" / "jobs.example.yaml"


def test_the_shipped_example_is_a_valid_jobs_file() -> None:
    result = parse_jobs_file(EXAMPLE.read_text(encoding="utf-8"))

    assert isinstance(result, Ok)
    assert [job.id for job in result.value.jobs] == ["hourly-sync", "nightly-backup", "heartbeat"]


def test_the_example_shows_a_per_run_success_report() -> None:
    result = parse_jobs_file(EXAMPLE.read_text(encoding="utf-8"))

    assert isinstance(result, Ok)
    assert result.value.jobs[0].notify.on_success is True
