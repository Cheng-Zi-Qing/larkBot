from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from jobs.history import SqliteRunHistory
from jobs.model import RunStatus
from tests.builders import T0, build_run, build_run_at

HOUR = timedelta(hours=1)


def build_history(tmp_path: Path) -> SqliteRunHistory:
    return SqliteRunHistory(tmp_path / "jobs.db")


def test_a_saved_run_reads_back_unchanged(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    run = build_run(exit_code=None, output_tail="日志 ok")

    history.save(run)

    assert history.recent("job-a", limit=5) == [run]


def test_times_in_other_offsets_keep_their_instant(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    local = T0.astimezone(timezone(timedelta(hours=8)))
    run = build_run(scheduled_at=local, started_at=local, finished_at=local + HOUR)

    history.save(run)

    assert history.recent("job-a", limit=1)[0].started_at == T0


def test_recent_is_newest_first_and_limited_to_one_job(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    for index in range(4):
        history.save(build_run_at(T0 + HOUR * index, run_id=f"r{index}", status=RunStatus.OK))
    history.save(build_run_at(T0, run_id="other", status=RunStatus.OK, job_id="job-b"))

    recent = history.recent("job-a", limit=3)

    assert [run.run_id for run in recent] == ["r3", "r2", "r1"]


def test_saving_the_same_run_id_replaces_the_row(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    history.save(build_run(status=RunStatus.FAILED))
    history.save(build_run(status=RunStatus.OK))

    assert [run.status for run in history.recent("job-a", limit=5)] == [RunStatus.OK]


def test_since_returns_runs_started_at_or_after_the_cutoff_oldest_first(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    for index in range(4):
        history.save(build_run_at(T0 + HOUR * index, run_id=f"r{index}", status=RunStatus.OK))

    runs = history.since(T0 + HOUR)

    assert [run.run_id for run in runs] == ["r1", "r2", "r3"]


def test_last_scheduled_at_is_the_latest_scheduled_time_for_the_job(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    assert history.last_scheduled_at("job-a") is None
    history.save(build_run_at(T0, run_id="r0", status=RunStatus.OK))
    history.save(build_run_at(T0 + HOUR, run_id="r1", status=RunStatus.FAILED))
    history.save(build_run_at(T0 + 5 * HOUR, run_id="r2", status=RunStatus.OK, job_id="job-b"))

    assert history.last_scheduled_at("job-a") == T0 + HOUR


def test_last_success_ignores_failures_and_returns_the_finish_time(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    assert history.last_success_at("job-a") is None
    history.save(build_run_at(T0, run_id="r0", status=RunStatus.OK))
    history.save(build_run_at(T0 + HOUR, run_id="r1", status=RunStatus.FAILED))

    assert history.last_success_at("job-a") == T0 + timedelta(seconds=5)


def test_runs_survive_reopening_the_database(tmp_path: Path) -> None:
    build_history(tmp_path).save(build_run())

    assert len(build_history(tmp_path).recent("job-a", limit=5)) == 1


def test_database_parent_directory_is_created(tmp_path: Path) -> None:
    history = SqliteRunHistory(tmp_path / "nested" / "dir" / "jobs.db")

    history.save(build_run())

    assert history.last_scheduled_at("job-a") == datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


def test_a_running_row_is_listed_with_its_process_group(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    running = build_run(status=RunStatus.RUNNING, exit_code=None, output_tail="", finished_at=T0)

    history.save_running(running, process_group_id=4242)

    [entry] = history.running_runs()
    assert entry.run == running
    assert entry.process_group_id == 4242


def test_a_running_row_counts_as_scheduled_but_not_as_success_or_activity(
    tmp_path: Path,
) -> None:
    history = build_history(tmp_path)
    running = build_run(
        status=RunStatus.RUNNING,
        exit_code=None,
        output_tail="",
        scheduled_at=T0 + HOUR,
        finished_at=T0,
    )

    history.save_running(running, process_group_id=1)

    assert history.last_scheduled_at("job-a") == T0 + HOUR
    assert history.last_success_at("job-a") is None


def test_finishing_a_run_removes_it_from_the_running_list(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    history.save_running(build_run(status=RunStatus.RUNNING, finished_at=T0), process_group_id=1)

    history.save(build_run(status=RunStatus.OK))

    assert history.running_runs() == []
    assert [run.status for run in history.recent("job-a", limit=5)] == [RunStatus.OK]


def test_only_running_rows_are_listed(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    history.save(build_run(run_id="done"))

    assert history.running_runs() == []


def test_the_boot_id_is_stored_with_a_running_row(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    history.save_running(
        build_run(status=RunStatus.RUNNING, finished_at=T0), process_group_id=1, boot_id="boot-9"
    )
    history.save_running(
        build_run(run_id="legacy", status=RunStatus.RUNNING, finished_at=T0), process_group_id=2
    )

    assert [entry.boot_id for entry in history.running_runs()] == ["boot-9", None]


def test_the_leader_start_time_is_stored_with_a_running_row(tmp_path: Path) -> None:
    history = build_history(tmp_path)
    history.save_running(
        build_run(status=RunStatus.RUNNING, finished_at=T0),
        process_group_id=1,
        boot_id="boot-9",
        leader_started="Thu Dec 11 08:00:00 2026",
    )

    assert [entry.leader_started for entry in history.running_runs()] == [
        "Thu Dec 11 08:00:00 2026"
    ]
