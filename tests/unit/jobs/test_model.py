from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jobs.model import OUTPUT_TAIL_BYTES, RunRecord, RunStatus, RunTrigger
from shared.errors import InvariantError

START = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


BASE_RUN = RunRecord(
    run_id="run-1",
    job_id="job-a",
    trigger=RunTrigger.SCHEDULE,
    status=RunStatus.OK,
    scheduled_at=START,
    started_at=START,
    finished_at=START + timedelta(seconds=5),
    exit_code=0,
    output_tail="done",
)


def build_run(**overrides: Any) -> RunRecord:
    return replace(BASE_RUN, **overrides)


def test_run_may_finish_at_the_instant_it_started() -> None:
    assert build_run(finished_at=START).finished_at == START


def test_run_cannot_finish_before_it_started() -> None:
    with pytest.raises(InvariantError):
        build_run(finished_at=START - timedelta(seconds=1))


def test_output_tail_at_the_limit_is_accepted() -> None:
    assert len(build_run(output_tail="a" * OUTPUT_TAIL_BYTES).output_tail) == OUTPUT_TAIL_BYTES


def test_output_tail_over_the_limit_is_rejected() -> None:
    with pytest.raises(InvariantError):
        build_run(output_tail="a" * (OUTPUT_TAIL_BYTES + 1))


def test_output_tail_limit_counts_bytes_not_characters() -> None:
    with pytest.raises(InvariantError):
        build_run(output_tail="好" * (OUTPUT_TAIL_BYTES // 3 + 1))


@pytest.mark.parametrize("field", ["scheduled_at", "started_at", "finished_at"])
def test_naive_times_are_rejected(field: str) -> None:
    with pytest.raises(InvariantError):
        build_run(**{field: START.replace(tzinfo=None)})
