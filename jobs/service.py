from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jobs.cards import Card, config_invalid_card, format_local, status_label
from jobs.change import AppliedChange, ChangeKind, EditKind, JobChange, JobEdit
from jobs.interactive_cards import job_detail_card, job_list_card, recent_runs_card
from jobs.model import (
    OUTPUT_TAIL_BYTES,
    Alert,
    AlertKind,
    RunningRun,
    RunRecord,
    RunStatus,
    RunTrigger,
)
from jobs.policy import (
    build_digest,
    build_startup_notice,
    decide_run_alerts,
    decide_stall_alert,
)
from jobs.ports import (
    Clock,
    CommandRunner,
    FailureWatcher,
    JobsSource,
    Notifier,
    ProcessGroups,
    RunHistory,
    StateStore,
)
from jobs.spec import (
    EditPreview,
    InvalidJobsFile,
    JobsFile,
    JobSpec,
    canonical_job_yaml,
    parse_job_entry,
)
from jobs.views import render_job_detail, render_job_list, render_run_output
from shared import log_context
from shared.errors import InvariantError
from shared.result import Err, Ok, Result

logger = logging.getLogger(__name__)

HISTORY_WINDOW = 500
JOB_DETAIL_RUNS = 10
LOGS_REPLY_LINES = 60
DIGEST_WINDOW = timedelta(hours=24)
RECENT_RUNS_WINDOW = timedelta(hours=24)
HEARTBEAT_KEY = "heartbeat_at"
LAST_DIGEST_DAY_KEY = "last_digest_day"
STALL_ALERTED_KEY = "stall_alerted"
ENABLED_SINCE_KEY = "enabled_since"
LAST_STARTUP_NOTICE_KEY = "last_startup_notice_at"
SUPPRESSED_RESTARTS_KEY = "suppressed_restarts"
LAST_SELF_CHECK_KEY = "last_self_check_failure"
INTERRUPTED_KEY = "interrupted_runs"
STARTUP_NOTICE_INTERVAL = timedelta(minutes=30)
INTERRUPTED_ON_SHUTDOWN = "larkBot 退出时中断"
INTERRUPTED_ON_RESTART = "larkBot 重启时中断"
INTERRUPTED_ON_REBOOT = "larkBot 重启时中断（机器已重启）"
HEARTBEAT_INTERVAL = timedelta(minutes=1)


CLOSING_CODE = "jobs.closing"
CLOSING_MESSAGE = "larkBot 正在退出"


class JobsService:
    def __init__(
        self,
        *,
        source: JobsSource,
        history: RunHistory,
        notifier: Notifier,
        runner: CommandRunner,
        state: StateStore,
        process_groups: ProcessGroups,
        boot_id: str | None,
        process_start: Callable[[int], str | None],
        clock: Clock,
        new_run_id: Callable[[], str],
        submit: Callable[[Callable[[], object]], object],
        failure_watcher: FailureWatcher | None = None,
    ) -> None:
        self._source = source
        self._failure_watcher = failure_watcher
        self._history = history
        self._notifier = notifier
        self._runner = runner
        self._state = state
        self._process_groups = process_groups
        self._boot_id = boot_id
        self._process_start = process_start
        self._clock = clock
        self._new_run_id = new_run_id
        self._submit = submit
        self._closing = False
        self._lock = threading.Lock()
        self._claimed: set[str] = set()
        self._active_groups: dict[str, int | None] = {}
        self._interrupted_run_ids: set[str] = set()
        self._stall_alerted: set[str] = set(_load_list(state.get(STALL_ALERTED_KEY)))
        self._enabled_since = _load_moments(state.get(ENABLED_SINCE_KEY))
        self._booted_at = clock.now()
        self._previous_activity = _parse_moment(state.get(HEARTBEAT_KEY))
        self._last_beat: datetime | None = None

    def beat(self, now: datetime) -> None:
        if self._last_beat is not None and now - self._last_beat < HEARTBEAT_INTERVAL:
            return
        self._state.set(HEARTBEAT_KEY, now.isoformat())
        self._last_beat = now

    @property
    def is_closing(self) -> bool:
        return self._closing

    def begin_closing(self) -> None:
        with self._lock:
            self._closing = True

    def try_claim(self, job_id: str) -> bool:
        with self._lock:
            if self._closing or job_id in self._claimed:
                return False
            self._claimed.add(job_id)
            return True

    def release(self, job_id: str) -> None:
        with self._lock:
            self._claimed.discard(job_id)

    def is_running(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._claimed

    def run_job(
        self,
        job_id: str,
        *,
        trigger: RunTrigger,
        scheduled_at: datetime,
        run_id: str | None = None,
        claimed: bool = False,
    ) -> Result[RunRecord]:
        if self._closing:
            if claimed:
                self.release(job_id)
            return Err(CLOSING_CODE, CLOSING_MESSAGE)
        if not claimed and not self.try_claim(job_id):
            return Err("jobs.already_running", f"{job_id} 正在运行，跳过")
        try:
            found = self._find_job(job_id)
            if isinstance(found, Err):
                return found
            return Ok(
                self._run_claimed(
                    found.value,
                    run_id=run_id or self._new_run_id(),
                    trigger=trigger,
                    scheduled_at=scheduled_at,
                )
            )
        except Exception as error:
            logger.exception("jobs.task_failed job=%s", job_id)
            return Err("jobs.run_failed", f"{type(error).__name__}: {error}")
        finally:
            self.release(job_id)

    def interrupt_running(self) -> None:
        with self._lock:
            active = dict(self._active_groups)
            self._interrupted_run_ids.update(active)
        self._process_groups.terminate([group for group in active.values() if group is not None])
        self._state.set(HEARTBEAT_KEY, self._clock.now().isoformat())

    def recover_interrupted(self) -> None:
        leftovers = self._history.running_runs()
        same_boot = [entry for entry in leftovers if self._same_boot(entry)]
        self._process_groups.terminate(
            [entry.process_group_id for entry in same_boot if entry.process_group_id]
        )
        for entry in leftovers:
            rebooted = entry.boot_id is not None and entry.boot_id != self._boot_id
            marker = INTERRUPTED_ON_REBOOT if rebooted else INTERRUPTED_ON_RESTART
            self._save_interrupted(entry.run, marker=marker)

    def _same_boot(self, entry: RunningRun) -> bool:
        if self._boot_id is None or entry.boot_id != self._boot_id:
            return False
        if entry.process_group_id is None or entry.leader_started is None:
            return False
        return self._process_start(entry.process_group_id) == entry.leader_started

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
        self._send_all(
            decide_run_alerts(run, previous=previous, job=job, timezone=self._timezone())
        )

    def check_stalls(self, now: datetime) -> None:
        for job in self._source.current().jobs:
            if not job.enabled:
                self._forget_enabled_since(job.id)
                self._forget_stall(job.id)
                continue
            enabled_since = self._enabled_since.get(job.id)
            if enabled_since is None:
                enabled_since = self._enabled_since[job.id] = now
                self._save_enabled_since()
            last_success = self._history.last_success_at(job.id)
            alert = decide_stall_alert(
                job,
                last_success_at=max(last_success, enabled_since) if last_success else enabled_since,
                stalled_since_alerted=job.id in self._stall_alerted,
                now=now,
                timezone=self._timezone(),
            )
            if alert and self._send(alert):
                self._stall_alerted.add(job.id)
                self._save_stalls()

    def maybe_send_digest(self, now: datetime) -> None:
        jobs_file = self._source.current()
        local_now = now.astimezone(ZoneInfo(jobs_file.timezone))
        day = local_now.date().isoformat()
        if local_now.time() < jobs_file.digest_at or self._state.get(LAST_DIGEST_DAY_KEY) == day:
            return
        if self._send(self._digest(now)):
            self._state.set(LAST_DIGEST_DAY_KEY, day)

    def digest_now(self) -> Result[str]:
        digest = self._digest(self._clock.now())
        manual = replace(
            digest,
            idempotency_key=f"{digest.idempotency_key}:manual:{self._clock.now().isoformat()}",
        )
        sent = self._notifier.send(manual)
        return sent if isinstance(sent, Err) else Ok("日报已发送")

    def startup_notice(self, version: str) -> None:
        now = self._clock.now()
        last_notice = _parse_moment(self._state.get(LAST_STARTUP_NOTICE_KEY))
        restarts = int(self._state.get(SUPPRESSED_RESTARTS_KEY) or 0)
        if last_notice is not None and now - last_notice < STARTUP_NOTICE_INTERVAL:
            self._state.set(SUPPRESSED_RESTARTS_KEY, str(restarts + 1))
            return
        missed = [
            run for run in self._history.since(self._booted_at) if run.status is RunStatus.MISSED
        ]
        notice = build_startup_notice(
            version=version,
            started_at=now,
            last_stop_at=self._previous_activity,
            missed=missed,
            interrupted=_load_list(self._state.get(INTERRUPTED_KEY)),
            restarts=restarts,
            timezone=self._timezone(),
        )
        if self._send(notice):
            self._state.set(LAST_STARTUP_NOTICE_KEY, now.isoformat())
            self._state.set(SUPPRESSED_RESTARTS_KEY, "0")
            self._state.set(INTERRUPTED_KEY, json.dumps([]))

    def self_check_failed(self, text: str) -> None:
        now = self._clock.now()
        last = _load_self_check(self._state.get(LAST_SELF_CHECK_KEY))
        if last is not None and last[1] == text and now - last[0] < STARTUP_NOTICE_INTERVAL:
            return
        alert = Alert(
            kind=AlertKind.SELF_CHECK_FAILED,
            job_id=None,
            text=text,
            idempotency_key=f"self_check:{now.isoformat()}",
        )
        if self._send(alert):
            record = {"at": now.isoformat(), "text": text}
            self._state.set(LAST_SELF_CHECK_KEY, json.dumps(record, ensure_ascii=False))

    def report_invalid_config(self, error: Err) -> None:
        card = config_invalid_card(message=error.message, kept_previous=_kept_previous(error))
        self._send(
            Alert(
                kind=AlertKind.CONFIG_INVALID,
                job_id=None,
                text=f"{_invalid_config_prefix(error)}{error.message}",
                idempotency_key=f"config_invalid:{self._clock.now().isoformat()}",
                card_json=json.dumps(card, ensure_ascii=False),
            )
        )

    def list_text(self) -> str:
        jobs_file = self._source.current()
        return render_job_list(
            jobs_file,
            last_runs=self._last_runs(jobs_file),
            running_job_ids=self._running_job_ids(),
            now=self._clock.now(),
        )

    def list_card(self, *, notice: str | None = None) -> Card:
        jobs_file = self._source.current()
        return job_list_card(
            jobs_file,
            last_runs=self._last_runs(jobs_file),
            running_job_ids=self._running_job_ids(),
            now=self._clock.now(),
            notice=notice,
        )

    def job(self, job_id: str) -> Result[JobSpec]:
        return self._find_job(job_id)

    def timezone(self) -> str:
        return self._timezone()

    def run_record(self, job_id: str, run_id: str) -> Result[RunRecord]:
        for run in self._history.recent(job_id, limit=HISTORY_WINDOW):
            if run.run_id == run_id:
                return Ok(run)
        return Err("jobs.no_such_run", f"{job_id} 没有 {run_id} 这次运行记录")

    def last_run_failed(self, job_id: str) -> bool:
        counted = (
            run
            for run in self._history.recent(job_id, limit=HISTORY_WINDOW)
            if run.status is RunStatus.OK or run.is_failure
        )
        latest = next(counted, None)
        return latest is not None and latest.is_failure

    def job_card(self, job_id: str, *, notice: str | None = None) -> Result[Card]:
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        return Ok(
            job_detail_card(
                found.value,
                runs=self._history.recent(job_id, limit=JOB_DETAIL_RUNS),
                timezone=self._timezone(),
                running=self.is_running(job_id),
                notice=notice,
            )
        )

    def recent_runs_card(self) -> Card:
        return recent_runs_card(
            self._source.current().jobs,
            runs=self._recent_runs(),
            timezone=self._timezone(),
            window=RECENT_RUNS_WINDOW,
        )

    def recent_runs_text(self) -> str:
        runs = sorted(self._recent_runs(), key=lambda run: run.started_at, reverse=True)
        if not runs:
            return "最近 1 天没有运行记录"
        failed = sum(1 for run in runs if run.is_failure)
        lines = [
            f"- {format_local(run.started_at, self._timezone())} {run.job_id} "
            f"{status_label(run.status)}"
            for run in runs
        ]
        return "\n".join([f"最近 1 天运行 {len(runs)} 次，失败 {failed} 次", *lines])

    def apply_change(self, change: JobChange) -> Result[AppliedChange]:
        found = self._find_job(change.job_id)
        if isinstance(found, Err):
            return found
        name = found.value.name
        match change.kind:
            case ChangeKind.DELETE:
                removed = self._delete(change.job_id)
                if isinstance(removed, Err):
                    return removed
                return Ok(AppliedChange(change, name, f"已删除 {name}", removed.value))
            case ChangeKind.PAUSE:
                done = self.pause(change.job_id)
            case ChangeKind.RESUME:
                done = self.resume(change.job_id)
            case ChangeKind.RUN:
                done = self.run_now(change.job_id)
        return done if isinstance(done, Err) else Ok(AppliedChange(change, name, done.value))

    def preview_edit(self, kind: EditKind, job_yaml: str, *, job_id: str) -> Result[EditPreview]:
        canonical = canonical_job_yaml(job_yaml)
        if isinstance(canonical, Err):
            return canonical
        parsed = parse_job_entry(canonical.value)
        if isinstance(parsed, Err):
            return parsed
        job = parsed.value
        current = next((known for known in self._source.current().jobs if known.id == job.id), None)
        if kind is EditKind.ADD and current is not None:
            return Err("jobs.job_exists", f"已经有任务 {job.id}，要改它用 modify，或换一个 id")
        if kind is EditKind.MODIFY and job.id != job_id:
            return Err("jobs.id_changed", f"修改时不能改任务 id（原来是 {job_id}）")
        if kind is EditKind.MODIFY and current is None:
            return _unknown_job(job_id)
        return Ok(EditPreview(JobEdit(kind, job.id, canonical.value), job, current))

    def apply_edit(self, edit: JobEdit) -> Result[AppliedChange]:
        preview = self.preview_edit(edit.kind, edit.job_yaml, job_id=edit.job_id)
        if isinstance(preview, Err):
            return preview
        name = preview.value.job.name
        if edit.kind is EditKind.ADD:
            added = self._source.add(edit.job_yaml)
            return (
                added if isinstance(added, Err) else Ok(AppliedChange(edit, name, f"已新增 {name}"))
            )
        replaced = self._source.replace(edit.job_id, edit.job_yaml)
        if isinstance(replaced, Err):
            return replaced
        return Ok(AppliedChange(edit, name, f"已修改 {name}", previous_yaml=replaced.value))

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
        if self._closing:
            return Err(CLOSING_CODE, CLOSING_MESSAGE)
        found = self._find_job(job_id)
        if isinstance(found, Err):
            return found
        if not self.try_claim(job_id):
            return Err("jobs.already_running", f"{job_id} 正在运行，跳过")
        run_id = self._new_run_id()
        scheduled_at = self._clock.now()
        try:
            self._submit(
                lambda: self.run_job(
                    job_id,
                    trigger=RunTrigger.MANUAL,
                    scheduled_at=scheduled_at,
                    run_id=run_id,
                    claimed=True,
                )
            )
        except Exception:
            self.release(job_id)
            raise
        return Ok(f"已开始 {found.value.name}，run_id={run_id}")

    def _run_claimed(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord:
        with log_context.bound(job_id=job.id, run_id=run_id):
            return self._run_bound(job, run_id=run_id, trigger=trigger, scheduled_at=scheduled_at)

    def _run_bound(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord:
        started_at = self._clock.now()
        try:
            run = self._runner.run(
                job,
                run_id=run_id,
                trigger=trigger,
                scheduled_at=scheduled_at,
                on_start=lambda group_id: self._note_started(
                    job,
                    run_id=run_id,
                    trigger=trigger,
                    scheduled_at=scheduled_at,
                    group_id=group_id,
                ),
            )
        except Exception as error:
            logger.exception("jobs.run_crashed job=%s run=%s", job.id, run_id)
            run = self._crashed(
                job,
                run_id=run_id,
                trigger=trigger,
                scheduled_at=scheduled_at,
                started_at=started_at,
                reason=f"{type(error).__name__}: {error}",
            )
        with self._lock:
            self._active_groups.pop(run_id, None)
            interrupted = run_id in self._interrupted_run_ids
        if interrupted:
            self._save_interrupted(run, marker=INTERRUPTED_ON_SHUTDOWN)
            return run
        try:
            self._record_and_alert(job, run, trigger=trigger)
        except Exception as error:
            logger.exception("jobs.record_failed job=%s run=%s", job.id, run_id)
            self._report_unrecorded(job, run, error=error, trigger=trigger)
        return run

    def _record_and_alert(self, job: JobSpec, run: RunRecord, *, trigger: RunTrigger) -> None:
        previous = [
            earlier
            for earlier in self._history.recent(job.id, limit=HISTORY_WINDOW)
            if earlier.run_id != run.run_id
        ]
        self._history.save(run)
        if run.status is RunStatus.OK:
            self._forget_stall(job.id)
        alerts = decide_run_alerts(
            run,
            previous=previous,
            job=_effective_job(job, trigger),
            timezone=self._timezone(),
        )
        self._send_all(alerts)
        self._watch_failure(job, run, alerts=alerts)

    def _watch_failure(self, job: JobSpec, run: RunRecord, *, alerts: list[Alert]) -> None:
        first_failure = any(alert.kind is AlertKind.FAILURE for alert in alerts)
        if self._failure_watcher is None or job.is_agent or not first_failure:
            return
        try:
            self._failure_watcher.first_failure(job, run, timezone=self._timezone())
        except Exception:
            logger.exception("jobs.failure_watch_failed job=%s run=%s", job.id, run.run_id)

    def _report_unrecorded(
        self, job: JobSpec, run: RunRecord, *, error: Exception, trigger: RunTrigger
    ) -> None:
        crashed = replace(
            run,
            status=RunStatus.CRASHED,
            exit_code=None,
            output_tail=f"{type(error).__name__}: {error}\n{run.output_tail}"[-OUTPUT_TAIL_BYTES:],
        )
        try:
            self._send_all(
                decide_run_alerts(
                    crashed,
                    previous=[],
                    job=_effective_job(job, trigger),
                    timezone=self._timezone(),
                )
            )
        except Exception:
            logger.exception("jobs.report_failed job=%s run=%s", job.id, run.run_id)

    def _note_started(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        group_id: int | None,
    ) -> None:
        now = self._clock.now()
        with self._lock:
            self._active_groups[run_id] = group_id
            if self._closing:
                self._interrupted_run_ids.add(run_id)
        if self._closing:
            raise InvariantError(CLOSING_MESSAGE)
        self._history.save_running(
            RunRecord(
                run_id=run_id,
                job_id=job.id,
                trigger=trigger,
                status=RunStatus.RUNNING,
                scheduled_at=scheduled_at,
                started_at=now,
                finished_at=now,
                exit_code=None,
                output_tail="",
            ),
            process_group_id=group_id,
            boot_id=self._boot_id,
            leader_started=None if group_id is None else self._process_start(group_id),
        )

    def _crashed(
        self,
        job: JobSpec,
        *,
        run_id: str,
        trigger: RunTrigger,
        scheduled_at: datetime,
        started_at: datetime,
        reason: str,
    ) -> RunRecord:
        return RunRecord(
            run_id=run_id,
            job_id=job.id,
            trigger=trigger,
            status=RunStatus.CRASHED,
            scheduled_at=scheduled_at,
            started_at=started_at,
            finished_at=max(self._clock.now(), started_at),
            exit_code=None,
            output_tail=reason[-OUTPUT_TAIL_BYTES:],
        )

    def _save_interrupted(self, run: RunRecord, *, marker: str) -> None:
        room = OUTPUT_TAIL_BYTES - len(marker.encode()) - 1
        kept = run.output_tail.encode()[-room:].decode(errors="ignore")
        self._history.save(
            replace(
                run,
                status=RunStatus.INTERRUPTED,
                exit_code=None,
                finished_at=max(self._clock.now(), run.started_at),
                output_tail=f"{marker}\n{kept}",
            )
        )
        interrupted = _load_list(self._state.get(INTERRUPTED_KEY))
        interrupted.append(f"{run.job_id} ({run.run_id})")
        self._state.set(INTERRUPTED_KEY, json.dumps(interrupted))

    def _forget_enabled_since(self, job_id: str) -> None:
        if self._enabled_since.pop(job_id, None) is not None:
            self._save_enabled_since()

    def _save_enabled_since(self) -> None:
        self._state.set(
            ENABLED_SINCE_KEY,
            json.dumps(
                {job_id: moment.isoformat() for job_id, moment in self._enabled_since.items()}
            ),
        )

    def _forget_stall(self, job_id: str) -> None:
        if job_id in self._stall_alerted:
            self._stall_alerted.discard(job_id)
            self._save_stalls()

    def _save_stalls(self) -> None:
        self._state.set(STALL_ALERTED_KEY, json.dumps(sorted(self._stall_alerted)))

    def _timezone(self) -> str:
        return self._source.current().timezone

    def _find_job(self, job_id: str) -> Result[JobSpec]:
        for job in self._source.current().jobs:
            if job.id == job_id:
                return Ok(job)
        return _unknown_job(job_id)

    def _delete(self, job_id: str) -> Result[str]:
        removed = self._source.remove(job_id)
        if isinstance(removed, Ok):
            self._forget_stall(job_id)
            self._forget_enabled_since(job_id)
        return removed

    def _last_runs(self, jobs_file: JobsFile) -> dict[str, RunRecord]:
        return {
            job.id: runs[0]
            for job in jobs_file.jobs
            if (runs := self._history.recent(job.id, limit=1))
        }

    def _running_job_ids(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._claimed)

    def _recent_runs(self) -> list[RunRecord]:
        return self._history.since(self._clock.now() - RECENT_RUNS_WINDOW)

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
    loud: dict[str, object] = {"on_failure": True, "repeat_every": 1}
    loud.update({"on_result": "always"} if job.is_agent else {"on_success": True})
    notify = job.notify.model_copy(update=loud)
    return job.model_copy(update={"notify": notify})


def _unknown_job(job_id: str) -> Err:
    return Err("jobs.unknown_job", f"没有这个任务: {job_id}")


def _kept_previous(error: Err) -> bool:
    return not isinstance(error, InvalidJobsFile) or error.kept_previous


def _invalid_config_prefix(error: Err) -> str:
    if not _kept_previous(error):
        return "jobs.yaml 校验失败，当前没有任何任务在运行："
    return "jobs.yaml 校验失败，继续使用上一份有效配置："


def _load_moments(text: str | None) -> dict[str, datetime]:
    loaded = json.loads(text) if text else {}
    return {str(job_id): datetime.fromisoformat(moment) for job_id, moment in loaded.items()}


def _load_list(text: str | None) -> list[str]:
    return [str(item) for item in json.loads(text)] if text else []


def _load_self_check(raw: str | None) -> tuple[datetime, str] | None:
    if not raw:
        return None
    try:
        record = json.loads(raw)
        return datetime.fromisoformat(str(record["at"])), str(record["text"])
    except (ValueError, TypeError, KeyError):
        return None


def _parse_moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None
