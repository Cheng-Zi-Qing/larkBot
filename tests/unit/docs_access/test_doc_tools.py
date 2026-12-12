from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from typing import Any

import pytest

import config
import tools
from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.tools import (
    DocToolError,
    RevisionBook,
    doc_key,
    edit_document,
    is_whole_document,
    read_document,
)

DOC = "https://x.feishu.cn/docx/doxcnABC"


class ScriptedCli:
    def __init__(self, *replies: dict[str, Any] | str) -> None:
        self.calls: list[list[str]] = []
        self._replies = list(replies)

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        reply = self._replies.pop(0)
        stdout = reply if isinstance(reply, str) else json.dumps(reply)
        return subprocess.CompletedProcess(list(argv), 0, stdout=stdout, stderr="")

    def flag(self, call: int, name: str) -> str | None:
        argv = self.calls[call]
        return argv[argv.index(name) + 1] if name in argv else None


def fetched(content: str, revision: int = 5) -> dict[str, Any]:
    return {
        "ok": True,
        "data": {
            "document": {"document_id": "doxcnABC", "revision_id": revision, "content": content}
        },
    }


def updated(revision: int, *, new_blocks: Sequence[str] = (), count: int = 1) -> dict[str, Any]:
    return {
        "ok": True,
        "data": {
            "document": {
                "revision_id": revision,
                "new_blocks": [{"block_id": block} for block in new_blocks],
            },
            "result": "success",
            "updated_blocks_count": count,
            "warnings": [],
        },
    }


def book_at(revision: int) -> RevisionBook:
    book = RevisionBook()
    book.remember(DOC, {"revision_id": revision})
    return book


def failed(message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"type": "api", "message": message}}


def test_a_read_returns_the_document_and_remembers_its_revision() -> None:
    cli, book = ScriptedCli(fetched("<p>你好</p>", revision=9)), RevisionBook()

    output = json.loads(read_document({"doc": DOC}, docs=LarkDocs(run=cli), book=book))

    assert output["data"]["document"]["content"] == "<p>你好</p>"
    assert book.revision_for(DOC) == 9
    assert book.revision_for("doxcnABC") == 9


def test_a_long_full_read_returns_only_the_outline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "DOC_READ_MAX_CHARS", 10)
    outline = {"ok": True, "data": {"document": {"revision_id": 9, "content": "<h1>一</h1>"}}}
    cli = ScriptedCli(fetched("x" * 11, revision=9), outline)

    output = json.loads(read_document({"doc": DOC}, docs=LarkDocs(run=cli), book=RevisionBook()))

    assert output["data"]["document"]["content"] == "<h1>一</h1>"
    assert "只返回了大纲" in output["data"]["note"]
    assert cli.flag(1, "--scope") == "outline"
    assert cli.flag(1, "--detail") == "with-ids"


def test_a_long_partial_read_is_cut_with_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "DOC_READ_MAX_CHARS", 10)
    cli = ScriptedCli(fetched("y" * 50))

    output = json.loads(
        read_document(
            {"doc": DOC, "scope": "keyword", "keyword": "y"},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
        )
    )["data"]

    assert output["document"]["content"] == "y" * 10
    assert "只返回了前 10 字" in output["note"]
    assert len(cli.calls) == 1


@pytest.mark.parametrize("outline", [failed("boom"), fetched("z" * 11)])
def test_a_long_read_without_a_usable_outline_is_cut(
    monkeypatch: pytest.MonkeyPatch, outline: dict[str, Any]
) -> None:
    monkeypatch.setattr(config, "DOC_READ_MAX_CHARS", 10)
    cli = ScriptedCli(fetched("x" * 11), outline)

    output = json.loads(read_document({"doc": DOC}, docs=LarkDocs(run=cli), book=RevisionBook()))

    assert output["data"]["document"]["content"] == "x" * 10
    assert "缩小范围" in output["data"]["note"]


def test_only_whole_reads_count_as_the_whole_document() -> None:
    whole = json.dumps({"data": {"document": {"content": "x"}}})
    cut = json.dumps({"data": {"document": {"content": "x"}, "note": "只返回了大纲"}})

    assert is_whole_document({"doc": DOC}, whole) is True
    assert is_whole_document({"doc": DOC, "scope": "full"}, whole) is True
    assert is_whole_document({"doc": DOC}, cut) is False
    assert is_whole_document({"doc": DOC, "scope": "outline"}, whole) is False
    assert is_whole_document({"doc": DOC}, "not json") is False
    assert is_whole_document({"doc": DOC}, "[]") is False


def test_a_wiki_read_and_a_docx_edit_share_one_revision() -> None:
    book = RevisionBook()
    wiki = "https://x.feishu.cn/wiki/wikcnXYZ"

    book.remember(wiki, {"document_id": "doxcnABC", "revision_id": 5})
    book.remember(DOC, {"revision_id": 6})

    assert book.revision_for(wiki) == 6
    assert book.revision_for("doxcnABC") == 6


def test_a_revision_never_moves_backwards() -> None:
    book = RevisionBook()

    book.remember(DOC, {"revision_id": 8})
    book.remember(DOC, {"revision_id": 7})
    book.remember(DOC, {"revision_id": "9"})

    assert book.revision_for(DOC) == 8


def test_a_delete_without_a_block_count_is_a_success() -> None:
    reply = updated(6)
    del reply["data"]["updated_blocks_count"]

    output = edit_document(
        {"doc": DOC, "command": "block_delete", "block_id": "blk1"},
        docs=LarkDocs(run=ScriptedCli(reply)),
        book=book_at(5),
    )

    assert json.loads(output)["data"]["revision_id"] == 6


@pytest.mark.parametrize("reply", [failed("permission denied"), "not json", "[]"])
def test_a_failed_read_raises_with_the_reason(reply: dict[str, Any] | str) -> None:
    with pytest.raises(DocToolError):
        read_document({"doc": DOC}, docs=LarkDocs(run=ScriptedCli(reply)), book=RevisionBook())


def test_a_reply_without_data_reads_as_empty() -> None:
    cli = ScriptedCli({"ok": True, "data": []})

    output = read_document({"doc": DOC}, docs=LarkDocs(run=cli), book=RevisionBook())

    assert json.loads(output) == {"data": {}}


def test_the_registered_tools_use_the_shared_revision_book(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cli = ScriptedCli(fetched("<p>x</p>", revision=4), failed("boom"))
    monkeypatch.setattr(doc_tools._Defaults, "docs", LarkDocs(run=cli))
    monkeypatch.setattr(doc_tools._Defaults, "book", RevisionBook())

    read = tools.execute_tool("req_doc", "read_doc", {"doc": DOC})
    edit = tools.execute_tool(
        "req_doc", "edit_doc", {"doc": DOC, "command": "append", "content": "<p>y</p>"}
    )

    assert read.success is True
    assert cli.flag(1, "--revision-id") == "4"
    assert edit.success is False
    assert "boom" in edit.output
    assert "不要重试写入操作" not in edit.output
    assert "直接回复给用户" in edit.output


def test_an_invalid_request_never_reaches_the_cli() -> None:
    cli = ScriptedCli()

    with pytest.raises(DocToolError, match="start_block_id"):
        read_document({"doc": DOC, "scope": "section"}, docs=LarkDocs(run=cli), book=RevisionBook())

    assert cli.calls == []


def test_an_edit_is_based_on_the_last_read_revision_and_read_back() -> None:
    book = RevisionBook()
    book.remember(DOC, {"document_id": "doxcnABC", "revision_id": 5})
    cli = ScriptedCli(updated(6, new_blocks=["blkN"]), fetched("<p>新</p>", revision=6))

    output = json.loads(
        edit_document(
            {"doc": DOC, "command": "block_replace", "block_id": "blk1", "content": "<p>新</p>"},
            docs=LarkDocs(run=cli),
            book=book,
        )
    )["data"]

    assert cli.flag(0, "--revision-id") == "5"
    assert cli.flag(1, "--scope") == "range"
    assert cli.flag(1, "--start-block-id") == "blkN"
    assert output["verified"] is True
    assert output["revision_id"] == 6
    assert output["base_revision_id"] == 5
    assert book.revision_for(DOC) == 6


def test_an_edit_without_a_previous_read_is_based_on_the_current_revision() -> None:
    outline = fetched("<h1>一</h1>", revision=3)
    cli = ScriptedCli(outline, updated(4, count=1))

    output = edit_document(
        {"doc": DOC, "command": "str_replace", "pattern": "旧", "content": "新"},
        docs=LarkDocs(run=cli),
        book=RevisionBook(),
        new_write_id=lambda: "w1",
    )

    assert cli.flag(0, "--scope") == "outline"
    assert cli.flag(0, "--max-depth") == "1"
    assert cli.flag(1, "--revision-id") == "3"
    assert json.loads(output)["data"]["write"] == {
        "write_id": "w1",
        "doc": "doxcnABC",
        "document_id": "doxcnABC",
        "before_revision": 3,
        "after_revision": 4,
        "undoes": "",
    }


def test_an_edit_on_an_unreadable_revision_is_not_written() -> None:
    cli = ScriptedCli({"ok": True, "data": {"document": {"content": "x"}}})

    with pytest.raises(DocToolError, match="版本号"):
        edit_document(
            {"doc": DOC, "command": "append", "content": "<p>x</p>"},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
        )

    assert len(cli.calls) == 1


def test_a_conflict_tells_the_agent_to_read_again() -> None:
    book = RevisionBook()
    book.remember(DOC, {"revision_id": 5})
    cli = ScriptedCli(failed("revision conflict: base revision 5 is stale"))

    with pytest.raises(DocToolError, match="重新读"):
        edit_document(
            {"doc": DOC, "command": "append", "content": "<p>x</p>"},
            docs=LarkDocs(run=cli),
            book=book,
        )

    assert book.revision_for(DOC) == 5


def test_an_unrelated_failure_has_no_conflict_hint() -> None:
    cli = ScriptedCli(failed("permission denied"))

    with pytest.raises(DocToolError) as raised:
        edit_document(
            {"doc": DOC, "command": "append", "content": "<p>x</p>"},
            docs=LarkDocs(run=cli),
            book=RevisionBook(),
        )

    assert "重新读" not in str(raised.value)


def test_a_partial_write_is_a_failure() -> None:
    reply = updated(6, new_blocks=["blkN"])
    reply["data"]["result"] = "partial_success"
    reply["data"]["warnings"] = ["table downgraded"]

    with pytest.raises(DocToolError, match=r"(?s)partial_success.*重新读"):
        edit_document(
            {"doc": DOC, "command": "append", "content": "<p>x</p>"},
            docs=LarkDocs(run=ScriptedCli(reply)),
            book=book_at(5),
        )


def test_an_edit_that_changed_nothing_is_a_failure() -> None:
    with pytest.raises(DocToolError, match="没有改动"):
        edit_document(
            {"doc": DOC, "command": "str_replace", "pattern": "不存在", "content": "x"},
            docs=LarkDocs(run=ScriptedCli(updated(6, count=0))),
            book=book_at(5),
        )


@pytest.mark.parametrize("read_back", [fetched("   "), failed("not found")])
def test_new_content_that_cannot_be_read_back_is_a_failure(read_back: dict[str, Any]) -> None:
    book = book_at(5)
    cli = ScriptedCli(updated(6, new_blocks=["blkN"]), read_back)

    with pytest.raises(DocToolError, match="回读"):
        edit_document(
            {"doc": DOC, "command": "append", "content": "<p>x</p>"},
            docs=LarkDocs(run=cli),
            book=book,
        )

    assert book.revision_for(DOC) == 5


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired(["lark-cli"], 30), OSError("no lark-cli")]
)
def test_a_cli_that_cannot_finish_is_a_failure(error: Exception) -> None:
    def broken(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise error

    with pytest.raises(DocToolError, match="lark-cli"):
        read_document({"doc": DOC}, docs=LarkDocs(run=broken), book=RevisionBook())


@pytest.mark.parametrize(
    ("doc", "key"),
    [
        (DOC, "doxcnABC"),
        ("https://x.feishu.cn/wiki/wikcnXYZ?from=a", "wikcnXYZ"),
        (" doxcnABC ", "doxcnABC"),
    ],
)
def test_documents_are_keyed_by_token(doc: str, key: str) -> None:
    assert doc_key(doc) == key
