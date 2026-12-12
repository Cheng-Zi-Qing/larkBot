from __future__ import annotations

import logging
from collections.abc import Callable

import pytest

from jobs.healthcheck import HEALTHCHECK_TIMEOUT_SECONDS, UrlHealthPinger

URL = "https://hc-ping.com/abc"


class DeferredSpawn:
    def __init__(self) -> None:
        self.tasks: list[Callable[[], None]] = []

    def __call__(self, task: Callable[[], None]) -> None:
        self.tasks.append(task)

    def run_all(self) -> None:
        pending, self.tasks = self.tasks, []
        for task in pending:
            task()


def test_ping_requests_the_url_with_a_ten_second_timeout() -> None:
    calls: list[tuple[str, float]] = []
    pinger = UrlHealthPinger(
        URL, fetch=lambda url, timeout: calls.append((url, timeout)), spawn=lambda task: task()
    )

    pinger.ping()

    assert calls == [(URL, 10.0)]
    assert HEALTHCHECK_TIMEOUT_SECONDS == 10.0


def test_ping_returns_before_the_request_finishes() -> None:
    calls: list[str] = []
    spawn = DeferredSpawn()
    pinger = UrlHealthPinger(URL, fetch=lambda url, timeout: calls.append(url), spawn=spawn)

    pinger.ping()

    assert calls == []
    spawn.run_all()
    assert calls == [URL]


def test_a_failing_request_is_logged_and_never_raised(caplog: pytest.LogCaptureFixture) -> None:
    def failing_fetch(url: str, timeout: float) -> None:
        raise OSError("connection refused")

    pinger = UrlHealthPinger(URL, fetch=failing_fetch, spawn=lambda task: task())

    with caplog.at_level(logging.WARNING):
        pinger.ping()

    assert any(record.getMessage() == "jobs.healthcheck_failed" for record in caplog.records)


def test_a_ping_is_skipped_while_the_previous_one_is_still_in_flight() -> None:
    calls: list[str] = []
    spawn = DeferredSpawn()
    pinger = UrlHealthPinger(URL, fetch=lambda url, timeout: calls.append(url), spawn=spawn)

    pinger.ping()
    pinger.ping()
    spawn.run_all()
    pinger.ping()
    spawn.run_all()

    assert calls == [URL, URL]


def test_a_failed_request_frees_the_slot_for_the_next_ping() -> None:
    attempts: list[str] = []

    def flaky_fetch(url: str, timeout: float) -> None:
        attempts.append(url)
        if len(attempts) == 1:
            raise OSError("down")

    pinger = UrlHealthPinger(URL, fetch=flaky_fetch, spawn=lambda task: task())

    pinger.ping()
    pinger.ping()

    assert len(attempts) == 2
