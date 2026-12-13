from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="get_my_tasks",
        area="task",
        description="获取用户的任务列表",
        identity="user",
        label="查看任务",
        claude_schema=_schema("get_my_tasks", "Get the user's task list", {}),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+get-my-tasks",
            "--as",
            "user",
            "--format",
            "json",
        ],
    )
)

register(
    ToolDef(
        name="create_task",
        area="task",
        description="创建任务",
        identity="user",
        category="organize",
        label="创建任务",
        claude_schema=_schema(
            "create_task",
            "Create a new task",
            {
                "summary": {"type": "string", "description": "Task summary"},
                "due": {"type": "string", "description": "Optional due datetime (ISO 8601)"},
            },
            ["summary"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+create",
            "--as",
            "user",
            "--format",
            "json",
            "--summary",
            i["summary"],
            *(["--due", i["due"]] if i.get("due") else []),
        ],
    )
)

register(
    ToolDef(
        name="search_tasks",
        area="task",
        description="搜索任务",
        identity="user",
        label="搜索任务",
        claude_schema=_schema(
            "search_tasks",
            "Search for tasks",
            {
                "query": {"type": "string", "description": "Search keyword"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+search",
            "--as",
            "user",
            "--format",
            "json",
            "--query",
            i["query"],
        ],
    )
)

register(
    ToolDef(
        name="update_task",
        area="task",
        description="更新任务属性（标题/描述/截止时间）",
        identity="user",
        category="organize",
        label="更新任务",
        claude_schema=_schema(
            "update_task",
            "Update task attributes",
            {
                "task_id": {"type": "string", "description": "Task ID"},
                "summary": {"type": "string", "description": "Optional: new task title"},
                "description": {"type": "string", "description": "Optional: new description"},
                "due": {"type": "string", "description": "Optional: new due date (ISO 8601)"},
            },
            ["task_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+update",
            "--as",
            "user",
            "--format",
            "json",
            "--task-id",
            i["task_id"],
            *(["--summary", i["summary"]] if i.get("summary") else []),
            *(["--description", i["description"]] if i.get("description") else []),
            *(["--due", i["due"]] if i.get("due") else []),
        ],
    )
)

register(
    ToolDef(
        name="complete_task",
        area="task",
        description="标记任务完成",
        identity="user",
        category="organize",
        label="完成任务",
        claude_schema=_schema(
            "complete_task",
            "Mark a task as complete",
            {
                "task_id": {"type": "string", "description": "Task ID"},
            },
            ["task_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+complete",
            "--as",
            "user",
            "--format",
            "json",
            "--task-id",
            i["task_id"],
        ],
    )
)

register(
    ToolDef(
        name="comment_task",
        area="task",
        description="给任务添加评论",
        identity="user",
        category="organize",
        label="评论任务",
        claude_schema=_schema(
            "comment_task",
            "Add a comment to a task",
            {
                "task_id": {"type": "string", "description": "Task ID"},
                "content": {"type": "string", "description": "Comment content"},
            },
            ["task_id", "content"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "task",
            "+comment",
            "--as",
            "user",
            "--format",
            "json",
            "--task-id",
            i["task_id"],
            "--content",
            i["content"],
        ],
    )
)
