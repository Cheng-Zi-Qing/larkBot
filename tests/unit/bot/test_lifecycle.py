from __future__ import annotations

import logging
from collections.abc import Callable
from types import SimpleNamespace

import pytest

import bot
import bot.consumer
import bot.jobs_runtime
import bot.router
import config
import hooks
from bot.lifecycle import run_all
from tests.fakes.consumer import lines_then_sigterm

main: Callable[[], None] = bot.main


def test_every_step_runs_even_when_an_earlier_one_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ran: list[str] = []

    def failing() -> None:
        ran.append("failing")
        raise RuntimeError("boom")

    with caplog.at_level(logging.ERROR), pytest.raises(RuntimeError, match="boom"):
        run_all([failing, lambda: ran.append("second"), lambda: ran.append("third")])

    assert ran == ["failing", "second", "third"]
    assert any(record.getMessage() == "bot.shutdown_step_failed" for record in caplog.records)


def test_run_all_is_silent_when_nothing_fails() -> None:
    run_all([lambda: None])


class Recorder:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, jobs_fail: bool = False) -> None:
        self.events: list[str] = []
        monkeypatch.setattr(config, "validate", lambda: None)
        monkeypatch.setattr(config, "TOOLS_CUSTOM_DIR", config.TOOLS_CUSTOM_DIR / "absent-dir")
        monkeypatch.setattr(hooks, "load_custom_hooks", lambda: None)
        monkeypatch.setattr(bot.jobs_runtime, "install_sigterm_handler", lambda: None)
        monkeypatch.setattr(bot.jobs_runtime, "start_jobs_runtime", self.start_jobs(jobs_fail))
        monkeypatch.setattr(
            bot.consumer,
            "start_event_consumer",
            lambda: SimpleNamespace(stdout=lines_then_sigterm()),
        )
        monkeypatch.setattr(
            bot.consumer, "shutdown_consumer", lambda proc: self.events.append("consumer")
        )
        monkeypatch.setattr(bot.router, "shutdown", lambda: self.events.append("router"))

    def start_jobs(self, fail: bool) -> Callable[[object], object]:
        def shutdown() -> None:
            self.events.append("jobs")
            if fail:
                raise RuntimeError("jobs shutdown failed")

        return lambda env: SimpleNamespace(shutdown=shutdown)


def test_a_failing_jobs_shutdown_does_not_skip_the_other_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder(monkeypatch, jobs_fail=True)

    with pytest.raises(RuntimeError, match="jobs shutdown failed"):
        main()

    assert recorder.events == ["jobs", "router", "consumer"]
