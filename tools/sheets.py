from __future__ import annotations

from docs_access import sheet_tools as docs_access_sheets
from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="read_sheet",
        area="sheets",
        description="读取电子表格数据",
        identity="user",
        label="读取电子表格",
        claude_schema=_schema(
            "read_sheet",
            "Read data from a spreadsheet",
            {
                "spreadsheet_token": {"type": "string", "description": "Spreadsheet token"},
                "sheet_id": {"type": "string", "description": "Sheet ID"},
                "range": {"type": "string", "description": "Optional cell range (e.g. A1:D10)"},
            },
            ["spreadsheet_token", "sheet_id"],
        ),
        python_func=docs_access_sheets.read_sheet,
    )
)

register(
    ToolDef(
        name="create_sheet",
        area="sheets",
        description="创建电子表格",
        identity="user",
        category="write",
        label="创建电子表格",
        claude_schema=_schema(
            "create_sheet",
            "Create a spreadsheet with optional headers and data",
            {
                "title": {"type": "string", "description": "Spreadsheet title"},
                "headers": {
                    "type": "string",
                    "description": 'Optional: header row as JSON array, e.g. ["Name","Age"]',
                },
                "data": {
                    "type": "string",
                    "description": "Optional: initial data as JSON 2D array",
                },
                "folder_token": {"type": "string", "description": "Optional: target folder token"},
            },
            ["title"],
        ),
        python_func=docs_access_sheets.create_sheet,
    )
)

register(
    ToolDef(
        name="append_sheet",
        area="sheets",
        description="向电子表格追加行",
        identity="user",
        category="write",
        label="追加表格数据",
        claude_schema=_schema(
            "append_sheet",
            "Append rows to a spreadsheet",
            {
                "spreadsheet_token": {"type": "string", "description": "Spreadsheet token"},
                "sheet_id": {"type": "string", "description": "Sheet ID"},
                "range": {"type": "string", "description": "Append range, e.g. A1:D1"},
                "values": {"type": "string", "description": "2D array JSON of row values"},
            },
            ["spreadsheet_token", "sheet_id", "range", "values"],
        ),
        python_func=docs_access_sheets.append_sheet,
    )
)

register(
    ToolDef(
        name="find_sheet",
        area="sheets",
        description="在电子表格中查找单元格",
        identity="user",
        label="查找表格数据",
        claude_schema=_schema(
            "find_sheet",
            "Find cells in a spreadsheet by keyword",
            {
                "spreadsheet_token": {"type": "string", "description": "Spreadsheet token"},
                "sheet_id": {"type": "string", "description": "Sheet ID"},
                "find": {"type": "string", "description": "Search text"},
                "range": {"type": "string", "description": "Optional: search range (e.g. A1:D100)"},
            },
            ["spreadsheet_token", "sheet_id", "find"],
        ),
        python_func=docs_access_sheets.find_sheet,
    )
)

_SHEET = {"type": "string", "description": "Spreadsheet URL or token"}
_SHEET_NAME = {"type": "string", "description": "Sub-sheet name (created if missing on write)"}
_SHEET_ID = {"type": "string", "description": "Sub-sheet ID (alternative to sheet_name)"}
_TABLE = {
    "columns": {"type": "array", "items": {"type": "string"}, "description": "Column names"},
    "data": {
        "type": "array",
        "items": {"type": "array"},
        "description": "Rows; each row has one value per column (text, number, bool or null)",
    },
    "dtypes": {
        "type": "object",
        "description": (
            "Column → pandas dtype: int64/float64 for numbers, datetime64[ns] for dates "
            "(values as yyyy-mm-dd), bool; other columns stay text"
        ),
    },
    "formats": {
        "type": "object",
        "description": "Column → number format, e.g. #,##0.00 or 0.0% or yyyy-mm",
    },
}

register(
    ToolDef(
        name="sheet_read",
        area="sheets",
        description="按范围读飞书电子表格，返回带列名和类型的表；不给子表就读全部子表",
        identity="user",
        label="读取表格",
        claude_schema=_schema(
            "sheet_read",
            "Read a Lark spreadsheet as typed tables (columns plus rows), optionally one "
            "sub-sheet and an A1 range",
            {
                "sheet": _SHEET,
                "sheet_name": _SHEET_NAME,
                "sheet_id": _SHEET_ID,
                "range": {"type": "string", "description": "A1 range, e.g. A1:F30"},
            },
            ["sheet"],
        ),
        python_func=docs_access_sheets.sheet_read,
    )
)

register(
    ToolDef(
        name="sheet_write",
        area="sheets",
        description=(
            "把一张带类型的表写进飞书电子表格的子表：数字、日期保持原类型，可指定数字格式。"
            "mode=append 追加到已有子表的数据下面（不写表头，子表必须已存在）；"
            "overwrite（默认）从 start_cell 起覆盖，带表头，子表不存在会新建"
        ),
        identity="user",
        category="write",
        label="写入表格",
        claude_schema=_schema(
            "sheet_write",
            "Write a typed table into a sub-sheet of a Lark spreadsheet. Numbers and dates "
            "keep their types. mode=append adds rows below the data of an existing sub-sheet, "
            "without a header; overwrite (default) writes header and rows from start_cell, "
            "replacing what is there, and creates the sub-sheet if missing.",
            {
                "sheet": _SHEET,
                "sheet_name": _SHEET_NAME,
                **_TABLE,
                "mode": {"type": "string", "enum": ["overwrite", "append"]},
                "start_cell": {"type": "string", "description": "Top-left cell, default A1"},
            },
            ["sheet", "sheet_name", "columns", "data"],
        ),
        python_func=docs_access_sheets.sheet_write,
    )
)

register(
    ToolDef(
        name="sheet_create",
        area="sheets",
        description="新建飞书电子表格，可以同时写入一张带类型的表（分析结果直接交付成表格）",
        identity="user",
        category="write",
        label="新建表格",
        claude_schema=_schema(
            "sheet_create",
            "Create a Lark spreadsheet, optionally filled with one typed table",
            {
                "title": {"type": "string", "description": "Spreadsheet title"},
                "sheet_name": {"type": "string", "description": "Sub-sheet name, default Sheet1"},
                **_TABLE,
                "folder_token": {"type": "string", "description": "Target folder token"},
            },
            ["title"],
        ),
        python_func=docs_access_sheets.sheet_create,
    )
)

register(
    ToolDef(
        name="sheet_chart",
        area="sheets",
        description="按数据范围在飞书电子表格里生成基础图表（柱状、折线、饼图等），数据范围含表头",
        identity="user",
        category="write",
        label="生成图表",
        claude_schema=_schema(
            "sheet_chart",
            "Create a basic chart in a Lark spreadsheet from a data range that includes headers; "
            "the first column is the category axis",
            {
                "sheet": _SHEET,
                "sheet_name": _SHEET_NAME,
                "sheet_id": _SHEET_ID,
                "data_range": {"type": "string", "description": "A1 range with headers"},
                "chart_type": {
                    "type": "string",
                    "enum": [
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
                    ],
                },
                "title": {"type": "string", "description": "Chart title"},
            },
            ["sheet", "data_range", "chart_type"],
        ),
        python_func=docs_access_sheets.sheet_chart,
    )
)
