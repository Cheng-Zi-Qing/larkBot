from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from agent.tool_limits import LIMIT_IDLE, ChatToolLimits

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
TOOLS = frozenset({"local_read"})


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


def test_a_limit_holds_for_its_chat_only() -> None:
    limits = ChatToolLimits(clock=Clock())

    limits.impose("c1", TOOLS, purpose="讨论修复")

    limit = limits.for_turn("c1")
    assert limit is not None
    assert (limit.tools, limit.purpose) == (TOOLS, "讨论修复")
    assert limits.for_turn("c2") is None


def test_each_turn_renews_the_limit() -> None:
    clock = Clock()
    limits = ChatToolLimits(clock=clock)
    limits.impose("c1", TOOLS, purpose="讨论修复")

    clock.now = T0 + LIMIT_IDLE - timedelta(seconds=1)
    assert limits.for_turn("c1") is not None
    clock.now = T0 + 2 * LIMIT_IDLE - timedelta(seconds=2)
    renewed = limits.for_turn("c1")

    assert renewed is not None
    assert renewed.expires_at == clock.now + LIMIT_IDLE


def test_an_idle_limit_closes_only_when_asked() -> None:
    clock = Clock()
    limits = ChatToolLimits(clock=clock)
    limits.impose("c1", TOOLS, purpose="讨论修复")

    clock.now = T0 + LIMIT_IDLE - timedelta(seconds=1)
    assert limits.close_if_idle("c1") is False
    clock.now = T0 + LIMIT_IDLE
    assert limits.for_turn("c1") is not None
    clock.now = T0 + 2 * LIMIT_IDLE

    assert limits.close_if_idle("c1") is True
    assert limits.for_turn("c1") is None
    assert limits.close_if_idle("c1") is False
    assert limits.close_if_idle("c2") is False


def test_lifting_reports_whether_a_limit_was_there() -> None:
    clock = Clock()
    limits = ChatToolLimits(clock=clock)
    limits.impose("c1", TOOLS, purpose="讨论修复")
    limits.impose("c2", TOOLS, purpose="讨论修复")

    assert limits.lift("c1") is True
    assert limits.lift("c1") is False
    assert limits.for_turn("c1") is None
    clock.now = T0 + 5 * LIMIT_IDLE
    assert limits.lift("c2") is True
    assert limits.lift("c2") is False


@given(
    st.lists(st.integers(min_value=0, max_value=int(LIMIT_IDLE.total_seconds()) * 2), max_size=8)
)
def test_a_limit_lives_while_turns_come_within_the_idle_window(gaps: list[int]) -> None:
    clock = Clock()
    limits = ChatToolLimits(clock=clock)
    limits.impose("c1", TOOLS, purpose="讨论修复")
    alive = True
    for gap in gaps:
        clock.now += timedelta(seconds=gap)
        closed = limits.close_if_idle("c1")
        assert closed is (alive and timedelta(seconds=gap) >= LIMIT_IDLE)
        alive = alive and not closed
        assert (limits.for_turn("c1") is not None) is alive
