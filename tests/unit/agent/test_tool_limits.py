from __future__ import annotations

import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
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


def test_a_limit_remembers_the_job_under_discussion() -> None:
    limits = ChatToolLimits(clock=Clock())

    limits.impose("c1", TOOLS, purpose="讨论修复", job_id="j-sync")

    limit = limits.for_turn("c1")
    assert limit is not None
    assert limit.job_id == "j-sync"


def test_limits_survive_a_restart(tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "data" / "tool_limits.json"
    ChatToolLimits(clock=clock, path=path).impose("c1", TOOLS, purpose="讨论修复", job_id="j1")

    reloaded = ChatToolLimits(clock=clock, path=path)

    limit = reloaded.for_turn("c1")
    assert limit is not None
    assert (limit.tools, limit.purpose, limit.job_id) == (TOOLS, "讨论修复", "j1")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    clock.now = T0 + 3 * LIMIT_IDLE
    assert ChatToolLimits(clock=clock, path=path).close_if_idle("c1") is True
    assert ChatToolLimits(clock=clock, path=path).for_turn("c1") is None


def test_lifting_is_saved(tmp_path: Path) -> None:
    path = tmp_path / "tool_limits.json"
    limits = ChatToolLimits(clock=Clock(), path=path)
    limits.impose("c1", TOOLS, purpose="讨论修复")
    limits.impose("c2", TOOLS, purpose="讨论修复")

    limits.lift("c1")

    reloaded = ChatToolLimits(clock=Clock(), path=path)
    assert reloaded.for_turn("c1") is None
    assert reloaded.for_turn("c2") is not None


def test_an_unreadable_file_keeps_every_chat_unlimited_and_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "tool_limits.json"
    path.write_text("{not json", encoding="utf-8")

    limits = ChatToolLimits(clock=Clock(), path=path)

    assert limits.for_turn("c1") is None
    assert "agent.tool_limits_unreadable" in caplog.text


def test_a_limit_without_a_job_is_tied_to_none() -> None:
    limits = ChatToolLimits(clock=Clock())

    assert limits.impose("c1", TOOLS, purpose="讨论修复").job_id == ""


def test_the_saved_file_is_readable_utf8_in_a_new_folder(tmp_path: Path) -> None:
    path = tmp_path / "a" / "b" / "tool_limits.json"

    ChatToolLimits(clock=Clock(), path=path).impose("c1", TOOLS, purpose="讨论修复", job_id="j1")

    assert json.loads(path.read_bytes().decode("utf-8")) == {
        "c1": {
            "tools": ["local_read"],
            "purpose": "讨论修复",
            "expires_at": (T0 + LIMIT_IDLE).isoformat(),
            "job_id": "j1",
        }
    }
    assert "讨论修复" in path.read_text(encoding="utf-8")
    assert [entry.name for entry in path.parent.iterdir()] == ["tool_limits.json"]


def test_a_saved_limit_without_a_job_loads_with_none(tmp_path: Path) -> None:
    path = tmp_path / "tool_limits.json"
    record = {"tools": ["local_read"], "purpose": "讨论修复", "expires_at": T0.isoformat()}
    path.write_text(json.dumps({"c1": record}), encoding="utf-8")

    limit = ChatToolLimits(clock=Clock(), path=path).for_turn("c1")

    assert limit is not None
    assert limit.job_id == ""


@pytest.mark.parametrize("tools", ["local_read", None, 3])
def test_a_record_whose_tools_are_not_a_list_is_unreadable(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, tools: object
) -> None:
    path = tmp_path / "tool_limits.json"
    record = {"tools": tools, "purpose": "讨论修复", "expires_at": T0.isoformat()}
    path.write_text(json.dumps({"c1": record}), encoding="utf-8")

    limits = ChatToolLimits(clock=Clock(), path=path)

    assert limits.for_turn("c1") is None
    assert (
        caplog.records[-1]
        .getMessage()
        .startswith(f"agent.tool_limits_unreadable path={path} error=")
    )


def test_holding_a_limit_does_not_renew_it() -> None:
    clock = Clock()
    limits = ChatToolLimits(clock=clock)
    limits.impose("c1", TOOLS, purpose="讨论修复")
    clock.now = T0 + LIMIT_IDLE - timedelta(seconds=1)

    assert limits.holds("c1") is True
    assert limits.holds("c2") is False
    clock.now = T0 + LIMIT_IDLE
    assert limits.close_if_idle("c1") is True
    assert limits.holds("c1") is False


def test_a_failed_save_keeps_the_limit_in_memory_and_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    limits = ChatToolLimits(clock=Clock(), path=blocker / "tool_limits.json")

    limits.impose("c1", TOOLS, purpose="讨论修复")

    assert limits.for_turn("c1") is not None
    assert limits.lift("c1") is True
    assert "agent.tool_limits_unsaved" in caplog.text


def test_a_failed_write_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken_dump(*_: object, **__: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(json, "dump", broken_dump)
    limits = ChatToolLimits(clock=Clock(), path=tmp_path / "tool_limits.json")

    limits.impose("c1", TOOLS, purpose="讨论修复")

    assert list(tmp_path.iterdir()) == []
    assert "agent.tool_limits_unsaved" in caplog.text
