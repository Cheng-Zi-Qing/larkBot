from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import bot
import bot.inbox
import bot.router
from bot import job_control, jobs_commands
from bot.card_actions import CardAction
from bot.jobs_runtime import JobsRuntime, install_sigterm_handler, start_jobs_runtime
from jobs.model import Alert, AlertKind
from shared.errors import InvariantError
from tests.fakes.notifier import RecordingNotifier

run_main: Callable[[], None] = bot.main


def non_digest_kinds(alerts: list[Alert]) -> list[AlertKind]:
    return [alert.kind for alert in alerts if alert.kind is not AlertKind.DIGEST]


def environment(tmp_path: Path) -> dict[str, str]:
    return {
        "OWNER_OPEN_ID": "ou_owner",
        "JOBS_FILE": str(tmp_path / "jobs.yaml"),
        "JOBS_DB_PATH": str(tmp_path / "jobs.db"),
        "JOBS_LOG_DIR": str(tmp_path / "logs"),
        "PATH": "/usr/bin:/bin",
    }


@pytest.fixture(autouse=True)
def clean_commands() -> Iterator[None]:
    yield
    jobs_commands.install(None)


def test_started_runtime_installs_the_slash_commands_and_announces_startup(
    tmp_path: Path,
) -> None:
    notifier = RecordingNotifier()

    runtime = start_jobs_runtime(environment(tmp_path), notifier=notifier)
    try:
        assert jobs_commands.reply_for("/jobs") == "没有配置任何任务"
        assert non_digest_kinds(notifier.sent) == [AlertKind.STARTUP]
    finally:
        runtime.shutdown()

    assert jobs_commands.reply_for("/jobs") == "定时任务未启用"


def test_missing_owner_is_an_invariant_violation(tmp_path: Path) -> None:
    env = environment(tmp_path)
    del env["OWNER_OPEN_ID"]

    with pytest.raises(InvariantError):
        start_jobs_runtime(env, notifier=RecordingNotifier())


def test_main_starts_the_scheduler_and_stops_it_when_the_consumer_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    consumer = MagicMock()
    consumer.stdout = iter([])
    notifier = RecordingNotifier()

    with (
        patch("bot.consumer.start_event_consumer", return_value=consumer),
        patch("bot.consumer.shutdown_consumer"),
        patch("bot.jobs_runtime.build_notifier", return_value=notifier),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        run_main()

    assert non_digest_kinds(notifier.sent) == [AlertKind.STARTUP]
    assert jobs_commands.reply_for("/jobs") == "定时任务未启用"


def terminate_self_and_wait() -> None:
    os.kill(os.getpid(), signal.SIGTERM)
    time.sleep(2)


def test_sigterm_is_turned_into_the_normal_shutdown_path() -> None:
    previous = signal.getsignal(signal.SIGTERM)
    install_sigterm_handler()
    try:
        with pytest.raises(KeyboardInterrupt):
            terminate_self_and_wait()
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_main_installs_the_sigterm_handler_and_stops_jobs_before_anything_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    consumer = MagicMock()
    consumer.stdout = iter([])
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    order: list[str] = []
    original_shutdown = JobsRuntime.shutdown

    def spy_shutdown(runtime: JobsRuntime) -> None:
        order.append("jobs")
        original_shutdown(runtime)

    with (
        patch("bot.consumer.start_event_consumer", return_value=consumer),
        patch("bot.consumer.shutdown_consumer", side_effect=lambda proc: order.append("consumer")),
        patch("bot.jobs_runtime.build_notifier", return_value=RecordingNotifier()),
        patch("bot.jobs_runtime.JobsRuntime.shutdown", spy_shutdown),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        try:
            run_main()
            handler = signal.getsignal(signal.SIGTERM)
        finally:
            signal.signal(signal.SIGTERM, previous)

    assert handler is not signal.SIG_DFL
    assert order == ["jobs", "consumer"]


def test_jobs_are_stopped_even_when_the_consumer_fails_to_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)
    notifier = RecordingNotifier()

    with (
        patch("bot.consumer.start_event_consumer", side_effect=RuntimeError("no consumer")),
        patch("bot.consumer.shutdown_consumer") as stop_consumer,
        patch("bot.jobs_runtime.build_notifier", return_value=notifier),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        try:
            with pytest.raises(RuntimeError, match="no consumer"):
                run_main()
        finally:
            signal.signal(signal.SIGTERM, previous)

    assert jobs_commands.reply_for("/jobs") == "定时任务未启用"
    stop_consumer.assert_not_called()


def test_started_runtime_installs_job_control_and_listens_for_buttons(
    tmp_path: Path, no_real_card_listener: list[Callable[[CardAction], None]]
) -> None:
    runtime = start_jobs_runtime(environment(tmp_path), notifier=RecordingNotifier())
    try:
        control = job_control.installed()
        assert control is not None
        assert no_real_card_listener == [control.handle_action]
    finally:
        runtime.shutdown()

    assert job_control.installed() is None


def test_shutdown_stops_the_button_listener(tmp_path: Path) -> None:
    runtime = start_jobs_runtime(environment(tmp_path), notifier=RecordingNotifier())
    listener = MagicMock()

    replace(runtime, card_listener=listener).shutdown()

    listener.stop.assert_called_once_with()


def test_main_hands_each_event_line_to_the_inbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    consumer = MagicMock()
    consumer.stdout = iter(['{"content": "hi"}\n', "\n", "not json\n"])
    handled: list[dict[str, str]] = []
    monkeypatch.setattr(bot.inbox, "handle_event", handled.append)
    monkeypatch.setattr(bot.router, "_executor", InlineExecutor())
    monkeypatch.setattr(bot.router, "shutdown", lambda: None)
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)

    with (
        patch("bot.consumer.start_event_consumer", return_value=consumer),
        patch("bot.consumer.shutdown_consumer"),
        patch("bot.jobs_runtime.build_notifier", return_value=RecordingNotifier()),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        try:
            run_main()
        finally:
            signal.signal(signal.SIGTERM, previous)

    assert handled == [{"content": "hi"}]


class InlineExecutor:
    def submit(self, function: Callable[[dict[str, str]], None], event: dict[str, str]) -> None:
        function(event)
