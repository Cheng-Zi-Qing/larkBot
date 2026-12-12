from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from bot.supervisor import ConsumerSupervisor
from shared.restart_policy import ALERT_AFTER_RESTARTS


class StopSupervising(BaseException):
    pass


class FakeConsumer:
    def __init__(self, name: str) -> None:
        self.name = name

    def poll(self) -> int:
        return 1


def run_supervisor(
    *, starts: list[Any], sleeps_before_stop: int
) -> tuple[ConsumerSupervisor[Any], list[str], list[float], list[int]]:
    events: list[str] = []
    sleeps: list[float] = []
    alerts: list[int] = []
    pending = list(starts)
    clock = SimpleNamespace(now=0.0)

    def start() -> Any:
        item = pending.pop(0)
        if isinstance(item, Exception):
            raise item
        events.append(f"start {item.name}")
        return item

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= sleeps_before_stop:
            raise StopSupervising

    def consume(process: Any) -> None:
        events.append(f"consume {process.name}")
        clock.now += 1

    runner = ConsumerSupervisor(
        start=start,
        stop=lambda process: events.append(f"stop {process.name}"),
        consume=consume,
        alert=alerts.append,
        monotonic=lambda: clock.now,
        sleep=sleep,
    )
    with pytest.raises(StopSupervising):
        runner.run()
    return runner, events, sleeps, alerts


def test_an_exited_consumer_is_stopped_and_restarted_after_a_delay() -> None:
    _, events, sleeps, _ = run_supervisor(
        starts=[FakeConsumer("first"), FakeConsumer("second")], sleeps_before_stop=2
    )

    assert events == [
        "start first",
        "consume first",
        "stop first",
        "start second",
        "consume second",
        "stop second",
    ]
    assert sleeps == [1, 2]


def test_a_failed_restart_is_retried_with_a_longer_delay() -> None:
    _, events, sleeps, _ = run_supervisor(
        starts=[FakeConsumer("first"), RuntimeError("not ready"), FakeConsumer("third")],
        sleeps_before_stop=3,
    )

    assert events == [
        "start first",
        "consume first",
        "stop first",
        "start third",
        "consume third",
        "stop third",
    ]
    assert sleeps == [1, 2, 4]


def test_repeated_exits_alert_the_owner() -> None:
    consumers = [FakeConsumer(f"c{index}") for index in range(9)]

    _, _, _, alerts = run_supervisor(starts=consumers, sleeps_before_stop=7)

    assert alerts == [ALERT_AFTER_RESTARTS + 1]


def test_the_running_consumer_is_known_for_shutdown() -> None:
    seen: list[object] = []
    first = FakeConsumer("first")
    runner: ConsumerSupervisor[FakeConsumer] = ConsumerSupervisor(
        start=lambda: first,
        stop=lambda process: None,
        consume=lambda process: seen.append(runner.current),
        alert=lambda count: None,
        sleep=lambda seconds: (_ for _ in ()).throw(StopSupervising()),
    )

    with pytest.raises(StopSupervising):
        runner.run()

    assert seen == [first]
    assert runner.current is None


def test_a_first_start_failure_is_raised_without_restarting() -> None:
    runner: ConsumerSupervisor[FakeConsumer] = ConsumerSupervisor(
        start=lambda: (_ for _ in ()).throw(RuntimeError("not ready")),
        stop=lambda process: None,
        consume=lambda process: None,
        alert=lambda count: None,
    )

    with pytest.raises(RuntimeError, match="not ready"):
        runner.run()

    assert runner.current is None


@pytest.mark.parametrize("interrupted", ["consume", "stop"])
def test_an_interrupt_leaves_the_consumer_for_shutdown_to_stop(interrupted: str) -> None:
    first = FakeConsumer("first")

    def interrupt(process: FakeConsumer) -> None:
        raise KeyboardInterrupt

    def ignore(process: FakeConsumer) -> None:
        return None

    runner: ConsumerSupervisor[FakeConsumer] = ConsumerSupervisor(
        start=lambda: first,
        stop=interrupt if interrupted == "stop" else ignore,
        consume=interrupt if interrupted == "consume" else ignore,
        alert=lambda count: None,
    )

    with pytest.raises(KeyboardInterrupt):
        runner.run()

    assert runner.current is first
