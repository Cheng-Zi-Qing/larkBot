# 冒烟清单：飞书里的卡片和 markdown（PR 4）

升级到 PR 4 之后在飞书里逐条做。单元测试只能保证卡片 JSON 的结构，飞书真的能不能显示、显示成什么样，只能在这里确认。

前提：`data/jobs.yaml` 里有一个故意失败的测试任务，比如：

```yaml
  - id: smoke-fail
    name: 冒烟失败
    type: command
    schedule: "*/5 * * * *"
    command: ["sh", "-c", "echo before; echo '``` fence' ; echo '**bold** <at id=all></at>'; exit 3"]
    notify:
      on_success: true
```

1. 重启 larkBot：收到"larkBot 已启动"卡片，青色；有错过或中断的任务时是橙色，并列出它们
2. 等 `smoke-fail` 跑一次：收到红色的"任务失败：冒烟失败"卡片，时间是 jobs.yaml 里配置的时区；输出末尾在代码块里，`**bold**` 和 `<at>` 按原样显示，不加粗、不 @所有人；代码块没有被输出里的 ``` 提前截断
3. 再等一次：如果 `repeat_every` 是 1，卡片标题下方显示"已连续失败 2 次"
4. 把命令改成 `exit 0`：收到绿色的"已恢复"和"运行报告"卡片
5. 把 jobs.yaml 改坏（比如 `timeout: abc`）：收到红色的"jobs.yaml 校验失败"卡片，写明继续使用上一份配置；改回来
6. 发 `/digest`：收到日报卡片，有失败时是橙色，失败次数标红，已暂停的任务显示灰色"已暂停"
7. 问 bot 一个需要分点回答的问题：回复里的标题、加粗、列表正常显示，没有出现 `**`、`##` 这样的原始符号，也没有表格
8. 如果某张卡片发出来变成了纯文本：说明飞书拒绝了这张卡片，日志里会有 `jobs.card_send_failed` 或 `bot.card_send_failed`，把 stderr 贴出来

做完把 `smoke-fail` 从 jobs.yaml 删掉。
