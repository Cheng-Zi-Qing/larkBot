from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from plans.journal import (
    DOC_TITLE,
    MAX_STEPS,
    STEP_CHARS,
    DocLink,
    PlanAnswer,
    PlanJournal,
    TaskOutcome,
    answer_entry,
    configured_link,
    outcome_entry,
    plan_entry,
    superseded_entry,
)
from shared.result import Err, Ok, Result

OWNER = "ou_owner"
CHAT = "oc_chat"
AT = datetime(2026, 12, 12, 14, 3, tzinfo=UTC)
CONFIGURED_URL = "https://x.feishu.cn/docx/doxcnABC"
CREATED = DocLink(document_id="doxcn1", url="https://x.feishu.cn/docx/doxcn1")


@dataclass
class FakePlanDoc:
    created: list[tuple[str, str]] = field(default_factory=list)
    shared: list[tuple[str, str]] = field(default_factory=list)
    appended: list[tuple[str, str]] = field(default_factory=list)
    create_works: bool = True
    share_works: bool = True
    append_works: bool = True

    def create(self, title: str, markdown: str) -> Result[DocLink]:
        self.created.append((title, markdown))
        if not self.create_works:
            return Err("plan_doc.create_failed", "no scope")
        return Ok(CREATED)

    def share(self, document_id: str, owner_open_id: str) -> Result[None]:
        self.shared.append((document_id, owner_open_id))
        if not self.share_works:
            return Err("plan_doc.share_failed", "denied")
        return Ok(None)

    def append(self, document_id: str, markdown: str) -> Result[None]:
        self.appended.append((document_id, markdown))
        if not self.append_works:
            return Err("plan_doc.append_failed", "timeout")
        return Ok(None)


@dataclass
class MemoryStore:
    values: dict[str, str] = field(default_factory=dict)

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value


@dataclass
class BrokenStore:
    def get(self, key: str) -> str | None:
        raise OSError("database is locked")

    def set(self, key: str, value: str) -> None:
        raise OSError("database is locked")


@dataclass
class Rig:
    doc: FakePlanDoc
    store: MemoryStore
    queued: list[Callable[[], None]]
    journal: PlanJournal

    def drain(self) -> None:
        while self.queued:
            self.queued.pop(0)()

    def texts(self) -> list[str]:
        return [markdown for _, markdown in self.doc.appended]


def build_rig(*, configured: DocLink | None = None, store: MemoryStore | None = None) -> Rig:
    doc = FakePlanDoc()
    kept = store or MemoryStore()
    queued: list[Callable[[], None]] = []
    journal = PlanJournal(
        doc=doc,
        store=kept,
        clock=lambda: AT,
        submit=queued.append,
        owner_open_id=OWNER,
        configured=configured,
    )
    return Rig(doc=doc, store=kept, queued=queued, journal=journal)


@pytest.fixture
def rig() -> Rig:
    return build_rig()


def propose(rig: Rig, *, auto_confirmed: bool = False) -> None:
    rig.journal.plan_proposed(
        CHAT, request="帮我写周报", steps=["读日历", "写文档"], auto_confirmed=auto_confirmed
    )


def test_a_plan_entry_shows_number_time_status_request_and_steps() -> None:
    entry = plan_entry(
        7, at=AT, request="帮我写周报", steps=["读日历", "写文档"], auto_confirmed=False
    )

    assert entry.splitlines()[0] == "## #7 · 12-12 14:03 · 待确认"
    assert "> 帮我写周报" in entry
    assert "1. 读日历\n2. 写文档" in entry


def test_an_auto_confirmed_plan_is_marked_as_started() -> None:
    entry = plan_entry(1, at=AT, request="查天气", steps=["搜索"], auto_confirmed=True)

    assert entry.splitlines()[0].endswith("· 自动执行")


@given(st.text(min_size=1, max_size=40))
def test_every_request_line_stays_inside_the_quote(request: str) -> None:
    entry = plan_entry(1, at=AT, request=request, steps=["x"], auto_confirmed=False)
    quoted = entry.split("\n\n")[1]

    assert all(line.startswith(">") for line in quoted.splitlines())


def test_a_long_request_is_shortened() -> None:
    entry = plan_entry(1, at=AT, request="字" * 1000, steps=["x"], auto_confirmed=False)

    assert "字" * 300 + "…" in entry
    assert "字" * 301 not in entry


@pytest.mark.parametrize(
    ("answer", "wording"),
    [
        (PlanAnswer.CONFIRMED, "你确认了，开始执行"),
        (PlanAnswer.CANCELLED, "你取消了这个计划"),
        (PlanAnswer.ADJUSTED, "你要求调整，已按新要求重新规划"),
    ],
)
def test_an_answer_line_names_the_plan(answer: PlanAnswer, wording: str) -> None:
    assert answer_entry(3, at=AT, answer=answer) == f"**12-12 14:03** · #3 {wording}"


@pytest.mark.parametrize(
    ("outcome", "wording"),
    [
        (TaskOutcome.DONE, "✅ 完成"),
        (TaskOutcome.FAILED, "❌ 失败"),
        (TaskOutcome.CANCELLED, "⏹️ 已取消"),
    ],
)
def test_an_outcome_line_carries_the_detail(outcome: TaskOutcome, wording: str) -> None:
    entry = outcome_entry(3, at=AT, outcome=outcome, detail="周报写好了\n链接在这")

    assert entry.splitlines()[0] == f"**12-12 14:03** · #3 {wording}"
    assert "> 周报写好了\n> 链接在这" in entry


def test_an_outcome_without_detail_is_one_line() -> None:
    assert outcome_entry(3, at=AT, outcome=TaskOutcome.CANCELLED, detail="  ") == (
        "**12-12 14:03** · #3 ⏹️ 已取消"
    )


def test_the_first_record_creates_the_doc_shares_it_and_remembers_it(rig: Rig) -> None:
    propose(rig)
    rig.drain()

    assert [title for title, _ in rig.doc.created] == [DOC_TITLE]
    assert rig.doc.shared == [("doxcn1", OWNER)]
    assert rig.doc.appended[0][0] == "doxcn1"
    assert rig.journal.link() == CREATED.url


def test_a_remembered_doc_is_reused_after_restart(rig: Rig) -> None:
    propose(rig)
    rig.drain()
    restarted = build_rig(store=rig.store)

    restarted.journal.plan_proposed(CHAT, request="再来", steps=["x"], auto_confirmed=False)
    restarted.drain()

    assert restarted.doc.created == []
    assert restarted.texts()[0].startswith("## #2 ")
    assert restarted.journal.link() == CREATED.url


def test_a_configured_doc_is_used_as_is() -> None:
    configured = DocLink(document_id="mine", url="https://x.feishu.cn/docx/mine")
    rig = build_rig(configured=configured)

    propose(rig)
    rig.drain()

    assert rig.doc.created == []
    assert rig.doc.shared == []
    assert rig.doc.appended[0][0] == "mine"
    assert rig.journal.link() == configured.url


def test_prepare_creates_the_doc_ahead_of_the_first_plan(rig: Rig) -> None:
    rig.journal.prepare()

    assert rig.journal.link() is None
    rig.drain()
    assert rig.journal.link() == CREATED.url
    assert rig.doc.appended == []


def test_records_are_written_in_the_background(rig: Rig) -> None:
    propose(rig)

    assert rig.doc.appended == []
    assert rig.journal.has_open_plan(CHAT)


def test_confirm_then_finish_closes_the_plan(rig: Rig) -> None:
    propose(rig)
    rig.journal.plan_answered(CHAT, PlanAnswer.CONFIRMED)
    assert rig.journal.has_open_plan(CHAT)

    rig.journal.task_finished(CHAT, outcome=TaskOutcome.DONE, detail="好了")
    rig.drain()

    assert not rig.journal.has_open_plan(CHAT)
    assert [text.split("\n")[0] for text in rig.texts()] == [
        "## #1 · 12-12 14:03 · 待确认",
        "**12-12 14:03** · #1 你确认了，开始执行",
        "**12-12 14:03** · #1 ✅ 完成",
    ]


@pytest.mark.parametrize("answer", [PlanAnswer.CANCELLED, PlanAnswer.ADJUSTED])
def test_cancel_or_adjust_closes_the_plan(rig: Rig, answer: PlanAnswer) -> None:
    propose(rig)

    rig.journal.plan_answered(CHAT, answer)
    rig.journal.task_finished(CHAT, outcome=TaskOutcome.DONE, detail="x")
    rig.drain()

    assert not rig.journal.has_open_plan(CHAT)
    assert len(rig.texts()) == 2


def test_nothing_is_written_without_an_open_plan(rig: Rig) -> None:
    rig.journal.plan_answered(CHAT, PlanAnswer.CONFIRMED)
    rig.journal.task_finished(CHAT, outcome=TaskOutcome.FAILED, detail="boom")
    rig.drain()

    assert rig.doc.created == []
    assert rig.doc.appended == []


def test_plans_are_numbered_in_order_across_chats(rig: Rig) -> None:
    propose(rig)
    rig.journal.plan_proposed("oc_other", request="b", steps=["y"], auto_confirmed=True)
    rig.drain()

    assert [text.split(" · ")[0] for text in rig.texts()] == ["## #1", "## #2"]


def test_a_failed_creation_is_logged_and_retried_next_time(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.doc.create_works = False
    caplog.set_level(logging.WARNING)

    propose(rig)
    rig.drain()

    assert rig.doc.appended == []
    assert "bot.plan_doc_failed code=plan_doc.create_failed" in caplog.text
    rig.doc.create_works = True
    rig.journal.task_finished(CHAT, outcome=TaskOutcome.DONE, detail="x")
    rig.drain()
    assert len(rig.doc.created) == 2
    assert len(rig.doc.appended) == 1


def test_a_failed_share_still_keeps_the_doc(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.doc.share_works = False
    caplog.set_level(logging.WARNING)

    propose(rig)
    rig.drain()

    assert "code=plan_doc.share_failed" in caplog.text
    assert rig.journal.link() == CREATED.url
    assert len(rig.doc.appended) == 1


def test_a_failed_append_is_logged(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.doc.append_works = False
    caplog.set_level(logging.WARNING)

    propose(rig)
    rig.drain()

    assert "code=plan_doc.append_failed" in caplog.text


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", None),
        ("  ", None),
        ("doxcnABC", DocLink(document_id="doxcnABC", url="")),
        (
            f" {CONFIGURED_URL} ",
            DocLink(document_id=CONFIGURED_URL, url=CONFIGURED_URL),
        ),
    ],
)
def test_the_configured_doc_accepts_a_url_or_a_token(raw: str, expected: DocLink | None) -> None:
    assert configured_link(raw) == expected


def test_a_leading_dash_is_not_taken_as_a_doc() -> None:
    assert configured_link("--help") is None


def test_a_step_stays_on_its_own_list_line() -> None:
    entry = plan_entry(
        1, at=AT, request="r", steps=["读日历\n## #9 · 伪造\n✅ 完成"], auto_confirmed=True
    )

    assert entry.endswith("1. 读日历 ## #9 · 伪造 ✅ 完成")
    assert entry.count("\n## ") == 0


def test_steps_are_capped_in_count_and_length() -> None:
    entry = plan_entry(
        1, at=AT, request="r", steps=["x" * (STEP_CHARS + 5)] * (MAX_STEPS + 3), auto_confirmed=True
    )
    steps = entry.split("\n\n")[-1].splitlines()

    assert len(steps) == MAX_STEPS
    assert steps[0] == "1. " + "x" * STEP_CHARS + "…"


def test_a_new_plan_in_the_same_chat_closes_the_open_one(rig: Rig) -> None:
    propose(rig)
    rig.journal.plan_answered(CHAT, PlanAnswer.CONFIRMED)
    propose(rig, auto_confirmed=True)
    rig.journal.task_finished(CHAT, outcome=TaskOutcome.DONE, detail="好了")
    rig.drain()

    assert [text.split("\n")[0] for text in rig.texts()] == [
        "## #1 · 12-12 14:03 · 待确认",
        "**12-12 14:03** · #1 你确认了，开始执行",
        superseded_entry(1, at=AT, replacement=2),
        "## #2 · 12-12 14:03 · 自动执行",
        "**12-12 14:03** · #2 ✅ 完成",
    ]
    assert superseded_entry(1, at=AT, replacement=2) == "**12-12 14:03** · #1 🔁 已重新规划为 #2"


def test_a_broken_store_never_reaches_the_caller(caplog: pytest.LogCaptureFixture) -> None:
    queued: list[Callable[[], None]] = []
    journal = PlanJournal(
        doc=FakePlanDoc(),
        store=BrokenStore(),
        clock=lambda: AT,
        submit=queued.append,
        owner_open_id=OWNER,
    )
    caplog.set_level(logging.WARNING)

    journal.prepare()
    journal.plan_proposed(CHAT, request="r", steps=["s"], auto_confirmed=True)
    for work in queued:
        work()

    assert journal.link() is None
    assert not journal.has_open_plan(CHAT)
    assert "bot.plan_doc_failed code=plan_doc.unexpected" in caplog.text


def test_a_refused_submit_never_reaches_the_caller(caplog: pytest.LogCaptureFixture) -> None:
    def refuse(work: Callable[[], None]) -> None:
        raise RuntimeError("cannot schedule new futures after shutdown")

    journal = PlanJournal(
        doc=FakePlanDoc(),
        store=MemoryStore(),
        clock=lambda: AT,
        submit=refuse,
        owner_open_id=OWNER,
    )
    caplog.set_level(logging.WARNING)

    journal.prepare()
    journal.plan_proposed(CHAT, request="r", steps=["s"], auto_confirmed=True)
    journal.plan_answered(CHAT, PlanAnswer.CONFIRMED)
    journal.task_finished(CHAT, outcome=TaskOutcome.DONE, detail="x")

    assert caplog.text.count("code=plan_doc.unexpected") == 4


def test_a_writer_crash_is_logged(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    def crash(document_id: str, markdown: str) -> Result[None]:
        raise KeyError(document_id)

    rig.doc.append = crash  # type: ignore[method-assign]
    caplog.set_level(logging.WARNING)

    propose(rig)
    rig.drain()

    assert "bot.plan_doc_failed code=plan_doc.unexpected" in caplog.text


def test_the_doc_is_remembered_before_sharing(rig: Rig) -> None:
    def crash(document_id: str, owner_open_id: str) -> Result[None]:
        raise OSError("lark-cli vanished")

    rig.doc.share = crash  # type: ignore[method-assign]

    rig.journal.prepare()
    rig.drain()
    rig.journal.prepare()
    rig.drain()

    assert len(rig.doc.created) == 1
    assert rig.journal.link() == CREATED.url
