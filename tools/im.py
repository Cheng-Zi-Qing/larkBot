from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="search_messages",
        area="im",
        description="搜索飞书消息",
        identity="user",
        label="搜索消息",
        claude_schema=_schema(
            "search_messages",
            "Search messages across chats",
            {
                "query": {"type": "string", "description": "Search keyword"},
                "chat_id": {"type": "string", "description": "Optional: limit to a specific chat"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "im",
            "+messages-search",
            "--as",
            "user",
            "--format",
            "json",
            "--query",
            i["query"],
            *(["--chat-id", i["chat_id"]] if i.get("chat_id") else []),
        ],
    )
)

register(
    ToolDef(
        name="get_chat_history",
        area="im",
        description="获取群聊/私聊的历史消息",
        identity="user",
        label="读取聊天记录",
        claude_schema=_schema(
            "get_chat_history",
            "Get message history of a chat",
            {
                "chat_id": {"type": "string", "description": "Chat ID"},
                "page_size": {"type": "integer", "description": "Number of messages (default 20)"},
            },
            ["chat_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "im",
            "+chat-messages-list",
            "--as",
            "user",
            "--format",
            "json",
            "--chat-id",
            i["chat_id"],
            *(["--page-size", str(i["page_size"])] if i.get("page_size") else []),
        ],
    )
)

register(
    ToolDef(
        name="send_message",
        area="im",
        description="向群聊/私聊发送消息",
        identity="bot",
        category="communicate",
        label="发送消息",
        claude_schema=_schema(
            "send_message",
            "Send a text message to a chat",
            {
                "chat_id": {"type": "string", "description": "Target chat ID"},
                "text": {"type": "string", "description": "Message text"},
            },
            ["chat_id", "text"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "im",
            "+messages-send",
            "--as",
            "bot",
            "--format",
            "json",
            "--chat-id",
            i["chat_id"],
            "--text",
            i["text"],
        ],
    )
)

register(
    ToolDef(
        name="reply_message",
        area="im",
        description="回复指定消息",
        identity="bot",
        category="communicate",
        label="回复消息",
        claude_schema=_schema(
            "reply_message",
            "Reply to a specific message",
            {
                "message_id": {"type": "string", "description": "Message ID to reply to"},
                "text": {"type": "string", "description": "Reply text"},
            },
            ["message_id", "text"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "im",
            "+messages-reply",
            "--as",
            "bot",
            "--format",
            "json",
            "--message-id",
            i["message_id"],
            "--text",
            i["text"],
        ],
    )
)

register(
    ToolDef(
        name="search_chats",
        area="im",
        description="搜索群聊",
        identity="user",
        label="搜索会话",
        claude_schema=_schema(
            "search_chats",
            "Search for chats/groups by name",
            {
                "query": {"type": "string", "description": "Search keyword"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "im",
            "+chat-search",
            "--as",
            "user",
            "--format",
            "json",
            "--query",
            i["query"],
        ],
    )
)
