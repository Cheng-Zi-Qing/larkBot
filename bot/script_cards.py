from __future__ import annotations

from pathlib import Path

from jobs.cards import Card, build_card, code_block, markdown_element
from jobs.change import Decision, decision_value
from jobs.interactive_cards import PROPOSAL_MINUTES, button, button_row
from jobs.script_spec import ScriptWrite

SCRIPT_NOTE = (
    "确认后只写入文件，现在不会运行；已有任务在用这个文件的话，下次定时运行就用新内容。"
    "新增跑这个脚本的任务时，确认新增后会自动试跑一次，结果用卡片发给你。"
)
CHANGES_TITLE = "**改了这些行**（- 是原来的，+ 是改后的）"
FULL_TITLE = "**写入后的全文**"


def script_hint(confirm_code: str) -> str:
    return f"核对脚本后点下面的按钮，或回复「确认 {confirm_code}」。{PROPOSAL_MINUTES} 分钟内有效。"


def script_confirm_card(
    write: ScriptWrite, *, path: Path, proposal_id: str, confirm_code: str, notice: str = ""
) -> Card:
    changes = (
        []
        if write.previous is None
        else [markdown_element(CHANGES_TITLE), markdown_element(code_block(write.changed_lines()))]
    )
    body = [*changes, markdown_element(FULL_TITLE), markdown_element(code_block(write.content))]
    return build_card(
        title=f"确认{write.verb}？",
        template="orange",
        elements=[
            markdown_element(
                f"**任务** `{write.job_id}` · **文件** `{path}` · **共 {write.line_count} 行**"
            ),
            *body,
            *([markdown_element(f"**{notice}**")] if notice else []),
            markdown_element(SCRIPT_NOTE),
            markdown_element(script_hint(confirm_code)),
            button_row(
                [
                    button(
                        f"确认{write.verb}",
                        decision_value(Decision.CONFIRM, proposal_id),
                        style="primary",
                    ),
                    button("取消", decision_value(Decision.CANCEL, proposal_id)),
                ]
            ),
        ],
    )


def script_written_card(write: ScriptWrite, *, path: Path) -> Card:
    return build_card(
        title=f"已{write.verb}：{write.file_name}",
        template="green",
        elements=[markdown_element(f"`{path}`，共 {write.line_count} 行。")],
    )


def script_failed_card(write: ScriptWrite, *, message: str) -> Card:
    return build_card(
        title=f"{write.verb}失败：{write.file_name}",
        template="red",
        elements=[markdown_element(message)],
    )
