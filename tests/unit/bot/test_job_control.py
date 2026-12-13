from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from bot.card_actions import CardAction
from bot.command_runs import CommandLog
from bot.job_changes import PROPOSAL_LIFETIME, PendingJobChanges
from bot.job_control import JobControl
from jobs.change import ChangeKind, JobChange
from jobs.scripts import ScriptStore
from local_files import commands
from tests.builders import build_job
from tests.unit.jobs.test_interactive_cards import buttons_of, header_of, markdown_of
from tests.unit.jobs.test_service import Harness, build_harness, run_ok

OWNER = "ou_owner"
CHAT = "oc_chat"
CODE = "K7Q2"
CALLBACK = "tok-1"
type Card = dict[str, Any]


@dataclass
class RecordingChannel:
    sent: list[tuple[str, Card]] = field(default_factory=list)
    updated: list[tuple[str, Card]] = field(default_factory=list)
    send_works: bool = True
    update_works: bool = True

    def send(self, chat_id: str, card: Card) -> bool:
        self.sent.append((chat_id, card))
        return self.send_works

    def update(self, token: str, card: Card) -> bool:
        self.updated.append((token, card))
        return self.update_works


@dataclass
class Rig:
    control: JobControl
    channel: RecordingChannel
    harness: Harness
    pending: PendingJobChanges
    diagnoses: dict[str, str] = field(default_factory=dict)
    discussions: list[tuple[str, str]] = field(default_factory=list)
    discussed_jobs: list[str] = field(default_factory=list)

    def last_sent(self) -> Card:
        return self.channel.sent[-1][1]

    def last_updated(self) -> Card:
        return self.channel.updated[-1][1]

    def job_ids(self) -> list[str]:
        return [job.id for job in self.harness.source.current().jobs]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return build_rig(scripts_root=tmp_path / "scripts")


def build_rig(*, scripts_root: Path | None = None) -> Rig:
    harness = build_harness(build_job(id="a", name="Alpha"), build_job(id="b", name="Beta"))
    ids = count(1)
    pending = PendingJobChanges(clock=harness.clock.now, new_id=lambda: f"p-{next(ids)}")
    channel = RecordingChannel()
    seen: set[str] = set()

    def is_duplicate(event_id: str) -> bool:
        duplicate = event_id in seen
        seen.add(event_id)
        return duplicate

    diagnoses: dict[str, str] = {}
    discussions: list[tuple[str, str]] = []
    discussed_jobs: list[str] = []

    def start_discussion(chat_id: str, content: str, *, job_id: str) -> None:
        discussions.append((chat_id, content))
        discussed_jobs.append(job_id)

    control = JobControl(
        service=harness.service,
        pending=pending,
        channel=channel,
        owner_open_id=OWNER,
        is_duplicate=is_duplicate,
        new_confirm_code=lambda: CODE,
        command_log=CommandLog(clock=harness.clock.now),
        run_command=commands.run,
        spawn=lambda task: task(),
        scripts=ScriptStore(scripts_root or Path(tempfile.mkdtemp(prefix="scripts-"))),
        diagnoses=diagnoses.get,
        start_discussion=start_discussion,
    )
    return Rig(control, channel, harness, pending, diagnoses, discussions, discussed_jobs)


def click(value: dict[str, str], *, event_id: str = "ev-1", operator_id: str = OWNER) -> CardAction:
    return CardAction(
        event_id=event_id, operator_id=operator_id, chat_id=CHAT, token=CALLBACK, value=value
    )


def change(op: str, job_id: str = "a", view: str = "list") -> dict[str, str]:
    return {"op": op, "job_id": job_id, "view": view}


def test_show_jobs_sends_the_list_card_and_tells_the_model(rig: Rig) -> None:
    reply = rig.control.show_jobs(CHAT)

    [(chat_id, card)] = rig.channel.sent
    assert chat_id == CHAT
    assert header_of(card)[0] == "定时任务"
    assert reply.startswith("任务列表已用卡片发给用户")
    assert "a（Alpha）" in reply


def test_show_jobs_asks_the_model_to_relay_when_the_card_fails(rig: Rig) -> None:
    rig.channel.send_works = False

    reply = rig.control.show_jobs(CHAT)

    assert reply.startswith("卡片没发出去")
    assert "a（Alpha）" in reply


def test_show_runs_of_one_job(rig: Rig) -> None:
    run_ok(rig.harness, "a")

    reply = rig.control.show_runs(CHAT, "a")

    assert header_of(rig.last_sent())[0] == "Alpha"
    assert "a：Alpha" in reply


def test_show_runs_of_an_unknown_job_sends_nothing(rig: Rig) -> None:
    reply = rig.control.show_runs(CHAT, "ghost")

    assert rig.channel.sent == []
    assert "没有这个任务: ghost" in reply
    assert "list_jobs" in reply


def test_show_recent_runs_of_all_jobs(rig: Rig) -> None:
    run_ok(rig.harness, "a")

    reply = rig.control.show_runs(CHAT, None)

    assert header_of(rig.last_sent())[0] == "最近 1 天的运行"
    assert reply.startswith("运行记录已用卡片发给用户")
    assert "最近 1 天运行 1 次" in reply


def test_a_proposal_sends_a_confirmation_card_and_changes_nothing(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        reply = rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    assert header_of(rig.last_sent())[0] == "确认删除：Alpha？"
    assert buttons_of(rig.last_sent())[0][1] == {"op": "confirm", "proposal_id": "p-1"}
    assert "还没有执行" in reply
    assert rig.job_ids() == ["a", "b"]
    assert "bot.job_change_proposed" in caplog.text


def test_a_proposal_whose_card_fails_tells_the_model_to_ask_for_text(rig: Rig) -> None:
    rig.channel.send_works = False

    reply = rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))

    assert "回复“确认”" in reply
    assert rig.pending.current(CHAT) is not None


def test_a_proposal_for_an_unknown_job_is_refused(rig: Rig) -> None:
    reply = rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "ghost"))

    assert "没有这个任务: ghost" in reply
    assert rig.pending.current(CHAT) is None
    assert rig.channel.sent == []


def test_replying_confirm_applies_the_proposal(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    with caplog.at_level(logging.INFO):
        assert rig.control.awaits_answer(OWNER, CHAT) is True
        assert rig.control.is_answer(CHAT, "确认") is True
        rig.control.answer(CHAT, "确认")

    assert rig.job_ids() == ["b"]
    assert header_of(rig.last_sent()) == ("已删除：Alpha", "green", None)
    assert "  - id: a" in markdown_of(rig.last_sent())
    assert rig.pending.current(CHAT) is None
    assert "bot.job_change_applied" in caplog.text


def test_casual_agreement_does_not_delete(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    assert rig.control.is_answer(CHAT, "好") is False
    assert rig.job_ids() == ["a", "b"]


def test_casual_agreement_is_enough_to_pause(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))

    assert rig.control.is_answer(CHAT, "好的") is True
    rig.control.answer(CHAT, "好的")

    assert rig.harness.source.current().jobs[0].enabled is False


def test_replying_cancel_drops_the_proposal(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    assert rig.control.is_answer(CHAT, "算了") is True
    rig.control.answer(CHAT, "算了")

    assert rig.job_ids() == ["a", "b"]
    assert header_of(rig.last_sent()) == ("已取消删除：Alpha", "grey", None)
    assert rig.pending.current(CHAT) is None


def test_other_text_is_not_an_answer_and_can_be_discarded(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    assert rig.control.is_answer(CHAT, "先别删，看看日志") is False
    rig.control.discard(CHAT)

    assert rig.pending.current(CHAT) is None
    assert rig.job_ids() == ["a", "b"]


def test_nothing_awaits_an_answer_without_a_proposal(rig: Rig) -> None:
    assert rig.control.awaits_answer(OWNER, CHAT) is False
    assert rig.control.is_answer(CHAT, "确认") is False


def test_someone_else_is_never_awaited(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    assert rig.control.awaits_answer("ou_stranger", CHAT) is False


def test_an_answer_after_expiry_says_so(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    rig.harness.clock.advance(PROPOSAL_LIFETIME)

    rig.control.answer(CHAT, "确认")

    assert header_of(rig.last_sent())[0] == "这个确认已失效"
    assert rig.job_ids() == ["a", "b"]


def test_an_answer_that_no_longer_fits_the_proposal_changes_nothing(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    rig.control.answer(CHAT, "好")

    assert header_of(rig.last_sent())[0] == "这个确认已失效"
    assert rig.job_ids() == ["a", "b"]


def test_a_pause_button_acts_at_once_and_refreshes_the_list(rig: Rig) -> None:
    rig.control.handle_action(click(change("pause")))

    assert rig.harness.source.current().jobs[0].enabled is False
    token, card = rig.channel.updated[0]
    assert token == CALLBACK
    assert markdown_of(card).startswith("**已暂停 Alpha**")
    assert buttons_of(card)[0][0] == "恢复"
    assert rig.channel.sent == []


def test_a_button_on_the_detail_card_refreshes_the_detail(rig: Rig) -> None:
    rig.control.handle_action(click(change("resume", view="detail")))

    assert header_of(rig.last_updated())[0] == "Alpha"
    assert markdown_of(rig.last_updated()).startswith("**已恢复 Alpha**")


def test_a_run_button_starts_the_job(rig: Rig) -> None:
    rig.control.handle_action(click(change("run")))
    rig.harness.run_deferred()

    assert [call[0] for call in rig.harness.runner.calls] == ["a"]
    assert "已开始 Alpha" in markdown_of(rig.last_updated())


def test_a_failed_button_action_shows_why(rig: Rig) -> None:
    rig.control.handle_action(click(change("pause", job_id="ghost")))

    text = markdown_of(rig.last_updated())
    assert text.startswith("<font color='red'>暂停失败：没有这个任务: ghost</font>")


def test_a_delete_button_asks_for_confirmation_first(rig: Rig) -> None:
    rig.control.handle_action(click(change("delete")))

    assert rig.job_ids() == ["a", "b"]
    assert header_of(rig.last_sent())[0] == "确认删除：Alpha？"
    assert rig.channel.updated == []


def test_the_confirm_button_applies_and_replaces_the_card(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    rig.control.handle_action(click({"op": "confirm", "proposal_id": "p-1"}))

    assert rig.job_ids() == ["b"]
    assert header_of(rig.last_updated()) == ("已删除：Alpha", "green", None)
    assert buttons_of(rig.last_updated()) == []


def test_the_cancel_button_closes_the_card(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))

    rig.control.handle_action(click({"op": "cancel", "proposal_id": "p-1"}))

    assert rig.job_ids() == ["a", "b"]
    assert header_of(rig.last_updated())[1] == "grey"
    assert rig.pending.current(CHAT) is None


def test_a_stale_confirm_button_does_nothing(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "a"))
    rig.control.propose(CHAT, JobChange(ChangeKind.DELETE, "b"))

    rig.control.handle_action(click({"op": "confirm", "proposal_id": "p-1"}))

    assert rig.job_ids() == ["a", "b"]
    assert header_of(rig.last_updated())[0] == "这个确认已失效"
    assert rig.pending.current(CHAT) is not None


def test_a_confirm_button_after_a_text_confirmation_does_nothing(rig: Rig) -> None:
    rig.control.propose(CHAT, JobChange(ChangeKind.PAUSE, "a"))
    rig.control.answer(CHAT, "确认")
    rig.control.handle_action(click({"op": "confirm", "proposal_id": "p-1"}))

    assert header_of(rig.last_updated())[0] == "这个确认已失效"


def test_a_click_from_someone_else_is_dropped(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        rig.control.handle_action(click(change("pause"), operator_id="ou_stranger"))

    assert rig.harness.source.current().jobs[0].enabled is True
    assert rig.channel.updated == []
    assert "bot.card_action_rejected" in caplog.text


def test_a_repeated_click_event_acts_once(rig: Rig) -> None:
    rig.control.handle_action(click(change("run")))
    rig.control.handle_action(click(change("run")))
    rig.harness.run_deferred()

    assert len(rig.harness.runner.calls) == 1
    assert len(rig.channel.updated) == 1


@pytest.mark.parametrize(
    "value",
    [{}, {"op": "explode", "job_id": "a"}, {"op": "pause"}, {"op": "pause", "job_id": ""}],
)
def test_a_malformed_click_is_ignored(
    rig: Rig, value: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        rig.control.handle_action(click(value))

    assert rig.channel.updated == []
    assert rig.channel.sent == []
    assert "bot.card_action_invalid" in caplog.text


def test_a_card_that_cannot_be_updated_is_sent_again(rig: Rig) -> None:
    rig.channel.update_works = False

    rig.control.handle_action(click(change("pause")))

    assert len(rig.channel.updated) == 1
    assert markdown_of(rig.last_sent()).startswith("**已暂停 Alpha**")
