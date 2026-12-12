from __future__ import annotations

from datetime import UTC, datetime, timedelta

from jobs.loop import HEALTHCHECK_INTERVAL, SchedulerLoop
from tests.fakes.health import RecordingHealthPinger
from tests.unit.jobs.test_loop import World

START = datetime(2026, 12, 11, 8, 0, tzinfo=UTC)


def loop_with(world: World, pinger: RecordingHealthPinger | None) -> SchedulerLoop:
    return SchedulerLoop(
        source=world.source,
        history=world.history,
        service=world.service,
        clock=world.clock,
        submit=lambda task: task(),
        tick_seconds=0.01,
        pinger=pinger,
    )


def test_the_first_tick_pings_and_the_next_ones_wait_for_the_interval() -> None:
    world = World(now=START)
    pinger = RecordingHealthPinger()
    loop = loop_with(world, pinger)

    loop.tick(world.clock.now())
    world.clock.advance(timedelta(minutes=1))
    loop.tick(world.clock.now())
    world.clock.advance(HEALTHCHECK_INTERVAL - timedelta(minutes=1, seconds=1))
    loop.tick(world.clock.now())

    assert pinger.pings == 1

    world.clock.advance(timedelta(seconds=1))
    loop.tick(world.clock.now())

    assert pinger.pings == 2


def test_the_interval_is_five_minutes() -> None:
    assert timedelta(minutes=5) == HEALTHCHECK_INTERVAL


def test_without_a_pinger_ticks_just_work() -> None:
    world = World(now=START)

    loop_with(world, None).tick(world.clock.now())
