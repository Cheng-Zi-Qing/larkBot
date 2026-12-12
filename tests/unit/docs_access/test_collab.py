from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docs_access.collab import (
    MemberGrant,
    add_comment_argv,
    copy_doc_argv,
    describe_comment,
    list_comments_argv,
    member_add_argv,
    member_list_argv,
    parse_grant,
    reply_comment_argv,
    reply_elements,
    required,
    resolve_comment_argv,
    target_flags,
)
from shared.result import Err, Ok

DOC = "https://x.feishu.cn/docx/doxcnABC"
NEXT_PAGE = "p2"


def flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


@given(st.text())
def test_comment_text_is_sent_as_one_text_element(text: str) -> None:
    assert json.loads(reply_elements(text)) == [{"type": "text", "text": text}]


@pytest.mark.parametrize(
    ("doc", "flags"),
    [
        (DOC, ["--url", DOC]),
        ("http://x/docx/a", ["--url", "http://x/docx/a"]),
        ("doxcnABC", ["--token", "doxcnABC", "--type", "docx"]),
    ],
)
def test_urls_and_bare_tokens_are_addressed_differently(doc: str, flags: list[str]) -> None:
    assert target_flags(doc) == flags


def test_listing_comments_defaults_to_unresolved() -> None:
    argv = list_comments_argv(DOC, unresolved_only=True)

    assert argv[:5] == ["lark-cli", "drive", "+list-comments", "--as", "user"]
    assert flag(argv, "--solved-status") == "false"
    assert flag(argv, "--page-size") == "50"
    assert "--page-token" not in argv


def test_listing_all_comments_can_page() -> None:
    argv = list_comments_argv(DOC, unresolved_only=False, page_token=NEXT_PAGE)

    assert flag(argv, "--solved-status") == "all"
    assert flag(argv, "--page-token") == NEXT_PAGE


def test_a_comment_is_anchored_to_a_block_or_the_whole_doc() -> None:
    anchored = add_comment_argv(DOC, "请补充", block_id="blk1")
    whole = add_comment_argv(DOC, "整体意见")

    assert flag(anchored, "--block-id") == "blk1"
    assert "--full-comment" not in anchored
    assert "--full-comment" in whole
    assert "--block-id" not in whole
    assert json.loads(str(flag(whole, "--content"))) == [{"type": "text", "text": "整体意见"}]
    assert flag(whole, "--doc") == DOC


def test_replies_and_resolutions_name_the_comment() -> None:
    reply = reply_comment_argv(DOC, "c1", "已改")
    resolve = resolve_comment_argv(DOC, "c1")

    assert reply[2] == "+add-reply"
    assert flag(reply, "--comment-id") == "c1"
    assert json.loads(str(flag(reply, "--content")))[0]["text"] == "已改"
    assert resolve[2] == "+resolve-comment"
    assert flag(resolve, "--comment-id") == "c1"


def test_a_copy_goes_to_my_space_unless_a_folder_is_given() -> None:
    assert flag(copy_doc_argv(DOC, "新 PRD"), "--folder-token") == "my_space"
    assert flag(copy_doc_argv(DOC, "新 PRD", folder="fld1"), "--folder-token") == "fld1"
    assert flag(copy_doc_argv(DOC, "-x"), "--name") != "-x"


def test_members_are_listed_by_url_or_typed_token() -> None:
    assert "--type" not in member_list_argv(DOC)
    assert flag(member_list_argv("doxcnABC"), "--type") == "docx"


def test_a_grant_defaults_to_view_for_a_user() -> None:
    assert parse_grant({"doc": DOC, "member_id": "ou_1"}) == Ok(
        MemberGrant(doc=DOC, member_id="ou_1", member_type="openid", permission="view")
    )


def test_a_grant_is_sent_confirmed_and_notified() -> None:
    grant = MemberGrant(doc="doxcnABC", member_id="a@x.com", member_type="email", permission="edit")

    argv = member_add_argv(grant)

    assert flag(argv, "--member-id") == "a@x.com"
    assert flag(argv, "--member-type") == "email"
    assert flag(argv, "--perm") == "edit"
    assert flag(argv, "--type") == "docx"
    assert "--yes" in argv
    assert "--need-notification" in argv


def test_a_grant_describes_who_gets_what() -> None:
    grant = MemberGrant(doc=DOC, member_id="ou_1", member_type="openid", permission="full_access")

    assert grant.describe() == f"给 用户 ou_1 可管理权限（文档 {DOC}）"


@pytest.mark.parametrize(
    ("tool_input", "problem"),
    [
        ({"member_id": "ou_1"}, "缺少 doc"),
        ({"doc": DOC}, "缺少 member_id"),
        ({"doc": DOC, "member_id": "ou_1", "member_type": "phone"}, "member_type"),
        ({"doc": DOC, "member_id": "ou_1", "permission": "owner"}, "permission"),
    ],
)
def test_invalid_grants_are_rejected(tool_input: dict[str, str], problem: str) -> None:
    parsed = parse_grant(tool_input)

    assert isinstance(parsed, Err)
    assert parsed.code == "docs.invalid_request"
    assert problem in parsed.message


def test_required_values_are_trimmed_and_all_missing_are_named() -> None:
    assert required({"doc": " d ", "text": "t"}, "doc", "text") == Ok({"doc": "d", "text": "t"})
    missing = required({"doc": "  ", "text": 3}, "doc", "text")
    assert isinstance(missing, Err)
    assert missing.message == "缺少 doc、text"


TEXT_ELEMENT = '[{"type": "text", "text": "改了"}]'


def test_comment_text_keeps_chinese_readable() -> None:
    assert reply_elements("改了") == TEXT_ELEMENT


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (
            lambda: add_comment_argv(DOC, "改了", block_id="b1"),
            [
                "lark-cli",
                "drive",
                "+add-comment",
                "--as",
                "user",
                "--doc",
                DOC,
                "--content",
                TEXT_ELEMENT,
                "--block-id",
                "b1",
            ],
        ),
        (
            lambda: add_comment_argv("doxcnABC", "改了"),
            [
                "lark-cli",
                "drive",
                "+add-comment",
                "--as",
                "user",
                "--doc",
                "doxcnABC",
                "--type",
                "docx",
                "--content",
                TEXT_ELEMENT,
                "--full-comment",
            ],
        ),
        (
            lambda: reply_comment_argv("doxcnABC", "c1", "改了"),
            [
                "lark-cli",
                "drive",
                "+add-reply",
                "--as",
                "user",
                "--token",
                "doxcnABC",
                "--type",
                "docx",
                "--comment-id",
                "c1",
                "--content",
                TEXT_ELEMENT,
            ],
        ),
        (
            lambda: resolve_comment_argv(DOC, "c1"),
            [
                "lark-cli",
                "drive",
                "+resolve-comment",
                "--as",
                "user",
                "--url",
                DOC,
                "--comment-id",
                "c1",
            ],
        ),
        (
            lambda: copy_doc_argv(DOC, "副本"),
            [
                "lark-cli",
                "drive",
                "+copy",
                "--as",
                "user",
                "--url",
                DOC,
                "--name",
                "副本",
                "--folder-token",
                "my_space",
            ],
        ),
        (
            lambda: member_list_argv("doxcnABC"),
            [
                "lark-cli",
                "drive",
                "+member-list",
                "--as",
                "user",
                "--token",
                "doxcnABC",
                "--type",
                "docx",
                "--fields",
                "name,type",
            ],
        ),
        (
            lambda: member_list_argv(DOC),
            [
                "lark-cli",
                "drive",
                "+member-list",
                "--as",
                "user",
                "--token",
                DOC,
                "--fields",
                "name,type",
            ],
        ),
        (
            lambda: member_add_argv(
                MemberGrant(doc=DOC, member_id="ou_1", member_type="openid", permission="view")
            ),
            [
                "lark-cli",
                "drive",
                "+member-add",
                "--as",
                "user",
                "--token",
                DOC,
                "--member-id",
                "ou_1",
                "--member-type",
                "openid",
                "--perm",
                "view",
                "--need-notification",
                "--yes",
            ],
        ),
        (
            lambda: list_comments_argv("doxcnABC", unresolved_only=True),
            [
                "lark-cli",
                "drive",
                "+list-comments",
                "--as",
                "user",
                "--token",
                "doxcnABC",
                "--type",
                "docx",
                "--solved-status",
                "false",
                "--need-relation",
                "--page-size",
                "50",
            ],
        ),
    ],
)
def test_each_command_is_built_exactly(build: Callable[[], list[str]], expected: list[str]) -> None:
    assert build() == expected


@pytest.mark.parametrize(
    ("tool_input", "message"),
    [
        ({"member_id": "ou_1"}, "缺少 doc"),
        ({"doc": DOC}, "缺少 member_id（先用 search_user 查到对方的 open_id）"),
        (
            {"doc": DOC, "member_id": "ou_1", "member_type": "phone"},
            "member_type 只能是 email、openid、openchat、opendepartmentid",
        ),
        (
            {"doc": DOC, "member_id": "ou_1", "permission": "owner"},
            "permission 只能是 view、edit、full_access",
        ),
    ],
)
def test_grant_problems_are_explained_exactly(tool_input: dict[str, str], message: str) -> None:
    assert parse_grant(tool_input) == Err("docs.invalid_request", message)


def test_a_missing_value_is_an_invalid_request() -> None:
    assert required({}, "doc") == Err("docs.invalid_request", "缺少 doc")


def test_a_wiki_share_covers_only_that_page() -> None:
    wiki = "https://x.feishu.cn/wiki/wikcnX"
    grant = MemberGrant(doc=wiki, member_id="ou_1", member_type="openid", permission="view")

    argv = member_add_argv(grant)

    assert flag(argv, "--perm-type") == "single_page"
    assert "--perm-type" not in member_add_argv(
        MemberGrant(doc=DOC, member_id="ou_1", member_type="openid", permission="view")
    )


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected"),
    [
        (
            "add_comment",
            {"doc": DOC, "text": "这里缺数据", "block_id": "b1"},
            f"以你的身份在段落 b1 加评论（文档 {DOC}）：「这里缺数据」",
        ),
        (
            "add_comment",
            {"doc": DOC, "text": "整体"},
            f"以你的身份加全文评论（文档 {DOC}）：「整体」",
        ),
        (
            "reply_comment",
            {"doc": DOC, "comment_id": "c1", "text": "已改"},
            f"以你的身份回复评论 c1（文档 {DOC}）：「已改」",
        ),
        (
            "add_comment",
            {"doc": DOC, "text": "长" * 301},
            f"以你的身份加全文评论（文档 {DOC}）：「{'长' * 300}…」",
        ),
    ],
)
def test_a_comment_confirmation_shows_the_words(
    tool_name: str, tool_input: dict[str, str], expected: str
) -> None:
    assert describe_comment(tool_name, tool_input) == expected
