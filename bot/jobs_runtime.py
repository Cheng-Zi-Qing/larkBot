from __future__ import annotations

import signal
from collections.abc import Mapping
from dataclasses import dataclass
from types import FrameType

from bot import jobs_commands
from jobs import wiring
from jobs.boot_id import SysctlBootId
from jobs.notify import LarkCliNotifier
from jobs.ports import Notifier
from jobs.process_start import PsStartTime
from jobs.settings import JobsSettings, load_settings
from shared.errors import InvariantError
from shared.result import Err


@dataclass(frozen=True)
class JobsRuntime:
    running: wiring.RunningJobs

    def shutdown(self) -> None:
        jobs_commands.install(None)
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
    return JobsRuntime(running)


def install_sigterm_handler() -> None:
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)


def _raise_keyboard_interrupt(signal_number: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt
