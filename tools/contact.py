from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="search_user",
        area="contact",
        description="搜索通讯录用户",
        identity="user",
        label="搜索用户",
        claude_schema=_schema(
            "search_user",
            "Search for users in the company directory",
            {
                "query": {"type": "string", "description": "Name or keyword to search"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "contact",
            "+search-user",
            "--as",
            "user",
            "--format",
            "json",
            "--query",
            i["query"],
        ],
    )
)
