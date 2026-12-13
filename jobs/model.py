from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from shared.errors import InvariantError

OUTPUT_TAIL_BYTES = 64 * 1024


class RunStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED_OVERLAP = "skipped_overlap"
    MISSED = "missed"
    CRASHED = "crashed"
    RUNNING = "running"
    INTERRUPTED = "interrupted"


class RunTrigger(StrEnum):
    SCHEDULE = "schedule"
    MANUAL = "manual"
    CATCHUP = "catchup"


class AlertKind(StrEnum):
    FAILURE = "failure"
    REPEAT_FAILURE = "repeat_failure"
    RECOVERY = "recovery"
    SUCCESS_REPORT = "success_report"
    AGENT_RESULT = "agent_result"
    STALLED = "stalled"
    OVERLAP = "overlap"
    DIGEST = "digest"
    STARTUP = "startup"
    CONFIG_INVALID = "config_invalid"
    CONSUMER_RESTARTS = "consumer_restarts"
    SELF_CHECK_FAILED = "self_check_failed"
    DIAGNOSIS = "diagnosis"


FAILURE_STATUSES = frozenset({RunStatus.FAILED, RunStatus.TIMEOUT, RunStatus.CRASHED})


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    job_id: str
    trigger: RunTrigger
    status: RunStatus
    scheduled_at: datetime
    started_at: datetime
    finished_at: datetime
    exit_code: int | None
    output_tail: str

    def __post_init__(self) -> None:
        for moment in (self.scheduled_at, self.started_at, self.finished_at):
            if moment.tzinfo is None:
                raise InvariantError(f"run {self.run_id} has a naive datetime")
        if self.finished_at < self.started_at:
            raise InvariantError(f"run {self.run_id} finished before it started")
        if len(self.output_tail.encode()) > OUTPUT_TAIL_BYTES:
            raise InvariantError(f"run {self.run_id} output_tail exceeds {OUTPUT_TAIL_BYTES} bytes")

    @property
    def duration_seconds(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def is_failure(self) -> bool:
        return self.status in FAILURE_STATUSES


@dataclass(frozen=True)
class Alert:
    kind: AlertKind
    job_id: str | None
    text: str
    idempotency_key: str
    card_json: str | None = None


@dataclass(frozen=True)
class AgentRequest:
    job_id: str
    run_id: str
    persona: str
    prompt: str
    allow_write: tuple[str, ...]
    max_rounds: int
    write_targets: tuple[str, ...] = ()
    allow_web: bool = False


@dataclass(frozen=True)
class RunningRun:
    run: RunRecord
    process_group_id: int | None
    boot_id: str | None = None
    leader_started: str | None = None
