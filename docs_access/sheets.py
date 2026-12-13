from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from shared.lark_cli import literal_value
from shared.result import Err, Ok, Result

INVALID_REQUEST = "docs.invalid_request"
WRITE_MODES = ("overwrite", "append")
CHART_TYPES = (
    "column",
    "bar",
    "line",
    "area",
    "pie",
    "scatter",
    "combo",
    "radar",
    "bubble",
    "waterfall",
    "pareto",
)
CELL = re.compile(r"^[A-Z]{1,3}[1-9][0-9]*$")
RANGE_START = re.compile(r"^([A-Z]{1,3})([1-9][0-9]*)?")
READ_MAX_CHARS = 20_000
STATUS_KEYS = frozenset({"result", "status"})
SUCCESS_STATUSES = frozenset({"success", "ok", "done"})
PROBLEM_KEYS = frozenset({"warnings", "formula_errors", "failed_ranges", "errors"})


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[str, ...]
    data: tuple[tuple[object, ...], ...]
    dtypes: Mapping[str, str] = field(default_factory=dict)
    formats: Mapping[str, str] = field(default_factory=dict)
    mode: str = "overwrite"
    start_cell: str = ""
    header: bool | None = None

    def as_json(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "name": self.name,
            "columns": list(self.columns),
            "data": [list(row) for row in self.data],
            "mode": self.mode,
        }
        if self.dtypes:
            item["dtypes"] = dict(self.dtypes)
        if self.formats:
            item["formats"] = dict(self.formats)
        if self.start_cell:
            item["start_cell"] = self.start_cell
        if self.header is not None:
            item["header"] = self.header
        return item


def parse_table(tool_input: Mapping[str, object], *, default_name: str = "") -> Result[Table]:
    columns = _json_value(tool_input.get("columns"))
    data = _json_value(tool_input.get("data"))
    dtypes = _json_value(tool_input.get("dtypes")) or {}
    formats = _json_value(tool_input.get("formats")) or {}
    name = _text(tool_input, "sheet_name") or default_name
    mode = _text(tool_input, "mode") or "overwrite"
    start_cell = _text(tool_input, "start_cell").upper()
    problem = _table_problem(columns, data, name=name, mode=mode, start_cell=start_cell)
    problem = problem or _mapping_problem(dtypes, "dtypes") or _mapping_problem(formats, "formats")
    if problem:
        return Err(INVALID_REQUEST, problem)
    if not (isinstance(columns, list) and isinstance(data, list)):
        return Err(INVALID_REQUEST, "表格参数格式不对")
    if not (isinstance(dtypes, dict) and isinstance(formats, dict)):
        return Err(INVALID_REQUEST, "表格参数格式不对")
    return Ok(
        Table(
            name=name,
            columns=tuple(str(column) for column in columns),
            data=tuple(tuple(row) for row in data),
            dtypes={str(k): str(v) for k, v in dtypes.items()},
            formats={str(k): str(v) for k, v in formats.items()},
            mode=mode,
            start_cell=start_cell,
        )
    )


def _table_problem(columns: object, data: object, *, name: str, mode: str, start_cell: str) -> str:
    checks = (
        (not name, "缺少 sheet_name（子表名，不存在会新建）"),
        (
            not isinstance(columns, list)
            or not columns
            or not all(isinstance(c, str) for c in columns),
            "columns 要是非空的列名数组",
        ),
        (isinstance(columns, list) and len(set(columns)) != len(columns), "columns 里有重复的列名"),
        (not isinstance(data, list), "data 要是二维数组（每行一个数组）"),
        (mode not in WRITE_MODES, "mode 只能是 overwrite 或 append"),
        (bool(start_cell) and not CELL.match(start_cell), "start_cell 要是单个单元格，比如 A1"),
    )
    failed = next((message for broken, message in checks if broken), "")
    if failed or not isinstance(columns, list) or not isinstance(data, list):
        return failed
    width = len(columns)
    for index, row in enumerate(data, 1):
        if not isinstance(row, list) or len(row) != width:
            return f"data 第 {index} 行要有 {width} 个值，和 columns 对应"
        if any(isinstance(cell, dict | list) for cell in row):
            return f"data 第 {index} 行里有嵌套的值，单元格只能是文本、数字、布尔或空"
    return ""


def _mapping_problem(value: object, key: str) -> str:
    if not isinstance(value, dict):
        return f"{key} 要是「列名 → 值」的对象"
    return ""


def locator(sheet: str) -> list[str]:
    if sheet.startswith(("http://", "https://")):
        return ["--url", sheet]
    return ["--spreadsheet-token", sheet]


def subsheet(*, sheet_id: str = "", sheet_name: str = "") -> list[str]:
    if sheet_id:
        return ["--sheet-id", sheet_id]
    if sheet_name:
        return ["--sheet-name", literal_value(sheet_name)]
    return []


def table_get_argv(
    sheet: str, *, sheet_id: str = "", sheet_name: str = "", cell_range: str = ""
) -> list[str]:
    argv = ["lark-cli", "sheets", "+table-get", "--as", "user", *locator(sheet)]
    argv += subsheet(sheet_id=sheet_id, sheet_name=sheet_name)
    argv += ["--range", cell_range] if cell_range else []
    return [*argv, "--max-chars", str(READ_MAX_CHARS)]


def table_put_argv(sheet: str, tables: Sequence[Table]) -> list[str]:
    payload = json.dumps({"sheets": [table.as_json() for table in tables]}, ensure_ascii=False)
    return [
        "lark-cli",
        "sheets",
        "+table-put",
        "--as",
        "user",
        *locator(sheet),
        "--sheets",
        payload,
    ]


def workbook_create_argv(
    title: str,
    *,
    tables: Sequence[Table] = (),
    values: Sequence[Sequence[object]] = (),
    folder_token: str = "",
) -> list[str]:
    argv = ["lark-cli", "sheets", "+workbook-create", "--as", "user", "--title"]
    argv.append(literal_value(title))
    if tables:
        payload = {"sheets": [table.as_json() for table in tables]}
        argv += ["--sheets", json.dumps(payload, ensure_ascii=False)]
    elif values:
        argv += ["--values", json.dumps([list(row) for row in values], ensure_ascii=False)]
    return argv + (["--folder-token", folder_token] if folder_token else [])


def workbook_info_argv(sheet: str) -> list[str]:
    return ["lark-cli", "sheets", "+workbook-info", "--as", "user", *locator(sheet)]


def chart_argv(
    sheet: str,
    *,
    data_range: str,
    chart_type: str,
    sheet_id: str = "",
    sheet_name: str = "",
    title: str = "",
) -> list[str]:
    argv = ["lark-cli", "sheets", "+chart-create-basic", "--as", "user", *locator(sheet)]
    argv += subsheet(sheet_id=sheet_id, sheet_name=sheet_name)
    argv += ["--data-range", data_range, "--chart-type", chart_type, "--data-labels", "value"]
    if chart_type == "pie":
        argv += ["--legend-position", "bottom"]
    return argv + (["--title", literal_value(title)] if title else [])


def cells_search_argv(
    sheet: str, find: str, *, sheet_id: str = "", sheet_name: str = "", cell_range: str = ""
) -> list[str]:
    argv = ["lark-cli", "sheets", "+cells-search", "--as", "user", *locator(sheet)]
    argv += subsheet(sheet_id=sheet_id, sheet_name=sheet_name)
    argv += ["--find", literal_value(find)]
    return argv + (["--range", cell_range] if cell_range else [])


def infer_dtypes(columns: Sequence[str], rows: Sequence[Sequence[object]]) -> dict[str, str]:
    dtypes: dict[str, str] = {}
    for index, column in enumerate(columns):
        values = [row[index] for row in rows if index < len(row) and row[index] is not None]
        dtype = _common_dtype(values)
        if dtype:
            dtypes[column] = dtype
    return dtypes


def _common_dtype(values: Sequence[object]) -> str:
    if not values:
        return ""
    if all(isinstance(value, bool) for value in values):
        return "bool"
    if any(isinstance(value, bool) for value in values):
        return ""
    if all(isinstance(value, int) for value in values):
        return "int64"
    if all(isinstance(value, int | float) for value in values):
        return "float64"
    return ""


def has_sheet_named(workbook: Mapping[str, Any], name: str) -> bool:
    sheets = workbook.get("sheets")
    return any(
        isinstance(entry, dict) and name in (entry.get("title"), entry.get("sheet_name"))
        for entry in (sheets if isinstance(sheets, list) else [])
    )


def failure_markers(reply: object) -> list[str]:
    found: list[str] = []
    _collect_failures(reply, found)
    return found


def _collect_failures(node: object, found: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect_failures(item, found)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key in STATUS_KEYS and isinstance(value, str) and value not in SUCCESS_STATUSES:
            found.append(f"{key}={value}")
        elif key in PROBLEM_KEYS and value:
            found.append(f"{key}={json.dumps(value, ensure_ascii=False)[:200]}")
        else:
            _collect_failures(value, found)


def sheet_title(workbook: Mapping[str, Any], sheet_id: str) -> str:
    sheets = workbook.get("sheets")
    for entry in sheets if isinstance(sheets, list) else []:
        if isinstance(entry, dict) and entry.get("sheet_id") == sheet_id:
            title = entry.get("title") or entry.get("sheet_name")
            return title if isinstance(title, str) else ""
    return ""


def range_start(cell_range: str) -> str:
    found = RANGE_START.match(cell_range.rsplit("!", 1)[-1].strip().upper())
    return f"{found.group(1)}{found.group(2) or 1}" if found else "A1"


def json_rows(value: object) -> Result[list[list[object]]]:
    rows = _json_value(value)
    if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
        return Err(INVALID_REQUEST, '要是二维数组，比如 [["张三", 95]]')
    if any(isinstance(cell, dict | list) for row in rows for cell in row):
        return Err(INVALID_REQUEST, "单元格只能是文本、数字、布尔或空，不能再嵌套数组或对象")
    return Ok([list(row) for row in rows])


def json_row(value: object) -> Result[list[object]]:
    row = _json_value(value)
    if not isinstance(row, list):
        return Err(INVALID_REQUEST, '要是数组，比如 ["姓名", "分数"]')
    return Ok(list(row))


def _json_value(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        parsed: object = json.loads(value)
    except json.JSONDecodeError:
        return value
    return parsed


def _text(tool_input: Mapping[str, object], key: str) -> str:
    value = tool_input.get(key)
    return value.strip() if isinstance(value, str) else ""
