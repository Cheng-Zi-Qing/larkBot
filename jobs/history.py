from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from jobs.model import RunningRun, RunRecord, RunStatus, RunTrigger

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_runs (
    run_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    exit_code INTEGER,
    output_tail TEXT NOT NULL,
    process_group_id INTEGER,
    boot_id TEXT,
    leader_started TEXT
);
CREATE INDEX IF NOT EXISTS job_runs_by_job ON job_runs (job_id, started_at);
CREATE INDEX IF NOT EXISTS job_runs_by_start ON job_runs (started_at);
"""
ADD_PROCESS_GROUP_COLUMN = "ALTER TABLE job_runs ADD COLUMN process_group_id INTEGER"
ADD_BOOT_ID_COLUMN = "ALTER TABLE job_runs ADD COLUMN boot_id TEXT"
ADD_LEADER_STARTED_COLUMN = "ALTER TABLE job_runs ADD COLUMN leader_started TEXT"
TABLE_COLUMNS = "PRAGMA table_info(job_runs)"
INSERT_RUN = (
    "INSERT OR REPLACE INTO job_runs (run_id, job_id, trigger, status, scheduled_at, "
    "started_at, finished_at, exit_code, output_tail, process_group_id, boot_id, leader_started) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
SELECT_RUNNING = (
    "SELECT run_id, job_id, trigger, status, scheduled_at, started_at, finished_at, "
    "exit_code, output_tail, process_group_id, boot_id, leader_started "
    "FROM job_runs WHERE status = ? ORDER BY started_at ASC"
)
SELECT_RUNS = (
    "SELECT run_id, job_id, trigger, status, scheduled_at, started_at, finished_at, "
    "exit_code, output_tail FROM job_runs "
)
SELECT_RECENT = SELECT_RUNS + "WHERE job_id = ? ORDER BY started_at DESC LIMIT ?"
SELECT_SINCE = SELECT_RUNS + "WHERE started_at >= ? ORDER BY started_at ASC"
SELECT_LAST_SCHEDULED = "SELECT MAX(scheduled_at) FROM job_runs WHERE job_id = ?"
SELECT_LAST_SUCCESS = "SELECT MAX(finished_at) FROM job_runs WHERE job_id = ? AND status = ?"


class SqliteRunHistory:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock:
            self._connection.executescript(SCHEMA)
            columns = [row[1] for row in self._connection.execute(TABLE_COLUMNS)]
            if "process_group_id" not in columns:
                self._connection.execute(ADD_PROCESS_GROUP_COLUMN)
            if "boot_id" not in columns:
                self._connection.execute(ADD_BOOT_ID_COLUMN)
            if "leader_started" not in columns:
                self._connection.execute(ADD_LEADER_STARTED_COLUMN)

    def save(self, run: RunRecord) -> None:
        self._save(run, process_group_id=None, boot_id=None, leader_started=None)

    def save_running(
        self,
        run: RunRecord,
        *,
        process_group_id: int | None,
        boot_id: str | None = None,
        leader_started: str | None = None,
    ) -> None:
        self._save(
            run,
            process_group_id=process_group_id,
            boot_id=boot_id,
            leader_started=leader_started,
        )

    def running_runs(self) -> list[RunningRun]:
        with self._lock:
            rows = self._connection.execute(SELECT_RUNNING, (RunStatus.RUNNING.value,)).fetchall()
        return [RunningRun(_to_run(row[:9]), row[9], row[10], row[11]) for row in rows]

    def _save(
        self,
        run: RunRecord,
        *,
        process_group_id: int | None,
        boot_id: str | None,
        leader_started: str | None,
    ) -> None:
        row = (
            run.run_id,
            run.job_id,
            run.trigger.value,
            run.status.value,
            _to_text(run.scheduled_at),
            _to_text(run.started_at),
            _to_text(run.finished_at),
            run.exit_code,
            run.output_tail,
            process_group_id,
            boot_id,
            leader_started,
        )
        with self._lock, self._connection:
            self._connection.execute(INSERT_RUN, row)

    def recent(self, job_id: str, *, limit: int) -> list[RunRecord]:
        return self._select_runs(SELECT_RECENT, (job_id, limit))

    def since(self, started_after: datetime) -> list[RunRecord]:
        return self._select_runs(SELECT_SINCE, (_to_text(started_after),))

    def last_scheduled_at(self, job_id: str) -> datetime | None:
        return self._select_moment(SELECT_LAST_SCHEDULED, (job_id,))

    def last_success_at(self, job_id: str) -> datetime | None:
        return self._select_moment(SELECT_LAST_SUCCESS, (job_id, RunStatus.OK.value))

    def _select_runs(self, query: str, parameters: tuple[object, ...]) -> list[RunRecord]:
        with self._lock:
            rows = self._connection.execute(query, parameters).fetchall()
        return [_to_run(row) for row in rows]

    def _select_moment(self, query: str, parameters: tuple[object, ...]) -> datetime | None:
        with self._lock:
            row = self._connection.execute(query, parameters).fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None


def _to_text(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _to_run(row: tuple[object, ...]) -> RunRecord:
    run_id, job_id, trigger, status, scheduled_at, started_at, finished_at, exit_code, tail = row
    return RunRecord(
        run_id=str(run_id),
        job_id=str(job_id),
        trigger=RunTrigger(str(trigger)),
        status=RunStatus(str(status)),
        scheduled_at=datetime.fromisoformat(str(scheduled_at)),
        started_at=datetime.fromisoformat(str(started_at)),
        finished_at=datetime.fromisoformat(str(finished_at)),
        exit_code=int(str(exit_code)) if exit_code is not None else None,
        output_tail=str(tail),
    )
