from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="wiki_list_spaces",
        description="列出知识库空间",
        identity="user",
        label="列出知识库",
        claude_schema=_schema(
            "wiki_list_spaces",
            "List available wiki spaces",
            {
                "page_size": {"type": "integer", "description": "Results per page (optional)"},
            },
            [],
        ),
        build_command=lambda i: [
            "lark-cli",
            "wiki",
            "+space-list",
            "--as",
            "user",
            "--format",
            "json",
            "--page-all",
            *(["--page-size", str(i["page_size"])] if i.get("page_size") else []),
        ],
    )
)

register(
    ToolDef(
        name="wiki_create_node",
        description="在知识库中创建节点",
        identity="user",
        category="write",
        label="创建知识库节点",
        claude_schema=_schema(
            "wiki_create_node",
            "Create a new node in a wiki space",
            {
                "space_id": {"type": "string", "description": "Wiki space ID"},
                "title": {"type": "string", "description": "Node title"},
                "parent_node_token": {
                    "type": "string",
                    "description": "Parent node token (optional, root if omitted)",
                },
                "obj_type": {"type": "string", "description": "Object type (optional)"},
            },
            ["space_id", "title"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "wiki",
            "+node-create",
            "--as",
            "user",
            "--format",
            "json",
            "--space-id",
            i["space_id"],
            "--title",
            i["title"],
            *(
                ["--parent-node-token", i["parent_node_token"]]
                if i.get("parent_node_token")
                else []
            ),
            *(["--obj-type", i["obj_type"]] if i.get("obj_type") else []),
        ],
    )
)

register(
    ToolDef(
        name="wiki_get_node",
        description="获取知识库节点详情",
        identity="user",
        label="查看知识库节点",
        claude_schema=_schema(
            "wiki_get_node",
            "Get details of a wiki node",
            {
                "token": {"type": "string", "description": "Node token"},
                "space_id": {"type": "string", "description": "Wiki space ID (optional)"},
            },
            ["token"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "wiki",
            "+node-get",
            "--as",
            "user",
            "--format",
            "json",
            "--token",
            i["token"],
            *(["--space-id", i["space_id"]] if i.get("space_id") else []),
        ],
    )
)

register(
    ToolDef(
        name="wiki_list_nodes",
        description="列出知识库节点列表",
        identity="user",
        label="列出知识库节点",
        claude_schema=_schema(
            "wiki_list_nodes",
            "List nodes in a wiki space or under a parent node",
            {
                "space_id": {"type": "string", "description": "Wiki space ID"},
                "parent_node_token": {
                    "type": "string",
                    "description": "Parent node token (optional, lists root if omitted)",
                },
            },
            ["space_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "wiki",
            "+node-list",
            "--as",
            "user",
            "--format",
            "json",
            "--space-id",
            i["space_id"],
            "--page-all",
            *(
                ["--parent-node-token", i["parent_node_token"]]
                if i.get("parent_node_token")
                else []
            ),
        ],
    )
)

register(
    ToolDef(
        name="wiki_move",
        description="移动知识库节点",
        identity="user",
        category="organize",
        label="移动知识库节点",
        claude_schema=_schema(
            "wiki_move",
            "Move a wiki node to a different location",
            {
                "node_token": {"type": "string", "description": "Node token to move"},
                "target_space_id": {"type": "string", "description": "Target wiki space ID"},
                "parent_node_token": {
                    "type": "string",
                    "description": "Target parent node token (optional)",
                },
            },
            ["node_token", "target_space_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "wiki",
            "+move",
            "--as",
            "user",
            "--format",
            "json",
            "--node-token",
            i["node_token"],
            "--target-space-id",
            i["target_space_id"],
            *(
                ["--parent-node-token", i["parent_node_token"]]
                if i.get("parent_node_token")
                else []
            ),
            "--apply",
        ],
    )
)
