"""PRD 生成 workflow."""

from __future__ import annotations

import config
from workflows import WorkflowDef, register


def _template_steps() -> list[str]:
    if not config.PRD_TEMPLATE_DOC:
        return []
    return [
        f"copy_doc 复制 PRD 模板（{config.PRD_TEMPLATE_DOC}）新建文档，"
        "再用 read_doc（outline、with-ids）看模板结构"
    ]


def _save_step() -> str:
    if config.PRD_TEMPLATE_DOC:
        return "用 edit_doc 按节填进复制出来的模板（block_replace / block_insert_after）"
    return "保存为飞书文档"


register(
    WorkflowDef(
        id="prd",
        name="PRD 生成",
        persona="pm",
        trigger_patterns=[
            "prd",
            "产品需求文档",
            "需求文档",
            "写prd",
            "写 prd",
            "需求分析",
        ],
        steps=[
            "搜索内部相关文档（drive+search）",
            "搜索团队讨论记录（search_messages）",
            "搜索相关任务（search_tasks）",
            "回忆历史对话（recall_memory）",
            "JTBD 分析：当[场景]，用户想要[行动]，以便[结果]",
            *_template_steps(),
            "按 8 节模板生成 PRD",
            "RICE 优先级排序所有需求项",
            "可选：拆解为飞书任务（create_task）",
            _save_step(),
        ],
        tools_hint=[
            "search_docs",
            "search_messages",
            "search_tasks",
            "recall_memory",
            "web_search",
            "create_doc",
            "create_task",
        ],
        output_template=(
            "## 1. 问题定义（Who/What/Why/Evidence）\n"
            "## 2. JTBD 分析\n"
            "## 3. 用户故事 & 验收标准\n"
            "## 4. 功能需求（RICE 排序表）\n"
            "## 5. 非功能需求\n"
            "## 6. 成功指标（North Star + Guardrails）\n"
            "## 7. GTM 路径\n"
            "## 8. 里程碑（阶段/交付物/时间/验收标准）"
        ),
    )
)

register(
    WorkflowDef(
        id="gtm",
        name="GTM 策略",
        persona="pm",
        trigger_patterns=[
            "gtm",
            "go-to-market",
            "go to market",
            "上市策略",
            "市场进入",
            "gtm策略",
        ],
        steps=[
            "搜索目标市场和客户画像",
            "评估 GTM 路径：PLG（自助/低客单）vs SLG（高客单/定制）vs 混合",
            "搜索竞品 GTM 策略和渠道",
            "客户旅程映射：Awareness→Consideration→Decision→Onboarding→Adoption→Expansion→Advocacy",
            "输出 GTM 方案 + 渠道矩阵 + 里程碑",
        ],
        tools_hint=["web_research", "web_search", "search_docs", "recall_memory"],
        output_template=(
            "## GTM 路径评估（PLG/SLG/混合 + 评分）\n"
            "## 目标客户画像（ICP）\n"
            "## 客户旅程映射（阶段/触点/内容/指标）\n"
            "## 渠道矩阵（渠道/覆盖/成本/适配度）\n"
            "## 竞品 GTM 对比\n"
            "## 里程碑（阶段/目标/关键动作/时间）"
        ),
    )
)

register(
    WorkflowDef(
        id="resolve_comments",
        name="处理评论",
        persona="pm",
        trigger_patterns=[
            "处理评论",
            "回复评论",
            "评论处理",
            "改评论",
            "看评论",
            "文档评论",
            "未解决评论",
            "未解决的评论",
        ],
        steps=[
            "list_comments 列出未解决的评论",
            "read_doc（detail=with-ids）读每条评论所在的段落",
            "逐条给出改法，在聊天里列给用户，等用户确认要改哪些",
            "按确认的改法用 edit_doc 改正文（按段落，改完回读）",
            "reply_comment 回复每条评论，说明怎么改的；resolve_comment 标为已解决",
            "汇总：改了几条、没改的几条和原因",
        ],
        tools_hint=["list_comments", "read_doc", "edit_doc", "reply_comment", "resolve_comment"],
        output_template=(
            "## 未解决评论 {N} 条\n"
            "| # | 段落 | 评论 | 建议改法 |\n\n"
            "确认要改哪几条后，我改正文、回复评论并标为已解决。"
        ),
    )
)
