# PR 4–6 实现计划：飞书里的使用体验

属于 `docs/dev/2026-12-11-scheduler-and-hardening.md` 第 11 节的 PR 4、5、6（2026-12-12 插入）。PR 5 从原 PR 10 拆出来提前，第 6 节的设计在这里有三处改动，见"与原设计的差异"。

## 为什么

部署后在飞书里用了一天，有三个问题：

1. 要停掉一个任务，bot 只会回"发 /pause 或改 jobs.yaml"。你不想记命令，希望说一句话或者点一下就完成。
2. bot 发的都是纯文本，任务列表、失败提醒、日报挤成一团，不好看。
3. bot 执行多步任务时提交的计划，聊天记录一刷就找不到了，希望集中存进一个飞书文档。

## 总原则

- **不让你用指令**：bot 发出的任何内容都不再提斜杠命令。斜杠命令的处理代码保留，作为 LLM 不可用时的后备，但不出现在提示、帮助和人设里。
- **结构化**：任务、运行结果、提醒、确认请求一律用飞书卡片；agent 的普通回复用 markdown 发送，标题、加粗、列表都能正常显示。
- **能点就不用打字**：卡片上放按钮；打字说也行，回复"确认"同样生效。
- **改动由代码执行**：LLM 只能提议改动。卡片内容和按钮由代码按真实数据生成，你点击按钮或回复确认后由代码执行，不经过 LLM。

## PR 4 `feat`：结构化输出

做：
- `bot/transport.send_reply` 改用 `--markdown`；新增 `send_card(chat_id, card)`，用 `--msg-type interactive --content`
- `jobs/cards.py`（领域，纯函数，返回卡片 JSON 的 dict）：任务列表、任务详情、单次运行输出、失败/恢复/成功/停摆提醒、日报、启动通知、配置校验失败。状态用颜色标签（运行中蓝、启用绿、已暂停灰、失败红），时间用本地时区
- `Alert` 加 `card` 字段；`LarkCliNotifier` 有卡片时发卡片，没有时发文本
- 斜杠命令的回复保持文本：它们是后备入口，改成卡片要先解冻 `bot/commands.py`，不值得
- 人设 [输出规范] 补一条：聊天回复先给结论，用短标题和列表组织；不用表格（飞书消息不显示表格），需要表格时写进文档
- 已有的文本渲染（`jobs.views`、`Alert.text`）保留，作为卡片发送失败时的退路，也给 PR 5 的工具返回给 LLM 用

这一步还没有按钮，卡片只负责展示。去掉斜杠命令提示放在 PR 5：那时已经能用说话查任务，不会出现没法查的空档。

## PR 5 `feat`：用说话和按钮管理任务

做：
- 只读工具 `list_jobs`、`get_job_runs`：你问"有哪些任务""昨晚哪些失败了"，bot 回的是代码渲染好的卡片，LLM 只负责选择调用哪个工具
- `propose_job_change(action, job_id)`：action 是 delete、pause、resume、run。只存一条待确认的提议，然后发一张确认卡片（任务 id、名称、schedule、command，下面两个按钮"确认删除"和"取消"）
- 任务列表卡片每一行带按钮：暂停或恢复、立即运行、删除。暂停、恢复、立即运行点了直接执行（点击本身就是你的确认）；删除先换成确认卡片
- 按钮回调：新开一个 `lark-cli event consume card.action.trigger` 进程，和消息消费并列。`operator_id` 不是 owner 就丢弃并记日志，按 `event_id` 去重
- 按钮的 value 带提议 id，过期或已被替换的提议点了无效，卡片更新成"已过期"。执行后用回调 token 把卡片改成结果状态（"已删除 hello"，按钮消失）
- 去掉所有提到斜杠命令的文案：`jobs.service._find_job` 的"发送 /jobs 查看"、人设提示词
- 删除任务：store、端口、service；运行历史保留；结果卡片里附上被删掉的 YAML 片段，误删时粘回去即可恢复
- 文字确认：同一个会话同一时间只有一条待确认的提议，10 分钟有效；删除只认“确认”“确定”，暂停、恢复、立即运行也认“好”“可以”这类词；你整条回复是确认词就执行，是取消词就作废，其他内容让提议作废，消息照常交给 agent
- `shared/confirmation.py`：`parse_confirmation(text) -> CONFIRM | CANCEL | OTHER`。去掉首尾空白和标点后整条等于确认词（确认、好、好的、是、是的、可以、ok、yes）才算确认；含否定词（别、不、没、先不、不要、取消、算了）一律不算确认。以后 S2 复用

不做（仍在 PR 13）：自然语言新增、修改任务（要生成并展示 shell 命令）、`type: agent` 任务和 `allow_write`。

**需要你做一次**：飞书开发者后台 → 应用 → 事件与回调 → 回调配置，打开卡片回传交互（`card.action.trigger`），然后发布一个新版本。没打开时消费进程能启动但收不到点击；按钮点了没反应时，文字确认照样能用。

## PR 6 `feat`：执行计划存进飞书文档

做：
- 新配置 `PLAN_DOC_URL`：一个专门的飞书文档。没配置时第一次提交计划自动新建"larkBot 执行计划"，把链接存进 jobs 的 state，之后一直往这个文档追加
- agent 每次 `submit_plan`，代码把这一条追加到文档末尾：时间、你的原话、当前角色、编号步骤、状态"待确认"
- 你确认或取消后、任务结束后，在同一条记录下追加状态和结果（成功时附交付物链接，失败时附错误摘要）。只追加，不覆盖、不删除
- 发给你的计划卡片底部带"在文档里查看"链接
- 写文档失败不影响任务执行，只记日志 `bot.plan_doc_failed`

实现时的调整（PR 6）：
- 配置名是 `PLAN_DOC`，链接或 token 都行。自动新建的文档以 bot 身份创建，再把 `OWNER_OPEN_ID` 加为可管理：你本机 lark-cli 的用户登录会过期，bot 身份不会。文档 id 和链接存在 `jobs.db` 的 state 表里，重启后接着用
- 启动时就在后台建好文档；所有写入走一个单线程队列，按顺序追加，不拖慢回复
- 链接放在这一轮的最终回复（或"等你确认"的那条回复）末尾，而不是计划消息里：计划消息发出时这一条记录还没写进文档
- 记录没有写"当前角色"：PR 8 要合并角色，到时再看要不要加
- 结果摘录是最终回复的前 500 字，交付物链接在回复里就会一起带上；失败时写错误摘要；任务被取消、被补充或被新任务顶掉时记"已取消"
- 路由先做了一次不改行为的重构（解冻 `bot/router.py`），再加挂钩
- 记录是附带功能：记录过程中任何异常都只记日志（`plan_doc.unexpected`），不会让任务失败或丢回复
- 高危操作的暂停（"⚠️ 即将执行"）和计划确认一样算"等你回复"，计划保持打开，不记"完成"
- 同一个对话里出了新计划而旧计划还开着（比如确认后 agent 重新规划），旧计划记"已重新规划为 #N"，不会悬空
- 计划步骤压成一行、单条最多 200 字、最多 30 条，避免模型输出在文档里伪造标题或结果行
- 退出时不等写入队列，避免 lark-cli 卡住拖慢重启；进程退出前队列里已有的记录仍会写完
- 已知限制：打开的计划按对话记，不按任务记。高危暂停后你转去问一件不相干的事，这件事的结果会记到那个计划下；刚被取消的任务和新任务几乎同时结束时，也可能串到一起。真遇到再改成按任务记

## 与原设计的差异

1. **确认方式**：原设计要回复"确认 K7Q2"这样的确认码。这次改成按钮加"确认"文字回复。按钮绑定提议 id，不会点错；文字确认靠"一次只有一条提议、10 分钟过期"来防错。确认码留到 PR 13 新增、修改任务时再评估。
2. **范围**：原设计把增删改放在一起；这次先只做不需要生成命令的操作。
3. **斜杠命令**：原设计把斜杠命令当主要入口；现在它们只是后备，不再对你提起。

## 模块和接口

```text
shared/confirmation.py   parse_confirmation，纯函数（PR 5）
jobs/cards.py            领域：提醒类卡片和共用的卡片积木，纯函数（PR 4）
jobs/interactive_cards.py 领域：任务列表、详情、运行记录、确认、结果卡片，带按钮（PR 5）
jobs/change.py           领域：JobChange、ChangeKind、AppliedChange、按钮 value（PR 5）
jobs/model.py            Alert 加 card_json（PR 4）
jobs/notify.py           有卡片时发 interactive 消息（PR 4）
jobs/ports.py            JobsSource 加 remove(job_id) -> Result[str]（PR 5）
jobs/store.py            YamlJobsStore.remove，和 set_enabled 共用原子写入（PR 5）
jobs/service.py          list_card、job_card、recent_runs_card/text、job、apply_change（PR 5）
bot/transport.py         send_reply 走 markdown（PR 4）；send_card、update_card、LarkCardChannel（PR 5）
bot/job_changes.py       PendingJobChanges：chat_id → 提议，时钟注入（PR 5）
bot/job_control.py       JobControl：工具、文字确认、按钮回调都走它（PR 5）
bot/card_actions.py      解析 card.action.trigger 事件，起监听进程（PR 5）
bot/inbox.py             消息先过这里：有待确认提议且回复是确认/取消词时就地处理，否则交给 router（PR 5）
bot/app.py               main 从 bot/__init__.py 搬过来，带类型；bot/__init__.py 只剩工具注册顺序（PR 5）
bot/jobs_runtime.py      组装 JobControl、起按钮监听，退出时先停监听（PR 5）
job_tools.py             list_jobs、get_job_runs、propose_job_change，都是 read 类（PR 5）
plans/journal.py         计划记录：条目格式（纯函数）、编号、找到或新建文档、后台追加（PR 6）
bot/plan_doc.py          LarkPlanDoc：lark-cli 新建文档、加权限、追加（PR 6）
```

`jobs.cards`、`jobs.change` 加进 import-linter 的领域层和 `make mutate`。`job_tools` 在 `bot/__init__.py` 里排在 `plan_tool` 之后注册，`tool_registration_order.golden` 追加三行。

## 人设提示词（PR 5 的最终文案）

> 你不能自己安排定时执行或定时汇报，也不能在对话结束后主动发消息。定时任务由 data/jobs.yaml 定义。用户问任务情况时调用 list_jobs、get_job_runs，结果会以卡片直接发给用户，你只补充一两句结论。用户要删除、暂停、恢复或立即运行已有任务时，先用 list_jobs 找到任务 id，再调用 propose_job_change；改动要等用户点按钮或回复确认才生效，提议后不要说"已删除""已暂停"。用户要新增或修改定时任务时，给出可直接粘贴进 jobs.yaml 的 YAML 片段，不要说"已记下"或答应以后主动汇报。不要让用户输入斜杠命令。

`tests/unit/personas/test_scheduling_boundary.py` 现在断言提示词里有 `/jobs`。这条和"不让你用指令"的新需求冲突，改成断言提示词里**没有**斜杠命令、有 `list_jobs` 和 `propose_job_change`；其余三条断言不变。这是需求变更，提交带 `Spec-Change:` trailer。

## 错误码和日志（登记进 CONVENTIONS）

| 名字 | 说明 |
|---|---|
| `jobs.unknown_job` | 沿用；`store.remove`、`describe_change` 也返回它 |
| `bot.job_change_proposed` | 产生一条待确认提议（chat_id、kind、job_id、proposal_id） |
| `bot.job_change_applied` | 确认后执行完成（来源：按钮或文字，结果码） |
| `bot.card_action_rejected` | 按钮点击不是 owner 发的，已丢弃 |
| `bot.card_update_failed` | 回调后更新卡片失败，只记日志 |
| `bot.plan_doc_failed` | 写计划文档失败，只记日志，任务照常 |

## 测试顺序（每步先写失败的测试）

PR 4：
1. `jobs/cards.py`：每种卡片的结构快照（golden），空列表、已暂停、运行中、失败带输出末尾的情况；性质测试：任何任务列表渲染出的卡片都是合法 JSON，每个任务恰好出现一次
2. `LarkCliNotifier`：有卡片时的 argv；没卡片时和以前一样
3. `send_reply` 走 markdown、`send_card` 的 argv；发送失败时退回文本

PR 5：
1. `parse_confirmation`：列举测试（"确认"、"好的。"、"先别删"、"不确认"、"确认一下这个任务是干嘛的"）；性质测试：含否定词的消息永远不是 CONFIRM
2. `YamlJobsStore.remove`：其他任务、注释、缩进不变；返回的片段能粘回并重新解析；id 不存在返回 `jobs.unknown_job`
3. `JobsService.delete / describe_change / apply_change`：内存 fake；删除后列表里没有、历史还在、停摆标记被清掉；四种操作各一遍
4. `PendingJobChanges`：确认执行一次后清掉；过期不执行；取消；其他内容作废；新提议替换旧提议；旧提议的按钮无效
5. `card_actions`：非 owner 丢弃并记日志；重复 event_id 只执行一次；暂停按钮直接执行，删除按钮先出确认卡片
6. router：有提议时"确认"不进 agent、不进计划确认流程；没有提议时"确认"照旧
7. 工具：未知 id 不产生提议；jobs 未启用时三个工具的回复
8. 人设：上面说的断言调整；`test_unknown_job_gets_the_friendly_message` 里 `/jobs` 的断言同样改成"不含斜杠命令"（Spec-Change）
9. 扫描 `jobs/` `bot/` `personas/` 里发给用户的字符串常量，断言不含 `/jobs` `/pause` 等命令

PR 6：
1. `plan_doc`：用 fake 文档网关；没配置时新建一次并记住链接；每次计划追加一条；状态更新只追加；写失败不抛到 agent
2. 计划卡片带文档链接

每个 PR 提交前跑 `make verify`。
