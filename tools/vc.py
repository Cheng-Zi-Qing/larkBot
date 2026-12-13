from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="search_meetings",
        area="meetings",
        description="搜索会议记录",
        identity="user",
        label="搜索会议",
        claude_schema=_schema(
            "search_meetings",
            "Search for video conference meetings",
            {
                "start": {"type": "string", "description": "Start datetime (ISO 8601)"},
                "end": {"type": "string", "description": "End datetime (ISO 8601)"},
            },
            ["start", "end"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "vc",
            "+search",
            "--as",
            "user",
            "--format",
            "json",
            "--start",
            i["start"],
            "--end",
            i["end"],
        ],
    )
)
