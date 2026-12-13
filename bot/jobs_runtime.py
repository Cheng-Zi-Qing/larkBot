from __future__ import annotations

import logging
import secrets
import signal
import threading
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from types import FrameType

from agent import tool_limits
from agent.diagnosis import DiagnosisLog, FailureDiagnoser
from agent.tool_limits import ChatToolLimits
from agent.unattended import UnattendedAgent
from bot import job_control, jobs_commands, router
from bot.card_actions import CardListener, start_card_listener
from bot.command_runs import CommandLog
from bot.job_changes import PendingJobChanges
from bot.job_control import JobControl
from bot.plan_doc import LarkPlanDoc
from bot.transport import LarkCardChannel, dedup_check
from jobs import wiring
from jobs.boot_id import SysctlBootId
from jobs.model import Alert, AlertKind
from jobs.notify import LarkCliNotifier
from jobs.ports import Notifier
from jobs.process_start import PsStartTime
from jobs.scripts import ScriptStore
from jobs.service import JobsService
from jobs.settings import JobsSettings, load_settings
from jobs.state import SqliteStateStore
from local_files import commands
from plans import journal as plan_journal
from plans.journal import PlanDoc, PlanJournal, configured_link
from shared.errors import InvariantError
from shared.result import Err

PROPOSAL_ID_CHARS = 12
CONFIRM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CONFIRM_CODE_LENGTH = 4
PLAN_DOC_SETTING = "PLAN_DOC"
PLAN_WRITER_THREAD = "plan-doc"
COMMAND_THREAD = "local-command"
DIAGNOSIS_THREAD = "diagnosis"


TOOL_LIMITS_FILE = "tool_limits.json"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Diagnosis:
    diagnoser: FailureDiagnoser
    log: DiagnosisLog
    executor: ThreadPoolExecutor
    cancel: threading.Event

    def shutdown(self) -> None:
        self.cancel.set()
        self.executor.shutdown(wait=False, cancel_futures=True)


def build_diagnosis(notifier: Notifier, scripts: ScriptStore) -> Diagnosis:
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=DIAGNOSIS_THREAD)
    cancel = threading.Event()
    log = DiagnosisLog()
    diagnoser = FailureDiagnoser(
        agent=UnattendedAgent(),
        notifier=notifier,
        scripts=scripts,
        log=log,
        submit=executor.submit,
        cancel=cancel,
        clock=wiring.SystemClock().now,
    )
    return Diagnosis(diagnoser, log, executor, cancel)


@dataclass(frozen=True)
class JobsRuntime:
    running: wiring.RunningJobs
    card_listener: CardListener | None = None
    plan_writer: ThreadPoolExecutor | None = None
    notifier: Notifier | None = None
    diagnosis: Diagnosis | None = None

    def alert_owner(self, kind: AlertKind, text: str, *, idempotency_key: str) -> None:
        if self.notifier is None:
            logger.warning("bot.owner_alert_skipped kind=%s", kind.value)
            return
        try:
            sent = self.notifier.send(
                Alert(kind=kind, job_id=None, text=text, idempotency_key=idempotency_key)
            )
        except Exception:
            logger.exception("bot.owner_alert_failed kind=%s code=unexpected", kind.value)
            return
        if isinstance(sent, Err):
            logger.warning("bot.owner_alert_failed kind=%s code=%s", kind.value, sent.code)

    def shutdown(self) -> None:
        jobs_commands.install(None)
        job_control.install(None)
        tool_limits.install(None)
        plan_journal.install(None)
        try:
            if self.card_listener is not None:
                self.card_listener.stop()
            self.running.shutdown()
        finally:
            if self.plan_writer is not None:
                self.plan_writer.shutdown(wait=False)
            if self.diagnosis is not None:
                self.diagnosis.shutdown()


def build_notifier(settings: JobsSettings) -> Notifier:
    return LarkCliNotifier(settings.owner_open_id)


def start_jobs_runtime(env: Mapping[str, str], *, notifier: Notifier | None = None) -> JobsRuntime:
    loaded = load_settings(env)
    if isinstance(loaded, Err):
        raise InvariantError(f"{loaded.code}: {loaded.message}")
    owner_notifier = notifier or build_notifier(loaded.value)
    scripts = ScriptStore(loaded.value.scripts_dir.resolve())
    diagnosis = build_diagnosis(owner_notifier, scripts)
    running = wiring.start(
        loaded.value,
        notifier=owner_notifier,
        clock=wiring.SystemClock(),
        version=wiring.read_project_version(),
        boot_id=SysctlBootId().current,
        process_start=PsStartTime().start_time,
        parent_env=env,
        agent_session=UnattendedAgent(),
        failure_watcher=diagnosis.diagnoser,
    )
    jobs_commands.install(running.service)
    control = build_job_control(
        running.service, loaded.value, scripts=scripts, diagnoses=diagnosis.log.find
    )
    job_control.install(control)
    tool_limits.install(
        ChatToolLimits(
            clock=wiring.SystemClock().now,
            path=loaded.value.db_path.resolve().parent / TOOL_LIMITS_FILE,
        )
    )
    plan_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix=PLAN_WRITER_THREAD)
    journal = build_plan_journal(
        loaded.value, plan_writer=plan_writer, plan_doc_setting=env.get(PLAN_DOC_SETTING, "")
    )
    plan_journal.install(journal)
    journal.prepare()
    return JobsRuntime(
        running,
        start_card_listener(control.handle_action),
        plan_writer=plan_writer,
        notifier=owner_notifier,
        diagnosis=diagnosis,
    )


def build_plan_doc() -> PlanDoc:
    return LarkPlanDoc()


def build_plan_journal(
    settings: JobsSettings, *, plan_writer: ThreadPoolExecutor, plan_doc_setting: str
) -> PlanJournal:
    return PlanJournal(
        doc=build_plan_doc(),
        store=SqliteStateStore(settings.db_path),
        clock=_local_now,
        submit=plan_writer.submit,
        owner_open_id=settings.owner_open_id,
        configured=configured_link(plan_doc_setting),
    )


def _local_now() -> datetime:
    return wiring.SystemClock().now().astimezone()


def build_job_control(
    service: JobsService,
    settings: JobsSettings,
    *,
    scripts: ScriptStore,
    diagnoses: Callable[[str], str | None],
) -> JobControl:
    return JobControl(
        service=service,
        pending=PendingJobChanges(clock=wiring.SystemClock().now, new_id=_new_proposal_id),
        channel=LarkCardChannel(),
        owner_open_id=settings.owner_open_id,
        is_duplicate=dedup_check,
        new_confirm_code=new_confirm_code,
        command_log=CommandLog(clock=wiring.SystemClock().now),
        run_command=commands.run,
        spawn=_spawn_command,
        scripts=scripts,
        diagnoses=diagnoses,
        start_discussion=router.start_discussion,
    )


def _spawn_command(task: Callable[[], None]) -> None:
    threading.Thread(target=task, name=COMMAND_THREAD, daemon=True).start()


def new_confirm_code() -> str:
    return "".join(secrets.choice(CONFIRM_CODE_ALPHABET) for _ in range(CONFIRM_CODE_LENGTH))


def _new_proposal_id() -> str:
    return uuid.uuid4().hex[:PROPOSAL_ID_CHARS]


def install_sigterm_handler() -> None:
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)


def _raise_keyboard_interrupt(signal_number: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt
