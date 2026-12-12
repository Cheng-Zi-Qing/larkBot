from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from shared.result import Err, Ok, Result

DOC_TITLE = "larkBot 执行计划"
DOC_INTRO = "bot 提出的每个执行计划、你的确认或取消、最后的结果，都按时间追加在这里。"
DOCUMENT_ID_KEY = "plan_doc.document_id"
DOCUMENT_URL_KEY = "plan_doc.url"
SEQUENCE_KEY = "plan_doc.sequence"
TIME_FORMAT = "%m-%d %H:%M"
REQUEST_CHARS = 300
DETAIL_CHARS = 500
STEP_CHARS = 200
MAX_STEPS = 30
ELLIPSIS = "…"
URL_PREFIXES = ("http://", "https://")
FAILED_EVENT = "bot.plan_doc_failed"
UNEXPECTED_CODE = "plan_doc.unexpected"
OPTION_PREFIX = "-"

logger = logging.getLogger(__name__)

type Submit = Callable[[Callable[[], None]], object]


@dataclass(frozen=True)
class DocLink:
    document_id: str
    url: str


class PlanDoc(Protocol):
    def create(self, title: str, markdown: str) -> Result[DocLink]: ...

    def share(self, document_id: str, owner_open_id: str) -> Result[None]: ...

    def append(self, document_id: str, markdown: str) -> Result[None]: ...


class KeyValueStore(Protocol):
    def get(self, key: str) -> str | None: ...

    def set(self, key: str, value: str) -> None: ...


class PlanAnswer(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    ADJUSTED = "adjusted"


class TaskOutcome(StrEnum):
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


ANSWER_WORDING = {
    PlanAnswer.CONFIRMED: "你确认了，开始执行",
    PlanAnswer.CANCELLED: "你取消了这个计划",
    PlanAnswer.ADJUSTED: "你要求调整，已按新要求重新规划",
}
OUTCOME_WORDING = {
    TaskOutcome.DONE: "✅ 完成",
    TaskOutcome.FAILED: "❌ 失败",
    TaskOutcome.CANCELLED: "⏹️ 已取消",
}


def plan_entry(
    number: int, *, at: datetime, request: str, steps: Sequence[str], auto_confirmed: bool
) -> str:
    status = "自动执行" if auto_confirmed else "待确认"
    numbered = "\n".join(
        f"{index}. {_one_line(step)}" for index, step in enumerate(steps[:MAX_STEPS], 1)
    )
    return (
        f"## #{number} · {at.strftime(TIME_FORMAT)} · {status}\n\n"
        f"{_quote(_shorten(request, REQUEST_CHARS))}\n\n{numbered}"
    )


def answer_entry(number: int, *, at: datetime, answer: PlanAnswer) -> str:
    return f"{_stamp(number, at)} {ANSWER_WORDING[answer]}"


def outcome_entry(number: int, *, at: datetime, outcome: TaskOutcome, detail: str) -> str:
    line = f"{_stamp(number, at)} {OUTCOME_WORDING[outcome]}"
    if not detail.strip():
        return line
    return f"{line}\n\n{_quote(_shorten(detail.strip(), DETAIL_CHARS))}"


def superseded_entry(number: int, *, at: datetime, replacement: int) -> str:
    return f"{_stamp(number, at)} 🔁 已重新规划为 #{replacement}"


def configured_link(raw: str) -> DocLink | None:
    value = raw.strip()
    if not value or value.startswith(OPTION_PREFIX):
        return None
    return DocLink(document_id=value, url=value if value.startswith(URL_PREFIXES) else "")


def _stamp(number: int, at: datetime) -> str:
    return f"**{at.strftime(TIME_FORMAT)}** · #{number}"


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + ELLIPSIS


def _one_line(text: str) -> str:
    return _shorten(" ".join(text.split()), STEP_CHARS)


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" for line in text.splitlines() or [""])


class PlanJournal:
    def __init__(
        self,
        *,
        doc: PlanDoc,
        store: KeyValueStore,
        clock: Callable[[], datetime],
        submit: Submit,
        owner_open_id: str,
        configured: DocLink | None = None,
    ) -> None:
        self._doc = doc
        self._store = store
        self._clock = clock
        self._submit = submit
        self._owner_open_id = owner_open_id
        self._configured = configured
        self._lock = threading.Lock()
        self._open_plans: dict[str, int] = {}

    def prepare(self) -> None:
        self._guarded(lambda: self._submit(self._prepare_document))

    def link(self) -> str | None:
        if self._configured is not None:
            return self._configured.url or None
        try:
            return self._store.get(DOCUMENT_URL_KEY) or None
        except Exception:
            logger.exception("%s code=%s", FAILED_EVENT, UNEXPECTED_CODE)
            return None

    def has_open_plan(self, chat_id: str) -> bool:
        with self._lock:
            return chat_id in self._open_plans

    def plan_proposed(
        self, chat_id: str, *, request: str, steps: Sequence[str], auto_confirmed: bool
    ) -> None:
        def record() -> None:
            with self._lock:
                number = int(self._store.get(SEQUENCE_KEY) or 0) + 1
                self._store.set(SEQUENCE_KEY, str(number))
                previous = self._open_plans.get(chat_id)
                self._open_plans[chat_id] = number
                at = self._clock()
                if previous is not None:
                    self._write(superseded_entry(previous, at=at, replacement=number))
                self._write(
                    plan_entry(
                        number, at=at, request=request, steps=steps, auto_confirmed=auto_confirmed
                    )
                )

        self._guarded(record)

    def plan_answered(self, chat_id: str, answer: PlanAnswer) -> None:
        def record() -> None:
            with self._lock:
                number = (
                    self._open_plans.get(chat_id)
                    if answer is PlanAnswer.CONFIRMED
                    else self._open_plans.pop(chat_id, None)
                )
                if number is not None:
                    self._write(answer_entry(number, at=self._clock(), answer=answer))

        self._guarded(record)

    def task_finished(self, chat_id: str, *, outcome: TaskOutcome, detail: str) -> None:
        def record() -> None:
            with self._lock:
                number = self._open_plans.pop(chat_id, None)
                if number is not None:
                    self._write(
                        outcome_entry(number, at=self._clock(), outcome=outcome, detail=detail)
                    )

        self._guarded(record)

    def _write(self, entry: str) -> None:
        self._submit(lambda: self._guarded(lambda: self._append(entry)))

    def _append(self, entry: str) -> None:
        document = self._ensure_document()
        if document is None:
            return
        _log_failure(self._doc.append(document.document_id, entry))

    def _prepare_document(self) -> None:
        self._guarded(self._ensure_document)

    def _ensure_document(self) -> DocLink | None:
        if self._configured is not None:
            return self._configured
        document_id = self._store.get(DOCUMENT_ID_KEY)
        if document_id:
            return DocLink(document_id=document_id, url=self._store.get(DOCUMENT_URL_KEY) or "")
        created = self._doc.create(DOC_TITLE, f"# {DOC_TITLE}\n\n{DOC_INTRO}")
        if isinstance(created, Err):
            _log_failure(created)
            return None
        self._store.set(DOCUMENT_ID_KEY, created.value.document_id)
        self._store.set(DOCUMENT_URL_KEY, created.value.url)
        _log_failure(self._doc.share(created.value.document_id, self._owner_open_id))
        return created.value

    @staticmethod
    def _guarded(work: Callable[[], object]) -> None:
        try:
            work()
        except Exception:
            logger.exception("%s code=%s", FAILED_EVENT, UNEXPECTED_CODE)


def _log_failure(result: Result[object]) -> None:
    match result:
        case Err(code=code, message=message):
            logger.warning("%s code=%s message=%s", FAILED_EVENT, code, message)
        case Ok():
            pass


class _Installed:
    journal: PlanJournal | None = None


def install(journal: PlanJournal | None) -> None:
    _Installed.journal = journal


def installed() -> PlanJournal | None:
    return _Installed.journal
