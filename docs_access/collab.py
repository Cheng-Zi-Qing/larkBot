from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

INVALID_REQUEST = "docs.invalid_request"
PERMISSIONS = {"view": "可阅读", "edit": "可编辑", "full_access": "可管理"}
MEMBER_TYPES = {
    "email": "邮箱",
    "openid": "用户",
    "openchat": "群",
    "opendepartmentid": "部门",
}
MY_SPACE = "my_space"
COMMENT_PAGE_SIZE = 50
COMMENT_PREVIEW_CHARS = 300
WIKI_PATH = "/wiki/"


@dataclass(frozen=True)
class MemberGrant:
    doc: str
    member_id: str
    member_type: str
    permission: str

    def describe(self) -> str:
        who = f"{MEMBER_TYPES[self.member_type]} {self.member_id}"
        return f"给 {who} {PERMISSIONS[self.permission]}权限（文档 {self.doc}）"


def parse_grant(tool_input: Mapping[str, object]) -> Result[MemberGrant]:
    grant = MemberGrant(
        doc=_text(tool_input, "doc"),
        member_id=_text(tool_input, "member_id"),
        member_type=_text(tool_input, "member_type") or "openid",
        permission=_text(tool_input, "permission") or "view",
    )
    checks = (
        (not grant.doc, "缺少 doc"),
        (not grant.member_id, "缺少 member_id（先用 search_user 查到对方的 open_id）"),
        (
            grant.member_type not in MEMBER_TYPES,
            f"member_type 只能是 {'、'.join(MEMBER_TYPES)}",
        ),
        (grant.permission not in PERMISSIONS, f"permission 只能是 {'、'.join(PERMISSIONS)}"),
    )
    problem = next((message for broken, message in checks if broken), "")
    return Err(INVALID_REQUEST, problem) if problem else Ok(grant)


def describe_comment(tool_name: str, tool_input: Mapping[str, object]) -> str:
    text = _text(tool_input, "text")
    shown = text if len(text) <= COMMENT_PREVIEW_CHARS else f"{text[:COMMENT_PREVIEW_CHARS]}…"
    doc = _text(tool_input, "doc")
    if tool_name == "reply_comment":
        where = f"回复评论 {_text(tool_input, 'comment_id')}"
    elif block_id := _text(tool_input, "block_id"):
        where = f"在段落 {block_id} 加评论"
    else:
        where = "加全文评论"
    return f"以你的身份{where}（文档 {doc}）：「{shown}」"


def required(tool_input: Mapping[str, object], *keys: str) -> Result[dict[str, str]]:
    values = {key: _text(tool_input, key) for key in keys}
    missing = [key for key, value in values.items() if not value]
    if missing:
        return Err(INVALID_REQUEST, f"缺少 {'、'.join(missing)}")
    return Ok(values)


def reply_elements(text: str) -> str:
    return json.dumps([{"type": "text", "text": text}], ensure_ascii=False)


def target_flags(doc: str) -> list[str]:
    if _is_url(doc):
        return ["--url", doc]
    return ["--token", doc, "--type", "docx"]


def list_comments_argv(doc: str, *, unresolved_only: bool, page_token: str = "") -> list[str]:
    argv = ["lark-cli", "drive", "+list-comments", "--as", "user", *target_flags(doc)]
    argv += ["--solved-status", "false" if unresolved_only else "all", "--need-relation"]
    argv += ["--page-size", str(COMMENT_PAGE_SIZE)]
    return argv + (["--page-token", page_token] if page_token else [])


def add_comment_argv(doc: str, text: str, *, block_id: str = "") -> list[str]:
    argv = ["lark-cli", "drive", "+add-comment", "--as", "user", "--doc", doc]
    argv += [] if _is_url(doc) else ["--type", "docx"]
    argv += ["--content", reply_elements(text)]
    return argv + (["--block-id", block_id] if block_id else ["--full-comment"])


def reply_comment_argv(doc: str, comment_id: str, text: str) -> list[str]:
    argv = ["lark-cli", "drive", "+add-reply", "--as", "user", *target_flags(doc)]
    return [*argv, "--comment-id", comment_id, "--content", reply_elements(text)]


def resolve_comment_argv(doc: str, comment_id: str) -> list[str]:
    argv = ["lark-cli", "drive", "+resolve-comment", "--as", "user", *target_flags(doc)]
    return [*argv, "--comment-id", comment_id]


def copy_doc_argv(source: str, name: str, *, folder: str = "") -> list[str]:
    argv = ["lark-cli", "drive", "+copy", "--as", "user", *target_flags(source)]
    return [*argv, "--name", literal_value(name), "--folder-token", folder or MY_SPACE]


def member_list_argv(doc: str) -> list[str]:
    argv = ["lark-cli", "drive", "+member-list", "--as", "user", "--token", doc]
    argv += [] if _is_url(doc) else ["--type", "docx"]
    return [*argv, "--fields", "name,type"]


def member_add_argv(grant: MemberGrant) -> list[str]:
    argv = ["lark-cli", "drive", "+member-add", "--as", "user", "--token", grant.doc]
    argv += [] if _is_url(grant.doc) else ["--type", "docx"]
    argv += ["--perm-type", "single_page"] if WIKI_PATH in grant.doc else []
    argv += ["--member-id", grant.member_id, "--member-type", grant.member_type]
    return [*argv, "--perm", grant.permission, "--need-notification", "--yes"]


def _is_url(doc: str) -> bool:
    return doc.startswith(("http://", "https://"))


def _text(tool_input: Mapping[str, object], key: str) -> str:
    value = tool_input.get(key)
    return value.strip() if isinstance(value, str) else ""
