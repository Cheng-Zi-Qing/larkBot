#!/usr/bin/env bash
set -euo pipefail

# shellcheck source=deploy/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

PLIST_TEMPLATE="${DEPLOY_DIR}/launchd/${AGENT_LABEL}.plist"
PLIST_TARGET="${HOME}/Library/LaunchAgents/${AGENT_LABEL}.plist"
PID_FILE="${REPO_DIR}/run/bot.pid"
ENV_FILE="${REPO_DIR}/.env"
BASE_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
PLACEHOLDER_SUFFIX="xxx"
BOOTOUT_WAIT_SECONDS=65
STOP_WAIT_SECONDS=20

DRY_RUN=0
for argument in "$@"; do
    case "${argument}" in
        --dry-run) DRY_RUN=1 ;;
        *) die "${EXIT_USAGE}" "不认识的参数：${argument}。用法：deploy/install.sh [--dry-run]" ;;
    esac
done

env_value() {
    local key="$1"
    local line value
    line="$(grep -E "^[[:space:]]*${key}=" "${ENV_FILE}" | tail -n 1 || true)"
    value="${line#*=}"
    value="${value%%#*}"
    value="$(printf '%s' "${value}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e "s/^[\"']//" -e "s/[\"']\$//")"
    printf '%s' "${value}"
}

is_unset() {
    local value="$1"
    [ -z "${value}" ] || [[ "${value}" == *"${PLACEHOLDER_SUFFIX}" ]]
}

check_env_file() {
    [ -f "${ENV_FILE}" ] || die "${EXIT_BAD_ENV}" "找不到 ${ENV_FILE}。请复制 .env.example 为 .env，并填好 OWNER_OPEN_ID 和对应的 API key。"
    local provider
    provider="$(env_value LLM_PROVIDER)"
    provider="${provider:-anthropic}"
    local missing=()
    is_unset "$(env_value OWNER_OPEN_ID)" && missing+=("OWNER_OPEN_ID")
    case "${provider}" in
        anthropic) is_unset "$(env_value ANTHROPIC_API_KEY)" && missing+=("ANTHROPIC_API_KEY") ;;
        openai) is_unset "$(env_value OPENAI_API_KEY)" && missing+=("OPENAI_API_KEY") ;;
        *) die "${EXIT_BAD_ENV}" ".env 里的 LLM_PROVIDER=${provider} 不认识，只能是 anthropic 或 openai。" ;;
    esac
    if [ "${#missing[@]}" -gt 0 ]; then
        die "${EXIT_BAD_ENV}" ".env 缺少必填项：${missing[*]}。请在 ${ENV_FILE} 里填上真实的值（不能是 .env.example 里的占位符）后重试。"
    fi
}

build_agent_path() {
    local agent_path="${BASE_PATH}"
    local tool found directory
    for tool in lark-cli node uv; do
        found="$(command -v "${tool}" 2>/dev/null || true)"
        [ -n "${found}" ] || continue
        directory="$(dirname "${found}")"
        case ":${agent_path}:" in
            *":${directory}:"*) ;;
            *) agent_path="${agent_path}:${directory}" ;;
        esac
    done
    printf '%s' "${agent_path}"
}

verify_agent_path() {
    local agent_path="$1"
    env -i PATH="${agent_path}" /bin/sh -c 'command -v lark-cli' >/dev/null 2>&1 \
        || die 1 "launchd 用的 PATH（${agent_path}）下找不到 lark-cli。请把 lark-cli 装到这些目录之一，或检查它的路径里有没有冒号等特殊字符。"
}

escape_for_sed() {
    printf '%s' "$1" | sed 's/[&|\\]/\\&/g'
}

render_plist() {
    local agent_path="$1"
    sed \
        -e "s|__REPO__|$(escape_for_sed "${REPO_DIR}")|g" \
        -e "s|__HOME__|$(escape_for_sed "${HOME}")|g" \
        -e "s|__PATH__|$(escape_for_sed "${agent_path}")|g" \
        "${PLIST_TEMPLATE}"
}

lint_plist() {
    local file="$1"
    if command -v plutil >/dev/null 2>&1; then
        plutil -lint "${file}" >/dev/null \
            || die 1 "渲染出的 plist 没通过 plutil -lint：请检查 ${REPO_DIR} 和 ${HOME} 的路径里有没有特殊字符。"
    fi
}

check_runtime_config() {
    local output
    if ! output="$(cd "${REPO_DIR}" && "${REPO_DIR}/.venv/bin/python" -c 'import config; config.validate()' 2>&1)"; then
        printf '%s\n' "${output}" >&2
        die "${EXIT_BAD_ENV}" "启动自检没通过（上面是 bot 自己的报错）。还没有停掉旧进程，也没有安装任何东西。请修好 .env 后重新运行 deploy/install.sh。"
    fi
}

command_of() {
    ps -o command= -p "$1" 2>/dev/null | sed 's/[[:space:]]*$//' || true
}

is_alive() {
    kill -0 "$1" 2>/dev/null
}

stop_ctl_started_bot() {
    [ -f "${PID_FILE}" ] || return 0
    local pid
    pid="$(tr -d '[:space:]' < "${PID_FILE}")"
    case "${pid}" in
        ''|*[!0-9]*) warn "${PID_FILE} 里的内容不是 PID，已忽略。"; return 0 ;;
    esac
    local expected="${REPO_DIR}/.venv/bin/python -m bot"
    if [ "$(command_of "${pid}")" != "${expected}" ]; then
        say "${PID_FILE} 指向的进程（PID ${pid}）不是这个仓库的 bot，不会动它。"
        return 0
    fi
    say "发现 ctl.sh 启动的旧 bot（PID ${pid}），先停掉，避免同一条消息被回复两次..."
    local children child waited=0
    children="$(pgrep -P "${pid}" 2>/dev/null || true)"
    kill -TERM "${pid}" 2>/dev/null || true
    while is_alive "${pid}" && [ "${waited}" -lt "${STOP_WAIT_SECONDS}" ]; do
        sleep 1
        waited=$((waited + 1))
    done
    if is_alive "${pid}"; then
        kill -KILL "${pid}" 2>/dev/null || true
    fi
    for child in ${children}; do
        case "$(command_of "${child}")" in
            *lark-cli*) kill -TERM "${child}" 2>/dev/null || true ;;
        esac
    done
    rm -f "${PID_FILE}"
}

wait_until_unloaded() {
    local waited=0
    while launchctl print "${LAUNCHD_DOMAIN}/${AGENT_LABEL}" >/dev/null 2>&1; do
        if [ "${waited}" -ge "${BOOTOUT_WAIT_SECONDS}" ]; then
            die 1 "旧的 launchd 任务 ${BOOTOUT_WAIT_SECONDS} 秒还没退出。请等它退出后重新运行 deploy/install.sh，或手动 launchctl bootout ${LAUNCHD_DOMAIN}/${AGENT_LABEL}。"
        fi
        sleep 1
        waited=$((waited + 1))
    done
}

require_command uv "请先安装 uv：brew install uv"
require_command lark-cli "请先安装 lark-cli：npx @larksuite/cli@latest install"
command -v node >/dev/null 2>&1 || warn "找不到 node。lark-cli 的部分功能依赖它：brew install node"

refuse_when_tracked_files_changed
check_env_file

[ -f "${REPO_DIR}/data/jobs.yaml" ] || say "提示：data/jobs.yaml 不存在，调度器会空跑。需要定时任务时参考 data/jobs.example.yaml 创建它。"

AGENT_PATH="$(build_agent_path)"
verify_agent_path "${AGENT_PATH}"

RENDERED="$(mktemp)"
trap 'rm -f "${RENDERED}"' EXIT
render_plist "${AGENT_PATH}" > "${RENDERED}"
lint_plist "${RENDERED}"

if [ "${DRY_RUN}" -eq 1 ]; then
    say "--dry-run：只检查和渲染，不改动任何东西。渲染出的 plist 如下："
    cat "${RENDERED}"
    exit 0
fi

say "同步依赖..."
(cd "${REPO_DIR}" && uv sync --frozen) \
    || die 1 "uv sync --frozen 失败：看上面的报错，修好后重新运行 deploy/install.sh。"

check_runtime_config

stop_ctl_started_bot

mkdir -p "$(dirname "${PLIST_TARGET}")" "$(dirname "${LOG_FILE}")"
cp "${RENDERED}" "${PLIST_TARGET}"

launchctl bootout "${LAUNCHD_DOMAIN}/${AGENT_LABEL}" 2>/dev/null || true
wait_until_unloaded
launchctl bootstrap "${LAUNCHD_DOMAIN}" "${PLIST_TARGET}" \
    || die 1 "launchctl bootstrap 失败：看上面的报错。可以先 launchctl bootout ${LAUNCHD_DOMAIN}/${AGENT_LABEL} 再重新运行 deploy/install.sh。"

sleep "${LARKBOT_LAUNCHD_SETTLE_SECONDS:-2}"
show_agent_state
say "下一步：在飞书给 bot 发 /jobs，确认它回复；冒烟清单见 docs/dev/smoke-deploy.md。"
