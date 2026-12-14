from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from bot.card_actions import CardAction
from bot.command_cards import (
    command_confirm_card,
    command_result_card,
    command_started_card,
)
from bot.command_runs import CommandLog
from bot.job_changes import (
    PROPOSAL_LIFETIME,
    RERUN,
    TRIAL_RUN,
    FollowUp,
    PendingJobChanges,
    Proposal,
    Proposed,
)
from bot.script_cards import script_confirm_card, script_failed_card, script_written_card
from jobs.cards import escape_markdown
from jobs.change import (
    EDIT_VERBS,
    JOB_ID_KEY,
    OPERATION_KEY,
    PROPOSAL_ID_KEY,
    VIEW_KEY,
    ChangeKind,
    Decision,
    EditKind,
    JobChange,
    JobEdit,
    View,
)
from jobs.diagnosis import DISCUSS_OPERATION, RUN_ID_KEY, discussion_message, run_detail_text
from jobs.interactive_cards import (
    change_confirm_card,
    change_failed_card,
    change_result_card,
    closed_card,
    edit_confirm_card,
)
from jobs.model import RunRecord
from jobs.script_spec import ScriptWrite, plan_script_write, uses_script
from jobs.scripts import MAX_SHOWN_SCRIPTS, ScriptStore
from jobs.service import JobsService
from jobs.spec import JobSpec
from local_files.commands import COMMAND_VERB, CommandOutcome, CommandRequest
from local_files.redact import redact
from shared.confirmation import TRIMMED, Answer, parse_confirmation
from shared.result import Err, Ok, Result

type Card = dict[str, Any]

PROPOSAL_MINUTES = int(PROPOSAL_LIFETIME.total_seconds() // 60)
EXPIRED_TITLE = "这个确认已失效"
EXPIRED_REASON = f"已经处理过、被新的请求替换，或超过 {PROPOSAL_MINUTES} 分钟。需要的话重新说一遍。"
CANCELLED_REASON = "没有做任何改动。"
LIST_HINT = "先调用 list_jobs 查看有哪些任务。"
CONFIRM_PREFIX = "确认"
NEEDS_CODE_TITLE = "还没有执行"
NEEDS_CODE_REASON = (
    "确认码不对或没带。请看最新那张「确认{verb}」卡片{detail}：核对内容后点卡片上的按钮，"
    "或回复卡片上写的「确认」加确认码。"
)
QUOTES = "「」『』“”\u2018\u2019\"'"
TYPED_CODE = re.compile(r"[A-Z0-9]{0,6}")
COMMAND_RESULTS_SHOWN = 3
DISCUSS_FAILED = "没法开始讨论"
DISCUSS_STARTED = "开始讨论修复："
DISCUSS_REASON = (
    "我先看一下这次失败，稍后在对话里回复你。"
    "讨论期间这个对话只能读本机文件、看任务、提议修改，不能联网、改文档、发消息；"
    "说「结束讨论」或 30 分钟不说话后恢复。"
)
DECISIONS = frozenset(decision.value for decision in Decision)
CHANGES = frozenset(kind.value for kind in ChangeKind)
COMMAND_NO_EXIT_CODE = "没有正常结束（超时、被取消或出错）"
COMMAND_FINISHED_NOTE = (
    "[系统] 你提议的命令用户已确认，执行完了：{ending}，结果卡片已经发给用户。"
    "用 get_command_results 看输出，接着刚才的话题往下说；不要重复执行同一条命令。"
)

logger = logging.getLogger(__name__)


class Reply(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"
    NEEDS_CODE = "needs_code"
    OTHER = "other"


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
        new_confirm_code: Callable[[], str],
        command_log: CommandLog,
        run_command: Callable[[CommandRequest], CommandOutcome],
        spawn: Callable[[Callable[[], None]], None],
        scripts: ScriptStore,
        diagnoses: Callable[[str], str | None],
        start_discussion: Callable[[str, str], None],
        continue_chat: Callable[[str, str], None],
    ) -> None:
        self._service = service
        self._pending = pending
        self._channel = channel
        self._owner_open_id = owner_open_id
        self._is_duplicate = is_duplicate
        self._new_confirm_code = new_confirm_code
        self._command_log = command_log
        self._run_command = run_command
        self._spawn = spawn
        self._scripts = scripts
        self._diagnoses = diagnoses
        self._start_discussion = start_discussion
        self._continue_chat = continue_chat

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

    def propose_edit(self, chat_id: str, kind: EditKind, job_yaml: str, *, job_id: str) -> str:
        preview = self._service.preview_edit(kind, job_yaml, job_id=job_id)
        if isinstance(preview, Err):
            return f"没法{EDIT_VERBS[kind]}：{preview.message}。改好 job_yaml 再提议一次。"
        edit = preview.value.edit
        code = self._new_confirm_code()
        follow_up = self._run_after(edit, preview.value.job)
        proposal = self._pending.propose(chat_id, edit, confirm_code=code, follow_up=follow_up)
        logger.info(
            "bot.job_change_proposed chat_id=%s kind=%s job_id=%s proposal_id=%s",
            chat_id,
            edit.kind.value,
            edit.job_id,
            proposal.proposal_id,
        )
        name = preview.value.job.name
        card = edit_confirm_card(
            preview.value,
            proposal_id=proposal.proposal_id,
            confirm_code=code,
            notice=_notice_of(follow_up),
        )
        if self._channel.send(chat_id, card):
            return (
                f"已给用户发了{edit.verb}「{name}」的确认卡片，上面有完整配置。"
                "用户点按钮或回复卡片上的确认码后才会写入，现在还没有生效，不要说已经完成。"
            )
        self._pending.discard(chat_id)
        return (
            f"确认卡片没发出去，{edit.verb}「{name}」没有提议，也没有写入。"
            "请告诉用户卡片发送失败，稍后再说一遍；不要让用户回复确认。"
        )

    def propose_command(self, chat_id: str, request: CommandRequest) -> str:
        code = self._new_confirm_code()
        proposal = self._pending.propose(chat_id, request, confirm_code=code)
        logger.info(
            "bot.command_proposed chat_id=%s proposal_id=%s cwd=%s",
            chat_id,
            proposal.proposal_id,
            request.cwd,
        )
        card = command_confirm_card(request, proposal_id=proposal.proposal_id, confirm_code=code)
        if self._channel.send(chat_id, card):
            return (
                "已把完整命令和目录用确认卡片发给用户。用户确认后系统才会执行，结果用卡片发给用户；"
                "之后用 get_command_results 看输出。现在还没有执行，不要说已经执行。"
            )
        self._pending.discard(chat_id)
        return "确认卡片没发出去，命令没有提议，也没有执行。请告诉用户卡片发送失败，稍后再说一遍。"

    def propose_script(self, chat_id: str, job_id: str, file_name: str, *, content: str) -> str:
        previous = self._scripts.read(job_id, file_name)
        if isinstance(previous, Err):
            return f"没法写脚本：{previous.message}"
        planned = plan_script_write(job_id, file_name, content, previous=previous.value)
        if isinstance(planned, Err):
            return f"没法写脚本：{planned.message}。改好再提议一次。"
        write = planned.value
        path = self._scripts.path(job_id, file_name)
        code = self._new_confirm_code()
        found = self._service.job(job_id)
        follow_up = self._run_after(write, found.value) if isinstance(found, Ok) else None
        proposal = self._pending.propose(chat_id, write, confirm_code=code, follow_up=follow_up)
        logger.info(
            "bot.script_proposed chat_id=%s job_id=%s file=%s proposal_id=%s",
            chat_id,
            job_id,
            file_name,
            proposal.proposal_id,
        )
        card = script_confirm_card(
            write,
            path=path,
            proposal_id=proposal.proposal_id,
            confirm_code=code,
            notice=_notice_of(follow_up),
        )
        if self._channel.send(chat_id, card):
            return (
                f"已把{write.verb}的确认卡片发给用户。确认后脚本会写到 {path}，现在还没有写入。"
                f"要定时跑它，再用 propose_job_change 新增任务（id 用 {job_id}，"
                f'command 写解释器加这个完整路径，比如 ["/bin/zsh", "{path}"]，'
                "cwd 写脚本要在哪个目录跑）；新增后系统会自动试跑一次。"
            )
        self._pending.discard(chat_id)
        return f"确认卡片没发出去，{write.verb}没有提议，也没有写入。请告诉用户卡片发送失败。"

    def script_text(self, job_id: str) -> str:
        names = self._scripts.names(job_id)
        if not names:
            return f"{job_id} 还没有脚本（脚本放在 {self._scripts.directory(job_id)}）"
        shown = [self._script_block(job_id, name) for name in names[:MAX_SHOWN_SCRIPTS]]
        return redact("\n\n".join(shown))

    def _script_block(self, job_id: str, file_name: str) -> str:
        found = self._scripts.read(job_id, file_name)
        if isinstance(found, Err):
            return f"{self._scripts.path(job_id, file_name)}\n（读不了：{found.message}）"
        content = found.value or ""
        return f"{self._scripts.path(job_id, file_name)}\n{content}"

    def command_results(self) -> str:
        return self._command_log.text(limit=COMMAND_RESULTS_SHOWN)

    def awaits_answer(self, sender_id: str, chat_id: str) -> bool:
        return sender_id == self._owner_open_id and self._pending.current(chat_id) is not None

    def is_answer(self, chat_id: str, text: str) -> bool:
        proposal = self._pending.current(chat_id)
        return proposal is not None and _reply_to(proposal, text) is not Reply.OTHER

    def discard(self, chat_id: str) -> None:
        self._pending.discard(chat_id)

    def answer(self, chat_id: str, text: str) -> None:
        waiting = self._pending.current(chat_id)
        if (
            waiting is not None
            and waiting.confirm_code is not None
            and _reply_to(waiting, text) is Reply.NEEDS_CODE
        ):
            hint = NEEDS_CODE_REASON.format(
                verb=waiting.change.verb, detail=_detail(waiting.change)
            )
            self._channel.send(chat_id, closed_card(title=NEEDS_CODE_TITLE, reason=hint))
            return
        proposal = self._pending.take(chat_id)
        reply = _reply_to(proposal, text) if proposal is not None else Reply.OTHER
        if proposal is None or reply in (Reply.OTHER, Reply.NEEDS_CODE):
            self._channel.send(chat_id, closed_card(title=EXPIRED_TITLE, reason=EXPIRED_REASON))
        elif reply is Reply.CONFIRM:
            card, follow_up = self._apply(proposal, source="text")
            self._channel.send(chat_id, card)
            follow_up()
        else:
            self._channel.send(chat_id, self._cancelled(proposal.change))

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
        elif operation == DISCUSS_OPERATION and job_id:
            self._discuss(action, job_id)
        else:
            logger.warning("bot.card_action_invalid event_id=%s", action.event_id)

    def _discuss(self, action: CardAction, job_id: str) -> None:
        run_id = action.value.get(RUN_ID_KEY, "")
        found = self._failed_run(job_id, run_id)
        if isinstance(found, Err):
            self._channel.send(
                action.chat_id, closed_card(title=DISCUSS_FAILED, reason=found.message)
            )
            return
        job, run = found.value
        logger.info("bot.discussion_started job_id=%s run_id=%s", job_id, run_id)
        self._channel.send(
            action.chat_id,
            closed_card(title=f"{DISCUSS_STARTED}{job.name}", reason=DISCUSS_REASON),
        )
        self._start_discussion(
            action.chat_id, discussion_message(job, run, timezone=self._service.timezone())
        )

    def run_detail(self, job_id: str, run_id: str) -> str:
        found = self._failed_run(job_id, run_id)
        if isinstance(found, Err):
            return f"{found.message}。{LIST_HINT}"
        job, run = found.value
        return run_detail_text(
            job, run, diagnosis=self._diagnoses(run_id), timezone=self._service.timezone()
        )

    def _failed_run(self, job_id: str, run_id: str) -> Result[tuple[JobSpec, RunRecord]]:
        found = self._service.job(job_id)
        if isinstance(found, Err):
            return found
        run = self._service.run_record(job_id, run_id)
        if isinstance(run, Err):
            return run
        return Ok((found.value, run.value))

    def _decide(self, action: CardAction, decision: Decision) -> None:
        proposal_id = action.value.get(PROPOSAL_ID_KEY, "")
        proposal = self._pending.take(action.chat_id, proposal_id=proposal_id)
        if proposal is None:
            self._replace(action, closed_card(title=EXPIRED_TITLE, reason=EXPIRED_REASON))
        elif decision is Decision.CONFIRM:
            card, follow_up = self._apply(proposal, source="button")
            self._replace(action, card)
            follow_up()
        else:
            self._replace(action, self._cancelled(proposal.change))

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

    def _apply(self, proposal: Proposal, *, source: str) -> tuple[Card, Callable[[], None]]:
        change, chat_id = proposal.change, proposal.chat_id
        run_again = self._follow_up_run(proposal)
        if isinstance(change, CommandRequest):
            return self._start_command(change, source=source, chat_id=chat_id)
        if isinstance(change, ScriptWrite):
            card, written = self._write_script(change, source=source)
            return card, run_again if written else _nothing
        applied = (
            self._service.apply_edit(change)
            if isinstance(change, JobEdit)
            else self._service.apply_change(change)
        )
        self._log_applied(change, source=source, code=_code_of(applied))
        if isinstance(applied, Err):
            return change_failed_card(change, message=applied.message), _nothing
        return change_result_card(applied.value), run_again

    def _write_script(self, write: ScriptWrite, *, source: str) -> tuple[Card, bool]:
        written = self._scripts.write(write)
        logger.info(
            "bot.script_written source=%s job_id=%s file=%s code=%s",
            source,
            write.job_id,
            write.file_name,
            _code_of(written),
        )
        if isinstance(written, Err):
            return script_failed_card(write, message=written.message), False
        return script_written_card(write, path=written.value), True

    def _run_after(self, change: Proposed, job: JobSpec) -> FollowUp | None:
        if not job.enabled:
            return None
        if isinstance(change, JobEdit) and change.kind is EditKind.ADD:
            return TRIAL_RUN if self._runs_own_script(job, file_name=None) else None
        if isinstance(change, JobEdit):
            return RERUN if self._service.last_run_failed(job.id) else None
        if isinstance(change, ScriptWrite) and change.previous is not None:
            uses = self._runs_own_script(job, file_name=change.file_name)
            return RERUN if uses and self._service.last_run_failed(job.id) else None
        return None

    def _runs_own_script(self, job: JobSpec, *, file_name: str | None) -> bool:
        if not uses_script(job, self._scripts.directory(job.id)):
            return False
        name = Path((job.command or ("", ""))[1]).name
        script = self._scripts.read(job.id, name)
        found = isinstance(script, Ok) and script.value is not None
        return found and file_name in (None, name)

    def _follow_up_run(self, proposal: Proposal) -> Callable[[], None]:
        follow_up, change = proposal.follow_up, proposal.change
        if follow_up is None or isinstance(change, CommandRequest):
            return _nothing
        job_id, chat_id = change.job_id, proposal.chat_id

        def run_again() -> None:
            started = self._service.run_now(job_id)
            logger.info(
                "bot.follow_up_run job_id=%s kind=%s code=%s",
                job_id,
                follow_up.kind,
                _code_of(started),
            )
            reason = (
                f"{follow_up.started}（{started.value}）"
                if isinstance(started, Ok)
                else f"没能运行：{started.message}"
            )
            self._channel.send(chat_id, closed_card(title=follow_up.title, reason=reason))

        return run_again

    def _start_command(
        self, request: CommandRequest, *, source: str, chat_id: str
    ) -> tuple[Card, Callable[[], None]]:
        logger.info("bot.command_started source=%s cwd=%s", source, request.cwd)

        def finish() -> None:
            try:
                outcome = self._run_command(request)
            except Exception as error:
                logger.exception("bot.command_crashed cwd=%s", request.cwd)
                outcome = CommandOutcome(None, f"larkBot 执行命令时出错：{type(error).__name__}")
            self._command_log.record(request, outcome)
            logger.info("bot.command_finished cwd=%s exit_code=%s", request.cwd, outcome.exit_code)
            self._channel.send(chat_id, command_result_card(request, outcome=outcome))
            self._continue_chat(chat_id, _command_finished_note(outcome))

        return command_started_card(request), lambda: self._spawn(finish)

    def _cancelled(self, change: Proposed) -> Card:
        if isinstance(change, CommandRequest):
            return closed_card(title=f"已取消{COMMAND_VERB}", reason=CANCELLED_REASON)
        if isinstance(change, ScriptWrite):
            title = f"已取消{change.verb}：{change.file_name}"
            return closed_card(title=title, reason=CANCELLED_REASON)
        found = self._service.job(change.job_id)
        name = found.value.name if isinstance(found, Ok) else change.job_id
        return closed_card(title=f"已取消{change.verb}：{name}", reason=CANCELLED_REASON)

    def _replace(self, action: CardAction, card: Card) -> None:
        if action.token and self._channel.update(action.token, card):
            return
        self._channel.send(action.chat_id, card)

    def _log_applied(self, change: JobChange | JobEdit, *, source: str, code: str) -> None:
        logger.info(
            "bot.job_change_applied source=%s kind=%s job_id=%s code=%s",
            source,
            change.kind.value,
            change.job_id,
            code,
        )


def _nothing() -> None:
    return None


def _notice_of(follow_up: FollowUp | None) -> str:
    return follow_up.notice if follow_up is not None else ""


def _detail(change: Proposed) -> str:
    if isinstance(change, ScriptWrite):
        return f"（`{change.job_id}/{change.file_name}`）"
    return f"（`{change.job_id}`）" if isinstance(change, JobEdit) else ""


def _reply_to(proposal: Proposal, text: str) -> Reply:
    if proposal.confirm_code is None:
        change = proposal.change
        deleting = isinstance(change, JobChange) and change.kind is ChangeKind.DELETE
        answer = parse_confirmation(text, strict=deleting)
        return {Answer.CONFIRM: Reply.CONFIRM, Answer.CANCEL: Reply.CANCEL}.get(answer, Reply.OTHER)
    compact = "".join(unicodedata.normalize("NFKC", text).split()).strip(TRIMMED + QUOTES)
    typed = compact.removeprefix(CONFIRM_PREFIX).upper()
    if compact.startswith(CONFIRM_PREFIX) and typed == proposal.confirm_code:
        return Reply.CONFIRM
    answer = parse_confirmation(text)
    if answer is Answer.CANCEL:
        return Reply.CANCEL
    typing_code = compact.startswith(CONFIRM_PREFIX) and TYPED_CODE.fullmatch(typed) is not None
    if answer is Answer.CONFIRM or typing_code:
        return Reply.NEEDS_CODE
    return Reply.OTHER


def _code_of(result: object) -> str:
    return result.code if isinstance(result, Err) else "ok"


class _Installed:
    control: JobControl | None = None


def install(control: JobControl | None) -> None:
    _Installed.control = control


def installed() -> JobControl | None:
    return _Installed.control


def _command_finished_note(outcome: CommandOutcome) -> str:
    ending = COMMAND_NO_EXIT_CODE if outcome.exit_code is None else f"退出码 {outcome.exit_code}"
    return COMMAND_FINISHED_NOTE.format(ending=ending)
