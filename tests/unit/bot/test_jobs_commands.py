from __future__ import annotations

from collections.abc import Iterator

import pytest

from bot import jobs_commands
from jobs.model import RunStatus
from jobs.service import JobsService
from tests.builders import T0, build_job, build_run_at
from tests.fakes.clock import FakeClock
from tests.fakes.history import InMemoryRunHistory
from tests.fakes.notifier import RecordingNotifier
from tests.fakes.process_groups import RecordingProcessGroups
from tests.fakes.runner import ScriptedCommandRunner
from tests.fakes.source import InMemoryJobsSource
from tests.fakes.state import InMemoryStateStore


class Rig:
    def __init__(self) -> None:
        self.clock = FakeClock(T0)
        self.history = InMemoryRunHistory()
        self.notifier = RecordingNotifier()
        self.source = InMemoryJobsSource(build_job(name="Nightly sync"), timezone="UTC")
        self.runner = ScriptedCommandRunner(self.clock)
        self.state = InMemoryStateStore()
        self.groups = RecordingProcessGroups()
        self.deferred: list[object] = []
        self.service = JobsService(
            source=self.source,
            history=self.history,
            notifier=self.notifier,
            runner=self.runner,
            state=self.state,
            process_groups=self.groups,
            boot_id="boot-1",
            process_start=lambda group_id: None,
            clock=self.clock,
            new_run_id=lambda: "run-x",
            submit=self.deferred.append,
        )


@pytest.fixture
def rig() -> Iterator[Rig]:
    built = Rig()
    jobs_commands.install(built.service)
    yield built
    jobs_commands.install(None)


def test_non_jobs_text_is_not_a_jobs_command() -> None:
    assert jobs_commands.reply_for("/ping") is None
    assert jobs_commands.reply_for("/jobsfoo") is None
    assert jobs_commands.reply_for("hello") is None


def test_every_jobs_command_says_disabled_without_a_service() -> None:
    jobs_commands.install(None)

    for text in ("/jobs", "/job a", "/logs a", "/run a", "/pause a", "/resume a", "/digest"):
        assert jobs_commands.reply_for(text) == "定时任务未启用"


def test_jobs_lists_the_configured_jobs(rig: Rig) -> None:
    reply = jobs_commands.reply_for("/jobs")

    assert reply is not None
    assert "Nightly sync" in reply


def test_commands_are_case_insensitive_and_trim_whitespace(rig: Rig) -> None:
    reply = jobs_commands.reply_for("  /JOBS  ")

    assert reply is not None
    assert "Nightly sync" in reply


def test_job_shows_the_details_of_one_job(rig: Rig) -> None:
    reply = jobs_commands.reply_for("/job job-a")

    assert reply is not None
    assert "Nightly sync" in reply


def test_unknown_job_gets_the_friendly_message(rig: Rig) -> None:
    reply = jobs_commands.reply_for("/job ghost")

    assert reply is not None
    assert "ghost" in reply
    assert "/jobs" not in reply


def test_commands_that_need_an_id_explain_their_usage(rig: Rig) -> None:
    assert jobs_commands.reply_for("/job") == "用法: /job <id>"
    assert jobs_commands.reply_for("/logs") == "用法: /logs <id> [n]"
    assert jobs_commands.reply_for("/run") == "用法: /run <id>"
    assert jobs_commands.reply_for("/pause") == "用法: /pause <id>"
    assert jobs_commands.reply_for("/resume") == "用法: /resume <id>"


def test_logs_defaults_to_the_latest_run_and_accepts_n(rig: Rig) -> None:
    rig.history.save(build_run_at(T0, run_id="r0", status=RunStatus.OK, output_tail="first"))
    rig.history.save(
        build_run_at(T0.replace(hour=9), run_id="r1", status=RunStatus.OK, output_tail="second")
    )

    latest = jobs_commands.reply_for("/logs job-a")
    older = jobs_commands.reply_for("/logs job-a 2")

    assert latest is not None
    assert "second" in latest
    assert older is not None
    assert "first" in older


def test_logs_rejects_a_non_numeric_n(rig: Rig) -> None:
    assert jobs_commands.reply_for("/logs job-a abc") == "用法: /logs <id> [n]"


def test_run_starts_the_job_and_replies_with_the_run_id(rig: Rig) -> None:
    reply = jobs_commands.reply_for("/run job-a")

    assert reply is not None
    assert "run_id=run-x" in reply
    assert len(rig.deferred) == 1


def test_pause_and_resume_change_the_job(rig: Rig) -> None:
    paused = jobs_commands.reply_for("/pause job-a")
    assert paused is not None
    assert rig.source.current().jobs[0].enabled is False

    resumed = jobs_commands.reply_for("/resume job-a")
    assert resumed is not None
    assert rig.source.current().jobs[0].enabled is True


def test_digest_sends_a_digest_and_confirms(rig: Rig) -> None:
    reply = jobs_commands.reply_for("/digest")

    assert reply == "日报已发送"
    assert len(rig.notifier.sent) == 1
