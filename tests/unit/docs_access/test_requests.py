from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docs_access.requests import (
    COMMANDS,
    FetchRequest,
    UpdateRequest,
    fetch_argv,
    parse_fetch,
    parse_update,
    update_argv,
)
from shared.result import Err, Ok

DOC = "https://x.feishu.cn/docx/doxcnABC"


def flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def test_a_plain_read_fetches_the_whole_document() -> None:
    parsed = parse_fetch({"doc": DOC})

    assert parsed == Ok(FetchRequest(doc=DOC))
    assert fetch_argv(FetchRequest(doc=DOC)) == [
        "lark-cli",
        "docs",
        "+fetch",
        "--as",
        "user",
        "--doc",
        DOC,
        "--detail",
        "simple",
    ]


def test_a_section_read_passes_its_anchor_and_ids() -> None:
    parsed = parse_fetch(
        {"doc": DOC, "scope": "section", "start_block_id": "blk1", "detail": "with-ids"}
    )
    assert isinstance(parsed, Ok)

    argv = fetch_argv(parsed.value, revision_id=12)

    assert flag(argv, "--scope") == "section"
    assert flag(argv, "--start-block-id") == "blk1"
    assert flag(argv, "--detail") == "with-ids"
    assert flag(argv, "--revision-id") == "12"


def test_optional_numbers_are_only_sent_when_meaningful() -> None:
    request = FetchRequest(doc=DOC, scope="keyword", keyword="风险", context_after=2, max_depth=0)

    argv = fetch_argv(request)

    assert flag(argv, "--context-after") == "2"
    assert "--context-before" not in argv
    assert flag(argv, "--max-depth") == "0"
    assert "--revision-id" not in argv


@pytest.mark.parametrize(
    ("tool_input", "problem"),
    [
        ({}, "缺少 doc"),
        ({"doc": DOC, "scope": "page"}, "scope 只能是"),
        ({"doc": DOC, "detail": "all"}, "detail 只能是"),
        ({"doc": DOC, "scope": "section"}, "start_block_id"),
        ({"doc": DOC, "scope": "keyword"}, "keyword"),
    ],
)
def test_invalid_reads_are_rejected(tool_input: dict[str, object], problem: str) -> None:
    parsed = parse_fetch(tool_input)

    assert isinstance(parsed, Err)
    assert parsed.code == "docs.invalid_request"
    assert problem in parsed.message


def test_numbers_given_as_text_or_garbage_are_handled() -> None:
    parsed = parse_fetch(
        {"doc": DOC, "context_before": "3", "context_after": "x", "max_depth": True}
    )

    assert isinstance(parsed, Ok)
    assert parsed.value.context_before == 3
    assert parsed.value.context_after == 0
    assert parsed.value.max_depth == -1


def test_a_block_replace_sends_target_content_and_base_revision() -> None:
    parsed = parse_update(
        {"doc": DOC, "command": "block_replace", "block_id": "blk2", "content": "<p>新</p>"}
    )
    assert isinstance(parsed, Ok)

    argv = update_argv(parsed.value, base_revision=7)

    assert flag(argv, "--command") == "block_replace"
    assert flag(argv, "--block-id") == "blk2"
    assert flag(argv, "--content") == "<p>新</p>"
    assert flag(argv, "--revision-id") == "7"


def test_content_and_pattern_are_never_read_as_files_by_the_cli() -> None:
    request = UpdateRequest(doc=DOC, command="str_replace", pattern="@.env", content="-")

    argv = update_argv(request)

    assert not str(flag(argv, "--pattern")).startswith("@")
    assert not str(flag(argv, "--content")).startswith("-")


def test_str_replace_with_empty_content_deletes_the_match() -> None:
    parsed = parse_update({"doc": DOC, "command": "str_replace", "pattern": "旧"})
    assert isinstance(parsed, Ok)

    assert flag(update_argv(parsed.value), "--content") == ""


def test_a_move_sends_its_sources_and_no_content() -> None:
    request = UpdateRequest(
        doc=DOC, command="block_move_after", block_id="blk1", src_block_ids="blk2,blk3"
    )

    argv = update_argv(request)

    assert flag(argv, "--src-block-ids") == "blk2,blk3"
    assert "--content" not in argv


@pytest.mark.parametrize(
    ("tool_input", "problem"),
    [
        ({"command": "append", "content": "x"}, "缺少 doc"),
        ({"doc": DOC, "command": "rewrite"}, "command 只能是"),
        ({"doc": DOC, "command": "append", "content": "x", "doc_format": "html"}, "doc_format"),
        ({"doc": DOC, "command": "append"}, "append 要给 content"),
        ({"doc": DOC, "command": "str_replace", "content": "x"}, "pattern"),
        ({"doc": DOC, "command": "block_insert_after", "content": "x"}, "block_id"),
        ({"doc": DOC, "command": "block_move_after", "block_id": "b"}, "src_block_ids"),
        ({"doc": DOC, "command": "block_delete"}, "block_id，或"),
        (
            {"doc": DOC, "command": "block_delete", "block_id": "b", "start_block_id": "a"},
            "二选一",
        ),
        ({"doc": DOC, "command": "block_delete", "start_block_id": "a"}, "一起给"),
    ],
)
def test_invalid_edits_are_rejected(tool_input: dict[str, object], problem: str) -> None:
    parsed = parse_update(tool_input)

    assert isinstance(parsed, Err)
    assert problem in parsed.message


def test_a_range_delete_is_accepted() -> None:
    parsed = parse_update(
        {"doc": DOC, "command": "block_delete", "start_block_id": "a", "end_block_id": "b"}
    )

    assert isinstance(parsed, Ok)


@given(
    st.sampled_from(COMMANDS),
    st.text(min_size=1),
    st.text(),
    st.integers(min_value=-1, max_value=10_000),
)
def test_update_argv_always_targets_the_doc_as_user(
    command: str, content: str, pattern: str, revision: int
) -> None:
    request = UpdateRequest(doc=DOC, command=command, content=content, pattern=pattern)

    argv = update_argv(request, base_revision=revision)

    assert argv[:5] == ["lark-cli", "docs", "+update", "--as", "user"]
    assert flag(argv, "--doc") == DOC
    assert flag(argv, "--command") == command
    assert ("--revision-id" in argv) == (revision != -1)
    for value_flag in ("--content", "--pattern"):
        value = flag(argv, value_flag)
        assert value is None or not value.startswith(("@", "-"))
