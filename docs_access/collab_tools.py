from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from docs_access import tools as doc_tools
from docs_access.collab import (
    add_comment_argv,
    copy_doc_argv,
    list_comments_argv,
    member_add_argv,
    member_list_argv,
    parse_grant,
    reply_comment_argv,
    required,
    resolve_comment_argv,
)
from docs_access.gateway import LarkDocs
from docs_access.tools import DocToolError
from shared.result import Err, Result


def list_comments(tool_input: Mapping[str, object]) -> str:
    return list_document_comments(tool_input, docs=doc_tools._Defaults.docs)


def add_comment(tool_input: Mapping[str, object]) -> str:
    return add_document_comment(tool_input, docs=doc_tools._Defaults.docs)


def reply_comment(tool_input: Mapping[str, object]) -> str:
    return reply_document_comment(tool_input, docs=doc_tools._Defaults.docs)


def resolve_comment(tool_input: Mapping[str, object]) -> str:
    return resolve_document_comment(tool_input, docs=doc_tools._Defaults.docs)


def copy_doc(tool_input: Mapping[str, object]) -> str:
    return copy_document(tool_input, docs=doc_tools._Defaults.docs)


def list_doc_members(tool_input: Mapping[str, object]) -> str:
    return list_document_members(tool_input, docs=doc_tools._Defaults.docs)


def add_doc_member(tool_input: Mapping[str, object]) -> str:
    return add_document_member(tool_input, docs=doc_tools._Defaults.docs)


def list_document_comments(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    doc = _accepted(required(tool_input, "doc"))["doc"]
    unresolved_only = str(tool_input.get("unresolved_only", True)).strip().lower() != "false"
    page_token = str(tool_input.get("page_token") or "")
    argv = list_comments_argv(doc, unresolved_only=unresolved_only, page_token=page_token)
    return _dump(_accepted(docs.call(argv)))


def add_document_comment(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    values = _accepted(required(tool_input, "doc", "text"))
    block_id = str(tool_input.get("block_id") or "").strip()
    argv = add_comment_argv(values["doc"], values["text"], block_id=block_id)
    return _dump(_accepted(docs.call(argv)))


def reply_document_comment(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    values = _accepted(required(tool_input, "doc", "comment_id", "text"))
    argv = reply_comment_argv(values["doc"], values["comment_id"], values["text"])
    return _dump(_accepted(docs.call(argv)))


def resolve_document_comment(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    values = _accepted(required(tool_input, "doc", "comment_id"))
    return _dump(_accepted(docs.call(resolve_comment_argv(values["doc"], values["comment_id"]))))


def copy_document(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    values = _accepted(required(tool_input, "source", "name"))
    folder = str(tool_input.get("folder") or "").strip()
    argv = copy_doc_argv(values["source"], values["name"], folder=folder)
    return _dump(_accepted(docs.call(argv)))


def list_document_members(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    doc = _accepted(required(tool_input, "doc"))["doc"]
    return _dump(_accepted(docs.call(member_list_argv(doc))))


def add_document_member(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    grant = _accepted(parse_grant(tool_input))
    data = _accepted(docs.call(member_add_argv(grant)))
    return _dump({**data, "granted": grant.describe()})


def _accepted[T](result: Result[T]) -> T:
    if isinstance(result, Err):
        raise DocToolError(result.message)
    return result.value


def _dump(payload: Mapping[str, Any]) -> str:
    return json.dumps({"data": payload}, ensure_ascii=False)
