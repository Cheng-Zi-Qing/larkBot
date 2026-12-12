from __future__ import annotations

import errno
import os
import signal

from jobs.process_groups import PosixProcessGroups

GROUP = 4242


class World:
    def __init__(self, *, survives_term: bool, zombie_after_kill: bool = False) -> None:
        self.now = 0.0
        self.survives_term = survives_term
        self.zombie_after_kill = zombie_after_kill
        self.signals: list[tuple[float, int]] = []
        self.alive = True
        self.zombie = False

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def killpg(self, group_id: int, signal_number: int) -> None:
        assert group_id == GROUP
        if self.zombie:
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))
        if not self.alive:
            raise ProcessLookupError(errno.ESRCH, os.strerror(errno.ESRCH))
        if signal_number == 0:
            return
        self.signals.append((self.now, signal_number))
        if signal_number == signal.SIGKILL:
            self.zombie = self.zombie_after_kill
            self.alive = self.zombie_after_kill
        elif not self.survives_term:
            self.alive = False

    def groups(self, grace_seconds: float) -> PosixProcessGroups:
        return PosixProcessGroups(
            grace_seconds=grace_seconds,
            monotonic=self.monotonic,
            sleep=self.sleep,
            killpg=self.killpg,
        )


def test_a_group_that_ignores_sigterm_is_killed_only_after_the_grace_period() -> None:
    world = World(survives_term=True)

    world.groups(3.0).terminate([GROUP])

    [(term_at, term), (kill_at, kill)] = world.signals
    assert (term, kill) == (signal.SIGTERM, signal.SIGKILL)
    assert term_at == 0.0
    assert kill_at >= 3.0


def test_a_group_that_exits_on_sigterm_is_never_killed() -> None:
    world = World(survives_term=False)

    world.groups(3.0).terminate([GROUP])

    assert [number for _, number in world.signals] == [signal.SIGTERM]


def test_a_group_that_only_has_unreaped_zombies_counts_as_gone() -> None:
    world = World(survives_term=False)
    world.zombie = True

    world.groups(3.0).terminate([GROUP])

    assert world.signals == []
    assert world.now == 0.0


def test_a_group_that_turns_into_zombies_after_sigkill_ends_the_wait() -> None:
    world = World(survives_term=True, zombie_after_kill=True)

    world.groups(1.0).terminate([GROUP])

    assert world.now < 1.0 + 1.0 + 0.1
