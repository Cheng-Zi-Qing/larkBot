from __future__ import annotations

from datetime import timedelta
from itertools import count

from bot.job_changes import PROPOSAL_LIFETIME, PendingJobChanges
from jobs.change import ChangeKind, JobChange
from tests.builders import T0
from tests.fakes.clock import FakeClock

DELETE_A = JobChange(ChangeKind.DELETE, "a")
PAUSE_B = JobChange(ChangeKind.PAUSE, "b")


def build_pending() -> tuple[PendingJobChanges, FakeClock]:
    clock = FakeClock(T0)
    ids = count(1)
    return PendingJobChanges(clock=clock.now, new_id=lambda: f"p-{next(ids)}"), clock


def test_a_proposal_waits_for_its_chat() -> None:
    pending, _ = build_pending()

    proposal = pending.propose("chat-1", DELETE_A)

    assert proposal.proposal_id == "p-1"
    assert proposal.change == DELETE_A
    assert pending.current("chat-1") == proposal
    assert pending.current("chat-2") is None


def test_taking_a_proposal_clears_it() -> None:
    pending, _ = build_pending()
    proposal = pending.propose("chat-1", DELETE_A)

    assert pending.take("chat-1") == proposal
    assert pending.take("chat-1") is None
    assert pending.current("chat-1") is None


def test_a_button_must_name_the_current_proposal() -> None:
    pending, _ = build_pending()
    old = pending.propose("chat-1", DELETE_A)
    new = pending.propose("chat-1", PAUSE_B)

    assert pending.take("chat-1", proposal_id=old.proposal_id) is None
    assert pending.current("chat-1") == new
    assert pending.take("chat-1", proposal_id=new.proposal_id) == new


def test_a_proposal_expires() -> None:
    pending, clock = build_pending()
    pending.propose("chat-1", DELETE_A)

    clock.advance(PROPOSAL_LIFETIME - timedelta(seconds=1))
    assert pending.current("chat-1") is not None

    clock.advance(timedelta(seconds=1))
    assert pending.current("chat-1") is None
    assert pending.take("chat-1") is None


def test_an_expired_proposal_cannot_be_taken_by_button() -> None:
    pending, clock = build_pending()
    proposal = pending.propose("chat-1", DELETE_A)
    clock.advance(PROPOSAL_LIFETIME)

    assert pending.take("chat-1", proposal_id=proposal.proposal_id) is None


def test_discard_drops_the_proposal() -> None:
    pending, _ = build_pending()
    pending.propose("chat-1", DELETE_A)

    pending.discard("chat-1")
    pending.discard("chat-2")

    assert pending.current("chat-1") is None


def test_chats_do_not_share_proposals() -> None:
    pending, _ = build_pending()
    first = pending.propose("chat-1", DELETE_A)
    second = pending.propose("chat-2", PAUSE_B)

    assert pending.take("chat-2", proposal_id=first.proposal_id) is None
    assert pending.take("chat-1") == first
    assert pending.current("chat-2") == second
