from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="list_mail",
        area="mail",
        description="列出/搜索邮件摘要",
        identity="user",
        label="查看邮件",
        claude_schema=_schema(
            "list_mail",
            "List or search emails (returns summaries)",
            {
                "query": {"type": "string", "description": "Search keyword or filter expression"},
                "max": {"type": "integer", "description": "Max results (default 20)"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "mail",
            "+triage",
            "--as",
            "user",
            "--format",
            "json",
            "--query",
            i["query"],
            *(["--max", str(i["max"])] if i.get("max") else []),
        ],
    )
)

register(
    ToolDef(
        name="read_mail",
        area="mail",
        description="读取单封邮件完整内容",
        identity="user",
        label="读取邮件",
        claude_schema=_schema(
            "read_mail",
            "Read a single email message by ID",
            {
                "message_id": {"type": "string", "description": "Mail message ID"},
            },
            ["message_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "mail",
            "+message",
            "--as",
            "user",
            "--message-id",
            i["message_id"],
        ],
    )
)

register(
    ToolDef(
        name="send_mail",
        area="mail",
        description="撰写并发送邮件（默认存草稿，需确认后发送）",
        identity="user",
        category="communicate",
        label="发送邮件",
        claude_schema=_schema(
            "send_mail",
            "Compose and send an email. Saves as draft unless confirm_send=true.",
            {
                "to": {"type": "string", "description": "Recipient email(s), comma-separated"},
                "subject": {"type": "string", "description": "Email subject"},
                "body": {"type": "string", "description": "Email body (HTML or plain text)"},
                "cc": {"type": "string", "description": "CC email(s), comma-separated"},
                "confirm_send": {
                    "type": "boolean",
                    "description": "If true, send immediately; otherwise save as draft",
                },
            },
            ["to", "subject", "body"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "mail",
            "+send",
            "--as",
            "user",
            "--to",
            i["to"],
            "--subject",
            i["subject"],
            "--body",
            i["body"],
            *(["--cc", i["cc"]] if i.get("cc") else []),
            *(["--confirm-send"] if i.get("confirm_send") else []),
        ],
    )
)

register(
    ToolDef(
        name="reply_mail",
        area="mail",
        description="回复邮件（默认存草稿，需确认后发送）",
        identity="user",
        category="communicate",
        label="回复邮件",
        claude_schema=_schema(
            "reply_mail",
            "Reply to an email. Saves as draft unless confirm_send=true.",
            {
                "message_id": {"type": "string", "description": "Message ID to reply to"},
                "body": {"type": "string", "description": "Reply body (HTML or plain text)"},
                "confirm_send": {
                    "type": "boolean",
                    "description": "If true, send immediately; otherwise save as draft",
                },
            },
            ["message_id", "body"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "mail",
            "+reply",
            "--as",
            "user",
            "--message-id",
            i["message_id"],
            "--body",
            i["body"],
            *(["--confirm-send"] if i.get("confirm_send") else []),
        ],
    )
)
