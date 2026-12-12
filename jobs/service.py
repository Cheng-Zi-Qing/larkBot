from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jobs.model import Alert, AlertKind, RunRecord, RunStatus, RunTrigger
from jobs.policy import (
    build_digest,
    build_startup_notice,
    decide_run_alerts,
    decide_stall_alert,
)
from jobs.ports import Clock, CommandRunner, JobsSource, Notifier, RunHistory, StateStore
from jobs.spec import JobSpec
from jobs.views import render_job_detail, render_job_list, render_run_output
from shared.result import Err, Ok, Result

logger = logging.getLogger(__name__)

HISTORY_WINDOW = 500
JOB_DETAIL_RUNS = 10
LOGS_REPLY_LINES = 60
DIGEST_WINDOW = timedelta(hours=24)
HEARTBEAT_KEY = "heartbeat_at"
HEARTBEAT_INTERVAL = timedelta(minutes=1)


class JobsService:
    def __init__(
        self,
        *,
        source: JobsSource,
        history: RunHistory,
        notifier: Notifier,
        runner: CommandRunner,
        state: StateStore,
        clock: Clock,
        new_run_id: Callable[[], str],
        submit: Callable[[Callable[[], object]], object],
    ) -> None:
        self._source = source
        self._history = history
        self._notifier = notifier
        self._runner = runner
        self._state = state
        self._clock = clock
        self._new_run_id = new_run_id
        self._submit = submit
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._stall_alerted: set[str] = set()
        self._first_seen: dict[str, datetime] = {}
        self._digest_days: set[str] = set()
        self._booted_at = clock.now()
        self._previous_activity = _parse_moment(state.get(HEARTBEAT_KEY))
        self._last_beat: datetime | None = None

    def beat(self, now: datetime) -> None:
        if self._last_beat is not None and now - self._last_beat < HEARTBEAT_INTERVAL:
            return
        self._state.set(HEARTBEAT_KEY, now.isoformat())
        self._last_beat = now

    def is_running(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._running

    def run_job(
        self,
        job_id: str,
        *,
        trigger: RunTrigger,
        scheduled_at: datetime,
        run_id: str | None = None,
    ) -> Result[RunRecord]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        run = self._execute(
            found.value,
            run_id=run_id or self._new_run_id(),
            trigger=trigger,
            scheduled_at=scheduled_at,
        )
        previous = self._history.recent(job_id, limit=HISTORY_WINDOW)
        self._history.save(run)
        if run.status is RunStatus.OK:
            self._stall_alerted.discard(job_id)
        self._send_all(
            decide_run_alerts(run, previous=previous, job=_effective_job(found.value, trigger))
        )
        return Ok(run)

    def record_skip(self, job: JobSpec, *, status: RunStatus, scheduled_at: datetime) -> None:
        now = self._clock.now()
        run = RunRecord(
            run_id=self._new_run_id(),
            job_id=job.id,
            trigger=RunTrigger.SCHEDULE,
            status=status,
            scheduled_at=scheduled_at,
            started_at=now,
            finished_at=now,
            exit_code=None,
            output_tail="",
        )
        previous = self._history.recent(job.id, limit=HISTORY_WINDOW)
        self._history.save(run)
        self._send_all(decide_run_alerts(run, previous=previous, job=job))

    def check_stalls(self, now: datetime) -> None:
        for job in self._source.current().jobs:
            baseline = self._history.last_success_at(job.id) or self._first_seen.setdefault(
                job.id, now
            )
            alert = decide_stall_alert(
                job,
                last_success_at=baseline,
                stalled_since_alerted=job.id in self._stall_alerted,
                now=now,
            )
            if alert and self._send(alert):
                self._stall_alerted.add(job.id)

    def maybe_send_digest(self, now: datetime) -> None:
        jobs_file = self._source.current()
        local_now = now.astimezone(ZoneInfo(jobs_file.timezone))
        day = local_now.date().isoformat()
        if local_now.time() < jobs_file.digest_at or day in self._digest_days:
            return
        if self._send(self._digest(now)):
            self._digest_days.add(day)

    def digest_now(self) -> Result[str]:
        digest = self._digest(self._clock.now())
        manual = replace(
            digest,
            idempotency_key=f"{digest.idempotency_key}:manual:{self._clock.now().isoformat()}",
        )
        sent = self._notifier.send(manual)
        return sent if isinstance(sent, Err) else Ok("日报已发送")

    def startup_notice(self, version: str) -> None:
        missed = [
            run for run in self._history.since(self._booted_at) if run.status is RunStatus.MISSED
        ]
        self._send(
            build_startup_notice(
                version=version,
                started_at=self._clock.now(),
                last_stop_at=self._previous_activity,
                missed=missed,
            )
        )

    def report_invalid_config(self, error: Err) -> None:
        self._send(
            Alert(
                kind=AlertKind.CONFIG_INVALID,
                job_id=None,
                text=f"jobs.yaml 校验失败，继续使用上一份有效配置：{error.message}",
                idempotency_key=f"config_invalid:{self._clock.now().isoformat()}",
            )
        )

    def list_text(self) -> str:
        jobs_file = self._source.current()
        last_runs = {
            job.id: runs[0]
            for job in jobs_file.jobs
            if (runs := self._history.recent(job.id, limit=1))
        }
        with self._lock:
            running = frozenset(self._running)
        return render_job_list(
            jobs_file, last_runs=last_runs, running_job_ids=running, now=self._clock.now()
        )

    def job_text(self, job_id: str) -> Result[str]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        runs = self._history.recent(job_id, limit=JOB_DETAIL_RUNS)
        return Ok(
            render_job_detail(found.value, runs=runs, timezone=self._source.current().timezone)
        )

    def logs_text(self, job_id: str, *, nth: int) -> Result[str]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        runs = self._history.recent(job_id, limit=nth)
        if nth < 1 or len(runs) < nth:
            return Err("jobs.no_such_run", f"{job_id} 没有第 {nth} 次运行记录")
        return Ok(
            render_run_output(
                runs[nth - 1], timezone=self._source.current().timezone, max_lines=LOGS_REPLY_LINES
            )
        )

    def pause(self, job_id: str) -> Result[str]:
        return self._set_enabled(job_id, enabled=False, done="已暂停")

    def resume(self, job_id: str) -> Result[str]:
        return self._set_enabled(job_id, enabled=True, done="已恢复")

    def run_now(self, job_id: str) -> Result[str]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        if self.is_running(job_id):
            return Err("jobs.already_running", f"{job_id} 正在运行，等它跑完再试")
        run_id = self._new_run_id()
        scheduled_at = self._clock.now()
        self._submit(
            lambda: self.run_job(
                job_id, trigger=RunTrigger.MANUAL, scheduled_at=scheduled_at, run_id=run_id
            )
        )
        return Ok(f"已开始 {found.value.name}，run_id={run_id}")

    def _execute(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord:
        with self._lock:
            self._running.add(job.id)
        try:
            return self._runner.run(job, run_id=run_id, trigger=trigger, scheduled_at=scheduled_at)
        finally:
            with self._lock:
                self._running.discard(job.id)

    def _find_job(self, job_id: str) -> Result[JobSpec]:
        for job in self._source.current().jobs:
            if job.id == job_id:
                return Ok(job)
        return Err("jobs.unknown_job", f"没有这个任务: {job_id}。发送 /jobs 查看任务列表")

    def _set_enabled(self, job_id: str, *, enabled: bool, done: str) -> Result[str]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        changed = self._source.set_enabled(job_id, enabled=enabled)
        return changed if isinstance(changed, Err) else Ok(f"{done} {found.value.name}")

    def _digest(self, now: datetime) -> Alert:
        local_now = now.astimezone(ZoneInfo(self._source.current().timezone))
        return build_digest(
            self._source.current().jobs,
            runs_24h=self._history.since(now - DIGEST_WINDOW),
            now=local_now,
            stalled_job_ids=frozenset(self._stall_alerted),
        )

    def _send_all(self, alerts: list[Alert]) -> None:
        for alert in alerts:
            self._send(alert)

    def _send(self, alert: Alert) -> bool:
        sent = self._notifier.send(alert)
        if isinstance(sent, Err):
            logger.warning("jobs.alert_send_failed kind=%s code=%s", alert.kind.value, sent.code)
        return isinstance(sent, Ok)


def _effective_job(job: JobSpec, trigger: RunTrigger) -> JobSpec:
    if trigger is not RunTrigger.MANUAL:
        return job
    notify = job.notify.model_copy(
        update={"on_success": True, "on_failure": True, "repeat_every": 1}
    )
    return job.model_copy(update={"notify": notify})


def _parse_moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None
