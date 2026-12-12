from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

import config
import tools
from docs_access import history
from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.history import (
    draw_diagram,
    list_history,
    revert_document,
    undo_document_edit,
)
from docs_access.journal import WriteJournal
from docs_access.tools import DocToolError, RevisionBook
from docs_access.undo import WriteRecord

DOC = "https://x.feishu.cn/docx/doxcnABC"
WHITEBOARD = "wbT"


class ScriptedCli:
    def __init__(self, *replies: dict[str, Any]) -> None:
        self.calls: list[list[str]] = []
        self._replies = list(replies)

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, json.dumps(self._replies.pop(0)), "")

    def command(self, call: int) -> str:
        return self.calls[call][2]

    def flag(self, call: int, name: str) -> str | None:
        argv = self.calls[call]
        return argv[argv.index(name) + 1] if name in argv else None


def ok(data: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": data}


def at_revision(revision: int, content: str = "<h1>一</h1>", **extra: Any) -> dict[str, Any]:
    document = {"document_id": "doxcnABC", "revision_id": revision, "content": content, **extra}
    return ok({"document": document})


def journal_with(
    tmp_path: Path, *records: WriteRecord, extra_lines: Sequence[str] = ()
) -> WriteJournal:
    lines = [json.dumps({"success": True, "doc_write": record.as_json()}) for record in records]
    (tmp_path / "doc_audit.2026-12-12.jsonl").write_text(
        "\n".join([*extra_lines, *lines]) + "\n", encoding="utf-8"
    )
    return WriteJournal(log_dir=lambda: tmp_path)


def edit(write_id: str, before: int, after: int, *, undoes: str = "") -> WriteRecord:
    return WriteRecord(
        write_id=write_id,
        doc="doxcnABC",
        document_id="doxcnABC",
        before_revision=before,
        after_revision=after,
        undoes=undoes,
    )


def no_sleep(seconds: float) -> None:
    return None


def test_undo_reverts_to_the_history_version_before_the_bot_write(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    history_page = ok(
        {
            "entries": [{"revision_id": 5, "history_version_id": "11", "edit_time": "t"}],
            "has_more": False,
        }
    )
    cli = ScriptedCli(
        at_revision(6),
        history_page,
        at_revision(6),
        ok({"status": "done", "task_id": "k"}),
        at_revision(7),
    )

    output = json.loads(
        undo_document_edit(
            {},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
            journal=journal,
            sleep=no_sleep,
            new_write_id=lambda: "u1",
        )
    )["data"]

    assert cli.command(3) == "+history-revert"
    assert cli.flag(3, "--history-version-id") == "11"
    assert output["method"] == "history_revert"
    assert output["write"] == edit("u1", 6, 7, undoes="w1").as_json()


def test_undo_refuses_when_someone_changed_the_doc_after_the_bot(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    cli = ScriptedCli(at_revision(9))

    with pytest.raises(DocToolError, match="又被改过"):
        undo_document_edit({}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal)

    assert len(cli.calls) == 1


def test_undo_without_a_snapshot_overwrites_with_the_old_revision(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    old = at_revision(5, "<p>旧</p>", reference_map={"image": {"r1": {"token": "t"}}})
    cli = ScriptedCli(
        at_revision(6),
        ok({"entries": [], "has_more": False}),
        old,
        ok({"document": {"revision_id": 7}, "result": "success"}),
        at_revision(7),
    )

    output = json.loads(
        undo_document_edit({}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal)
    )["data"]

    assert cli.flag(2, "--revision-id") == "5"
    assert cli.flag(3, "--command") == "overwrite"
    assert cli.flag(3, "--content") == "<p>旧</p>"
    assert cli.flag(3, "--revision-id") == "6"
    assert json.loads(str(cli.flag(3, "--reference-map"))) == {"image": {"r1": {"token": "t"}}}
    assert output["method"] == "overwrite"


@pytest.mark.parametrize(
    ("old", "problem"),
    [
        (at_revision(4, "<p>旧</p>"), "读不到版本 5"),
        (at_revision(5, "<fragment><p/></fragment>"), "片段"),
    ],
)
def test_undo_never_overwrites_with_a_wrong_or_partial_version(
    tmp_path: Path, old: dict[str, Any], problem: str
) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    cli = ScriptedCli(at_revision(6), ok({"entries": [], "has_more": False}), old)

    with pytest.raises(DocToolError, match=problem):
        undo_document_edit({}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal)

    assert len(cli.calls) == 3


def test_history_is_searched_page_by_page(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    cli = ScriptedCli(
        at_revision(6),
        ok(
            {
                "entries": [{"revision_id": 9, "history_version_id": "1"}],
                "has_more": True,
                "page_token": "p2",
            }
        ),
        ok({"entries": [{"revision_id": 5, "history_version_id": "2"}], "has_more": False}),
        at_revision(6),
        ok({"status": "running", "task_id": "k"}),
        ok({"status": "running"}),
        ok({"status": "done"}),
        at_revision(8),
    )
    sleeps: list[float] = []

    undo_document_edit(
        {}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal, sleep=sleeps.append
    )

    assert cli.flag(2, "--page-token") == "p2"
    assert cli.flag(5, "--task-id") == "k"
    assert sleeps == [3.0, 3.0]


@pytest.mark.parametrize("final", ["failed", "partial_failed", "running"])
def test_a_revert_that_does_not_finish_is_a_failure(tmp_path: Path, final: str) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    polls = [ok({"status": final})] * 10
    cli = ScriptedCli(
        at_revision(6),
        ok({"entries": [{"revision_id": 5, "history_version_id": "2"}]}),
        at_revision(6),
        ok({"status": "running", "task_id": "k"}),
        *polls,
    )

    with pytest.raises(DocToolError, match="回滚没有完成"):
        undo_document_edit(
            {}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal, sleep=no_sleep
        )


def test_undo_with_nothing_recorded_explains_itself(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, extra_lines=["not json", json.dumps({"success": False})])

    with pytest.raises(DocToolError, match="没有找到"):
        undo_document_edit(
            {"doc": DOC},
            docs=LarkDocs(run=ScriptedCli(at_revision(6))),
            book=RevisionBook(),
            journal=journal,
        )


def test_the_journal_reads_newest_files_and_lines_first(tmp_path: Path) -> None:
    older = json.dumps({"success": True, "doc_write": edit("w1", 1, 2).as_json()})
    newer = json.dumps({"success": True, "doc_write": edit("w2", 2, 3).as_json()})
    failed = json.dumps({"success": False, "doc_write": edit("wx", 3, 4).as_json()})
    (tmp_path / "doc_audit.2026-12-11.jsonl").write_text(older + "\n", encoding="utf-8")
    (tmp_path / "doc_audit.2026-12-12.jsonl").write_text(
        newer + "\n" + failed + "\n[]\n", encoding="utf-8"
    )

    ids = [record.write_id for record in WriteJournal(log_dir=lambda: tmp_path).newest_first()]

    assert ids == ["w2", "w1"]


def test_revert_records_the_write_around_it() -> None:
    cli = ScriptedCli(at_revision(6), ok({"status": "done"}), at_revision(7))

    output = json.loads(
        revert_document(
            {"doc": DOC, "history_version_id": "11"},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
            new_write_id=lambda: "r1",
        )
    )["data"]

    assert output["write"] == edit("r1", 6, 7).as_json()


@pytest.mark.parametrize("tool_input", [{"doc": DOC}, {"history_version_id": "1"}])
def test_revert_needs_a_doc_and_a_version(tool_input: dict[str, str]) -> None:
    with pytest.raises(DocToolError, match="缺少"):
        revert_document(tool_input, docs=LarkDocs(run=ScriptedCli()), book=RevisionBook())


def test_history_lists_one_page() -> None:
    cli = ScriptedCli(ok({"entries": [], "has_more": False}))

    output = list_history({"doc": DOC, "page_token": "p3"}, docs=LarkDocs(run=cli))

    assert json.loads(output) == {"data": {"entries": [], "has_more": False}}
    assert cli.flag(0, "--page-token") == "p3"
    assert cli.flag(0, "--page-size") == "20"


def test_a_diagram_is_inserted_as_an_escaped_whiteboard_after_a_block() -> None:
    book = RevisionBook()
    book.remember(DOC, {"revision_id": 5})
    cli = ScriptedCli(
        ok(
            {
                "document": {"revision_id": 6, "new_blocks": [{"block_id": "wb1"}]},
                "result": "success",
            }
        ),
        at_revision(6, "<whiteboard/>"),
    )

    draw_diagram(
        {"doc": DOC, "mermaid": "graph TD; A-->B & C", "after_block_id": "blk1"},
        docs=LarkDocs(run=cli),
        book=book,
    )

    assert cli.flag(0, "--command") == "block_insert_after"
    assert cli.flag(0, "--block-id") == "blk1"
    assert cli.flag(0, "--content") == (
        '<whiteboard type="mermaid">graph TD; A--&gt;B &amp; C</whiteboard>'
    )


def test_a_diagram_without_a_block_is_appended() -> None:
    book = RevisionBook()
    book.remember(DOC, {"revision_id": 5})
    cli = ScriptedCli(
        ok({"document": {"revision_id": 6}, "result": "success", "updated_blocks_count": 1})
    )

    draw_diagram({"doc": DOC, "mermaid": "graph TD; A-->B"}, docs=LarkDocs(run=cli), book=book)

    assert cli.flag(0, "--command") == "append"


def test_an_existing_whiteboard_is_overwritten_by_token() -> None:
    cli = ScriptedCli(ok({"updated": True}))

    output = json.loads(
        draw_diagram(
            {"whiteboard_token": WHITEBOARD, "mermaid": "graph TD; A-->B"},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
        )
    )["data"]

    assert cli.command(0) == "+whiteboard-update"
    assert cli.flag(0, "--input_format") == "mermaid"
    assert "--overwrite" in cli.calls[0]
    assert output["whiteboard_token"] == WHITEBOARD


def test_a_diagram_needs_mermaid() -> None:
    with pytest.raises(DocToolError, match="mermaid"):
        draw_diagram({"doc": DOC}, docs=LarkDocs(run=ScriptedCli()), book=RevisionBook())


def test_an_edit_then_undo_through_the_registry_uses_the_audit_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    book = RevisionBook()
    book.remember(DOC, {"document_id": "doxcnABC", "revision_id": 5})
    cli = ScriptedCli(
        ok({"document": {"revision_id": 6}, "result": "success", "updated_blocks_count": 1}),
        at_revision(6),
        ok({"entries": [{"revision_id": 5, "history_version_id": "11"}]}),
        at_revision(6),
        ok({"status": "done"}),
        at_revision(7),
    )
    monkeypatch.setattr(doc_tools._Defaults, "docs", LarkDocs(run=cli))
    monkeypatch.setattr(doc_tools._Defaults, "book", book)
    monkeypatch.setattr(history._Defaults, "journal", WriteJournal(log_dir=lambda: tmp_path))

    edited = tools.execute_tool(
        "req_e", "edit_doc", {"doc": DOC, "command": "str_replace", "pattern": "a", "content": "b"}
    )
    undone = tools.execute_tool("req_u", "undo_doc_edit", {})

    assert edited.success is True
    assert undone.success is True, undone.output
    audit = [
        json.loads(line)
        for path in sorted(tmp_path.glob("doc_audit.*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert [entry["tool"] for entry in audit] == ["edit_doc", "undo_doc_edit"]
    assert audit[0]["doc_write"]["after_revision"] == 6
    assert audit[1]["doc_write"]["undoes"] == audit[0]["doc_write"]["write_id"]


def test_a_change_made_while_looking_up_history_stops_the_revert(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    cli = ScriptedCli(
        at_revision(6),
        ok({"entries": [{"revision_id": 5, "history_version_id": "2"}]}),
        at_revision(7),
    )

    with pytest.raises(DocToolError, match="又被改过"):
        undo_document_edit({}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal)

    assert "+history-revert" not in [cli.command(i) for i in range(len(cli.calls))]


def test_undo_by_wiki_link_finds_a_write_made_by_docx_link(tmp_path: Path) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    wiki = "https://x.feishu.cn/wiki/wikcnXYZ"
    cli = ScriptedCli(
        at_revision(6),
        ok({"entries": [{"revision_id": 5, "history_version_id": "2"}]}),
        at_revision(6),
        ok({"status": "done"}),
        at_revision(7),
    )

    output = json.loads(
        undo_document_edit(
            {"doc": wiki}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal
        )
    )["data"]

    assert cli.flag(0, "--doc") == wiki
    assert output["write"]["undoes"] == "w1"


@pytest.mark.parametrize(
    "restored",
    [
        ok({"document": {"revision_id": 7}, "result": "success", "warnings": ["image dropped"]}),
        ok({"document": {"revision_id": 7}, "result": "partial_success"}),
    ],
)
def test_an_overwrite_restore_with_warnings_is_a_failure(
    tmp_path: Path, restored: dict[str, Any]
) -> None:
    journal = journal_with(tmp_path, edit("w1", 5, 6))
    cli = ScriptedCli(
        at_revision(6),
        ok({"entries": [], "has_more": False}),
        at_revision(5, "<p>旧</p>"),
        restored,
    )

    with pytest.raises(DocToolError, match="核对"):
        undo_document_edit({}, docs=LarkDocs(run=cli), book=RevisionBook(), journal=journal)


def test_a_write_without_a_revision_is_logged_as_untracked(
    caplog: pytest.LogCaptureFixture,
) -> None:
    book = RevisionBook()
    book.remember(DOC, {"revision_id": 5})
    cli = ScriptedCli(ok({"document": {}, "result": "success", "updated_blocks_count": 1}))

    with caplog.at_level("WARNING"):
        output = doc_tools.edit_document(
            {"doc": DOC, "command": "str_replace", "pattern": "a", "content": "b"},
            docs=LarkDocs(run=cli),
            book=book,
        )

    assert json.loads(output)["data"]["write"] is None
    assert "docs.write_untracked" in caplog.text
