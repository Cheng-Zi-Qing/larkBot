from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="create_markdown",
        area="markdown",
        description="创建 Markdown 云文档",
        identity="user",
        category="write",
        label="创建 Markdown",
        claude_schema=_schema(
            "create_markdown",
            "Create a new Markdown document in Drive",
            {
                "content": {"type": "string", "description": "Markdown content"},
                "name": {"type": "string", "description": "Document name"},
                "folder_token": {"type": "string", "description": "Target folder token (optional)"},
            },
            ["content", "name"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "markdown",
            "+create",
            "--as",
            "user",
            "--format",
            "json",
            "--content",
            i["content"],
            "--name",
            i["name"],
            *(["--folder-token", i["folder_token"]] if i.get("folder_token") else []),
        ],
    )
)

register(
    ToolDef(
        name="read_markdown",
        area="markdown",
        description="读取 Markdown 云文档原始内容",
        identity="user",
        label="读取 Markdown",
        claude_schema=_schema(
            "read_markdown",
            "Fetch the raw Markdown content of a document",
            {
                "file_token": {"type": "string", "description": "Markdown file token"},
            },
            ["file_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "markdown",
            "+fetch",
            "--as",
            "user",
            "--file-token",
            i["file_token"],
        ],
    )
)

register(
    ToolDef(
        name="overwrite_markdown",
        area="markdown",
        description="覆写 Markdown 云文档全部内容",
        identity="user",
        category="write",
        label="覆写 Markdown",
        claude_schema=_schema(
            "overwrite_markdown",
            "Overwrite the entire content of a Markdown document",
            {
                "file_token": {"type": "string", "description": "Markdown file token"},
                "content": {"type": "string", "description": "New Markdown content"},
            },
            ["file_token", "content"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "markdown",
            "+overwrite",
            "--as",
            "user",
            "--format",
            "json",
            "--file-token",
            i["file_token"],
            "--content",
            i["content"],
        ],
    )
)

register(
    ToolDef(
        name="patch_markdown",
        area="markdown",
        description="局部替换 Markdown 云文档内容（按模式匹配替换）",
        identity="user",
        category="write",
        label="修改 Markdown",
        claude_schema=_schema(
            "patch_markdown",
            "Patch a Markdown document by replacing matched text",
            {
                "file_token": {"type": "string", "description": "Markdown file token"},
                "pattern": {"type": "string", "description": "Text or regex pattern to match"},
                "content": {"type": "string", "description": "Replacement content"},
                "regex": {
                    "type": "boolean",
                    "description": "Treat pattern as regex (default false)",
                },
            },
            ["file_token", "pattern", "content"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "markdown",
            "+patch",
            "--as",
            "user",
            "--format",
            "json",
            "--file-token",
            i["file_token"],
            "--pattern",
            i["pattern"],
            "--content",
            i["content"],
            *(["--regex"] if i.get("regex") else []),
        ],
    )
)
