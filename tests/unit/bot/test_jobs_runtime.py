from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import bot
import bot.inbox
import bot.router
from bot import job_control, jobs_commands
from bot.card_actions import CardAction
from bot.jobs_runtime import JobsRuntime, install_sigterm_handler, start_jobs_runtime
from jobs.model import Alert, AlertKind
from plans import journal as plan_journal
from shared.errors import InvariantError
from tests.fakes.consumer import lines_then_sigterm
from tests.fakes.notifier import RecordingNotifier
from tests.unit.plans.test_journal import CREATED, FakePlanDoc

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
    consumer.stdout = lines_then_sigterm()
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
    consumer.stdout = lines_then_sigterm()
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


def test_started_runtime_prepares_the_plan_journal_and_shutdown_removes_it(
    tmp_path: Path, no_real_plan_doc: FakePlanDoc
) -> None:
    runtime = start_jobs_runtime(environment(tmp_path), notifier=RecordingNotifier())
    journal = plan_journal.installed()
    runtime.shutdown()
    assert runtime.plan_writer is not None
    runtime.plan_writer.shutdown(wait=True)

    assert journal is not None
    assert [title for title, _ in no_real_plan_doc.created] == ["larkBot 执行计划"]
    assert no_real_plan_doc.shared == [(CREATED.document_id, "ou_owner")]
    assert journal.link() == CREATED.url
    assert plan_journal.installed() is None


def test_a_configured_plan_doc_is_used_instead_of_creating_one(
    tmp_path: Path, no_real_plan_doc: FakePlanDoc
) -> None:
    configured = "https://x.feishu.cn/docx/mine"
    env = {**environment(tmp_path), "PLAN_DOC": configured}

    runtime = start_jobs_runtime(env, notifier=RecordingNotifier())
    journal = plan_journal.installed()
    runtime.shutdown()

    assert journal is not None
    assert journal.link() == configured
    assert no_real_plan_doc.created == []


def test_shutdown_stops_the_button_listener(tmp_path: Path) -> None:
    runtime = start_jobs_runtime(environment(tmp_path), notifier=RecordingNotifier())
    listener = MagicMock()

    replace(runtime, card_listener=listener).shutdown()

    listener.stop.assert_called_once_with()


def test_the_plan_writer_is_released_even_when_the_listener_fails_to_stop(
    tmp_path: Path,
) -> None:
    runtime = start_jobs_runtime(environment(tmp_path), notifier=RecordingNotifier())
    listener = MagicMock()
    listener.stop.side_effect = RuntimeError("socket gone")
    writer = MagicMock()

    with pytest.raises(RuntimeError, match="socket gone"):
        replace(runtime, card_listener=listener, plan_writer=writer).shutdown()

    writer.shutdown.assert_called_once_with(wait=False)
    assert runtime.plan_writer is not None
    runtime.plan_writer.shutdown(wait=True)
    runtime.running.shutdown()


def test_main_hands_each_event_line_to_the_inbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    consumer = MagicMock()
    consumer.stdout = lines_then_sigterm('{"content": "hi"}\n', "\n", "not json\n")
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


def test_the_runtime_alerts_the_owner_through_its_notifier(tmp_path: Path) -> None:
    notifier = RecordingNotifier()
    runtime = start_jobs_runtime(environment(tmp_path), notifier=notifier)
    try:
        runtime.alert_owner(AlertKind.SELF_CHECK_FAILED, "自检没通过", idempotency_key="k1")
    finally:
        runtime.shutdown()

    [alert] = [a for a in notifier.sent if a.kind is AlertKind.SELF_CHECK_FAILED]
    assert alert.text == "自检没通过"
    assert alert.idempotency_key == "k1"
    assert alert.job_id is None


def test_a_consumer_that_exits_is_restarted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    first, second = MagicMock(), MagicMock()
    first.stdout = iter(['{"content": "one"}\n'])
    second.stdout = lines_then_sigterm('{"content": "two"}\n')
    handled: list[dict[str, str]] = []
    stopped: list[object] = []
    delays: list[float] = []
    monkeypatch.setattr(bot.inbox, "handle_event", handled.append)
    monkeypatch.setattr(bot.router, "_executor", InlineExecutor())
    monkeypatch.setattr(bot.router, "shutdown", lambda: None)
    monkeypatch.setattr(
        "bot.supervisor.time", SimpleNamespace(sleep=delays.append, monotonic=time.monotonic)
    )
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)

    with (
        patch("bot.consumer.start_event_consumer", side_effect=[first, second]),
        patch("bot.consumer.shutdown_consumer", side_effect=stopped.append),
        patch("bot.jobs_runtime.build_notifier", return_value=RecordingNotifier()),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        try:
            run_main()
        finally:
            signal.signal(signal.SIGTERM, previous)

    assert handled == [{"content": "one"}, {"content": "two"}]
    assert delays == [1]
    assert stopped == [first, second]


def test_startup_runs_the_self_check_with_an_owner_alert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    no_real_self_check: list[Callable[[str], None]],
) -> None:
    for name, value in environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    consumer = MagicMock()
    consumer.stdout = lines_then_sigterm()
    notifier = RecordingNotifier()
    monkeypatch.setattr(bot.router, "shutdown", lambda: None)
    previous = signal.signal(signal.SIGTERM, signal.SIG_DFL)

    with (
        patch("bot.consumer.start_event_consumer", return_value=consumer),
        patch("bot.consumer.shutdown_consumer"),
        patch("bot.jobs_runtime.build_notifier", return_value=notifier),
        patch("config.validate"),
        patch("hooks.load_custom_hooks"),
    ):
        try:
            run_main()
        finally:
            signal.signal(signal.SIGTERM, previous)
    [alert] = no_real_self_check
    alert("lark-cli 没登录")

    assert [a.text for a in notifier.sent if a.kind is AlertKind.SELF_CHECK_FAILED] == [
        "lark-cli 没登录"
    ]
