from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from collections.abc import Callable, Mapping
from typing import Any

import config
from docs_access.gateway import LarkDocs
from docs_access.requests import (
    LATEST_REVISION,
    FetchRequest,
    UpdateRequest,
    fetch_argv,
    parse_fetch,
    parse_update,
    update_argv,
)
from docs_access.undo import WriteRecord, parse_write_record
from shared.result import Err, Result

DOC_TOKEN = re.compile(r"/(?:docx|docs|wiki)/([A-Za-z0-9]+)")
CONFLICT_HINTS = ("revision", "conflict", "版本")
SUCCESS = "success"
_log = logging.getLogger(__name__)
REREAD_HINT = "先用 read_doc 重新读要改的部分，确认现在的内容，再决定怎么改。"
GIVE_UP_HINT = "如果改了参数还是写不进去，把准备好的内容直接回复给用户，不要反复重试。"


class DocToolError(Exception):
    pass


class RevisionBook:
    def __init__(self) -> None:
        self._revisions: dict[str, int] = {}
        self._document_ids: dict[str, str] = {}
        self._lock = threading.Lock()

    def remember(self, doc: str, document: Mapping[str, Any]) -> None:
        revision = document.get("revision_id")
        if not isinstance(revision, int):
            return
        key = doc_key(doc)
        document_id = doc_key(str(document.get("document_id") or ""))
        with self._lock:
            if document_id:
                self._document_ids[key] = document_id
            canonical = self._document_ids.get(key, key)
            known = self._revisions.get(canonical, revision)
            self._revisions[canonical] = max(known, revision)

    def document_id_for(self, doc: str) -> str:
        with self._lock:
            return self._document_ids.get(doc_key(doc), "")

    def revision_for(self, doc: str) -> int:
        key = doc_key(doc)
        with self._lock:
            return self._revisions.get(self._document_ids.get(key, key), LATEST_REVISION)


def doc_key(doc: str) -> str:
    found = DOC_TOKEN.search(doc)
    return found.group(1) if found else doc.strip()


def random_write_id() -> str:
    return uuid.uuid4().hex


class _Defaults:
    docs = LarkDocs()
    book = RevisionBook()


def read_doc(tool_input: Mapping[str, object]) -> str:
    return read_document(tool_input, docs=_Defaults.docs, book=_Defaults.book)


def edit_doc(tool_input: Mapping[str, object]) -> str:
    return edit_document(tool_input, docs=_Defaults.docs, book=_Defaults.book)


def read_document(tool_input: Mapping[str, object], *, docs: LarkDocs, book: RevisionBook) -> str:
    request = _accepted(parse_fetch(tool_input))
    data = _accepted(docs.call(fetch_argv(request)))
    document = _document(data)
    book.remember(request.doc, document)
    content = document.get("content")
    if not isinstance(content, str) or len(content) <= config.DOC_READ_MAX_CHARS:
        return _dump(data)
    if request.scope == "full":
        outline = _short_outline(docs, request)
        if outline is not None:
            return _dump({**outline, "note": _outline_note(len(content))})
    return _dump(_truncated(data, document, content))


def is_whole_document(tool_input: Mapping[str, object], output: str) -> bool:
    if tool_input.get("scope", "full") != "full":
        return False
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return False
    data = payload.get("data") if isinstance(payload, dict) else None
    return isinstance(data, dict) and "note" not in data


def _short_outline(docs: LarkDocs, request: FetchRequest) -> dict[str, Any] | None:
    reply = docs.call(fetch_argv(_outline_of(request)))
    if isinstance(reply, Err):
        return None
    content = _document(reply.value).get("content")
    if not isinstance(content, str) or len(content) > config.DOC_READ_MAX_CHARS:
        return None
    return reply.value


def _outline_note(length: int) -> str:
    return (
        f"文档有 {length} 字，超过 {config.DOC_READ_MAX_CHARS} 字，只返回了大纲。"
        "用 scope=section 加 start_block_id（节标题的 ID）按节读，或 scope=keyword 按关键词读。"
    )


def _truncated(
    data: Mapping[str, Any], document: Mapping[str, Any], content: str
) -> dict[str, Any]:
    limit = config.DOC_READ_MAX_CHARS
    note = (
        f"内容有 {len(content)} 字，只返回了前 {limit} 字。"
        "缩小范围再读：换更小的 section、更短的 range，或更具体的 keyword。"
    )
    return {**data, "document": {**document, "content": content[:limit]}, "note": note}


def _outline_of(request: FetchRequest) -> FetchRequest:
    return FetchRequest(doc=request.doc, scope="outline", detail="with-ids")


def edit_document(
    tool_input: Mapping[str, object],
    *,
    docs: LarkDocs,
    book: RevisionBook,
    new_write_id: Callable[[], str] = random_write_id,
) -> str:
    request = _accepted(parse_update(tool_input))
    base = book.revision_for(request.doc)
    if base == LATEST_REVISION:
        base = current_revision(docs, book, request.doc)
    reply = docs.call(update_argv(request, base_revision=base))
    if isinstance(reply, Err):
        raise DocToolError(_failure_message(reply.message))
    data = reply.value
    document = _document(data)
    new_block_ids = _new_block_ids(document)
    _check_written(request, data, new_block_ids=new_block_ids)
    if new_block_ids:
        _read_back(docs, request.doc, new_block_ids)
    book.remember(request.doc, document)
    after = document.get("revision_id")
    if not isinstance(after, int):
        _log.warning(
            "docs.write_untracked doc=%s command=%s", doc_key(request.doc), request.command
        )
    write = (
        WriteRecord(
            write_id=new_write_id(),
            doc=doc_key(request.doc),
            document_id=book.document_id_for(request.doc),
            before_revision=base,
            after_revision=after,
        ).as_json()
        if isinstance(after, int)
        else None
    )
    return _dump(
        {
            "result": SUCCESS,
            "revision_id": after,
            "base_revision_id": base,
            "new_block_ids": new_block_ids,
            "updated_blocks_count": data.get("updated_blocks_count"),
            "warnings": data.get("warnings") or [],
            "verified": True,
            "write": write,
        }
    )


def current_revision(docs: LarkDocs, book: RevisionBook, doc: str) -> int:
    data = _accepted(docs.call(fetch_argv(FetchRequest(doc=doc, scope="outline", max_depth=1))))
    document = _document(data)
    revision = document.get("revision_id")
    if not isinstance(revision, int):
        raise DocToolError("读不到文档当前的版本号，没有写入")
    book.remember(doc, document)
    return revision


def write_of(output: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    record = parse_write_record(data.get("write")) if isinstance(data, dict) else None
    return record.as_json() if record else None


def _failure_message(message: str) -> str:
    lowered = message.lower()
    if any(hint in lowered for hint in CONFLICT_HINTS):
        return f"{message}\n{REREAD_HINT}"
    return f"{message}\n{GIVE_UP_HINT}"


def _check_written(
    request: UpdateRequest, data: Mapping[str, Any], *, new_block_ids: list[str]
) -> None:
    status = data.get("result", SUCCESS)
    if status != SUCCESS:
        warnings = data.get("warnings") or "无"
        raise DocToolError(f"写入结果是 {status}，警告：{warnings}\n{REREAD_HINT}")
    if not new_block_ids and data.get("updated_blocks_count") == 0:
        raise DocToolError(f"{request.command} 没有改动任何段落，检查 pattern 或段落 ID 是否还有效")


def _read_back(docs: LarkDocs, doc: str, block_ids: list[str]) -> None:
    check = FetchRequest(
        doc=doc, scope="range", start_block_id=block_ids[0], end_block_id=block_ids[-1]
    )
    reply = docs.call(fetch_argv(check))
    if isinstance(reply, Err):
        raise DocToolError(
            f"写入后回读失败，不确定内容是否写进去了：{reply.message}\n{REREAD_HINT}"
        )
    content = _document(reply.value).get("content")
    if not isinstance(content, str) or not content.strip():
        raise DocToolError(f"写入后回读不到新内容，按失败处理。\n{REREAD_HINT}")


def _new_block_ids(document: Mapping[str, Any]) -> list[str]:
    blocks = document.get("new_blocks")
    if not isinstance(blocks, list):
        return []
    return [
        str(block["block_id"])
        for block in blocks
        if isinstance(block, dict) and block.get("block_id")
    ]


def _document(data: Mapping[str, Any]) -> Mapping[str, Any]:
    document = data.get("document")
    return document if isinstance(document, dict) else {}


def _accepted[T](result: Result[T]) -> T:
    if isinstance(result, Err):
        raise DocToolError(result.message)
    return result.value


def _dump(payload: Mapping[str, Any]) -> str:
    return json.dumps({"data": payload}, ensure_ascii=False)
