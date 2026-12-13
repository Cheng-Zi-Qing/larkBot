from __future__ import annotations

from pathlib import Path

from jobs.spec import parse_jobs_file
from shared.result import Ok

EXAMPLE = Path(__file__).resolve().parents[3] / "data" / "jobs.example.yaml"


def test_the_shipped_example_is_a_valid_jobs_file() -> None:
    result = parse_jobs_file(EXAMPLE.read_text(encoding="utf-8"))

    assert isinstance(result, Ok)
    assert [job.id for job in result.value.jobs] == [
        "hourly-sync",
        "nightly-backup",
        "heartbeat",
        "weekday-brief",
        "weekly-report-doc",
    ]


def test_the_example_shows_a_per_run_success_report() -> None:
    result = parse_jobs_file(EXAMPLE.read_text(encoding="utf-8"))

    assert isinstance(result, Ok)
    assert result.value.jobs[0].notify.on_success is True


def test_the_example_agent_jobs_are_read_only_unless_they_say_otherwise() -> None:
    result = parse_jobs_file(EXAMPLE.read_text(encoding="utf-8"))

    assert isinstance(result, Ok)
    agents = {job.id: job for job in result.value.jobs if job.is_agent}
    assert agents["weekday-brief"].allow_write == ()
    assert agents["weekly-report-doc"].allow_write == ("create_doc",)
    assert all(job.enabled is False for job in agents.values())
