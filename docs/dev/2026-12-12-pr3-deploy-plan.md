# PR 3 实现计划：部署到常开的 Mac

属于 `docs/dev/2026-12-11-scheduler-and-hardening.md` 第 11 节的 PR 3，设计以第 10 节为准。本文件把它落到文件和测试上。

## 约束

- 那台 Mac 我连不上：脚本由你在那台机器上执行，所以脚本要自己检查前提、出错时说清楚下一步怎么做
- 那台 Mac 上的 larkBot 有你本地加的东西（比如包装脚本的 `evalcases_status` 工具），没进 GitHub。部署和升级**绝不覆盖本地改动**；以后本地扩展放进不进 git 的扩展目录
- 同一时间只能有一个 bot 在消费飞书事件，否则每条消息会被回复两次：安装时先停掉 `ctl.sh` 启动的旧进程

## 文件

### `deploy/launchd/com.larkbot.agent.plist`（模板）

占位符 `__REPO__`、`__HOME__`，由 install.sh 渲染：

- `ProgramArguments`：`__REPO__/.venv/bin/python -m bot`；`WorkingDirectory`：`__REPO__`
- `RunAtLoad`、`KeepAlive`、`ThrottleInterval=10`、`ExitTimeOut=30`（给 SIGTERM 收尾留时间）
- `EnvironmentVariables.PATH`：`/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin`
- 日志：`__HOME__/Library/Logs/larkbot.log`（stdout 和 stderr 同一个文件）

### `deploy/install.sh`（首次安装，可重复执行）

1. 前提：`uv`、`lark-cli` 必须有；`node` 没有只警告
2. **本地改动保护**：`git status --porcelain --untracked-files=no` 不为空时，列出这些文件，说明"请先把它们挪进 tools_custom/ 或提交到分支"，退出码 2。未跟踪的文件（扩展目录、data/、.env）不算
3. `uv sync --frozen`
4. 检查 `.env`：`OWNER_OPEN_ID` 必填；`LLM_PROVIDER` 对应的 key 必填。缺了列出缺哪些，退出码 3
5. `data/jobs.yaml` 不存在时提示（调度器会空跑），不自动创建
6. 停掉旧进程：`data/bot.pid`（或 ctl.sh 用的 pid 文件，按 ctl.sh 实际路径）指向的进程还活着就 `scripts/ctl.sh stop`
7. 渲染 plist 到 `~/Library/LaunchAgents/com.larkbot.agent.plist`；`launchctl bootout gui/$UID/com.larkbot.agent`（忽略"未加载"错误）；`launchctl bootstrap gui/$UID <plist>`
8. 打印 `launchctl print` 的状态行和日志最后 20 行，提示下一步：在飞书给 bot 发 `/jobs`

`--dry-run`：只做检查和渲染（输出到 stdout），不碰 launchctl 和进程。

### `deploy/upgrade.sh`

本地改动保护 → `git pull --ff-only` → `uv sync --frozen` → `launchctl kickstart -k gui/$UID/com.larkbot.agent` → 打印日志末尾。保护和 install 共用一个函数（`deploy/lib.sh`）。

### 本地扩展目录

- `tools_custom/`（加进 `.gitignore`，仓库里只留 `tools_custom/README.md` 和 `tools_custom/example.py.txt`，用 `!` 例外放行）：启动时在全部内置工具注册**之后**加载其中每个不以 `_` 开头的 `*.py`，模块里用 `tools.register(ToolDef(...))` 注册。加载失败的模块记日志 `bot.custom_tool_failed`（登记到 CONVENTIONS）并跳过，不影响启动。配置 `TOOLS_CUSTOM_DIR`，默认 `./tools_custom`。照 `hooks.load_custom_hooks` 的写法
- `personas_custom/rules.md`（同样 gitignore）：存在时内容追加在 `BASE_RULES` 之后。配置 `PERSONA_RULES_FILE`，默认 `./personas_custom/rules.md`
- 内置工具的注册顺序不能变：`tests/unit/test_registration_order.py` 必须通过；新测试验证自定义工具排在内置之后、坏模块被跳过

### 自监控：healthchecks.io

- 可选配置 `HEALTHCHECK_URL`；不配就关闭
- 调度循环的心跳（已有，每分钟最多写一次）同时 ping 这个 URL，最多每 5 分钟一次；ping 在独立线程里做，超时 10s，失败只记日志 `jobs.healthcheck_failed`，不影响调度
- 接口：`jobs/ports.py` 加 `HealthPinger` Protocol，`jobs/healthcheck.py` 用 urllib 实现，测试用 fake

### M5：默认模型

`config._DEFAULT_MODELS` 更新为当前型号。先加载 `claude-api` skill 核对 Anthropic 当前型号 ID，不凭记忆写；OpenAI 的默认值保持不动。

### M6：版本

- `pyproject.toml` 版本 `0.3.0`；启动通知里的版本号从同一个地方读（确认现在的来源，统一成一处）
- 合并后打 tag `v0.3.0`（这一步由合并的人做，不在 PR 里）

### 文档

- `deploy/README.md`：首次安装、升级、回滚（`git checkout v<上一个版本>` → `uv sync --frozen` → `launchctl kickstart -k`）、看日志、停用（`launchctl bootout`）、本地扩展目录怎么用
- `docs/dev/smoke-deploy.md`：部署后手动冒烟清单
  1. 发任意消息：bot 回复；不回复时到日志里搜 `bot.sender_rejected`，把里面的 sender_id 填进 `OWNER_OPEN_ID` 再 kickstart
  2. `/jobs` 能列出任务
  3. 写一个 `echo` 测试任务、`on_success: true`，`/run` 后收到报告
  4. `kill` 掉 bot 进程，launchd 10 秒内拉起，收到启动通知（30 分钟内重复重启只发一次）
- 两个现有 launchd 任务的迁移步骤按设计文档第 10 节，写进 `deploy/README.md`；具体命令等拿到 plist 内容后另补

## 测试

- `tests/integration/deploy/`：在 `tmp_path` 里建一个临时 git 仓库，PATH 前面放假的 `uv`、`lark-cli`、`launchctl`（记录调用参数的小脚本），跑 `install.sh --dry-run` 和正式模式：
  - 有已跟踪文件的改动 → 退出码 2，输出列出文件，不调用 launchctl
  - 只有未跟踪文件 → 继续
  - `.env` 缺 `OWNER_OPEN_ID` → 退出码 3
  - 渲染出的 plist 能被 `plutil -lint` 通过，路径占位符全部替换
  - 正式模式按顺序调用 bootout、bootstrap
  - upgrade：有改动时不执行 `git pull`
- 扩展目录、healthcheck 的单元测试
- `make verify` 全绿；覆盖率下限按实际值上调
