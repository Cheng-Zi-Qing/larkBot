# 部署到常开的 Mac

larkBot 由 launchd 保活，label 是 `com.larkbot.agent`，日志在 `~/Library/Logs/larkbot.log`。所有脚本在 larkBot 仓库根目录执行。

## 首次安装

前提：已装 `uv` 和 `lark-cli`（`node` 没有只警告），`.env` 里填好 `OWNER_OPEN_ID` 和所选 provider 的 API key。

```bash
git switch main && git pull --ff-only
deploy/install.sh --dry-run    # 只检查和渲染，不改动任何东西
deploy/install.sh
```

安装脚本按顺序做：

1. 检查工具；已跟踪文件有改动时拒绝继续（退出码 2，会列出文件）；检查 `.env`（缺项退出码 3）
2. 渲染 plist 并用 `plutil -lint` 检查。plist 的 PATH 是固定的基础路径加上安装时 `lark-cli`、`node`、`uv` 所在的目录，并确认 launchd 用这个 PATH 能找到 `lark-cli`
3. `uv sync --frozen`，然后用仓库的 `.env` 在干净环境里（`env -i`，只带 HOME 和 launchd 的 PATH，所以只在你 shell 里 export 的密钥不算数）跑启动自检（`config.validate()`），不通过就退出（退出码 3），此时还没有停任何进程、没有安装任何东西
4. 停掉 `scripts/ctl.sh` 启动的旧 bot：只在 `run/bot.pid` 指向的进程命令行形如 `…python… -m bot`（macOS 框架版 Python 在 `ps` 里显示的是 `Python.app` 里的路径，不是 `.venv/bin/python`）且它的工作目录就是这个仓库时才动它，向它发 SIGTERM，等它退出，再停它名下的 `lark-cli` 子进程；pid 文件指向别的进程时不会动；指向的是另一份 larkBot（命令行形如 `…python… -m bot` 但工作目录不是这个仓库）时退出码 4，打印 PID 和命令，由你确认后 `kill`。大小写或软链接不同的路径靠工作目录判断是不是同一个仓库
5. 安装 plist，`launchctl bootout`，等旧任务真正退出（最多 65 秒），再确认这个仓库里没有任何工作目录是这个仓库、还活着的 `python -m bot`（有就退出码 4），然后 `bootstrap`，打印状态和日志末尾

可以重复执行。

`data/jobs.yaml` 不存在时调度器空跑，脚本不会替你创建，参考 `data/jobs.example.yaml`。

装完后按 `docs/dev/smoke-deploy.md` 走一遍冒烟清单。

## 本地扩展，升级不会覆盖

这台机器上自己加的东西不要改仓库里已跟踪的文件，放进下面两处（都不进 git）：

- `tools_custom/`：放工具模块。启动时在全部内置工具之后加载每个不以 `_` 开头的 `*.py`，模块里用 `tools.register(tools.ToolDef(...))` 注册。参考 `tools_custom/example.py.txt`。加载失败（抛异常、`sys.exit`、和已有工具同名、schema 缺 name/description 或 input_schema 不是 object）的模块会整体回滚并跳过，日志里搜 `bot.custom_tool_failed`、`bot.custom_tool_conflict`、`bot.custom_tool_invalid`。目录位置用 `TOOLS_CUSTOM_DIR` 改
- `personas_custom/rules.md`：存在时，内容追加在所有角色的基础规则之后。位置用 `PERSONA_RULES_FILE` 改

已经直接改了已跟踪文件（例如包装脚本的 `evalcases_status` 工具）时，`install.sh` 和 `upgrade.sh` 会拒绝继续并列出文件。处理办法：把改动挪进 `tools_custom/`，再 `git checkout -- <文件>` 还原。

## 升级

```bash
deploy/upgrade.sh
```

做的事：本地改动检查、`git pull --ff-only`、`uv sync --frozen`、`launchctl kickstart -k`、打印日志末尾。plist 模板本身有变化时（看发布说明），重新运行 `deploy/install.sh`。

## 回滚

```bash
git checkout v<上一个版本>      # 例如 v0.2.0
uv sync --frozen
launchctl kickstart -k gui/$(id -u)/com.larkbot.agent
```

回滚后仓库处于 detached HEAD，`upgrade.sh` 会提示先 `git switch main`。

## 看日志、状态、停用

```bash
tail -f ~/Library/Logs/larkbot.log
launchctl print gui/$(id -u)/com.larkbot.agent | grep -E 'state|pid|last exit'
launchctl bootout gui/$(id -u)/com.larkbot.agent     # 停用；重新启用运行 deploy/install.sh
```

飞书消息没有回复时，在日志里搜 `bot.sender_rejected`，把里面的 sender_id 填进 `.env` 的 `OWNER_OPEN_ID`，再 kickstart。

## 自监控（可选）

在 healthchecks.io 建一个检查，周期 5 分钟、宽限 10 分钟，把 ping 地址写进 `.env` 的 `HEALTHCHECK_URL`，然后 `launchctl kickstart -k`。不配就关闭。调度循环每 5 分钟 ping 一次，ping 只带时间和来源 IP，不含任何内容；失败只记日志 `jobs.healthcheck_failed`。

## 迁移两个现有 launchd 任务

两个任务是 `com.evalcases.x-stats-refresh` 和 `com.evalcases.github-showcase`。建议先迁 X 数据刷新（Vercel 上有备份 cron），showcase 同步在 larkBot 稳定运行一周后再迁。

1. 部署 larkBot，`data/jobs.yaml` 里把要迁的任务先设成 `enabled: false`
2. 在那台 Mac 上停掉旧任务，plist 改名留作备份：

   ```bash
   launchctl bootout gui/$(id -u)/com.evalcases.x-stats-refresh
   mv ~/Library/LaunchAgents/com.evalcases.x-stats-refresh.plist \
      ~/Library/LaunchAgents/com.evalcases.x-stats-refresh.plist.bak
   ```

   showcase 同理，把名字换成 `com.evalcases.github-showcase`
3. 在飞书里说“恢复 x-stats-refresh”，确认后再说“立即运行 x-stats-refresh”（或在任务列表卡片上点按钮），确认成功
4. 观察 24 小时，看第二天的日报
5. 回滚：飞书里说“暂停 x-stats-refresh”并确认，把 plist 改回原名再启动：

   ```bash
   mv ~/Library/LaunchAgents/com.evalcases.x-stats-refresh.plist.bak \
      ~/Library/LaunchAgents/com.evalcases.x-stats-refresh.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.evalcases.x-stats-refresh.plist
   ```

两个任务在 `jobs.yaml` 里的 `command` 或 `shell` 要以那台 Mac 上 plist 的实际内容为准。迁移前把两个 plist 的内容贴出来核对，这一步还没做，本文不给具体的 YAML。
