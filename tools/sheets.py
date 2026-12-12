from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="read_sheet",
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
        build_command=lambda i: [
            "lark-cli",
            "sheets",
            "+read",
            "--as",
            "user",
            "--format",
            "json",
            "--spreadsheet-token",
            i["spreadsheet_token"],
            "--sheet-id",
            i["sheet_id"],
            *(["--range", i["range"]] if i.get("range") else []),
        ],
    )
)

register(
    ToolDef(
        name="create_sheet",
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
        build_command=lambda i: [
            "lark-cli",
            "sheets",
            "+create",
            "--as",
            "user",
            "--title",
            i["title"],
            *(["--headers", i["headers"]] if i.get("headers") else []),
            *(["--data", i["data"]] if i.get("data") else []),
            *(["--folder-token", i["folder_token"]] if i.get("folder_token") else []),
        ],
    )
)

register(
    ToolDef(
        name="append_sheet",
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
        build_command=lambda i: [
            "lark-cli",
            "sheets",
            "+append",
            "--as",
            "user",
            "--spreadsheet-token",
            i["spreadsheet_token"],
            "--sheet-id",
            i["sheet_id"],
            "--range",
            i["range"],
            "--values",
            i["values"],
        ],
    )
)

register(
    ToolDef(
        name="find_sheet",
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
        build_command=lambda i: [
            "lark-cli",
            "sheets",
            "+find",
            "--as",
            "user",
            "--spreadsheet-token",
            i["spreadsheet_token"],
            "--sheet-id",
            i["sheet_id"],
            "--find",
            i["find"],
            *(["--range", i["range"]] if i.get("range") else []),
        ],
    )
)
