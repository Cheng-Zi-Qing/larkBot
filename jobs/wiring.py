from __future__ import annotations

import threading
import tomllib
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from jobs.agent_runner import AgentJobRunner, RunnerByType
from jobs.healthcheck import UrlHealthPinger
from jobs.history import SqliteRunHistory
from jobs.loop import SchedulerLoop
from jobs.model import AgentRequest
from jobs.ports import AgentSession, Clock, FailureWatcher, Notifier
from jobs.process_groups import PosixProcessGroups
from jobs.runner import SubprocessCommandRunner
from jobs.service import JobsService
from jobs.settings import JobsSettings
from jobs.state import SqliteStateStore
from jobs.store import YamlJobsStore
from shared.errors import InvariantError
from shared.result import Err, Result

SHUTDOWN_JOIN_SECONDS = 5
TERMINATE_GRACE_SECONDS = 3.0
PYPROJECT_PATH = Path(__file__).resolve().parent.parent / "pyproject.toml"


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class UnavailableAgentSession:
    def run(self, request: AgentRequest, *, cancel: threading.Event) -> Result[str]:
        return Err("jobs.agent_unavailable", "这个进程没有接入 agent，跑不了 agent 任务")


@dataclass(frozen=True)
class RunningJobs:
    service: JobsService
    thread: threading.Thread
    stop: threading.Event
    executor: ThreadPoolExecutor
    agents: AgentJobRunner | None = None

    def shutdown(self) -> None:
        self.service.begin_closing()
        self.stop.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.service.interrupt_running()
        if self.agents is not None:
            self.agents.cancel_all()
        self.thread.join(SHUTDOWN_JOIN_SECONDS)
        self.executor.shutdown(wait=True)


class _InvalidConfigRelay:
    def __init__(self) -> None:
        self._service: JobsService | None = None
        self._buffered: list[Err] = []

    def __call__(self, error: Err) -> None:
        if self._service is None:
            self._buffered.append(error)
        else:
            self._service.report_invalid_config(error)

    def attach(self, service: JobsService) -> None:
        self._service = service
        for error in self._buffered:
            service.report_invalid_config(error)
        self._buffered.clear()


def read_project_version() -> str:
    with PYPROJECT_PATH.open("rb") as handle:
        version = tomllib.load(handle)["project"]["version"]
    if not isinstance(version, str):
        raise InvariantError("pyproject.toml project.version must be a string")
    return version


def start(
    settings: JobsSettings,
    *,
    notifier: Notifier,
    clock: Clock,
    version: str,
    boot_id: Callable[[], str | None],
    process_start: Callable[[int], str | None],
    parent_env: Mapping[str, str],
    agent_session: AgentSession | None = None,
    failure_watcher: FailureWatcher | None = None,
) -> RunningJobs:
    agents = AgentJobRunner(session=agent_session or UnavailableAgentSession(), clock=clock)
    executor = ThreadPoolExecutor(max_workers=settings.max_workers, thread_name_prefix="jobs")
    relay = _InvalidConfigRelay()
    source = YamlJobsStore(settings.jobs_file, on_invalid=relay)
    history = SqliteRunHistory(settings.db_path)
    service = JobsService(
        source=source,
        history=history,
        notifier=notifier,
        state=SqliteStateStore(settings.db_path),
        process_groups=PosixProcessGroups(grace_seconds=TERMINATE_GRACE_SECONDS),
        boot_id=boot_id(),
        process_start=process_start,
        runner=RunnerByType(
            command=SubprocessCommandRunner(
                log_dir=settings.log_dir, clock=clock, parent_env=parent_env
            ),
            agent=agents,
        ),
        clock=clock,
        new_run_id=lambda: f"run_{uuid.uuid4().hex[:12]}",
        submit=executor.submit,
        failure_watcher=failure_watcher,
    )
    loop = SchedulerLoop(
        source=source,
        history=history,
        service=service,
        clock=clock,
        submit=executor.submit,
        pinger=UrlHealthPinger(settings.healthcheck_url) if settings.healthcheck_url else None,
    )
    relay.attach(service)
    try:
        service.recover_interrupted()
        loop.tick(clock.now())
        service.startup_notice(version)
    except BaseException:
        service.begin_closing()
        executor.shutdown(wait=False, cancel_futures=True)
        service.interrupt_running()
        agents.cancel_all()
        raise
    stop = threading.Event()
    thread = threading.Thread(target=loop.run_forever, args=(stop,), name="jobs-loop", daemon=True)
    thread.start()
    return RunningJobs(service=service, thread=thread, stop=stop, executor=executor, agents=agents)
