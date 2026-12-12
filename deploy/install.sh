#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=deploy/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

PLIST_TEMPLATE="$DEPLOY_DIR/launchd/$AGENT_LABEL.plist"
PLIST_TARGET="$HOME/Library/LaunchAgents/$AGENT_LABEL.plist"
PID_FILE="$REPO_DIR/run/bot.pid"
CTL="${LARKBOT_CTL:-$REPO_DIR/scripts/ctl.sh}"
ENV_FILE="$REPO_DIR/.env"
PLACEHOLDER_SUFFIX="xxx"
SETTLE_SECONDS="${LARKBOT_LAUNCHD_SETTLE_SECONDS:-1}"

DRY_RUN=0
for argument in "$@"; do
    case "$argument" in
        --dry-run) DRY_RUN=1 ;;
        *) die "$EXIT_USAGE" "不认识的参数：$argument。用法：deploy/install.sh [--dry-run]" ;;
    esac
done

env_value() {
    local key="$1"
    local line value
    line="$(grep -E "^[[:space:]]*$key=" "$ENV_FILE" | tail -n 1 || true)"
    value="${line#*=}"
    value="${value%%#*}"
    value="$(printf '%s' "$value" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']\$//")"
    printf '%s' "$value"
}

is_unset() {
    local value="$1"
    [ -z "$value" ] || [[ "$value" == *"$PLACEHOLDER_SUFFIX" ]]
}

check_env_file() {
    [ -f "$ENV_FILE" ] || die "$EXIT_BAD_ENV" "找不到 $ENV_FILE。请复制 .env.example 为 .env，并填好 OWNER_OPEN_ID 和对应的 API key。"
    local provider
    provider="$(env_value LLM_PROVIDER)"
    provider="${provider:-anthropic}"
    local missing=()
    is_unset "$(env_value OWNER_OPEN_ID)" && missing+=("OWNER_OPEN_ID")
    case "$provider" in
        anthropic) is_unset "$(env_value ANTHROPIC_API_KEY)" && missing+=("ANTHROPIC_API_KEY") ;;
        openai) is_unset "$(env_value OPENAI_API_KEY)" && missing+=("OPENAI_API_KEY") ;;
        *) die "$EXIT_BAD_ENV" ".env 里的 LLM_PROVIDER=$provider 不认识，只能是 anthropic 或 openai。" ;;
    esac
    if [ "${#missing[@]}" -gt 0 ]; then
        die "$EXIT_BAD_ENV" ".env 缺少必填项：${missing[*]}。请在 $ENV_FILE 里填上真实的值（不能是 .env.example 里的占位符）后重试。"
    fi
}

render_plist() {
    local repo_escaped home_escaped
    repo_escaped="$(printf '%s' "$REPO_DIR" | sed 's/[&|\\]/\\&/g')"
    home_escaped="$(printf '%s' "$HOME" | sed 's/[&|\\]/\\&/g')"
    sed -e "s|__REPO__|$repo_escaped|g" -e "s|__HOME__|$home_escaped|g" "$PLIST_TEMPLATE"
}

stop_ctl_started_bot() {
    [ -f "$PID_FILE" ] || return 0
    local pid
    pid="$(cat "$PID_FILE")"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
        say "发现 ctl.sh 启动的旧进程（PID $pid），先停掉，避免同一条消息被回复两次..."
        "$CTL" stop
    fi
}

require_command uv "请先安装 uv：brew install uv"
require_command lark-cli "请先安装 lark-cli：npx @larksuite/cli@latest install"
command -v node >/dev/null 2>&1 || warn "找不到 node。lark-cli 的部分功能依赖它：brew install node"

refuse_when_tracked_files_changed
check_env_file

[ -f "$REPO_DIR/data/jobs.yaml" ] || say "提示：data/jobs.yaml 不存在，调度器会空跑。需要定时任务时参考 data/jobs.example.yaml 创建它。"

if [ "$DRY_RUN" -eq 1 ]; then
    say "--dry-run：只检查和渲染，不改动任何东西。渲染出的 plist 如下："
    render_plist
    exit 0
fi

say "同步依赖..."
(cd "$REPO_DIR" && uv sync --frozen) \
    || die 1 "uv sync --frozen 失败：看上面的报错，修好后重新运行 deploy/install.sh。"

stop_ctl_started_bot

mkdir -p "$(dirname "$PLIST_TARGET")" "$(dirname "$LOG_FILE")"
RENDERED="$(mktemp)"
trap 'rm -f "$RENDERED"' EXIT
render_plist > "$RENDERED"
if command -v plutil >/dev/null 2>&1; then
    plutil -lint "$RENDERED" >/dev/null \
        || die 1 "渲染出的 plist 没通过 plutil -lint：请检查 $REPO_DIR 和 $HOME 的路径里有没有特殊字符。"
fi
cp "$RENDERED" "$PLIST_TARGET"

launchctl bootout "$LAUNCHD_DOMAIN/$AGENT_LABEL" 2>/dev/null || true
sleep "$SETTLE_SECONDS"
launchctl bootstrap "$LAUNCHD_DOMAIN" "$PLIST_TARGET" \
    || die 1 "launchctl bootstrap 失败：看上面的报错。可以先 launchctl bootout $LAUNCHD_DOMAIN/$AGENT_LABEL 再重新运行 deploy/install.sh。"

sleep "${LARKBOT_LAUNCHD_SETTLE_SECONDS:-2}"
show_agent_state
say "下一步：在飞书给 bot 发 /jobs，确认它回复；冒烟清单见 docs/dev/smoke-deploy.md。"
