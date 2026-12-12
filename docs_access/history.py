from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from typing import Any

from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.journal import WriteJournal
from docs_access.requests import (
    FetchRequest,
    fetch_argv,
    history_list_argv,
    history_revert_argv,
    restore_argv,
    revert_status_argv,
    whiteboard_update_argv,
    whiteboard_xml,
)
from docs_access.tools import (
    DocToolError,
    RevisionBook,
    current_revision,
    doc_key,
    edit_document,
    random_write_id,
)
from docs_access.undo import (
    REVERT_DONE,
    REVERT_RUNNING,
    UndoTarget,
    WriteRecord,
    pick_history_entry,
    plan_undo,
)
from shared.result import Err, Result

HISTORY_PAGES = 5
REVERT_POLLS = 10
REVERT_POLL_SECONDS = 3.0
FRAGMENT_PREFIX = "<fragment"


def _system_sleep(seconds: float) -> None:
    time.sleep(seconds)


class _Defaults:
    journal = WriteJournal()


def undo_doc_edit(tool_input: Mapping[str, object]) -> str:
    return undo_document_edit(
        tool_input,
        docs=doc_tools._Defaults.docs,
        book=doc_tools._Defaults.book,
        journal=_Defaults.journal,
    )


def doc_history(tool_input: Mapping[str, object]) -> str:
    return list_history(tool_input, docs=doc_tools._Defaults.docs)


def doc_revert(tool_input: Mapping[str, object]) -> str:
    return revert_document(tool_input, docs=doc_tools._Defaults.docs, book=doc_tools._Defaults.book)


def doc_diagram(tool_input: Mapping[str, object]) -> str:
    return draw_diagram(tool_input, docs=doc_tools._Defaults.docs, book=doc_tools._Defaults.book)


def undo_document_edit(
    tool_input: Mapping[str, object],
    *,
    docs: LarkDocs,
    book: RevisionBook,
    journal: WriteJournal,
    sleep: Callable[[float], None] = _system_sleep,
    new_write_id: Callable[[], str] = random_write_id,
) -> str:
    doc = _text(tool_input, "doc")
    named_current = current_revision(docs, book, doc) if doc else None
    keys = frozenset({doc_key(doc), book.document_id_for(doc)} - {""}) if doc else frozenset()
    target = _accepted(plan_undo(journal.newest_first(), keys))
    current = (
        named_current if named_current is not None else current_revision(docs, book, target.doc)
    )
    if current != target.expected_current:
        raise DocToolError(_changed_since_write(target, current))

    def unchanged() -> None:
        latest = current_revision(docs, book, target.doc)
        if latest != current:
            raise DocToolError(_changed_since_write(target, latest))

    method = _restore(
        docs, target.doc, target.restore_revision, current=current, unchanged=unchanged, sleep=sleep
    )
    after = current_revision(docs, book, target.doc)
    write = WriteRecord(
        write_id=new_write_id(),
        doc=target.doc,
        document_id=book.document_id_for(target.doc),
        before_revision=current,
        after_revision=after,
        undoes=target.write_id,
    )
    return _dump(
        {
            "result": "success",
            "doc": target.doc,
            "restored_revision": target.restore_revision,
            "revision_id": after,
            "method": method,
            "write": write.as_json(),
        }
    )


def _changed_since_write(target: UndoTarget, current: int) -> str:
    return (
        f"文档在 bot 上次写入后又被改过"
        f"（bot 写完是版本 {target.expected_current}，现在是 {current}）。"
        "直接撤销会把那之后别人的改动一起丢掉，所以没有撤销。"
        "要回到更早的版本，用 doc_history 找到版本后用 doc_revert（需要确认）。"
    )


def list_history(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    doc = _required(tool_input, "doc")
    data = _accepted(docs.call(history_list_argv(doc, page_token=_text(tool_input, "page_token"))))
    return _dump(data)


def revert_document(
    tool_input: Mapping[str, object],
    *,
    docs: LarkDocs,
    book: RevisionBook,
    sleep: Callable[[float], None] = _system_sleep,
    new_write_id: Callable[[], str] = random_write_id,
) -> str:
    doc = _required(tool_input, "doc")
    history_version_id = _required(tool_input, "history_version_id")
    before = current_revision(docs, book, doc)
    _revert_to_history(docs, doc, history_version_id, sleep=sleep)
    after = current_revision(docs, book, doc)
    write = WriteRecord(
        write_id=new_write_id(),
        doc=doc_key(doc),
        document_id=book.document_id_for(doc),
        before_revision=before,
        after_revision=after,
    )
    return _dump({"result": "success", "revision_id": after, "write": write.as_json()})


def draw_diagram(tool_input: Mapping[str, object], *, docs: LarkDocs, book: RevisionBook) -> str:
    mermaid = _required(tool_input, "mermaid")
    whiteboard_token = _text(tool_input, "whiteboard_token")
    if whiteboard_token:
        data = _accepted(docs.call(whiteboard_update_argv(whiteboard_token, mermaid)))
        return _dump({"result": "success", "whiteboard_token": whiteboard_token, **data})
    after_block_id = _text(tool_input, "after_block_id")
    edit = {"doc": _required(tool_input, "doc"), "content": whiteboard_xml(mermaid)}
    if after_block_id:
        edit = {**edit, "command": "block_insert_after", "block_id": after_block_id}
    else:
        edit = {**edit, "command": "append"}
    return edit_document(edit, docs=docs, book=book)


def _restore(
    docs: LarkDocs,
    doc: str,
    revision: int,
    *,
    current: int,
    unchanged: Callable[[], None],
    sleep: Callable[[float], None],
) -> str:
    entry = _history_entry(docs, doc, revision)
    if entry is not None:
        unchanged()
        _revert_to_history(docs, doc, str(entry["history_version_id"]), sleep=sleep)
        return "history_revert"
    _overwrite_with_revision(docs, doc, revision, current=current)
    return "overwrite"


def _history_entry(docs: LarkDocs, doc: str, revision: int) -> Mapping[str, Any] | None:
    page_token = ""
    for _ in range(HISTORY_PAGES):
        data = _accepted(docs.call(history_list_argv(doc, page_token=page_token)))
        entries = data.get("entries")
        found = pick_history_entry(entries if isinstance(entries, list) else [], revision)
        if found is not None:
            return found
        page_token = str(data.get("page_token") or "")
        if data.get("has_more") is not True or not page_token:
            return None
    return None


def _revert_to_history(
    docs: LarkDocs, doc: str, history_version_id: str, *, sleep: Callable[[float], None]
) -> None:
    data = _accepted(docs.call(history_revert_argv(doc, history_version_id)))
    task_id = str(data.get("task_id") or "")
    status = data.get("status")
    for _ in range(REVERT_POLLS):
        if status != REVERT_RUNNING or not task_id:
            break
        sleep(REVERT_POLL_SECONDS)
        status = _accepted(docs.call(revert_status_argv(doc, task_id))).get("status")
    if status != REVERT_DONE:
        raise DocToolError(f"回滚没有完成（状态 {status}），文档可能只回滚了一部分，先读一遍再决定")


def _overwrite_with_revision(docs: LarkDocs, doc: str, revision: int, *, current: int) -> None:
    old = _accepted(docs.call(fetch_argv(FetchRequest(doc=doc), revision_id=revision)))
    document = old.get("document")
    document = document if isinstance(document, dict) else {}
    content = document.get("content")
    if document.get("revision_id") != revision or not isinstance(content, str):
        raise DocToolError(f"读不到版本 {revision} 的完整内容，没有撤销")
    if content.lstrip().startswith(FRAGMENT_PREFIX):
        raise DocToolError(f"版本 {revision} 只读到了片段，没有撤销")
    references = document.get("reference_map")
    reference_map = json.dumps(references, ensure_ascii=False) if references else ""
    argv = restore_argv(doc, content, base_revision=current, reference_map=reference_map)
    data = _accepted(docs.call(argv))
    result, warnings = data.get("result", "success"), data.get("warnings")
    if result != "success" or warnings:
        raise DocToolError(
            f"恢复旧版本的结果是 {result}，警告：{warnings or '无'}。"
            "先读一遍文档核对，再决定是否重来"
        )


def _required(tool_input: Mapping[str, object], key: str) -> str:
    value = _text(tool_input, key)
    if not value:
        raise DocToolError(f"缺少 {key}")
    return value


def _text(tool_input: Mapping[str, object], key: str) -> str:
    value = tool_input.get(key)
    return value.strip() if isinstance(value, str) else ""


def _accepted[T](result: Result[T]) -> T:
    if isinstance(result, Err):
        raise DocToolError(result.message)
    return result.value


def _dump(payload: Mapping[str, Any]) -> str:
    return json.dumps({"data": payload}, ensure_ascii=False)
