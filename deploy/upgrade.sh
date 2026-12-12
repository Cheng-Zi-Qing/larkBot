#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=deploy/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

require_command uv "请先安装 uv：brew install uv"
require_command git "请先安装 git"

refuse_when_tracked_files_changed

if ! git -C "${REPO_DIR}" symbolic-ref -q HEAD >/dev/null; then
    die 1 "当前处于 detached HEAD（可能是回滚后留下的），无法 git pull。请先运行 git switch main 再重新升级。"
fi

say "拉取最新代码..."
git -C "${REPO_DIR}" pull --ff-only \
    || die 1 "git pull --ff-only 失败：本地分支和远端已经分叉，或者网络不通。请手动处理后重试，不要强制覆盖。"

say "同步依赖..."
(cd "${REPO_DIR}" && uv sync --frozen) \
    || die 1 "uv sync --frozen 失败：看上面的报错，修好后重新运行 deploy/upgrade.sh。"

say "重启 bot..."
launchctl kickstart -k "${LAUNCHD_DOMAIN}/${AGENT_LABEL}" \
    || die 1 "launchd 里没有 ${AGENT_LABEL}：这台机器还没安装。请先运行 deploy/install.sh。"

sleep "${LARKBOT_LAUNCHD_SETTLE_SECONDS:-2}"
show_agent_state
say "下一步：在飞书问 bot「有哪些定时任务」，确认它回了任务列表卡片。"
