from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from docs_access.sheets import (
    Table,
    cells_search_argv,
    chart_argv,
    failure_markers,
    has_sheet_named,
    infer_dtypes,
    json_row,
    json_rows,
    locator,
    parse_table,
    range_start,
    sheet_title,
    subsheet,
    table_get_argv,
    table_put_argv,
    workbook_create_argv,
    workbook_info_argv,
)
from shared.result import Err, Ok

SHEET = "https://x.feishu.cn/sheets/shtcnABC"
FOLDER = "fldcnA"


def flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def test_a_typed_table_is_parsed_from_arrays_or_json_text() -> None:
    from_arrays = parse_table(
        {
            "sheet_name": "数据",
            "columns": ["城市", "销量"],
            "data": [["北京", 12.5]],
            "dtypes": {"销量": "float64"},
            "formats": {"销量": "#,##0.00"},
            "mode": "append",
            "start_cell": "b2",
        }
    )
    from_text = parse_table(
        {
            "sheet_name": "数据",
            "columns": '["城市", "销量"]',
            "data": '[["北京", 12.5]]',
            "dtypes": '{"销量": "float64"}',
            "formats": '{"销量": "#,##0.00"}',
            "mode": "append",
            "start_cell": "B2",
        }
    )

    expected = Table(
        name="数据",
        columns=("城市", "销量"),
        data=(("北京", 12.5),),
        dtypes={"销量": "float64"},
        formats={"销量": "#,##0.00"},
        mode="append",
        start_cell="B2",
    )
    assert from_arrays == Ok(expected)
    assert from_text == Ok(expected)


def test_a_table_without_a_name_uses_the_default() -> None:
    parsed = parse_table({"columns": ["a"], "data": []}, default_name="Sheet1")

    assert isinstance(parsed, Ok)
    assert parsed.value.name == "Sheet1"
    assert parsed.value.mode == "overwrite"


@pytest.mark.parametrize(
    ("tool_input", "message"),
    [
        ({"columns": ["a"], "data": []}, "缺少 sheet_name（子表名，不存在会新建）"),
        ({"sheet_name": "s", "columns": [], "data": []}, "columns 要是非空的列名数组"),
        ({"sheet_name": "s", "columns": ["a", 1], "data": []}, "columns 要是非空的列名数组"),
        ({"sheet_name": "s", "columns": "a,b", "data": []}, "columns 要是非空的列名数组"),
        ({"sheet_name": "s", "columns": ["a", "a"], "data": []}, "columns 里有重复的列名"),
        ({"sheet_name": "s", "columns": ["a"], "data": "x"}, "data 要是二维数组（每行一个数组）"),
        (
            {"sheet_name": "s", "columns": ["a"], "data": [], "mode": "replace"},
            "mode 只能是 overwrite 或 append",
        ),
        (
            {"sheet_name": "s", "columns": ["a"], "data": [], "start_cell": "A1:B2"},
            "start_cell 要是单个单元格，比如 A1",
        ),
        (
            {"sheet_name": "s", "columns": ["a", "b"], "data": [["x", 1], ["y"]]},
            "data 第 2 行要有 2 个值，和 columns 对应",
        ),
        (
            {"sheet_name": "s", "columns": ["a"], "data": ["x"]},
            "data 第 1 行要有 1 个值，和 columns 对应",
        ),
        (
            {"sheet_name": "s", "columns": ["a"], "data": [[{"v": 1}]]},
            "data 第 1 行里有嵌套的值，单元格只能是文本、数字、布尔或空",
        ),
        (
            {"sheet_name": "s", "columns": ["a"], "data": [], "dtypes": ["int64"]},
            "dtypes 要是「列名 → 值」的对象",
        ),
        (
            {"sheet_name": "s", "columns": ["a"], "data": [], "formats": "0.0%"},
            "formats 要是「列名 → 值」的对象",
        ),
    ],
)
def test_malformed_tables_are_explained(tool_input: dict[str, object], message: str) -> None:
    assert parse_table(tool_input) == Err("docs.invalid_request", message)


@given(
    st.lists(st.text(min_size=1), min_size=1, max_size=5, unique=True).flatmap(
        lambda columns: st.tuples(
            st.just(columns),
            st.lists(
                st.lists(
                    st.one_of(st.none(), st.booleans(), st.integers(), st.text()),
                    min_size=len(columns),
                    max_size=len(columns),
                ),
                max_size=5,
            ),
        )
    )
)
def test_every_well_formed_table_round_trips_into_the_payload(
    table: tuple[list[str], list[list[object]]],
) -> None:
    columns, data = table

    parsed = parse_table({"sheet_name": "s", "columns": columns, "data": data})

    assert isinstance(parsed, Ok)
    payload = json.loads(str(flag(table_put_argv(SHEET, [parsed.value]), "--sheets")))
    assert payload == {
        "sheets": [{"name": "s", "columns": columns, "data": data, "mode": "overwrite"}]
    }


def test_optional_table_fields_are_only_sent_when_set() -> None:
    table = Table(
        name="s",
        columns=("a",),
        data=((1,),),
        dtypes={"a": "int64"},
        formats={"a": "0"},
        start_cell="B2",
        header=False,
    )

    assert table.as_json() == {
        "name": "s",
        "columns": ["a"],
        "data": [[1]],
        "mode": "overwrite",
        "dtypes": {"a": "int64"},
        "formats": {"a": "0"},
        "start_cell": "B2",
        "header": False,
    }


@pytest.mark.parametrize(
    ("build", "expected"),
    [
        (lambda: locator(SHEET), ["--url", SHEET]),
        (lambda: locator("shtcnABC"), ["--spreadsheet-token", "shtcnABC"]),
        (lambda: subsheet(sheet_id="s1", sheet_name="数据"), ["--sheet-id", "s1"]),
        (lambda: subsheet(sheet_name="-数据"), ["--sheet-name", "\u200b-数据"]),
        (subsheet, []),
        (
            lambda: table_get_argv(SHEET),
            [
                "lark-cli",
                "sheets",
                "+table-get",
                "--as",
                "user",
                "--url",
                SHEET,
                "--max-chars",
                "20000",
            ],
        ),
        (
            lambda: table_get_argv("shtcnABC", sheet_id="s1", cell_range="A1:D10"),
            [
                "lark-cli",
                "sheets",
                "+table-get",
                "--as",
                "user",
                "--spreadsheet-token",
                "shtcnABC",
                "--sheet-id",
                "s1",
                "--range",
                "A1:D10",
                "--max-chars",
                "20000",
            ],
        ),
        (
            lambda: workbook_create_argv("表", values=[["姓名"], ["张三"]], folder_token=FOLDER),
            [
                "lark-cli",
                "sheets",
                "+workbook-create",
                "--as",
                "user",
                "--title",
                "表",
                "--values",
                '[["姓名"], ["张三"]]',
                "--folder-token",
                FOLDER,
            ],
        ),
        (
            lambda: workbook_create_argv("表"),
            ["lark-cli", "sheets", "+workbook-create", "--as", "user", "--title", "表"],
        ),
        (
            lambda: workbook_info_argv(SHEET),
            ["lark-cli", "sheets", "+workbook-info", "--as", "user", "--url", SHEET],
        ),
        (
            lambda: chart_argv(SHEET, data_range="A1:B9", chart_type="line", sheet_name="数据"),
            [
                "lark-cli",
                "sheets",
                "+chart-create-basic",
                "--as",
                "user",
                "--url",
                SHEET,
                "--sheet-name",
                "数据",
                "--data-range",
                "A1:B9",
                "--chart-type",
                "line",
                "--data-labels",
                "value",
            ],
        ),
        (
            lambda: chart_argv(SHEET, data_range="A1:B9", chart_type="pie", title="占比"),
            [
                "lark-cli",
                "sheets",
                "+chart-create-basic",
                "--as",
                "user",
                "--url",
                SHEET,
                "--data-range",
                "A1:B9",
                "--chart-type",
                "pie",
                "--data-labels",
                "value",
                "--legend-position",
                "bottom",
                "--title",
                "占比",
            ],
        ),
        (
            lambda: cells_search_argv(SHEET, "北京", sheet_id="s1", cell_range="A1:C9"),
            [
                "lark-cli",
                "sheets",
                "+cells-search",
                "--as",
                "user",
                "--url",
                SHEET,
                "--sheet-id",
                "s1",
                "--find",
                "北京",
                "--range",
                "A1:C9",
            ],
        ),
    ],
)
def test_each_command_is_built_exactly(build: Callable[[], list[str]], expected: list[str]) -> None:
    assert build() == expected


def test_a_new_workbook_with_a_table_sends_it_typed() -> None:
    table = Table(name="明细", columns=("a",), data=((1,),))

    argv = workbook_create_argv("报表", tables=[table], values=[["ignored"]])

    assert json.loads(str(flag(argv, "--sheets"))) == {"sheets": [table.as_json()]}
    assert "--values" not in argv


def test_the_sheet_title_is_found_by_id() -> None:
    workbook = {
        "sheets": [
            {"sheet_id": "s0", "title": "封面"},
            {"sheet_id": "s1", "sheet_name": "旧名"},
            {"sheet_id": "s2", "title": "明细", "sheet_name": "旧"},
            "junk",
        ]
    }

    assert sheet_title(workbook, "s1") == "旧名"
    assert sheet_title(workbook, "s2") == "明细"
    assert sheet_title(workbook, "s9") == ""
    assert sheet_title({"sheets": "x"}, "s1") == ""
    assert sheet_title({"sheets": [{"sheet_id": "s1", "title": 3}]}, "s1") == ""


@pytest.mark.parametrize(
    ("cell_range", "start"),
    [
        ("A1:D1", "A1"),
        ("c5", "C5"),
        ("Sheet1!B2:C9", "B2"),
        ("C:E", "C1"),
        ("", "A1"),
        ("?", "A1"),
    ],
)
def test_an_append_starts_at_the_range_s_first_cell(cell_range: str, start: str) -> None:
    assert range_start(cell_range) == start


def test_rows_and_a_row_are_read_from_json_text() -> None:
    assert json_rows('[["a", 1]]') == Ok([["a", 1]])
    assert json_row('["a", "b"]') == Ok(["a", "b"])
    assert json_rows("[1, 2]") == Err("docs.invalid_request", '要是二维数组，比如 [["张三", 95]]')
    assert json_rows("not json") == Err("docs.invalid_request", '要是二维数组，比如 [["张三", 95]]')
    assert json_row("{}") == Err("docs.invalid_request", '要是数组，比如 ["姓名", "分数"]')


@pytest.mark.parametrize(
    ("rows", "dtypes"),
    [
        ([["a", 1, 1.5, True]], {"c2": "int64", "c3": "float64", "c4": "bool"}),
        ([["a", 1, 2, True], ["b", 2.5, None, 1]], {"c2": "float64", "c3": "int64"}),
        ([[None, "1", 1, False], [None, 2, True, True]], {"c4": "bool"}),
        ([["a"]], {}),
    ],
)
def test_column_types_are_inferred_only_when_every_value_agrees(
    rows: list[list[object]], dtypes: dict[str, str]
) -> None:
    assert infer_dtypes(("c1", "c2", "c3", "c4"), rows) == dtypes


@given(st.lists(st.lists(st.integers(), min_size=1, max_size=1), min_size=1, max_size=5))
def test_an_all_integer_column_is_int64(rows: list[list[object]]) -> None:
    assert infer_dtypes(("n",), rows) == {"n": "int64"}


def test_a_sub_sheet_is_found_by_title_or_old_name() -> None:
    workbook = {"sheets": [{"title": "明细"}, {"sheet_name": "旧"}, "junk"]}

    assert has_sheet_named(workbook, "明细") is True
    assert has_sheet_named(workbook, "旧") is True
    assert has_sheet_named(workbook, "汇总") is False
    assert has_sheet_named({"sheets": "x"}, "明细") is False


def test_failure_markers_are_collected_from_anywhere() -> None:
    reply = {
        "result": "success",
        "status": "done",
        "sheets": [{"status": "partial_success", "warnings": []}, {"errors": ["bad"]}],
        "ok": 3,
    }

    assert failure_markers(reply) == ["status=partial_success", 'errors=["bad"]']
    assert failure_markers({"result": "success", "warnings": None}) == []
    assert failure_markers([{"result": "failed"}]) == ["result=failed"]
    assert failure_markers("text") == []


def test_nested_cells_are_rejected() -> None:
    assert json_rows('[["a", [1]]]') == Err(
        "docs.invalid_request", "单元格只能是文本、数字、布尔或空，不能再嵌套数组或对象"
    )
