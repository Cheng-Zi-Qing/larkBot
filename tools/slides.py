from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="create_slides",
        area="slides",
        description="创建演示文稿",
        identity="user",
        category="write",
        label="创建演示文稿",
        claude_schema=_schema(
            "create_slides",
            "Create a new slide deck",
            {
                "title": {"type": "string", "description": "Presentation title"},
                "slides": {
                    "type": "string",
                    "description": "Slides content (JSON array or structured text)",
                },
            },
            ["title"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "slides",
            "+create",
            "--as",
            "user",
            "--format",
            "json",
            "--title",
            i["title"],
            *(["--slides", i["slides"]] if i.get("slides") else []),
        ],
    )
)
