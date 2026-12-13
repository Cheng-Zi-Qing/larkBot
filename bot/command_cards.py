from __future__ import annotations

from jobs.cards import Card, build_card, code_block, markdown_element
from jobs.change import Decision, decision_value
from jobs.interactive_cards import PROPOSAL_MINUTES, button, button_row
from local_files.commands import COMMAND_VERB, CommandOutcome, CommandRequest

COMMAND_NOTE = (
    "命令以你的身份运行，能读写你能读写的文件；"
    "环境变量只带 PATH、HOME、LANG（zsh 仍会加载 ~/.zshenv）。"
    "跑完把退出码和输出末尾发给你，模型也能看到输出（常见格式的密钥会打码）。"
)


def command_hint(confirm_code: str) -> str:
    return (
        f"核对命令和目录后点下面的按钮，或回复「确认 {confirm_code}」。"
        f"{PROPOSAL_MINUTES} 分钟内有效。"
    )


def command_confirm_card(request: CommandRequest, *, proposal_id: str, confirm_code: str) -> Card:
    return build_card(
        title="确认执行这条命令？",
        template="orange",
        elements=[
            markdown_element(
                f"**目录** `{request.cwd}` · **超时** {request.timeout_minutes} 分钟"
                f" · **共 {request.command.count(chr(10)) + 1} 行**"
            ),
            markdown_element(code_block(request.command)),
            markdown_element(COMMAND_NOTE),
            markdown_element(command_hint(confirm_code)),
            button_row(
                [
                    button(
                        f"确认{COMMAND_VERB}",
                        decision_value(Decision.CONFIRM, proposal_id),
                        style="primary",
                    ),
                    button("取消", decision_value(Decision.CANCEL, proposal_id)),
                ]
            ),
        ],
    )


def command_started_card(request: CommandRequest) -> Card:
    return build_card(
        title="命令开始执行",
        template="blue",
        elements=[
            markdown_element(f"**目录** `{request.cwd}`"),
            markdown_element(code_block(request.command)),
        ],
    )


def command_result_card(request: CommandRequest, *, outcome: CommandOutcome) -> Card:
    return build_card(
        title="命令执行完成" if outcome.succeeded else "命令执行失败",
        template="green" if outcome.succeeded else "red",
        elements=[
            markdown_element(f"**目录** `{request.cwd}`"),
            markdown_element(code_block(request.command)),
            markdown_element(code_block(outcome.text)),
        ],
    )
