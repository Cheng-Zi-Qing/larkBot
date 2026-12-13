from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from docs_access import tools as doc_tools
from docs_access.gateway import LarkDocs
from docs_access.sheets import (
    CHART_TYPES,
    Table,
    cells_search_argv,
    chart_argv,
    failure_markers,
    has_sheet_named,
    infer_dtypes,
    json_row,
    json_rows,
    parse_table,
    range_start,
    sheet_title,
    table_get_argv,
    table_put_argv,
    workbook_create_argv,
    workbook_info_argv,
)
from docs_access.tools import DocToolError
from shared.result import Err, Result

CHART_TYPES_HINT = "column、bar、line、area、pie、scatter、combo、radar、bubble、waterfall、pareto"
DEFAULT_SHEET_NAME = "Sheet1"


def sheet_read(tool_input: Mapping[str, object]) -> str:
    return read_table(tool_input, docs=doc_tools._Defaults.docs)


def sheet_write(tool_input: Mapping[str, object]) -> str:
    return write_table(tool_input, docs=doc_tools._Defaults.docs)


def sheet_create(tool_input: Mapping[str, object]) -> str:
    return create_workbook(tool_input, docs=doc_tools._Defaults.docs)


def sheet_chart(tool_input: Mapping[str, object]) -> str:
    return create_chart(tool_input, docs=doc_tools._Defaults.docs)


def read_sheet(tool_input: Mapping[str, object]) -> str:
    return read_legacy_sheet(tool_input, docs=doc_tools._Defaults.docs)


def create_sheet(tool_input: Mapping[str, object]) -> str:
    return create_legacy_sheet(tool_input, docs=doc_tools._Defaults.docs)


def append_sheet(tool_input: Mapping[str, object]) -> str:
    return append_legacy_rows(tool_input, docs=doc_tools._Defaults.docs)


def find_sheet(tool_input: Mapping[str, object]) -> str:
    return find_legacy_cells(tool_input, docs=doc_tools._Defaults.docs)


def read_table(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    argv = table_get_argv(
        _required(tool_input, "sheet"),
        sheet_id=_text(tool_input, "sheet_id"),
        sheet_name=_text(tool_input, "sheet_name"),
        cell_range=_text(tool_input, "range"),
    )
    return _dump(_accepted(docs.call(argv)))


def write_table(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    sheet = _required(tool_input, "sheet")
    table = _accepted(parse_table(tool_input))
    if table.mode == "append":
        workbook = _accepted(docs.call(workbook_info_argv(sheet)))
        if not has_sheet_named(workbook, table.name):
            raise DocToolError(
                f"表格里没有叫「{table.name}」的子表。追加只能加到已有子表下面；"
                "要新建子表，用 mode=overwrite（会带表头）"
            )
    return _dump(_written(_accepted(docs.call(table_put_argv(sheet, [table])))))


def create_workbook(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    title = _required(tool_input, "title")
    folder_token = _text(tool_input, "folder_token")
    tables: list[Table] = []
    if tool_input.get("columns") is not None:
        tables.append(_accepted(parse_table(tool_input, default_name=DEFAULT_SHEET_NAME)))
    argv = workbook_create_argv(title, tables=tables, folder_token=folder_token)
    return _dump(_written(_accepted(docs.call(argv))))


def create_chart(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    sheet = _required(tool_input, "sheet")
    chart_type = _required(tool_input, "chart_type")
    if chart_type not in CHART_TYPES:
        raise DocToolError(f"chart_type 只能是 {CHART_TYPES_HINT}")
    argv = chart_argv(
        sheet,
        data_range=_required(tool_input, "data_range"),
        chart_type=chart_type,
        sheet_id=_text(tool_input, "sheet_id"),
        sheet_name=_text(tool_input, "sheet_name"),
        title=_text(tool_input, "title"),
    )
    return _dump(_accepted(docs.call(argv)))


def read_legacy_sheet(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    argv = table_get_argv(
        _required(tool_input, "spreadsheet_token"),
        sheet_id=_required(tool_input, "sheet_id"),
        cell_range=_text(tool_input, "range"),
    )
    return _dump(_accepted(docs.call(argv)))


def create_legacy_sheet(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    title = _required(tool_input, "title")
    headers = _accepted(json_row(tool_input["headers"])) if tool_input.get("headers") else []
    rows = _accepted(json_rows(tool_input["data"])) if tool_input.get("data") else []
    values = [headers, *rows] if headers else rows
    argv = workbook_create_argv(
        title, values=values, folder_token=_text(tool_input, "folder_token")
    )
    return _dump(_written(_accepted(docs.call(argv))))


def append_legacy_rows(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    sheet = _required(tool_input, "spreadsheet_token")
    sheet_id = _required(tool_input, "sheet_id")
    rows = _accepted(json_rows(tool_input.get("values")))
    if not rows:
        raise DocToolError("values 是空的，没有要追加的行")
    name = sheet_title(_accepted(docs.call(workbook_info_argv(sheet))), sheet_id)
    if not name:
        raise DocToolError(f"表格里没有 sheet_id 为 {sheet_id} 的子表")
    width = max(len(row) for row in rows)
    columns = tuple(f"col{index}" for index in range(1, width + 1))
    padded = tuple(tuple([*row, *([None] * (width - len(row)))]) for row in rows)
    table = Table(
        name=name,
        columns=columns,
        data=padded,
        dtypes=infer_dtypes(columns, padded),
        mode="append",
        start_cell=range_start(_text(tool_input, "range")),
        header=False,
    )
    return _dump(_written(_accepted(docs.call(table_put_argv(sheet, [table])))))


def find_legacy_cells(tool_input: Mapping[str, object], *, docs: LarkDocs) -> str:
    argv = cells_search_argv(
        _required(tool_input, "spreadsheet_token"),
        _required(tool_input, "find"),
        sheet_id=_required(tool_input, "sheet_id"),
        cell_range=_text(tool_input, "range"),
    )
    return _dump(_accepted(docs.call(argv)))


def _written(data: dict[str, Any]) -> dict[str, Any]:
    problems = failure_markers(data)
    if problems:
        raise DocToolError(f"表格写入没有完全成功（{'；'.join(problems)}），先读一遍表格核对")
    return data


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
