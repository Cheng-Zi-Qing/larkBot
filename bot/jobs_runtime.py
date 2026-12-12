from __future__ import annotations

import signal
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from types import FrameType

from bot import job_control, jobs_commands
from bot.card_actions import CardListener, start_card_listener
from bot.job_changes import PendingJobChanges
from bot.job_control import JobControl
from bot.transport import LarkCardChannel, dedup_check
from jobs import wiring
from jobs.boot_id import SysctlBootId
from jobs.notify import LarkCliNotifier
from jobs.ports import Notifier
from jobs.process_start import PsStartTime
from jobs.service import JobsService
from jobs.settings import JobsSettings, load_settings
from shared.errors import InvariantError
from shared.result import Err

PROPOSAL_ID_CHARS = 12


@dataclass(frozen=True)
class JobsRuntime:
    running: wiring.RunningJobs
    card_listener: CardListener | None = None

    def shutdown(self) -> None:
        jobs_commands.install(None)
        job_control.install(None)
        if self.card_listener is not None:
            self.card_listener.stop()
        self.running.shutdown()


def build_notifier(settings: JobsSettings) -> Notifier:
    return LarkCliNotifier(settings.owner_open_id)


def start_jobs_runtime(env: Mapping[str, str], *, notifier: Notifier | None = None) -> JobsRuntime:
    loaded = load_settings(env)
    if isinstance(loaded, Err):
        raise InvariantError(f"{loaded.code}: {loaded.message}")
    running = wiring.start(
        loaded.value,
        notifier=notifier or build_notifier(loaded.value),
        clock=wiring.SystemClock(),
        version=wiring.read_project_version(),
        boot_id=SysctlBootId().current,
        process_start=PsStartTime().start_time,
        parent_env=env,
    )
    jobs_commands.install(running.service)
    control = build_job_control(running.service, loaded.value)
    job_control.install(control)
    return JobsRuntime(running, start_card_listener(control.handle_action))


def build_job_control(service: JobsService, settings: JobsSettings) -> JobControl:
    return JobControl(
        service=service,
        pending=PendingJobChanges(clock=wiring.SystemClock().now, new_id=_new_proposal_id),
        channel=LarkCardChannel(),
        owner_open_id=settings.owner_open_id,
        is_duplicate=dedup_check,
    )


def _new_proposal_id() -> str:
    return uuid.uuid4().hex[:PROPOSAL_ID_CHARS]


def install_sigterm_handler() -> None:
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)


def _raise_keyboard_interrupt(signal_number: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt
