# 部署后手动冒烟清单

在那台常开的 Mac 上运行 `deploy/install.sh`（或 `deploy/upgrade.sh`）之后，按顺序做。每一步都要真的在飞书里操作，不要靠推测。

1. 发任意消息：bot 回复。不回复时到 `~/Library/Logs/larkbot.log` 里搜 `bot.sender_rejected`，把里面的 sender_id 填进 `.env` 的 `OWNER_OPEN_ID`，再 `launchctl kickstart -k gui/$(id -u)/com.larkbot.agent`
2. 问“有哪些定时任务”：收到任务列表卡片，列出 `data/jobs.yaml` 里的任务
3. 在 `jobs.yaml` 里写一个 `echo` 测试任务，设 `notify: {on_success: true}`，在任务列表卡片上点它的“立即运行”：收到运行报告
4. `kill` 掉 bot 进程（`pgrep -f "python -m bot"` 找 PID）：launchd 在 10 秒内把它拉起（ThrottleInterval），并收到启动通知。30 分钟内重复重启只发一条，其余并入下一条
5. 配了 `HEALTHCHECK_URL` 时：在 healthchecks.io 看到最近 5 分钟内有 ping
6. 放一个会失败的 `tools_custom/` 模块再重启：bot 照常启动，日志里有 `bot.custom_tool_failed`；用完删除这个模块
