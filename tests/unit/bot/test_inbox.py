from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

import bot.router
from bot import inbox, job_control, transport
from jobs.change import ChangeKind, JobChange
from tests.unit.bot.test_job_control import CHAT, OWNER, Rig, rig  # noqa: F401
from tests.unit.jobs.test_interactive_cards import header_of


@pytest.fixture
def routed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:  # noqa: F811
    forwarded: list[dict[str, Any]] = []
    monkeypatch.setattr(bot.router, "handle_message", forwarded.append)
    job_control.install(rig.control)
    yield forwarded
    job_control.install(None)


def message(content: str, *, message_id: str, sender_id: str = OWNER) -> dict[str, Any]:
    return {
        "chat_id": CHAT,
        "sender_id": sender_id,
        "content": content,
        "message_id": message_id,
        "event_id": f"ev-{message_id}",
    }


def test_without_a_proposal_everything_goes_to_the_router(routed: list[dict[str, Any]]) -> None:
    event = message("确认", message_id="om-inbox-1")

    inbox.handle_event(event)

    assert routed == [event]


def test_confirm_with_a_proposal_is_handled_here(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    inbox.handle_event(message("确认", message_id="om-inbox-2"))

    assert routed == []
    assert rig.job_ids() == ["b"]
    assert header_of(rig.last_sent())[0] == "已删除：Alpha"


def test_a_redelivered_confirmation_is_marked_seen_for_the_router(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))
    inbox.handle_event(message("确认", message_id="om-inbox-3"))

    assert transport.dedup_check("om-inbox-3") is True
    assert transport.dedup_check("ev-om-inbox-3") is True


def test_a_duplicate_answer_is_not_applied(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    transport.dedup_check("om-inbox-4")
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    inbox.handle_event(message("确认", message_id="om-inbox-4"))

    assert rig.job_ids() == ["a", "b"]
    assert routed == []


def test_other_text_drops_the_proposal_and_reaches_the_agent(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    event = message("这个任务是干嘛的", message_id="om-inbox-5")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.pending.current(CHAT) is None


def test_a_stranger_cannot_answer(
    rig: Rig,  # noqa: F811
    routed: list[dict[str, Any]],
) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    event = message("确认", message_id="om-inbox-6", sender_id="ou_stranger")

    inbox.handle_event(event)

    assert routed == [event]
    assert rig.job_ids() == ["a", "b"]


def test_without_jobs_everything_goes_to_the_router(routed: list[dict[str, Any]]) -> None:
    job_control.install(None)
    event = message("确认", message_id="om-inbox-7")

    inbox.handle_event(event)

    assert routed == [event]
