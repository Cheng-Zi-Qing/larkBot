from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from jobs.change import JobChange, JobEdit
from jobs.script_spec import ScriptWrite
from local_files.commands import CommandRequest

type Proposed = JobChange | JobEdit | CommandRequest | ScriptWrite

PROPOSAL_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True)
class FollowUp:
    kind: str
    title: str
    notice: str
    started: str


TRIAL_RUN = FollowUp(
    kind="trial",
    title="新任务开始试跑",
    notice="确认新增后会立即试跑一次，不等计划时间。",
    started="已开始试跑一次，跑完会把结果用卡片发给你",
)
RERUN = FollowUp(
    kind="rerun",
    title="修改后重跑",
    notice="这个任务上次运行失败了，确认后会立即重跑一次，看看修好没有。",
    started="已开始重跑一次，跑完会把结果用卡片发给你",
)


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    chat_id: str
    change: Proposed
    expires_at: datetime
    confirm_code: str | None = None
    follow_up: FollowUp | None = None


class PendingJobChanges:
    def __init__(
        self,
        *,
        clock: Callable[[], datetime],
        new_id: Callable[[], str],
        lifetime: timedelta = PROPOSAL_LIFETIME,
    ) -> None:
        self._clock = clock
        self._new_id = new_id
        self._lifetime = lifetime
        self._lock = threading.Lock()
        self._by_chat: dict[str, Proposal] = {}

    def propose(
        self,
        chat_id: str,
        change: Proposed,
        *,
        confirm_code: str | None = None,
        follow_up: FollowUp | None = None,
    ) -> Proposal:
        proposal = Proposal(
            proposal_id=self._new_id(),
            chat_id=chat_id,
            change=change,
            expires_at=self._clock() + self._lifetime,
            confirm_code=confirm_code,
            follow_up=follow_up,
        )
        with self._lock:
            self._by_chat[chat_id] = proposal
        return proposal

    def current(self, chat_id: str) -> Proposal | None:
        with self._lock:
            return self._live(chat_id)

    def take(self, chat_id: str, *, proposal_id: str | None = None) -> Proposal | None:
        with self._lock:
            proposal = self._live(chat_id)
            if proposal is None or proposal_id not in (None, proposal.proposal_id):
                return None
            del self._by_chat[chat_id]
            return proposal

    def discard(self, chat_id: str) -> None:
        with self._lock:
            self._by_chat.pop(chat_id, None)

    def _live(self, chat_id: str) -> Proposal | None:
        proposal = self._by_chat.get(chat_id)
        if proposal is not None and self._clock() >= proposal.expires_at:
            del self._by_chat[chat_id]
            return None
        return proposal
