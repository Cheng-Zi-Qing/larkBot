from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobs.model import RunStatus, RunTrigger
from jobs.ports import Clock, HealthPinger, JobsSource, RunHistory
from jobs.schedule import Schedule, next_fire
from jobs.service import JobsService
from jobs.spec import JobSpec

logger = logging.getLogger(__name__)

TICK_SECONDS = 15.0
MISFIRE_GRACE = timedelta(minutes=10)
HEALTHCHECK_INTERVAL = timedelta(minutes=5)


@dataclass(frozen=True)
class _Cursor:
    schedule: Schedule
    timezone: str
    due: datetime


class SchedulerLoop:
    def __init__(
        self,
        *,
        source: JobsSource,
        history: RunHistory,
        service: JobsService,
        clock: Clock,
        submit: Callable[[Callable[[], object]], object],
        tick_seconds: float = TICK_SECONDS,
        pinger: HealthPinger | None = None,
    ) -> None:
        self._source = source
        self._history = history
        self._service = service
        self._clock = clock
        self._submit = submit
        self._tick_seconds = tick_seconds
        self._cursors: dict[str, _Cursor] = {}
        self._first_tick_done = False
        self._pinger = pinger
        self._last_ping: datetime | None = None

    def tick(self, now: datetime) -> None:
        jobs_file = self._source.current()
        active = [job for job in jobs_file.jobs if job.enabled]
        self._cursors = {job.id: self._cursors[job.id] for job in active if job.id in self._cursors}
        for job in active:
            self._advance(job, now=now, timezone=jobs_file.timezone)
        self._first_tick_done = True
        self._service.beat(now)
        self._service.check_stalls(now)
        self._service.maybe_send_digest(now)
        self._ping_if_due(now)

    def _ping_if_due(self, now: datetime) -> None:
        if self._pinger is None:
            return
        if self._last_ping is not None and now - self._last_ping < HEALTHCHECK_INTERVAL:
            return
        self._last_ping = now
        self._pinger.ping()

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick(self._clock.now())
            except Exception:
                logger.exception("jobs.tick_failed")
            stop.wait(self._tick_seconds)

    def _advance(self, job: JobSpec, *, now: datetime, timezone: str) -> None:
        cursor = self._cursors.get(job.id)
        if cursor is None or cursor.schedule != job.schedule or cursor.timezone != timezone:
            cursor = self._start_cursor(job, now=now, timezone=timezone)
        last_due: datetime | None = None
        while cursor.due <= now:
            last_due = cursor.due
            cursor = _Cursor(
                job.schedule,
                timezone,
                next_fire(job.schedule, after=cursor.due, timezone=timezone),
            )
        self._cursors[job.id] = cursor
        if last_due is not None:
            self._fire(job, due=last_due, now=now)

    def _start_cursor(self, job: JobSpec, *, now: datetime, timezone: str) -> _Cursor:
        last_scheduled = None if self._first_tick_done else self._history.last_scheduled_at(job.id)
        base = last_scheduled or now
        return _Cursor(
            job.schedule, timezone, next_fire(job.schedule, after=base, timezone=timezone)
        )

    def _fire(self, job: JobSpec, *, due: datetime, now: datetime) -> None:
        if self._service.is_closing:
            return
        if not self._service.try_claim(job.id):
            self._service.record_skip(job, status=RunStatus.SKIPPED_OVERLAP, scheduled_at=due)
            return
        lateness = now - due
        if lateness > MISFIRE_GRACE:
            self._service.release(job.id)
            self._service.record_skip(job, status=RunStatus.MISSED, scheduled_at=due)
            return
        trigger = (
            RunTrigger.CATCHUP
            if lateness > timedelta(seconds=self._tick_seconds)
            else RunTrigger.SCHEDULE
        )
        try:
            self._submit(
                lambda: self._service.run_job(
                    job.id, trigger=trigger, scheduled_at=due, claimed=True
                )
            )
        except Exception:
            self._service.release(job.id)
            raise
