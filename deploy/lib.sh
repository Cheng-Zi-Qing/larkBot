#!/usr/bin/env bash
# 被 install.sh 和 upgrade.sh 引用，不单独执行。

AGENT_LABEL="com.larkbot.agent"
EXIT_USAGE=64
EXIT_MISSING_TOOL=1
EXIT_LOCAL_CHANGES=2
EXIT_BAD_ENV=3
EXIT_BOT_RUNNING=4
LOG_TAIL_LINES=20

DEPLOY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${DEPLOY_DIR}/.." && pwd)"
LAUNCHD_DOMAIN="gui/$(id -u)"
LOG_FILE="${HOME}/Library/Logs/larkbot.log"

say() {
    printf '%s\n' "$*"
}

warn() {
    printf '警告：%s\n' "$*" >&2
}

die() {
    local code="$1"
    shift
    printf '错误：%s\n' "$*" >&2
    exit "${code}"
}

require_command() {
    local name="$1"
    local hint="$2"
    command -v "${name}" >/dev/null 2>&1 || die "${EXIT_MISSING_TOOL}" "找不到 ${name}。${hint}"
}

refuse_when_tracked_files_changed() {
    local changed
    changed="$(git -C "${REPO_DIR}" status --porcelain --untracked-files=no)"
    if [ -z "${changed}" ]; then
        return 0
    fi
    {
        printf '错误：下面这些已跟踪的文件被改动过，为了不覆盖你的本地改动，已停止：\n'
        printf '%s\n' "${changed}" | sed 's/^/  /'
        printf '请把这些改动挪进 tools_custom/（工具）或 personas_custom/rules.md（角色规则），\n'
        printf '再用 git checkout -- <文件> 还原它们，然后重新运行本脚本。\n'
        printf '未跟踪的文件（tools_custom/、data/、.env）不受影响。\n'
    } >&2
    exit "${EXIT_LOCAL_CHANGES}"
}

show_agent_state() {
    say "launchd 状态："
    launchctl print "${LAUNCHD_DOMAIN}/${AGENT_LABEL}" 2>/dev/null \
        | grep -E '^[[:space:]]*(state|pid|last exit code) =' \
        || say "  （读不到状态，用 launchctl print ${LAUNCHD_DOMAIN}/${AGENT_LABEL} 手动查看）"
    say "日志最后 ${LOG_TAIL_LINES} 行（${LOG_FILE}）："
    if [ -f "${LOG_FILE}" ]; then
        tail -n "${LOG_TAIL_LINES}" "${LOG_FILE}"
    else
        say "  （日志文件还不存在，稍等几秒再看）"
    fi
}
