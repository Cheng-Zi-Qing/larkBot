from __future__ import annotations

from docs_access import collab_tools as docs_access_collab
from docs_access import history as docs_access_history
from docs_access import tools as docs_access_tools
from shared.lark_cli import literal_value
from tools import ToolDef, _schema, register

register(
    ToolDef(
        name="create_doc",
        area="docs",
        description=(
            "创建飞书文档。默认使用 XML 格式（支持富文本），也可用 markdown。"
            '链接语法：XML 用 <a href="URL">文字</a>，Markdown 用 [文字](URL)。'
            '链接预览卡片：<a type="url-preview" href="URL">标题</a>。'
        ),
        identity="user",
        category="write",
        label="创建文档",
        claude_schema=_schema(
            "create_doc",
            'Create a new Lark document. Default XML format supports rich elements; use doc_format=markdown for simple docs. Links: <a href="URL">text</a> in XML, [text](url) in markdown.',
            {
                "title": {"type": "string", "description": "Document title"},
                "content": {
                    "type": "string",
                    "description": "Document body. XML (default): use <p>, <h1>, <a href>, <table> etc. Markdown: standard syntax.",
                },
                "doc_format": {
                    "type": "string",
                    "description": "Content format: xml (default, richer) | markdown",
                    "enum": ["xml", "markdown"],
                },
            },
            ["title", "content"],
        ),
        build_command=lambda i: (
            [
                "lark-cli",
                "docs",
                "+create",
                "--as",
                "user",
                "--api-version",
                "v2",
                "--content",
                f"<title>{i['title']}</title>\n{i['content']}"
                if not i.get("doc_format") or i.get("doc_format") == "xml"
                else f"# {i['title']}\n\n{i['content']}",
            ]
            + (["--doc-format", i["doc_format"]] if i.get("doc_format") else [])
        ),
    )
)

register(
    ToolDef(
        name="read_doc",
        area="docs",
        description=(
            "读取飞书文档。长文档先用 scope=outline 看大纲，再按节（section）、段落区间（range）"
            "或关键词（keyword）读需要的部分；要精确修改时加 detail=with-ids 拿到段落 ID。"
            "整篇超过上限时只返回大纲。"
        ),
        identity="user",
        label="读取文档",
        claude_schema=_schema(
            "read_doc",
            "Read a Lark document, whole or in part. For long documents read the outline first, "
            "then a section, block range or keyword match. Use detail=with-ids to get block IDs "
            "for edit_doc. A full read of a very long document returns only the outline.",
            {
                "doc": {"type": "string", "description": "Document ID or URL"},
                "scope": {
                    "type": "string",
                    "enum": ["full", "outline", "section", "range", "keyword"],
                    "description": "full (default) | outline | section | range | keyword",
                },
                "detail": {
                    "type": "string",
                    "enum": ["simple", "with-ids", "full"],
                    "description": "with-ids returns block IDs needed by edit_doc block commands",
                },
                "keyword": {
                    "type": "string",
                    "description": "For scope=keyword; a|b matches either",
                },
                "start_block_id": {
                    "type": "string",
                    "description": "Heading block ID for scope=section; range start for scope=range",
                },
                "end_block_id": {
                    "type": "string",
                    "description": "Range end for scope=range; -1 means document end",
                },
                "context_before": {"type": "integer", "description": "Sibling blocks before"},
                "context_after": {"type": "integer", "description": "Sibling blocks after"},
                "max_depth": {"type": "integer", "description": "Heading level cap for outline"},
            },
            ["doc"],
        ),
        python_func=docs_access_tools.read_doc,
    )
)

register(
    ToolDef(
        name="edit_doc",
        area="docs",
        description=(
            "编辑已有飞书文档。改一段用 block_replace、在某段后插入用 block_insert_after、"
            "删段用 block_delete、移动用 block_move_after、复制用 block_copy_insert_after，"
            "段落 ID 先用 read_doc 的 detail=with-ids 取；行内改字用 str_replace；"
            "append 追加到文末；overwrite 覆盖整篇（会丢评论等内容，尽量不用）。"
            "如果文档在你读取后被别人改过，写入会失败，重新读再改。改标题用 rename_doc。"
            '链接：XML 用 <a href="URL">文字</a>，Markdown 用 [文字](URL)。'
        ),
        identity="user",
        category="write",
        label="编辑文档",
        claude_schema=_schema(
            "edit_doc",
            "Edit an existing Lark document. Prefer block commands with block IDs from "
            "read_doc(detail=with-ids): block_replace, block_insert_after, block_delete, "
            "block_move_after, block_copy_insert_after. str_replace for inline text, append for "
            "the end, overwrite only to replace the whole document. The write fails if the "
            "document changed after your last read; read again, then edit. Each write is read "
            "back to confirm it landed. To change the title use rename_doc.",
            {
                "doc": {"type": "string", "description": "Document ID or URL"},
                "command": {
                    "type": "string",
                    "enum": [
                        "append",
                        "overwrite",
                        "str_replace",
                        "block_insert_after",
                        "block_replace",
                        "block_delete",
                        "block_move_after",
                        "block_copy_insert_after",
                    ],
                },
                "content": {
                    "type": "string",
                    "description": "New content, XML by default or markdown with doc_format=markdown",
                },
                "pattern": {"type": "string", "description": "For str_replace: inline text"},
                "doc_format": {"type": "string", "enum": ["xml", "markdown"]},
                "block_id": {
                    "type": "string",
                    "description": "Target block; -1 is document end, 0 document start",
                },
                "start_block_id": {
                    "type": "string",
                    "description": "Range start for block_replace/block_delete",
                },
                "end_block_id": {
                    "type": "string",
                    "description": "Range end for block_replace/block_delete",
                },
                "src_block_ids": {
                    "type": "string",
                    "description": "Comma-separated source blocks to move or copy",
                },
            },
            ["doc", "command"],
        ),
        python_func=docs_access_tools.edit_doc,
    )
)

register(
    ToolDef(
        name="rename_doc",
        area="docs",
        description="修改飞书文档（或表格、多维表格、幻灯片、知识库节点）的标题",
        identity="user",
        category="write",
        label="改文档标题",
        claude_schema=_schema(
            "rename_doc",
            "Rename a Lark document, sheet, base, slides or wiki node by URL",
            {
                "url": {"type": "string", "description": "URL of the document to rename"},
                "title": {"type": "string", "description": "New title, not empty"},
            },
            ["url", "title"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "drive",
            "+update-title",
            "--as",
            "user",
            "--url",
            i["url"],
            "--title",
            literal_value(i["title"]),
        ],
    )
)

register(
    ToolDef(
        name="undo_doc_edit",
        area="docs",
        description=(
            "撤销 bot 最近一次对文档的改动（用户说「撤销」「改回去」时用）。"
            "不给 doc 就撤销 bot 最近写过的那篇；再说一次撤销就再往前退一步。"
            "如果文档在 bot 写完后又被别人改过，不会撤销，会说明原因。"
        ),
        identity="user",
        category="write",
        label="撤销文档改动",
        claude_schema=_schema(
            "undo_doc_edit",
            "Undo the bot's latest change to a Lark document, restoring the version before it. "
            "Without doc, undoes the bot's most recent document write; calling again steps "
            "further back. Refuses if someone changed the document after the bot's write.",
            {"doc": {"type": "string", "description": "Optional document ID or URL"}},
            [],
        ),
        python_func=docs_access_history.undo_doc_edit,
    )
)

register(
    ToolDef(
        name="doc_history",
        area="docs",
        description="列出飞书文档的历史版本（版本号、时间、编辑人），给 doc_revert 选版本用",
        identity="user",
        label="查看文档历史版本",
        claude_schema=_schema(
            "doc_history",
            "List a Lark document's history versions (revision_id, history_version_id, "
            "edit_time, editors), 20 per page",
            {
                "doc": {"type": "string", "description": "Document ID or URL"},
                "page_token": {"type": "string", "description": "page_token from the last page"},
            },
            ["doc"],
        ),
        python_func=docs_access_history.doc_history,
    )
)

register(
    ToolDef(
        name="doc_revert",
        area="docs",
        description="把飞书文档回滚到某个历史版本（history_version_id 来自 doc_history），之后的改动都会被撤掉",
        identity="user",
        category="write",
        label="回滚文档",
        claude_schema=_schema(
            "doc_revert",
            "Revert a Lark document to a history version from doc_history. Every change after "
            "that version is discarded, including other people's.",
            {
                "doc": {"type": "string", "description": "Document ID or URL"},
                "history_version_id": {
                    "type": "string",
                    "description": "history_version_id from doc_history (not revision_id)",
                },
            },
            ["doc", "history_version_id"],
        ),
        python_func=docs_access_history.doc_revert,
    )
)

register(
    ToolDef(
        name="doc_diagram",
        area="docs",
        description=(
            "在飞书文档里插入画板，或更新已有画板，内容用 mermaid 写（流程图、架构图、时序图）。"
            "插入时给 doc 和可选的 after_block_id（不给就加到文末）；更新时给 whiteboard_token。"
        ),
        identity="user",
        category="write",
        label="画图",
        claude_schema=_schema(
            "doc_diagram",
            "Insert a whiteboard drawn from mermaid into a Lark document (after a block, or at "
            "the end), or replace an existing whiteboard's content by whiteboard_token.",
            {
                "mermaid": {"type": "string", "description": "Mermaid source"},
                "doc": {"type": "string", "description": "Document ID or URL, for insert"},
                "after_block_id": {
                    "type": "string",
                    "description": "Insert after this block; omit to append",
                },
                "whiteboard_token": {
                    "type": "string",
                    "description": "Existing whiteboard to overwrite instead of inserting",
                },
            },
            ["mermaid"],
        ),
        python_func=docs_access_history.doc_diagram,
    )
)

register(
    ToolDef(
        name="list_comments",
        area="docs",
        description="列出飞书文档的评论（默认只看未解决的），带评论 ID、所在段落和回复",
        identity="user",
        label="查看文档评论",
        claude_schema=_schema(
            "list_comments",
            "List comments on a Lark document, unresolved only by default, with comment IDs, "
            "anchored text and replies",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "unresolved_only": {"type": "boolean", "description": "Default true"},
                "page_token": {"type": "string", "description": "page_token from the last page"},
            },
            ["doc"],
        ),
        python_func=docs_access_collab.list_comments,
    )
)

register(
    ToolDef(
        name="add_comment",
        area="docs",
        description=(
            "给飞书文档加评论。给 block_id（read_doc 的 detail=with-ids 取）就挂在那一段上，"
            "不给就是全文评论。评论以你的身份发出，协作者能看到"
        ),
        identity="user",
        category="write",
        label="添加文档评论",
        claude_schema=_schema(
            "add_comment",
            "Comment on a Lark document, anchored to a block when block_id is given "
            "(from read_doc detail=with-ids), otherwise on the whole document",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "text": {"type": "string", "description": "Comment text"},
                "block_id": {"type": "string", "description": "Block to anchor the comment to"},
            },
            ["doc", "text"],
        ),
        python_func=docs_access_collab.add_comment,
    )
)

register(
    ToolDef(
        name="reply_comment",
        area="docs",
        description="回复飞书文档里的一条评论（comment_id 来自 list_comments）",
        identity="user",
        category="write",
        label="回复文档评论",
        claude_schema=_schema(
            "reply_comment",
            "Reply to a comment on a Lark document; comment_id comes from list_comments",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "comment_id": {"type": "string"},
                "text": {"type": "string", "description": "Reply text"},
            },
            ["doc", "comment_id", "text"],
        ),
        python_func=docs_access_collab.reply_comment,
    )
)

register(
    ToolDef(
        name="resolve_comment",
        area="docs",
        description="把飞书文档里的一条评论标为已解决",
        identity="user",
        category="write",
        label="解决文档评论",
        claude_schema=_schema(
            "resolve_comment",
            "Mark a comment on a Lark document as resolved",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "comment_id": {"type": "string"},
            },
            ["doc", "comment_id"],
        ),
        python_func=docs_access_collab.resolve_comment,
    )
)

register(
    ToolDef(
        name="copy_doc",
        area="docs",
        description="复制一篇飞书文档（比如从模板新建），默认放进「我的空间」",
        identity="user",
        category="organize",
        label="复制文档",
        claude_schema=_schema(
            "copy_doc",
            "Copy a Lark document, e.g. to start from a template; lands in My Space unless a "
            "folder is given",
            {
                "source": {"type": "string", "description": "Source document URL or token"},
                "name": {"type": "string", "description": "Title of the copy"},
                "folder": {"type": "string", "description": "Target folder token or URL"},
            },
            ["source", "name"],
        ),
        python_func=docs_access_collab.copy_doc,
    )
)

register(
    ToolDef(
        name="list_doc_members",
        area="docs",
        description="查看飞书文档的协作者和各自的权限",
        identity="user",
        label="查看文档协作者",
        claude_schema=_schema(
            "list_doc_members",
            "List a Lark document's collaborators and their permissions",
            {"doc": {"type": "string", "description": "Document URL or token"}},
            ["doc"],
        ),
        python_func=docs_access_collab.list_doc_members,
    )
)

register(
    ToolDef(
        name="add_doc_member",
        area="docs",
        description=(
            "给飞书文档添加协作者（会通知对方）。member_id 用 search_user 查到的 open_id，"
            "或邮箱（member_type=email）、群（openchat）、部门（opendepartmentid）"
        ),
        identity="user",
        category="write",
        label="添加文档协作者",
        claude_schema=_schema(
            "add_doc_member",
            "Share a Lark document with a person, group or department (they get notified)",
            {
                "doc": {"type": "string", "description": "Document URL or token"},
                "member_id": {"type": "string", "description": "open_id, email, chat or dept ID"},
                "member_type": {
                    "type": "string",
                    "enum": ["openid", "email", "openchat", "opendepartmentid"],
                    "description": "Default openid",
                },
                "permission": {
                    "type": "string",
                    "enum": ["view", "edit", "full_access"],
                    "description": "Default view",
                },
            },
            ["doc", "member_id"],
        ),
        python_func=docs_access_collab.add_doc_member,
    )
)

register(
    ToolDef(
        name="search_docs",
        area="docs",
        description="搜索飞书文档/云盘文件",
        identity="user",
        label="搜索文档",
        claude_schema=_schema(
            "search_docs",
            "Search documents and files in Lark Drive",
            {
                "query": {"type": "string", "description": "Search keyword"},
            },
            ["query"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "docs",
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
        name="doc_insert_media",
        area="docs",
        description="向飞书文档中插入图片或文件",
        identity="user",
        category="write",
        label="插入媒体",
        claude_schema=_schema(
            "doc_insert_media",
            "Insert an image or file into a Lark document",
            {
                "doc": {"type": "string", "description": "Document ID or URL"},
                "file": {"type": "string", "description": "Local file path to insert"},
                "type": {
                    "type": "string",
                    "description": "Media type: image | file",
                    "enum": ["image", "file"],
                },
                "selection": {
                    "type": "string",
                    "description": "Optional: insert near this text (plain text or 'start...end')",
                },
            },
            ["doc", "file"],
        ),
        build_command=lambda i: [
            "lark-cli",
            "docs",
            "+media-insert",
            "--as",
            "user",
            "--doc",
            i["doc"],
            "--file",
            i["file"],
            *(["--type", i["type"]] if i.get("type") else []),
            *(["--selection-with-ellipsis", i["selection"]] if i.get("selection") else []),
        ],
    )
)
