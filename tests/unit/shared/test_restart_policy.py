from __future__ import annotations

from itertools import pairwise

from hypothesis import given
from hypothesis import strategies as st

from shared.restart_policy import (
    ALERT_AFTER_RESTARTS,
    ALERT_WINDOW_SECONDS,
    MAX_DELAY_SECONDS,
    STABLE_RUN_SECONDS,
    RestartDecision,
    RestartHistory,
    next_restart,
)


def quick_exits(count: int, *, every: float = 1.0) -> list[RestartDecision]:
    history = RestartHistory()
    decisions = []
    for index in range(count):
        decision = next_restart(history, exited_at=index * every, ran_seconds=0.5)
        decisions.append(decision)
        history = decision.history
    return decisions


def test_quick_exits_back_off_exponentially_up_to_a_minute() -> None:
    delays = [decision.delay_seconds for decision in quick_exits(9)]

    assert delays == [1, 2, 4, 8, 16, 32, 60, 60, 60]


def test_a_stable_run_resets_the_backoff() -> None:
    history = quick_exits(5)[-1].history

    decision = next_restart(history, exited_at=10_000, ran_seconds=STABLE_RUN_SECONDS)

    assert decision.delay_seconds == 1


def test_more_than_five_exits_in_ten_minutes_alerts_once() -> None:
    alerts = [decision.alert for decision in quick_exits(12, every=10)]

    assert alerts == [False] * ALERT_AFTER_RESTARTS + [True] + [False] * 6


def test_exits_spread_over_more_than_the_window_never_alert() -> None:
    spaced = quick_exits(20, every=ALERT_WINDOW_SECONDS / ALERT_AFTER_RESTARTS)

    assert not any(decision.alert for decision in spaced)


@given(
    st.lists(
        st.tuples(st.floats(0.1, 1_000), st.floats(0, 1_000)),
        min_size=1,
        max_size=60,
    )
)
def test_restart_policy_invariants(steps: list[tuple[float, float]]) -> None:
    history = RestartHistory()
    now = 0.0
    alert_times: list[float] = []
    for gap, ran in steps:
        now += gap
        decision = next_restart(history, exited_at=now, ran_seconds=ran)
        assert 1 <= decision.delay_seconds <= MAX_DELAY_SECONDS
        assert all(now - moment < ALERT_WINDOW_SECONDS for moment in decision.history.exits)
        if decision.alert:
            assert decision.recent_exits > ALERT_AFTER_RESTARTS
            alert_times.append(now)
        history = decision.history
    assert all(later - earlier >= ALERT_WINDOW_SECONDS for earlier, later in pairwise(alert_times))
