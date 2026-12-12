from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="drive_upload",
        description="上传文件到云空间",
        identity="user",
        category="write",
        label="上传文件",
        claude_schema=_schema(
            "drive_upload",
            "Upload a local file to Drive",
            {
                "file": {"type": "string", "description": "Local file path to upload"},
                "folder_token": {"type": "string", "description": "Target folder token (optional)"},
                "name": {"type": "string", "description": "Override filename in Drive (optional)"},
            },
            ["file"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+upload",
            "--as",
            "user",
            "--format",
            "json",
            "--file",
            i["file"],
            *(["--folder-token", i["folder_token"]] if i.get("folder_token") else []),
            *(["--name", i["name"]] if i.get("name") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_download",
        description="从云空间下载文件",
        identity="user",
        label="下载文件",
        claude_schema=_schema(
            "drive_download",
            "Download a file from Drive",
            {
                "file_token": {"type": "string", "description": "File token"},
                "output": {"type": "string", "description": "Local output path (optional)"},
            },
            ["file_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+download",
            "--as",
            "user",
            "--file-token",
            i["file_token"],
            *(["--output", i["output"]] if i.get("output") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_export",
        description="导出云文档为本地文件（docx/pdf等）",
        identity="user",
        label="导出文档",
        claude_schema=_schema(
            "drive_export",
            "Export a cloud document to a local file format",
            {
                "token": {"type": "string", "description": "Document token"},
                "doc_type": {
                    "type": "string",
                    "description": "Source doc type: docx, sheet, bitable, mindnote",
                },
                "file_extension": {
                    "type": "string",
                    "description": "Target format: docx, pdf, xlsx, csv",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Local output directory (optional)",
                },
            },
            ["token", "doc_type", "file_extension"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+export",
            "--as",
            "user",
            "--token",
            i["token"],
            "--doc-type",
            i["doc_type"],
            "--file-extension",
            i["file_extension"],
            *(["--output-dir", i["output_dir"]] if i.get("output_dir") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_import",
        description="导入本地文件为云文档",
        identity="user",
        category="write",
        label="导入文档",
        claude_schema=_schema(
            "drive_import",
            "Import a local file as a cloud document",
            {
                "file": {"type": "string", "description": "Local file path"},
                "folder_token": {"type": "string", "description": "Target folder token"},
                "name": {"type": "string", "description": "Document name in Drive (optional)"},
                "type": {"type": "string", "description": "Import type (optional)"},
            },
            ["file", "folder_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+import",
            "--as",
            "user",
            "--format",
            "json",
            "--file",
            i["file"],
            "--folder-token",
            i["folder_token"],
            *(["--name", i["name"]] if i.get("name") else []),
            *(["--type", i["type"]] if i.get("type") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_create_folder",
        description="在云空间创建文件夹",
        identity="user",
        category="write",
        label="创建文件夹",
        claude_schema=_schema(
            "drive_create_folder",
            "Create a folder in Drive",
            {
                "name": {"type": "string", "description": "Folder name"},
                "folder_token": {
                    "type": "string",
                    "description": "Parent folder token (optional, root if omitted)",
                },
            },
            ["name"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+create-folder",
            "--as",
            "user",
            "--format",
            "json",
            "--name",
            i["name"],
            *(["--folder-token", i["folder_token"]] if i.get("folder_token") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_move",
        description="移动云空间文件/文件夹",
        identity="user",
        category="organize",
        label="移动文件",
        claude_schema=_schema(
            "drive_move",
            "Move a file or folder in Drive",
            {
                "file_token": {"type": "string", "description": "File/folder token to move"},
                "folder_token": {"type": "string", "description": "Destination folder token"},
                "type": {"type": "string", "description": "Object type (optional)"},
            },
            ["file_token", "folder_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+move",
            "--as",
            "user",
            "--format",
            "json",
            "--file-token",
            i["file_token"],
            "--folder-token",
            i["folder_token"],
            *(["--type", i["type"]] if i.get("type") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_delete",
        description="删除云空间文件（危险操作）",
        identity="user",
        category="organize",
        label="删除文件",
        claude_schema=_schema(
            "drive_delete",
            "Delete a file from Drive (DANGEROUS - irreversible)",
            {
                "file_token": {"type": "string", "description": "File token to delete"},
                "type": {"type": "string", "description": "Object type (optional)"},
            },
            ["file_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+delete",
            "--as",
            "user",
            "--format",
            "json",
            "--file-token",
            i["file_token"],
            "--yes",
            *(["--type", i["type"]] if i.get("type") else []),
        ],
    )
)

register(
    ToolDef(
        name="drive_comment",
        description="给云文档添加评论",
        identity="user",
        category="write",
        label="文档评论",
        claude_schema=_schema(
            "drive_comment",
            "Add a comment to a document in Drive",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "content": {"type": "string", "description": "Comment content"},
            },
            ["doc", "content"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+add-comment",
            "--as",
            "user",
            "--format",
            "json",
            "--doc",
            i["doc"],
            "--content",
            i["content"],
        ],
    )
)

register(
    ToolDef(
        name="drive_inspect",
        description="查看云空间文件元信息（类型/权限/token）",
        identity="user",
        label="查看文件信息",
        claude_schema=_schema(
            "drive_inspect",
            "Inspect a Drive file to get metadata, type, and token",
            {
                "url": {"type": "string", "description": "File URL or token"},
                "type": {"type": "string", "description": "Object type hint (optional)"},
            },
            ["url"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+inspect",
            "--as",
            "user",
            "--format",
            "json",
            "--url",
            i["url"],
            *(["--type", i["type"]] if i.get("type") else []),
        ],
    )
)
