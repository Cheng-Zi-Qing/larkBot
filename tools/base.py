from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="read_table",
        area="base",
        description="读取多维表格记录",
        identity="user",
        label="读取多维表格",
        claude_schema=_schema(
            "read_table",
            "Search records in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Bitable app token"},
                "table_id": {"type": "string", "description": "Table ID"},
                "filter": {"type": "string", "description": "Optional filter expression"},
            },
            ["base_token", "table_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-search",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            *(["--filter", i["filter"]] if i.get("filter") else []),
        ],
    )
)

register(
    ToolDef(
        name="write_table",
        area="base",
        description="向多维表格写入记录",
        identity="user",
        category="write",
        label="写入多维表格",
        claude_schema=_schema(
            "write_table",
            "Create records in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Bitable app token"},
                "table_id": {"type": "string", "description": "Table ID"},
                "records": {"type": "string", "description": "JSON array of records to create"},
            },
            ["base_token", "table_id", "records"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-create",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--records",
            i["records"],
        ],
    )
)

register(
    ToolDef(
        name="query_table",
        area="base",
        description="查询多维表格数据",
        identity="user",
        label="查询多维表格",
        claude_schema=_schema(
            "query_table",
            "Run a data query on a Bitable table",
            {
                "base_token": {"type": "string", "description": "Bitable app token"},
                "table_id": {"type": "string", "description": "Table ID"},
                "query": {"type": "string", "description": "Query expression"},
            },
            ["base_token", "table_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+data-query",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            *(["--query", i["query"]] if i.get("query") else []),
        ],
    )
)

register(
    ToolDef(
        name="base_create",
        area="base",
        description="创建多维表格应用",
        identity="user",
        category="write",
        label="创建多维表格",
        claude_schema=_schema(
            "base_create",
            "Create a new Bitable base",
            {
                "name": {"type": "string", "description": "Base name"},
                "folder_token": {"type": "string", "description": "Folder token (optional)"},
            },
            ["name"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+base-create",
            "--as",
            "user",
            "--name",
            i["name"],
            *(["--folder-token", i["folder_token"]] if i.get("folder_token") else []),
        ],
    )
)

register(
    ToolDef(
        name="base_get",
        area="base",
        description="获取多维表格应用信息",
        identity="user",
        label="查看多维表格信息",
        claude_schema=_schema(
            "base_get",
            "Get metadata of a Bitable base",
            {
                "base_token": {"type": "string", "description": "Base token"},
            },
            ["base_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+base-get",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
        ],
    )
)

register(
    ToolDef(
        name="table_list",
        area="base",
        description="列出多维表格中的数据表",
        identity="user",
        label="列出数据表",
        claude_schema=_schema(
            "table_list",
            "List tables in a Bitable base",
            {
                "base_token": {"type": "string", "description": "Base token"},
            },
            ["base_token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+table-list",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
        ],
    )
)

register(
    ToolDef(
        name="table_create",
        area="base",
        description="在多维表格中创建数据表",
        identity="user",
        category="write",
        label="创建数据表",
        claude_schema=_schema(
            "table_create",
            "Create a table in a Bitable base",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "name": {"type": "string", "description": "Table name"},
                "fields": {
                    "type": "string",
                    "description": "Field definitions JSON array (optional)",
                },
            },
            ["base_token", "name"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+table-create",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--name",
            i["name"],
            *(["--fields", i["fields"]] if i.get("fields") else []),
        ],
    )
)

register(
    ToolDef(
        name="field_list",
        area="base",
        description="列出数据表的字段",
        identity="user",
        label="列出字段",
        claude_schema=_schema(
            "field_list",
            "List fields (columns) in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
            },
            ["base_token", "table_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+field-list",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
        ],
    )
)

register(
    ToolDef(
        name="field_create",
        area="base",
        description="在数据表中创建字段",
        identity="user",
        category="write",
        label="创建字段",
        claude_schema=_schema(
            "field_create",
            "Create a field (column) in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "json": {
                    "type": "string",
                    "description": 'Field property JSON, e.g. {"name":"Status","type":"text"}',
                },
            },
            ["base_token", "table_id", "json"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+field-create",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--json",
            i["json"],
        ],
    )
)

register(
    ToolDef(
        name="record_get",
        area="base",
        description="按 ID 获取多维表格记录",
        identity="user",
        label="获取记录",
        claude_schema=_schema(
            "record_get",
            "Get one or more records by ID",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "record_id": {
                    "type": "string",
                    "description": "Record ID (or comma-separated IDs)",
                },
            },
            ["base_token", "table_id", "record_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-get",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--record-id",
            i["record_id"],
        ],
    )
)

register(
    ToolDef(
        name="record_list",
        area="base",
        description="分页列出多维表格记录",
        identity="user",
        label="列出记录",
        claude_schema=_schema(
            "record_list",
            "List records in a Bitable table (paginated)",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "view_id": {"type": "string", "description": "View ID or name (optional)"},
                "limit": {"type": "integer", "description": "Page size, 1-200 (default 100)"},
            },
            ["base_token", "table_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-list",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            *(["--view-id", i["view_id"]] if i.get("view_id") else []),
            *(["--limit", str(i["limit"])] if i.get("limit") else []),
        ],
    )
)

register(
    ToolDef(
        name="record_batch_create",
        area="base",
        description="批量创建多维表格记录",
        identity="user",
        category="write",
        label="批量创建记录",
        claude_schema=_schema(
            "record_batch_create",
            "Batch create records in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "json": {
                    "type": "string",
                    "description": 'Batch JSON, e.g. {"fields":["Title","Status"],"rows":[["A","Open"]]}',
                },
            },
            ["base_token", "table_id", "json"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-batch-create",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--json",
            i["json"],
        ],
    )
)

register(
    ToolDef(
        name="record_batch_update",
        area="base",
        description="批量更新多维表格记录",
        identity="user",
        category="write",
        label="批量更新记录",
        claude_schema=_schema(
            "record_batch_update",
            "Batch update records in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "json": {
                    "type": "string",
                    "description": 'Update JSON, e.g. {"record_id_list":["recXXX"],"patch":{"Status":"Done"}}',
                },
            },
            ["base_token", "table_id", "json"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-batch-update",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--json",
            i["json"],
        ],
    )
)

register(
    ToolDef(
        name="record_upsert",
        area="base",
        description="创建或更新多维表格记录",
        identity="user",
        category="write",
        label="更新插入记录",
        claude_schema=_schema(
            "record_upsert",
            "Create or update a single record (upsert)",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "json": {"type": "string", "description": 'Record JSON, e.g. {"Name":"Alice"}'},
                "record_id": {
                    "type": "string",
                    "description": "Record ID for update (omit to create)",
                },
            },
            ["base_token", "table_id", "json"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-upsert",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--json",
            i["json"],
            *(["--record-id", i["record_id"]] if i.get("record_id") else []),
        ],
    )
)

register(
    ToolDef(
        name="record_delete",
        area="base",
        description="删除多维表格记录（危险操作）",
        identity="user",
        category="organize",
        label="删除记录",
        claude_schema=_schema(
            "record_delete",
            "Delete one or more records by ID (DANGEROUS)",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "record_id": {"type": "string", "description": "Record ID(s), comma-separated"},
            },
            ["base_token", "table_id", "record_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-delete",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--record-id",
            i["record_id"],
            "--yes",
        ],
    )
)

register(
    ToolDef(
        name="record_upload_attachment",
        area="base",
        description="上传附件到多维表格记录",
        identity="user",
        category="write",
        label="上传附件",
        claude_schema=_schema(
            "record_upload_attachment",
            "Upload files to a Bitable attachment field",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
                "record_id": {"type": "string", "description": "Record ID"},
                "field_id": {"type": "string", "description": "Attachment field ID or name"},
                "file": {"type": "string", "description": "Local file path"},
            },
            ["base_token", "table_id", "record_id", "field_id", "file"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+record-upload-attachment",
            "--as",
            "user",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
            "--record-id",
            i["record_id"],
            "--field-id",
            i["field_id"],
            "--file",
            i["file"],
        ],
    )
)

register(
    ToolDef(
        name="view_list",
        area="base",
        description="列出数据表的视图",
        identity="user",
        label="列出视图",
        claude_schema=_schema(
            "view_list",
            "List views in a Bitable table",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "table_id": {"type": "string", "description": "Table ID or name"},
            },
            ["base_token", "table_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+view-list",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--table-id",
            i["table_id"],
        ],
    )
)

register(
    ToolDef(
        name="data_query",
        area="base",
        description="用 JSON DSL 查询多维表格（聚合/过滤/排序）",
        identity="user",
        label="数据查询",
        claude_schema=_schema(
            "data_query",
            "Query Bitable data with JSON DSL (aggregation, filter, sort)",
            {
                "base_token": {"type": "string", "description": "Base token"},
                "dsl": {"type": "string", "description": "Query JSON DSL (LiteQuery Protocol)"},
            },
            ["base_token", "dsl"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "base",
            "+data-query",
            "--as",
            "user",
            "--format",
            "json",
            "--base-token",
            i["base_token"],
            "--dsl",
            i["dsl"],
        ],
    )
)
