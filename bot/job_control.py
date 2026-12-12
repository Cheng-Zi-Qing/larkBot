from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Protocol

from bot.card_actions import CardAction
from bot.job_changes import PROPOSAL_LIFETIME, PendingJobChanges
from jobs.cards import escape_markdown
from jobs.change import (
    JOB_ID_KEY,
    OPERATION_KEY,
    PROPOSAL_ID_KEY,
    VIEW_KEY,
    ChangeKind,
    Decision,
    JobChange,
    View,
)
from jobs.interactive_cards import (
    change_confirm_card,
    change_failed_card,
    change_result_card,
    closed_card,
)
from jobs.service import JobsService
from shared.confirmation import Answer, parse_confirmation
from shared.result import Err, Ok

type Card = dict[str, Any]

PROPOSAL_MINUTES = int(PROPOSAL_LIFETIME.total_seconds() // 60)
EXPIRED_TITLE = "这个确认已失效"
EXPIRED_REASON = f"已经处理过、被新的请求替换，或超过 {PROPOSAL_MINUTES} 分钟。需要的话重新说一遍。"
CANCELLED_REASON = "没有做任何改动。"
LIST_HINT = "先调用 list_jobs 查看有哪些任务。"
DECISIONS = frozenset(decision.value for decision in Decision)
CHANGES = frozenset(kind.value for kind in ChangeKind)

logger = logging.getLogger(__name__)


class CardChannel(Protocol):
    def send(self, chat_id: str, card: Card) -> bool: ...

    def update(self, token: str, card: Card) -> bool: ...


class JobControl:
    def __init__(
        self,
        *,
        service: JobsService,
        pending: PendingJobChanges,
        channel: CardChannel,
        owner_open_id: str,
        is_duplicate: Callable[[str], bool],
    ) -> None:
        self._service = service
        self._pending = pending
        self._channel = channel
        self._owner_open_id = owner_open_id
        self._is_duplicate = is_duplicate

    def show_jobs(self, chat_id: str) -> str:
        text = self._service.list_text()
        if self._channel.send(chat_id, self._service.list_card()):
            return f"任务列表已用卡片发给用户，卡片上有暂停、运行、删除按钮。\n{text}"
        return f"卡片没发出去，请把下面的任务列表整理后回复用户：\n{text}"

    def show_runs(self, chat_id: str, job_id: str | None) -> str:
        if job_id is None:
            card, text = self._service.recent_runs_card(), self._service.recent_runs_text()
        else:
            found = self._service.job_card(job_id)
            if isinstance(found, Err):
                return f"{found.message}。{LIST_HINT}"
            details = self._service.job_text(job_id)
            card, text = found.value, details.value if isinstance(details, Ok) else ""
        if self._channel.send(chat_id, card):
            return f"运行记录已用卡片发给用户。\n{text}"
        return f"卡片没发出去，请把下面的运行记录整理后回复用户：\n{text}"

    def propose(self, chat_id: str, change: JobChange) -> str:
        found = self._service.job(change.job_id)
        if isinstance(found, Err):
            return f"{found.message}。{LIST_HINT}"
        proposal = self._pending.propose(chat_id, change)
        logger.info(
            "bot.job_change_proposed chat_id=%s kind=%s job_id=%s proposal_id=%s",
            chat_id,
            change.kind.value,
            change.job_id,
            proposal.proposal_id,
        )
        name = found.value.name
        card = change_confirm_card(change, job=found.value, proposal_id=proposal.proposal_id)
        if self._channel.send(chat_id, card):
            return (
                f"已给用户发了{change.verb}「{name}」的确认卡片。"
                "用户点按钮或回复确认后才会执行，现在还没有执行，不要说已经完成。"
            )
        return (
            f"确认卡片没发出去。请告诉用户：要{change.verb}「{name}」（{change.job_id}），"
            f"回复“确认”即可执行，{PROPOSAL_MINUTES} 分钟内有效。现在还没有执行。"
        )

    def awaits_answer(self, sender_id: str, chat_id: str) -> bool:
        return sender_id == self._owner_open_id and self._pending.current(chat_id) is not None

    def is_answer(self, chat_id: str, text: str) -> bool:
        proposal = self._pending.current(chat_id)
        return proposal is not None and _answer_to(proposal.change, text) is not Answer.OTHER

    def discard(self, chat_id: str) -> None:
        self._pending.discard(chat_id)

    def answer(self, chat_id: str, text: str) -> None:
        proposal = self._pending.take(chat_id)
        reply = _answer_to(proposal.change, text) if proposal is not None else Answer.OTHER
        if proposal is None or reply is Answer.OTHER:
            card = closed_card(title=EXPIRED_TITLE, reason=EXPIRED_REASON)
        elif reply is Answer.CONFIRM:
            card = self._apply(proposal.change, source="text")
        else:
            card = self._cancelled(proposal.change)
        self._channel.send(chat_id, card)

    def handle_action(self, action: CardAction) -> None:
        if action.operator_id != self._owner_open_id:
            logger.warning(
                "bot.card_action_rejected operator_id=%s event_id=%s",
                action.operator_id,
                action.event_id,
            )
            return
        if self._is_duplicate(action.event_id):
            return
        operation = action.value.get(OPERATION_KEY, "")
        job_id = action.value.get(JOB_ID_KEY, "")
        if operation in DECISIONS:
            self._decide(action, Decision(operation))
        elif operation in CHANGES and job_id:
            self._act(action, JobChange(ChangeKind(operation), job_id))
        else:
            logger.warning("bot.card_action_invalid event_id=%s", action.event_id)

    def _decide(self, action: CardAction, decision: Decision) -> None:
        proposal_id = action.value.get(PROPOSAL_ID_KEY, "")
        proposal = self._pending.take(action.chat_id, proposal_id=proposal_id)
        if proposal is None:
            card = closed_card(title=EXPIRED_TITLE, reason=EXPIRED_REASON)
        elif decision is Decision.CONFIRM:
            card = self._apply(proposal.change, source="button")
        else:
            card = self._cancelled(proposal.change)
        self._replace(action, card)

    def _act(self, action: CardAction, change: JobChange) -> None:
        if change.kind is ChangeKind.DELETE:
            self.propose(action.chat_id, change)
            return
        applied = self._service.apply_change(change)
        self._log_applied(change, source="button", code=_code_of(applied))
        notice = (
            f"<font color='red'>{change.verb}失败：{escape_markdown(applied.message)}</font>"
            if isinstance(applied, Err)
            else f"**{escape_markdown(applied.value.summary)}**"
        )
        self._replace(action, self._refreshed(action, change, notice=notice))

    def _refreshed(self, action: CardAction, change: JobChange, *, notice: str) -> Card:
        if action.value.get(VIEW_KEY) == View.DETAIL.value:
            detail = self._service.job_card(change.job_id, notice=notice)
            if isinstance(detail, Ok):
                return detail.value
        return self._service.list_card(notice=notice)

    def _apply(self, change: JobChange, *, source: str) -> Card:
        applied = self._service.apply_change(change)
        self._log_applied(change, source=source, code=_code_of(applied))
        if isinstance(applied, Err):
            return change_failed_card(change, message=applied.message)
        return change_result_card(applied.value)

    def _cancelled(self, change: JobChange) -> Card:
        found = self._service.job(change.job_id)
        name = found.value.name if isinstance(found, Ok) else change.job_id
        return closed_card(title=f"已取消{change.verb}：{name}", reason=CANCELLED_REASON)

    def _replace(self, action: CardAction, card: Card) -> None:
        if action.token and self._channel.update(action.token, card):
            return
        self._channel.send(action.chat_id, card)

    def _log_applied(self, change: JobChange, *, source: str, code: str) -> None:
        logger.info(
            "bot.job_change_applied source=%s kind=%s job_id=%s code=%s",
            source,
            change.kind.value,
            change.job_id,
            code,
        )


def _answer_to(change: JobChange, text: str) -> Answer:
    return parse_confirmation(text, strict=change.kind is ChangeKind.DELETE)


def _code_of(result: object) -> str:
    return result.code if isinstance(result, Err) else "ok"


class _Installed:
    control: JobControl | None = None


def install(control: JobControl | None) -> None:
    _Installed.control = control


def installed() -> JobControl | None:
    return _Installed.control
