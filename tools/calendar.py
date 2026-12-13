from __future__ import annotations

from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="get_agenda",
        area="calendar",
        description="查看用户日历日程",
        identity="user",
        label="查看日程",
        claude_schema=_schema(
            "get_agenda",
            "Get the user's calendar agenda for today or a date range",
            {
                "start": {
                    "type": "string",
                    "description": "Start datetime (ISO 8601), default today",
                },
                "end": {"type": "string", "description": "End datetime (ISO 8601), default today"},
            },
        ),
        build_command=lambda i: [
            "lark-cli",
            "calendar",
            "+agenda",
            "--as",
            "user",
            "--format",
            "json",
            *(["--start", i["start"]] if i.get("start") else []),
            *(["--end", i["end"]] if i.get("end") else []),
        ],
    )
)

register(
    ToolDef(
        name="create_event",
        area="calendar",
        description="创建日历事件",
        identity="user",
        category="organize",
        label="创建日程",
        claude_schema=_schema(
            "create_event",
            "Create a calendar event",
            {
                "summary": {"type": "string", "description": "Event title"},
                "start": {"type": "string", "description": "Start datetime (ISO 8601)"},
                "end": {"type": "string", "description": "End datetime (ISO 8601)"},
                "description": {"type": "string", "description": "Optional event description"},
            },
            ["summary", "start", "end"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "calendar",
            "+create",
            "--as",
            "user",
            "--format",
            "json",
            "--summary",
            i["summary"],
            "--start",
            i["start"],
            "--end",
            i["end"],
            *(["--description", i["description"]] if i.get("description") else []),
        ],
    )
)

register(
    ToolDef(
        name="check_freebusy",
        area="calendar",
        description="查询用户忙闲状态",
        identity="user",
        label="查询空闲时间",
        claude_schema=_schema(
            "check_freebusy",
            "Check if a user is free or busy in a time range",
            {
                "user_id": {"type": "string", "description": "User ID to check"},
                "start": {"type": "string", "description": "Start datetime (ISO 8601)"},
                "end": {"type": "string", "description": "End datetime (ISO 8601)"},
            },
            ["user_id", "start", "end"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "calendar",
            "+freebusy",
            "--as",
            "user",
            "--format",
            "json",
            "--user-id",
            i["user_id"],
            "--start",
            i["start"],
            "--end",
            i["end"],
        ],
    )
)

register(
    ToolDef(
        name="update_event",
        area="calendar",
        description="更新日历事件（修改标题/时间/描述/参与者）",
        identity="user",
        category="organize",
        label="更新日程",
        claude_schema=_schema(
            "update_event",
            "Update a calendar event (title, time, attendees)",
            {
                "event_id": {"type": "string", "description": "Event ID to update"},
                "summary": {"type": "string", "description": "Optional: new event title"},
                "start": {
                    "type": "string",
                    "description": "Optional: new start time (ISO 8601, requires end)",
                },
                "end": {
                    "type": "string",
                    "description": "Optional: new end time (ISO 8601, requires start)",
                },
                "description": {"type": "string", "description": "Optional: new description"},
                "add_attendees": {
                    "type": "string",
                    "description": "Optional: comma-separated user/chat/room IDs to add",
                },
                "remove_attendees": {
                    "type": "string",
                    "description": "Optional: comma-separated IDs to remove",
                },
            },
            ["event_id"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "calendar",
            "+update",
            "--as",
            "user",
            "--format",
            "json",
            "--event-id",
            i["event_id"],
            *(["--summary", i["summary"]] if i.get("summary") else []),
            *(["--start", i["start"]] if i.get("start") else []),
            *(["--end", i["end"]] if i.get("end") else []),
            *(["--description", i["description"]] if i.get("description") else []),
            *(["--add-attendee-ids", i["add_attendees"]] if i.get("add_attendees") else []),
            *(
                ["--remove-attendee-ids", i["remove_attendees"]]
                if i.get("remove_attendees")
                else []
            ),
        ],
    )
)

register(
    ToolDef(
        name="find_room",
        area="calendar",
        description="查找可用会议室",
        identity="user",
        label="查找会议室",
        claude_schema=_schema(
            "find_room",
            "Find available meeting rooms for a time slot",
            {
                "slot": {
                    "type": "string",
                    "description": "Time slot in start~end format, e.g. 2026-05-22T14:00+08:00~2026-05-22T15:00+08:00",
                },
                "min_capacity": {
                    "type": "integer",
                    "description": "Optional: minimum room capacity",
                },
                "building": {"type": "string", "description": "Optional: building name constraint"},
            },
            ["slot"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "calendar",
            "+room-find",
            "--as",
            "user",
            "--format",
            "json",
            "--slot",
            i["slot"],
            *(["--min-capacity", str(i["min_capacity"])] if i.get("min_capacity") else []),
            *(["--building", i["building"]] if i.get("building") else []),
        ],
    )
)
