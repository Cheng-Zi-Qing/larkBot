# larkBot：定时任务管家 + 全面修复 开发文档

- 日期：2026-12-11
- 状态：已确认（2026-12-11，第 12 节全部按建议执行）
- 分支：按第 11 节的 10 个 PR 拆开，每个 PR 一个分支，用 squash 合入 `main`

## 1. 目标

把 larkBot 从"只在收到飞书消息时才干活的助手"改成**定时任务管家**：

1. 按计划执行一批定时任务（shell 命令任务，例如 X 帖子数据刷新、GitHub showcase 同步；也支持 LLM 巡检任务）
2. 盯住每次执行的结果：失败、超时、该成功却一直没成功时，在飞书私聊里提醒；恢复正常时也告诉你
3. 在飞书里查看和管理任务：查列表、看最近几次运行、手动跑一次、暂停或恢复；也能用自然语言增删改任务，改动前要你确认
4. 任务定义统一放在一个 YAML 文件里，可以直接编辑，也可以通过飞书对话修改，两种方式改的是同一个文件
5. 长期部署在那台常开的 Mac 上，用 launchd 保活
6. 同时修完上次审查发现的全部问题
7. 调整角色：保留管家、商业分析、产品经理、审核四个角色，去掉运营（见第 8 节）
8. 加强飞书文档的操作能力：精确读写、版本回滚、评论协作、模板、表格（见第 9 节）

不做：多用户/多租户、Web 管理界面、分布式调度。

## 2. 总体结构

```
飞书私聊 ──► consumer（带重连） ──► router（只接受 owner 的消息）
                                       │
                ┌──────────────────────┼─────────────────────┐
                ▼                      ▼                     ▼
          斜杠命令 /jobs…         agent（对话）          确认码处理
                │                      │ propose_job_change    │
                ▼                      ▼                       ▼
          jobs.service ◄──────────────────────────────── jobs.store（读写 jobs.yaml）
                │
   scheduler loop（注入时钟）──► runner（命令 / agent 任务）──► run 历史（SQLite）
                                                │
                                                ▼
                                     notify.policy（纯函数）──► 飞书私聊 owner
```

新增目录 `jobs/`：

| 模块 | 职责 |
|---|---|
| `jobs/spec.py` | YAML 的 pydantic 模型和校验（这是外部输入的边界，校验一次就行） |
| `jobs/store.py` | 读写 `jobs.yaml`：用 ruamel.yaml 保留注释，原子写入，按 mtime 热加载 |
| `jobs/schedule.py` | 计算下次触发时间：只用 APScheduler 3.x 的 `CronTrigger`/`IntervalTrigger` 解析 cron 和时区 |
| `jobs/loop.py` | 调度循环；时钟和 sleep 由外部注入，测试时用假时钟 |
| `jobs/runner.py` | 执行命令任务（进程组、超时、环境隔离、输出截断）和 agent 任务 |
| `jobs/history.py` | 运行记录仓储接口，加 SQLite 实现和内存 fake |
| `jobs/policy.py` | 纯函数：根据这次结果和历史，决定要不要发提醒、发什么 |
| `jobs/notify.py` | 通知网关接口，加 lark-cli 实现和内存 fake |
| `jobs/service.py` | 组装上面这些，给命令、agent 工具和调度循环调用 |

调度器为什么不直接用 APScheduler 的 BackgroundScheduler：它自带线程和 jobstore，没法注入时钟，测不了错过触发、补跑、重叠这些情况。所以只借它成熟的 cron 解析和时区处理，循环自己写，大约 100 行。

## 3. 任务定义（`data/jobs.yaml`）

路径由 `JOBS_FILE` 配置，默认 `./data/jobs.yaml`。

```yaml
timezone: Asia/Shanghai
digest_at: "09:00"
jobs:
  - id: x-stats-refresh
    name: X 帖子数据刷新
    type: command
    schedule: "0 * * * *"
    command: ["node", "~/evalcases-stats/evalcases-stats.mjs", "refresh", "--limit", "300"]
    cwd: ~/evalcases-stats
    env_file: ~/evalcases-stats/.env
    timeout: 50m
    expect_success_within: 3h
    notify: {on_failure: true, on_recovery: true, on_success: false, repeat_every: 6}
    enabled: true

  - id: github-showcase
    name: GitHub showcase 同步
    type: command
    schedule: "0 * * * *"
    shell: "…（照搬那台 Mac 上 plist 里的 zsh -c 内容）"
    timeout: 50m
    expect_success_within: 3h

  - id: weekday-brief
    name: 工作日简报
    type: agent
    schedule: "30 8 * * 1-5"
    persona: assistant
    prompt: "汇总我今天的日程、未完成待办和未读重要邮件"
    notify: {on_result: always}
```

字段规则：

- `id`：唯一，`[a-z0-9-]+`；`type`：`command` 或 `agent`
- `schedule`：五段 cron，或 `every: 15m` 这种写法
- 命令任务的 `command`（argv 列表）和 `shell`（字符串，用 `/bin/zsh -c` 执行）二选一
- `timeout` 默认 30m；超时后杀掉整个进程组
- 环境变量：只给最小集合（PATH、HOME、LANG），再加上 `env_file` 和 `env:` 里写的。**不继承 larkBot 自己的密钥**（比如 ANTHROPIC_API_KEY）
- `expect_success_within`：在这段时间里一直没有成功运行就提醒。这能兜住"调度器自己没触发"的情况
- agent 任务的 `notify.on_result`：`always`、`changed` 或 `never`。agent 判断没有值得说的内容时，输出 `NO_UPDATE`，这次就不发消息
- `enabled: false` 表示暂停。飞书里的暂停和恢复也是改这个字段

文件改坏了（校验不通过）：继续用上一份有效配置运行，并在飞书提醒你具体是哪一行、哪个错误。

## 4. 执行语义

- **同一个任务不重叠**：上一次还没跑完时到了下一次触发时间，这次跳过，记一条 `skipped_overlap`，同类提醒每小时最多发一次
- **错过的触发**（进程重启、机器睡眠）：在 `misfire_grace`（默认 10m）以内补跑一次，多次错过也只补一次；超出宽限时间的不补，记 `missed`，交给 `expect_success_within` 去兜底
- **并发**：任务用独立的线程池（`JOBS_MAX_WORKERS`，默认 4），和对话的线程池分开
- **输出**：数据库里只留最后 64KB，完整日志写到 `data/job-logs/<job_id>/<run_id>.log`，保留 30 天
- **运行记录表** `job_runs`：run_id、job_id、scheduled_at、started_at、finished_at、status（ok / failed / timeout / skipped_overlap / missed / crashed / interrupted，运行中的行是 running）。interrupted 表示 larkBot 重启或退出时被中断：它既不算失败也不算成功，不打断连续失败计数、exit_code、output_tail、trigger（schedule / manual / catchup）
- **agent 任务**：用独立的会话（`job:<id>`），不碰你的对话历史和记忆；轮数上限单独配置。默认只开放只读工具，因为无人值守时没人能确认写操作。如果任务确实需要写，比如"每周一把周报写进飞书文档"，要在 YAML 里用 `allow_write` 明确列出允许的操作，而且只能是不会破坏已有内容的写法：新建文档、在文档末尾追加、往表格追加行。整篇覆盖、删除、发消息、发邮件在无人值守时一律禁止。`allow_write` 也属于第 6 节说的需要确认码的改动

实现时的调整（PR 13a，agent 任务）：
- PR 13 拆成两个：13a 是 agent 任务本身（这次），13b 是用说话新增、修改任务
- 字段：`prompt`（必填）、`persona`（默认 assistant）、`max_rounds`（默认 15，上限 40）、`allow_write`（`create_doc`、`append_doc`、`append_sheet_rows`）、`notify.on_result`（`always` 默认、`changed`、`never`）。agent 任务不能写 `command`、`shell`、`cwd`、`env_file`、`env` 和 `notify.on_success`；命令任务不能写 agent 的字段
- 无人值守的循环是单独写的（`agent/unattended.py`），不复用对话的 agent 循环：对话循环里有计划确认、高危确认和记忆写入，定时任务一个都用不上。工具只给只读的，加上 `allow_write` 授权的新建或追加写法；不在范围里的调用回给模型「不允许」，不执行
- 任务的角色由任务自己的 `persona` 决定，不读、也不改对话里的当前角色，所以没用上 12c 设想的 ContextVar
- S6：agent 任务不写对话记忆；工具缓存按运行分会话（`job:<id>:<run_id>`），运行完清掉。原计划是每个任务一个会话 `job:<id>`，但缓存没有过期时间，按任务共用的话第二天会读到前一天的缓存
- agent 运行没有进程组，`running` 行的进程组为空；超时和退出用取消事件停下
- 结果用单独的卡片发（`agent_result`），回复是 `NO_UPDATE` 或空时不发；手动「立即运行」总是发结果
- 审查后收紧（无人值守时没人能把关，被网页、邮件里的指令带偏也不能造成破坏）：
  - 只读工具改成白名单，不再按 category 推断：`drive_download`、`drive_export` 会把文件写到模型指定的本地路径（比如 `tools_custom/`，下次启动会被当代码加载），扩展工具默认也是 read 类，都不给
  - 联网工具默认不给，任务写 `allow_web: true` 才给：任务能读你的邮件和文档时，任何联网调用都可能把内容带出去
  - 追加只能写到任务 `write_targets` 里列出的文档或表格，防止被带偏后往团队共享文档里追加内容
  - `edit_doc` 的追加按 `command=append` 判断（之前误按不存在的 `mode` 判断，覆盖和删除都能通过）；`append_sheet` 不再放行，表格追加只走 `sheet_write` 的 `mode=append` 且不带 `start_cell`
  - 写入的文本不能以 `@` 开头（lark-cli 会读本地文件）、不能以 `=` 开头（公式）、不能有 @提及和 `src=`
  - `web_read` 只读 http 和 https，对话里也一样（之前 `file://` 能读本机文件，这个问题在 13a 之前就有）
  - agent 任务不写文档索引（之前读过的文档会记在你的对话会话名下，`recall_memory` 能搜到）
  - 手动「立即运行」的结果是 NO_UPDATE 时也回一张卡片；`changed` 跳过 NO_UPDATE 的运行，和上一次有内容的结果比
- 第二次安全审查后再收紧：
  - 写入内容从黑名单改成白名单：文档只能写纯文本 Markdown（`doc_format=markdown`，不能有 `<`、`@`、`![`），因为 lark-cli 的 XML 和 Markdown 里有好几种引用本地文件的写法（`<source path="@./.env">`、`![](@./…)` 等），黑名单列不全；没开 `allow_web` 时内容里也不能有网址，因为远程图片和链接预览会被 lark-cli 或飞书去请求，等于把数据带出去
  - 表格：`columns`、`data` 等必须直接给数组，不能是 JSON 文本（之前检查看到的是整串文本，单元格里的公式漏过去了）；单元格不能以 `=` `+` `-` `@` 开头
  - `write_targets` 在 jobs.yaml 校验时就解析成「类型 + token」，看不懂的直接报错；调用时同样解析后精确比对，`/docx/别人的文档/目标token` 这种多一段路径的写法会被拒绝
  - 读工具的参数不能以 `@` 或 `-` 开头（lark-cli 的 JSON 参数支持 `@文件`）
  - `recall_memory` 不再给无人值守任务
  - `web_read` 拒绝本机、内网和保留地址（含跳转后的地址），防止联网任务被带去探测你 Mac 和局域网里的服务
- 已知的行为串扰：任务追加文档也会记进撤销日志（`chat_id` 为空），你在对话里不指定文档说「撤销」时，可能撤的是任务写的那次
- 没做：agent 任务的轮数之外的费用上限；运行日志只存在运行记录里（最多 64KB），不写 `data/job-logs/`；退出时正在进行的 LLM 请求不能中断
- 已确认：`mail +message` 是只读的，读邮件不会把它标成已读（改已读状态要用 `+message-modify`）

实现时的调整（PR 13b，用说话新增、修改任务）：
- `propose_job_change` 多了 `add`、`modify`，模型给一个任务的完整 YAML（`job_yaml`），不给差异片段：整段替换最不容易写错，你也能在卡片上看到完整配置
- 确认卡片列出改了哪些字段（旧值 → 新值），下面是要写入的完整 YAML；确认码 4 位，去掉了容易看混的 0、O、1、I
- 卡片上的按钮也能确认：按钮只认你本人点的，网页或文档里的注入点不了按钮，和第 12 节第 10 条要挡的东西一样。文字确认必须带码，只回「确认」不算，提议保留并提示你带上码
- 修改不能改 id（改 id 等于删掉旧任务再新增，运行记录会对不上）；要改 id 就分两步：新增一个，再删掉旧的
- 写入用和暂停、删除同一套 round-trip 写法：其他任务和注释原样保留，写之前整份文件再校验一次；修改成功后把改之前的那段配置发给你，改错了可以改回去
- 新增的任务直接按 YAML 里的 `enabled` 生效（默认启用）
- 审查后收紧：
  - 写入的不是模型给的原文，而是解码后重新生成的规范 YAML，卡片展示的也是它：原文里的 `!!binary`、`"\x63url"` 这类转义、锚点和合并键可以让卡片上看到的和实际生效的不一样；标签、日期、零宽和方向控制字符直接拒绝，一个任务最多 4000 个字符（卡片有大小上限）
  - 确认码从不交给模型：之前卡片发不出去时会让模型把码转告你，被带偏的模型可以给你看一段无害的配置、骗你回复码。现在卡片发不出去就作废这次提议
  - 码不对的提示里不再写码，改成让你去看最新那张卡片：之前模型连着提议两次时，提示会给出第二个提议的码，而你看过的是第一张卡片
  - 命令任务的卡片列出工作目录、环境文件和环境变量名（不显示值）
  - jobs.yaml 是空文件或只有注释时也能新增，注释保留

## 5. 提醒规则（`jobs/policy.py`，纯函数，有性质测试）

| 情况 | 行为 |
|---|---|
| 第一次失败或超时 | 立即提醒：任务名、退出码、耗时、最后 30 行输出、run_id |
| 连续失败 | 每失败 `repeat_every` 次（默认 6 次）再提醒一次，附上"已连续失败 N 次" |
| 失败后第一次成功 | 发"已恢复"，附上中断了多久 |
| 每次成功（`notify.on_success: true` 时） | 发一条运行报告：任务名、耗时、输出的最后 15 行。用来做"每小时跑完汇报一次"：任务输出里打印的数量（抓取、保存、失败、重试）会原样出现在报告里 |
| 超过 `expect_success_within` 没成功 | 发"疑似停摆"；恢复之前不再重复发 |
| 每天 `digest_at` | 发日报：过去 24 小时每个任务的成功数、失败数，有没有停摆 |
| larkBot 启动 | 发"已启动"，附上上次退出时间、这次版本号，以及停机期间错过了哪些任务 |

每条提醒带幂等键 `job:<run_id>:<kind>`（用 lark-cli 的 `--idempotency-key`），重试发送也不会重复。

## 6. 飞书里的管理方式

斜杠命令（不经过 LLM，结果确定）：

| 命令 | 作用 |
|---|---|
| `/jobs` | 列出全部任务：状态、下次运行时间、上次结果 |
| `/job <id>` | 任务详情和最近 10 次运行 |
| `/logs <id> [n]` | 第 n 次运行的输出末尾（默认最近一次） |
| `/run <id>` | 立即跑一次 |
| `/pause <id>`、`/resume <id>` | 暂停、恢复（会写回 YAML） |
| `/digest` | 立即发一份日报 |

自然语言修改：比如"每天 9 点帮我查一下 xxx"。

1. agent 调用新工具 `propose_job_change`，生成要做的改动（新增、修改或删除），以及改完后的 YAML 片段
2. bot 把差异和一个 4 位确认码发给你，例如"回复 `确认 K7Q2` 生效，10 分钟内有效"
3. 只有你回复的**整条消息**等于"确认 K7Q2"时，router 才会直接调用 `jobs.store` 写入。这一步不经过 LLM，所以网页内容里注入的指令改不了你的任务
4. 新增或修改 `command`/`shell` 任务时，确认消息里会把完整命令原样展示出来

还会新增只读工具 `list_jobs`、`get_job_runs`，你可以直接问"昨晚哪些任务失败了"。

## 7. 全面修复清单（对应上次审查）

### 安全和正确性

| # | 问题 | 改法 | 测试 |
|---|---|---|---|
| S1 | 谁都能私聊 bot，用你的身份操作飞书 | 新增必填配置 `OWNER_OPEN_ID`，缺失时不启动；不是你发的消息直接丢弃，并记日志 `bot.sender_rejected` | 别人发的消息不进入任何处理流程 |
| S2 | "先别执行"会被当成确认 | 抽出一个统一的 `parse_confirmation()`，router 和 planner 都用它：去掉标点后整条消息等于确认词才算确认；含否定词（别、不、先不、不要、取消…）一律不算确认 | 性质测试：任何含否定词的消息都不会被判成确认；列举测试覆盖 "book"、"google" 等误判 |
| S3 | 高危工具确认一次，后面同名调用全部放行 | 确认绑定到单次调用：工具名 + 规范化后参数的哈希 | 确认了发给 A 的邮件，发给 B 时仍然要确认 |
| S4 | 线程池被占满时"取消"无法处理 | 路由和对话执行分成两个线程池（路由 2 个线程，对话 4 个），任务调度再单独一个池 | 4 个长任务在跑时，取消消息能在 1 秒内被处理 |
| S5 | 同一个会话连发两条消息时，可能启动两个 agent | 路由判断按 chat_id 加锁 | 并发送两条消息，只会有一个活跃任务 |
| S6 | 记忆会话是进程级全局变量，定时任务一跑就会混进你的对话历史 | 只服务你一个人，所以人设保持全局一份即可；记忆会话分成两类：你的对话一个会话，每个定时 agent 任务一个独立会话 `job:<id>` | 定时任务跑完后，你的对话历史和记忆里没有它的内容 |
| S7 | Dockerfile 启动 `bot.py`，但这个文件已经不存在 | 按第 12 节第 5 条，删除 Dockerfile、docker-compose.yml、.dockerignore | 无（删除） |

实现时的调整（PR 9）：
- S2：确认只认 `shared.confirmation.is_confirmation`：整条回复按标点拆开后每一段都是确认词（「好的，执行吧」算），任何一段有否定词都不算（「先别执行」不算）。确认词加了「执行」「继续」「开始」「确认执行」「go」。取消仍按关键词宽松匹配，加了「先别」「别执行」，宁可多取消
- S3：高危操作的确认绑定到单次调用（`agent/approvals.py`：工具名 + 去掉首尾空白、键排序后参数的哈希）。暂停时记下等确认的调用；你回复确认后只放行这几个，每个用一次；参数变了就重新问。去掉了"最近几条消息里有确认词就放行所有高危工具"和"同名工具确认一次后全部放行"
- 高危暂停现在和计划确认一样算"等你回复"：下一条消息按确认、取消、调整处理，不会被当成新任务把暂停冲掉
- S4：路由（收消息、判断意图、取消）用 2 个线程，对话执行用 4 个线程，互不占用；定时任务本来就有自己的线程
- S5：同一个对话的消息按 chat_id 加锁依次路由
- S6 挪到 PR 13：现在的定时任务只跑命令，不进对话记忆；等加 agent 类定时任务时一起给每个任务独立的记忆会话

### 可靠性

| # | 改法 |
|---|---|
| R1 | consumer 退出后按指数退避重启（1s 起，最长 60s）；10 分钟内重启超过 5 次就在飞书提醒你 |
| R2 | 工具子进程改用进程组执行，取消时一起杀掉；LLM 请求只能等它超时，文档里写明 |
| R3 | "补充"改成保存原始消息加补充列表，拼接时只拼一层，不再越叠越长 |
| R4 | 重试和清空历史按 SDK 的异常类型判断（BadRequestError、RateLimitError、APITimeoutError），不再匹配类名字符串 |
| R5 | 意图分类用新配置 `LLM_FAST_MODEL`（默认用小模型）；明显的确认、取消用规则直接判断，不调用 LLM |
| R6 | 去重缓存改成按 TTL 淘汰，不再在超过 500 条时整个清空 |
| R7 | `send_reply` 返回成功或失败（带错误码 `transport.send_failed`），调用方据此决定是否重试 |
| R8 | 日志统一成结构化 JSON，自动带 request_id、job_id、run_id；事件名用 `模块.事件` 格式；替换掉散落的 `print` |
| R9 | 启动自检：检查 lark-cli 的 bot 身份和 user 身份是否可用、LLM key 是否可用；任何一项失败都发提醒并写日志，不静默运行 |
| R10 | 给 system prompt 和工具定义开 prompt 缓存（Anthropic 的 `cache_control`）。现在每一轮都把约 70 个工具定义重新发一遍，多轮任务的大部分输入 token 是重复的 |

实现时的调整（PR 10）：
- PR 10 拆成两个：10a 做 R3–R7、R10（对话里的消息处理和 LLM 调用），10b 做 R1、R2、R8、R9（进程、日志、启动自检）
- R4：`llm.is_rate_limited`、`is_timeout`、`is_bad_request` 用 anthropic 和 openai 两个 SDK 的异常类判断；限流重试、清空历史重试、失败回复都改用它们。不再看类名或错误文本里的 "429"
- R5：`LLM_FAST_MODEL` 留空时，主模型是 Claude 且没配 `ANTHROPIC_BASE_URL` 就用 `claude-haiku-5-5`，否则跟主模型（代理不一定有这个模型）。分类的 `max_tokens` 从 10 调到 256，因为新的小模型默认会先思考，10 个 token 可能一个字都输出不了。规则只判断明确的取消（`parse_confirmation` 判为 CANCEL），直接取消、不调 LLM。确认词不走规则：任务执行中判成 confirm 会取消当前任务、拿「好的」重新开一个，规则化以后每句「好的」都会打断任务，所以确认仍交给 LLM，这个行为要不要改等你定。其他情况仍交给 LLM，分类出错记 `bot.intent_classify_failed`，日志 `bot.intent_classified` 带 `source=rule|llm`
- R6：去重按 6 小时 TTL 淘汰，最多记 5000 条，超出时丢最早的；时间用单调时钟，测试里注入
- R7：`send_reply` 返回 `Ok(None)` 或 `Err("transport.send_failed")`。不自动重试：明确拒绝时本来就已改发纯文本，超时可能已经发出，重发会重复。对话的最终回复丢了记 `bot.reply_lost`
- 顺带修了一个从 PR 1 就存在的问题：锁定的 anthropic 2.x 和 openai 3.x 改用 httpx2，`llm.py` 还在传 `httpx.Timeout`，两个 SDK 在发请求前就抛 TypeError，所以按 uv.lock 装出来的环境调不通 LLM。现在用各自 SDK 的 `Timeout`，并加了用真客户端发请求的测试（单元测试原来都 mock 了客户端，所以没发现）
- R1：只重启「启动成功后又退出」的 consumer；第一次启动就失败仍然直接退出，交给 launchd 重启整个进程。连续跑满 5 分钟算稳定，下次退出从 1 秒重新算。10 分钟内退出超过 5 次提醒一次，同一个 10 分钟内不重复提醒
- R2：工具子进程在自己的进程组里跑（`shared/group_process.py`），每 0.1 秒看一次取消；取消或超时时先 SIGTERM 整个组，2 秒后 SIGKILL。取消信号通过 `shared/cancellation.py` 从 agent 循环传到工具，不用改工具的参数。LLM 请求没法中途打断，取消后要等这一轮请求返回（最长是 SDK 的超时）才停
- R8：`print` 只剩 `config.validate` 退出前的提示；其他改成日志。审计用的 `logs/*.jsonl`（工具调用、对话记录）格式不变
- R9：自检在启动后另开线程跑，不拖慢收消息。lark-cli 用 `lark-cli auth status --json --verify` 看 bot 和 user 身份；LLM 用主模型发一个 16 token 的请求，能返回就算通过
- R10：只在模型名以 `claude` 开头时加 `cache_control`（system 一段，加在最后一个工具上）；`LLM_PROMPT_CACHE=0` 可以关掉。OpenAI 兼容的接口不受影响

### 可维护性

| # | 改法 |
|---|---|
| M1 | 删除 `agent/_legacy.py`、`bot/_legacy.py` 和 `AGENT_LEGACY`/`BOT_LEGACY` 开关 |
| M2 | `tools.py` 按领域拆成 `tools/` 包（im、docs、base、sheets、calendar、task、mail、drive、wiki…），对外的导入名保持不变 |
| M3 | `memory.py` 拆成 `memory/` 包（session、cache、doc_index、recall） |
| M4 | 加 `pyproject.toml`，用 uv 管理依赖并提交 `uv.lock`；ruff 做 lint 和格式化；测试迁到 `tests/`，改用 pytest，性质测试用 hypothesis；加 GitHub Actions 跑 ruff 和 pytest |
| M5 | 默认模型更新为当前型号（实现时用 claude-api skill 核对型号 ID，不凭记忆写） |
| M6 | 版本号从 `0.2.0` 开始；会发给使用者的改动合并后打 `v<version>` tag |

新代码按 coding-standards 写：不写注释，预期内的失败返回 Result（错误码如 `jobs.invalid_spec`、`jobs.not_found`），时间、ID、随机数都通过注入。旧代码只在这次要改到的地方顺手调整，不全量重写。

## 8. 角色调整

保留 4 个角色：

| 角色 | 命令 | 侧重 |
|---|---|---|
| 管家（默认） | `/assis` | 日程、待办、邮件、会议纪要、周报早报，以及定时任务管理 |
| 商业分析 | `/assis-a` | 市场全景、可行性评估、行业快扫，产出放进飞书文档和表格 |
| 产品经理 | `/assis-p` | PRD、GTM、竞品，侧重文档的撰写和迭代修改 |
| 审核 | `/assis-r` | 事实核查和报告审阅，把意见以评论的形式留在文档对应的段落上 |

去掉运营：

- 删除 `personas/ops.py`、`persona_tools/ops.py`（content_research_brief、campaign_tracker 两个工具）、`workflows/content_plan.py`（4 个工作流）
- 删除 `/assis-o` 命令；`config.PERSONAS` 里的 ops 条目；`personas/base.py` 里"analyst → pm → ops"的链路描述和"ops 类 14 天"的时效规则
- `workflows/daily_ops.py` 实际属于管家（会议纪要、周报、早报、待办同步），不是运营。它保留，改名为 `workflows/assistant_routines.py`，免得和被删掉的运营混淆
- 人设现在有两处定义：`config.PERSONAS` 和 `personas/` 包。合并成只用 `personas/` 一处

测试：发 `/assis-o` 时提示"没有这个角色"，并列出现有角色；其余 4 个角色的工具集合和工作流匹配跟改动前一致。

实现时的调整（PR 8）：
- 角色的名字、提示词、别名、可用工具类别都只在 `personas/` 里定义；当前角色也由 `personas` 记录（`personas.current()`、`personas.switch()`）。`config.PERSONAS`、`config.set_persona` 等删掉了，`persona_tools` 只负责注册工具
- 换角色不用再输斜杠命令：直接说「切换到产品经理」「换成审稿人」「切到分析师」，后面加逗号或冒号可以接着说要做的事（「切换到产品经理，帮我写个 PRD」）。斜杠命令 `/assis-a` 等保留为后备
- 跨角色提示改成「💡 这类问题交给「产品经理」可能更好，说「切换到产品经理」就行」，提示词里的路由建议也不再出现斜杠命令
- 4 个角色的工具和工作流跟改动前一致，只少了运营的两个工具（content_research_brief、campaign_tracker）——它们原来对所有角色都可见。对照基线在 `tests/unit/golden/persona_capabilities.json`
- 角色名以 `personas/` 里的为准：产品经理、市场分析师、严苛审稿人、全能管家（原来 `config` 里叫 SaaS 产品经理、商业分析师）

## 9. 飞书文档能力加强

现在的文档工具只用到了 lark-cli 很小一部分：读文档只能整篇读，改文档只有追加、覆盖、行内替换三种。长 PRD 整篇读进来会撑爆上下文；只改一节也只能整篇覆盖，容易误伤别的段落，改坏了也没办法回退。

### 9.1 精确读取

- `read_doc` 增加参数 `scope`：`outline`（只要大纲）、`section`（某一节）、`range`（指定段落区间）、`keyword`（关键词附近）、`full`（整篇）；`detail=with-ids` 时返回段落 ID，后面精确编辑要用到
- 超过 `DOC_READ_MAX_CHARS`（默认 2 万字）的文档，先只返回大纲，并提示 agent 按节读取，不再整篇塞进上下文
- 每次读取都记下文档的 `revision_id`，写入时会用到

### 9.2 精确编辑

- `edit_doc` 增加按段落操作：替换、在某段之后插入、删除、移动、复制插入，都按段落 ID 指定位置（lark-cli 的 block_replace、block_insert_after、block_delete、block_move_after、block_copy_insert_after）
- 防覆盖：写入时带上读取时记下的 `revision_id`。如果文档在这之后被人改过，写入失败，agent 重新读一遍再改，不会覆盖掉别人的修改
- 写完回读被改的那一段，确认内容真的写进去了；没写进去按失败处理，不再报"已完成"
- 新增 `doc_diagram`：在文档里插入或更新画板，内容用 mermaid 描述（PRD 里的流程图、架构图）
- 新增 `rename_doc`（drive +update-title）
- 确认规则：整篇覆盖和删除段落要你确认；追加、插入、替换单个段落不用确认，但都可以撤销（见 9.3）

实现时的调整（PR 11a，9.1、9.2 的读写部分）：
- PR 11 拆成两个：11a 做精确读取、按段落编辑、防覆盖、写后回读、改标题；11b 做版本记录和撤销、历史版本和回滚、新的确认规则、画板
- 读写逻辑放在新包 `docs_access/`（参数校验和命令拼装是纯函数，进了变异测试）；`read_doc`、`edit_doc` 改成进程内工具，lark-cli 子进程照样能被取消
- 防覆盖：记下每篇文档最近一次读到或写入后的 `revision_id`，写入时作为基准版本传给 lark-cli。没读过的文档按最新版本写
- 写后核验：结果不是 success 算失败；有新段落就按 ID 回读，读不到内容算失败；没有新段落时要求实际改动段落数大于 0（`str_replace` 没匹配到也算失败）
- 超长保护（`DOC_READ_MAX_CHARS`，默认 2 万字）：整篇读取超长时返回大纲；大纲取不到或也超长时，和按节、区间、关键词读取一样截到上限并说明怎么缩小范围
- 版本记录按 `document_id` 合并：用知识库链接读、用文档链接写，记的是同一篇；版本号只增不减，并发读写不会把它改回旧值
- 写入失败的提示分两种：版本冲突、部分成功、回读失败时让 agent 重新读再改；其他失败才让它把内容直接回复给用户。`edit_doc` 不再套用旧的「不要重试」提示
- 返回里没有改动段落数时按成功处理，只有明确为 0 且没有新段落才算没改动
- 文档索引只收整篇读取的结果，按节读、截断和编辑结果不再覆盖索引摘要
- `rename_doc` 进审计，和其他写工具一样要确认
- `read_doc` 不再进会话缓存：按节读和改完再读都必须拿到最新内容
- 顺带修了一个问题：lark-cli 已经不接受 `docs +update --new-title`，带标题的 `edit_doc` 会直接失败。改标题改用新工具 `rename_doc`（`drive +update-title`）
- 9.3 的「新命令 `/undo`」按「不用斜杠命令」的决定改成说「撤销」，由 agent 调撤销工具，放在 11b

### 9.3 版本和撤销

- 每次 agent 写文档，都记下写之前和写之后的版本号，存进现有的 `doc_audit` 审计记录
- 新命令 `/undo`：把 bot 最近一次写的文档回滚到写之前的版本（docs +history-revert，轮询到回滚完成为止）。`/undo <文档链接>` 回滚指定文档最近一次被 bot 写的改动
- 新工具 `doc_history`：列出文档的历史版本；`doc_revert`：回滚到指定版本（要你确认）
- 表格和幻灯片的 history 命令格式和文档一样，同样纳入撤销

实现时的调整（PR 11b，9.2 的确认规则和画板、9.3）：
- 写入记录：`edit_doc`、`undo_doc_edit`、`doc_revert` 成功后，`doc_audit` 的那条审计记录多一个 `doc_write` 字段（写入 ID、文档、写前版本、写后版本、撤销的是哪次写入）。撤销从最近 30 天的审计文件里倒着找
- 没读过就写的文档，先取一次当前版本当基准版本，这样每次写入都有写前版本（11a 是直接按最新版本写）
- 撤销不用斜杠命令：说「撤销」「改回去」，agent 调 `undo_doc_edit`。不给文档就撤销 bot 最近写过的那篇；连说几次就一步步往前退，撤销本身不会被下一次撤销撤回
- 撤销前先核对版本：文档现在的版本必须等于 bot 最后一次写完的版本，否则说明之后有人改过，直接撤销会把别人的改动一起丢掉，所以拒绝，并提示用 `doc_history` 加 `doc_revert`（要确认）
- 恢复方式：历史版本里有写前那个版本时用 `docs +history-revert` 并轮询到 `done`；飞书的历史版本是快照，不是每个版本都有，没有时按 lark-cli 文档的做法读出旧版本全文（带 `reference_map`）再整篇覆盖，覆盖时以当前版本为基准
- 确认规则在审批闸门里按调用判断：`edit_doc` 只有 overwrite、block_delete 要确认；`undo_doc_edit` 不用确认；`doc_revert` 要确认；`doc_diagram` 插入新画板不用确认，覆盖已有画板（不能用文档版本撤销）要确认；其他审计工具照旧。注意：含写入步骤的计划仍然要先确认一次计划，这里去掉的是之后每个调用的第二次确认
- `doc_diagram`：插入时用 `<whiteboard type="mermaid">` 写进文档（走 `edit_doc` 的同一条路，可撤销）；更新已有画板用 `docs +whiteboard-update --overwrite`，需要用户身份有 `board:whiteboard:node:create` 权限，部署机上要先执行 `lark-cli auth login --scope "board:whiteboard:node:create"`
- 表格和幻灯片暂不纳入撤销：它们的 history 命令参数和翻页方式和文档不同（表格用 `--url`/`--spreadsheet-token` 和 `--end-version`，状态查询用 `--transaction-id`），而且写表格的工具不记版本号。留到后面单独做
- `docs +history-revert` 没有基准版本参数，挡不住并发修改：撤销在翻完历史版本、真正回滚之前再核对一次当前版本，把窗口缩到一次请求；整篇覆盖那条路带 `--revision-id`，由服务端挡
- 整篇覆盖恢复后，结果不是 success 或带警告都按失败处理，提示先读文档核对
- 撤销时指定了文档，先取一次它的当前版本，这样用知识库链接撤销文档链接写入的改动也能对上
- 确认规则复用 `edit_doc` 的参数校验，参数不合法时按要确认处理
- 未在真实文档上验证：`--revision-id` 遇到过期基准是拒绝还是自动合并；一次写入是否只让版本号加一

### 9.4 评论协作（审核和产品经理用）

- 新工具：`list_comments`（可只看未解决的）、`add_comment`（可以锚定到具体段落）、`reply_comment`、`resolve_comment`
- 审核角色的新工作流"审阅文档"：读全文，把每条意见作为评论锚定到对应段落，最后在聊天里给一份汇总，附上评论数和最严重的几条
- 产品经理的新工作流"处理评论"：列出未解决的评论，逐条给出改法，你确认后改正文，回复评论说明怎么改的，然后标为已解决

### 9.5 模板、整理和共享

- `copy_doc`（drive +copy）：从模板新建。配置项 `PRD_TEMPLATE_DOC` 指向你的 PRD 模板，产品经理写 PRD 时先复制模板再填内容
- `list_doc_members`、`add_doc_member`：查看和添加协作者。添加要你确认，确认消息里会列出对方是谁、给的什么权限
- wiki 增加 `wiki_copy_node`

实现时的调整（PR 12a，9.4、9.5）：
- PR 12 拆成两个：12a 做评论、模板和共享；12b 做表格和按角色加载工具
- 修了一个问题：原来的 `drive_comment` 把评论文字直接传给 lark-cli，但 `--content` 要的是 JSON 数组，所以这个工具一直失败。它被新的 `add_comment` 取代并移除
- 评论、复制、协作者工具走 `docs_access` 的同一个网关（能取消、统一解析返回、参数在调用 lark-cli 之前校验）；参数和命令拼装在 `docs_access/collab.py`，进了变异测试
- 确认规则：`add_comment`、`reply_comment` 以你的身份发出、协作者能看到，要确认（同一轮的多条评论一起确认）；`resolve_comment` 可以在文档里恢复，不用确认；`copy_doc` 和 `create_doc` 一样要确认；`add_doc_member` 要确认，确认消息写明对方（用户、邮箱、群或部门）和权限（可阅读、可编辑、可管理），添加时会通知对方
- 工作流：审核角色的「审阅文档」（触发词 审阅、批注、加评论…）登记在「报告审查」之前，因为「帮我审阅」也会命中「帮我审」；产品经理的「处理评论」
- `PRD_TEMPLATE_DOC` 设置后，PRD 工作流第一步是复制模板，最后一步改成按节填进复制出来的文档
- `wiki_copy_node`（`wiki +node-copy`）需要用户身份有 `wiki:node:copy` 权限
- 冒烟清单加了第 15–19 步
- 确认消息：一轮里有多个要确认的调用时逐条列出（以前只显示第一条，但一次确认会放行全部）；评论和回复的确认消息带上要发出的文字和位置
- 共享知识库页面时只给这一页（`--perm-type single_page`），不连带子页面
- 触发词收窄：审核角色用「审阅文档」「审阅这篇」「批注」「加评论」…，产品经理用「处理评论」「文档评论」「未解决评论」…，不再用单独的「审阅」「评论」，避免把普通的审阅请求或「用户评论」分析带进评论流程
- 还没做：确认消息里只显示协作者的 ID，不显示姓名；裸 token 一律按 docx 处理，知识库或表格要传链接

### 9.6 表格（分析角色用）

现在只有读、追加、查找三个工具，分析结果没法以带类型、带图表的表格交付。

- `sheet_read`：按范围读，返回带类型的表（sheets +table-get / +csv-get）
- `sheet_write`：写入带类型的表或 CSV（+table-put / +csv-put），数字和日期保持原类型
- `sheet_create`：新建表格时直接写入数据（+workbook-create）
- `sheet_chart`：按数据范围生成基础图表（+chart-create-basic）
- 原来的 `read_sheet`、`create_sheet`、`append_sheet`、`find_sheet` 保留，内部改成调用上面这些，对外的名字不变

实现时的调整（PR 12b，9.6）：
- 修了一个问题：lark-cli 1.0.100 已经没有 `sheets +read`、`+create`、`+append`、`+find`，原来的 `read_sheet`、`create_sheet`、`append_sheet`、`find_sheet` 全部报 unknown subcommand。四个工具名字和参数不变，内部分别改成 `+table-get`、`+workbook-create --values`、`+workbook-info` 加 `+table-put --mode append`、`+cells-search`
- 新工具 `sheet_read`、`sheet_write`、`sheet_create`、`sheet_chart`；`sheet_write` 和 `sheet_create` 都用带类型的表（列名、行、dtypes、数字格式），不再提供 CSV 写入，避免数字和日期变成文本
- 参数校验和命令拼装在 `docs_access/sheets.py`，进了变异测试；工具走 `docs_access` 的网关
- 确认规则：`sheet_write` 覆盖写要确认，追加不用；`sheet_create` 和 `create_doc` 一样要确认；`sheet_chart` 不用确认
- 写入结果里任何一层出现非成功状态（`partial_success`、`failed`）或非空的 `warnings`、`formula_errors`、`errors`，都按失败处理，提示先读表格核对
- `sheet_write` 追加前先查子表在不在，不在就拒绝：追加不写表头，也不要求确认，子表名写错不能悄悄新建一张没表头的子表
- `append_sheet` 按每列的值推断类型（全是整数用 int64，有小数用 float64，全是布尔用 bool），不然 `+table-put` 会把数字写成文本
- 还没在真实表格上验证 `+workbook-info` 和 `+table-put` 的返回结构，冒烟第 20–23 步覆盖
- 用户身份要有表格权限（至少 `sheets:spreadsheet:read`，写入另需写权限）；本机的用户登录没有，`--dry-run` 校验命令格式时用的是 bot 身份
- 冒烟清单加了第 20–23 步

### 9.7 控制工具数量

工具从约 70 个增加到 90 个左右，每个角色只加载自己需要的工具类别（沿用现有的 `PERSONA_CATEGORIES`，并改成按会话取角色）。加上 R10 的 prompt 缓存，新增工具对费用和响应速度的影响可以控制住。

实现时的调整（PR 12c，9.7）：
- 原来的 `tool_categories`（read、write、organize…）只按读写性质分，分析师和审阅者还是加载 82 个工具。新增按领域分的 `ToolDef.area`（docs、sheets、base、drive、wiki、calendar、meetings、im、mail、task、web、jobs、core，以及角色专用工具的角色 key），角色多一个 `tool_areas`，两个条件都满足才加载。`category` 还要留着：审批规则用它判断只读工具
- 加载数量：助理 98 → 94（不再加载分析师和产品经理的专用报告工具），产品经理 94 → 87，分析师 82 → 66，审阅者 82 → 60
- 角色没加载日历、会议记录、消息、邮件、任务、幻灯片或 Markdown 云文档类工具时，prompt 里写明缺哪些，让它建议用户说「切换到助理」，不假装做了
- 一次执行开始时取一次当前角色，prompt、工作流和工具列表都用它；执行中途你切换角色，下一次执行才生效，不会出现 prompt 和工具来自不同角色的情况
- 模型调用了这次执行没加载的工具（比如历史里留着别的角色的计划）时，这一轮全部拦下，回给模型「当前角色没有加载 X」，不执行
- `tools_custom/` 里的工具写了不认识的 `area`（比如拼错成 `calender`）时，整个模块回滚并记 `bot.custom_tool_invalid`，不会悄悄对所有角色都不加载
- 测试守住：基础规则、角色 prompt 和工作流里点名的工具都在对应角色里加载；角色专用工具只在自己的角色里加载
- 没做「按会话取角色」：bot 只处理你私聊发来的消息，群聊直接丢弃，只有一个会话，全局的当前角色就是这个会话的角色。PR 13 的 agent 任务需要在后台用固定角色跑、又不能改掉对话里的角色，到时用 ContextVar 给单次运行绑定角色

### 测试

- 每个新工具：至少一个成功用例，每种主要错误码一个用例（文档不存在、无权限、版本冲突）
- 用假的 lark-cli 网关（内存 fake），记录收到的 argv 并返回预设的输出，验证参数拼装正确
- 撤销：写入、撤销、再读，内容回到写之前
- 版本冲突：读完之后模拟别人改过文档，写入必须失败，并提示重新读取
- 在真实飞书上做一次冒烟测试（一份测试文档：读大纲、改一节、加评论、撤销），清单写在 `docs/dev/smoke-docs.md`，每次改文档工具后手动跑一遍

## 10. 部署到常开的 Mac

新增 `deploy/`：

- `deploy/launchd/com.larkbot.agent.plist`：`RunAtLoad`、`KeepAlive`、`ThrottleInterval=10`；PATH 包含 `/opt/homebrew/bin`（lark-cli 和 node 都在这里）；日志写到 `~/Library/Logs/larkbot.log`
- `deploy/install.sh`：检查 uv、lark-cli 和 node → `uv sync` → 检查 `.env` 的必填项 → 运行启动自检 → 安装 plist 并 `launchctl bootstrap`
- `deploy/README.md`：安装、升级（`git pull && uv sync && launchctl kickstart -k`）、回滚步骤

我连不上那台 Mac，所以在那台机器上的操作由你执行，我会提供逐条命令。

**两个现有任务的迁移步骤**（避免两边同时跑、push 冲突）：

1. 部署 larkBot，`jobs.yaml` 里这两个任务先设成 `enabled: false`
2. 在那台 Mac 上 `launchctl bootout` 掉 `com.evalcases.x-stats-refresh` 和 `com.evalcases.github-showcase`，plist 改名留作备份
3. 在飞书里依次 `/resume x-stats-refresh`、`/resume github-showcase`，再各 `/run` 一次，确认成功
4. 观察 24 小时，看第二天的日报
5. 回滚：`/pause` 这两个任务，把 plist 改回原名，再 `launchctl bootstrap`

这两个任务的命令要以那台 Mac 上 plist 的实际内容为准。上面 YAML 里的写法来自我之前的笔记，迁移前需要你把两个 plist 的内容贴给我核对。

## 11. PR 拆分和顺序

定时任务的核心和部署往前排，好让它尽早在那台 Mac 上跑起来；文档能力加强放在后面。

**2026-12-11 调整**：PR 1 合并后，你在飞书里发现 bot 会口头答应"每小时汇报"却做不到，要求先把定时执行和定时汇报做出来。所以把原来的 PR 6（jobs 核心）和 PR 7（部署）提到 PR 2、PR 3，拆文件和修复往后顺延。jobs 是新目录，不依赖 tools.py、memory.py 的拆分；斜杠命令能触发 shell 命令，所以 S1（只接受 owner 的消息）随 jobs 核心一起先落地。

**2026-12-12 调整**：部署后你在飞书里用了一天，提了三点：不想记斜杠命令，说一句话或点按钮就能管理任务；bot 发的内容要结构化；bot 执行的计划要集中存进一个飞书文档。所以插入 PR 4–6（计划见 `2026-12-12-pr4-6-lark-experience-plan.md`），原 PR 4–9 顺延为 PR 7–12；原 PR 10 里管理已有任务的部分并入 PR 5，剩下的新增、修改任务和 agent 任务成为 PR 13。斜杠命令保留为后备，不再出现在 bot 的任何提示里。

| PR | 内容 | 是否改变行为 |
|---|---|---|
| 1 `chore` | M4 工程化（pyproject、uv、ruff、pytest、CI、Claude hooks、CONVENTIONS.md），M1 删除 legacy，S7 删除 Docker | 否 |
| 2 `feat` | jobs 核心：spec、store、schedule、loop、runner、history、policy、notify，加斜杠命令、日报、S1 owner 校验；先只做命令任务 | 新功能 |
| 3 `feat` | deploy/、启动通知、迁移文档、M5、M6，打 tag。**合并后就可以部署到那台 Mac 上使用** | 新功能 |
| 4 `feat` | 结构化输出：回复改 markdown，提醒、日报、启动通知改飞书卡片 | 是 |
| 5 `feat` | 用说话和卡片按钮删除、暂停、恢复、立即运行已有任务（propose_job_change，按钮或回复"确认"生效），list_jobs、get_job_runs，parse_confirmation，去掉所有斜杠命令提示 | 新功能 |
| 6 `feat` | bot 提交的执行计划和结果追加进一个飞书文档 | 新功能 |
| 7 `refactor` | M2、M3 拆分 tools.py 和 memory.py，只搬代码 | 否（现有测试全部通过） |
| 8 `refactor` | 第 8 节：去掉运营角色，人设定义合并成一处 | 是（去掉运营） |
| 9 `fix` | S2–S6（S2 复用 PR 5 的 parse_confirmation） | 是 |
| 10 `fix` | R1–R10 | 是 |
| 11 `feat` | 9.1–9.3：精确读取、精确编辑、版本和撤销 | 新功能 |
| 12 `feat` | 9.4–9.7：评论协作、模板和共享、表格、按角色加载工具 | 新功能 |
| 13 `feat` | 自然语言新增、修改任务（确认方式待评估）、agent 任务（含 allow_write） | 新功能 |
| 14 `feat` | 读本机文件（`local_list`、`local_search`、`local_read`）和在对话里跑命令（`run_command`，每条都要你确认） | 新功能 |
| 15 `feat` | 脚本任务：你给脚本或让 bot 自己写，存进 `data/scripts/<任务id>/`，写入前确认，建任务后试跑一次 | 新功能 |
| 16 `feat` | 任务失败后自动诊断，失败卡片带原因、修复建议和「讨论修复」按钮 | 新功能 |
| 17 `feat` | 讨论修复期间收窄工具；高危确认写明收件人和会话；清掉 agent/loop.py、agent/gate.py 的冻结 | 是 |
| 18 `fix` | 上传本机文件的四个工具（插入文档、上传和导入云空间、多维表格附件）都要你确认，卡片写出目标和本机路径，路径按本机读取的规则检查 | 是 |
| 19 `fix` | 讨论内容不进长期记忆；对话里以 `@` 开头的参数不再被 lark-cli 当成文件读 | 是 |
| 20 `fix` | 讨论修复记得住前面说的话、不走计划确认；确认过的命令跑完后 bot 接着聊 | 是 |
| 21 `fix` | 任务输出为空时提示去找脚本自己的日志；读 larkBot 自己的数据被拒时指明该用的工具 | 是 |
| 22 `fix` | 对话不再每句都重开：新消息接着内存里的对话，太长时把较早的部分压缩成摘要，说「新对话」才清空；最后一条消息也进提示缓存 | 是 |
| 23 `fix` | 压缩按大小（约 15 万 token）而不是 30 条；保存对话时不再按条数截断 | 是 |

**2026-12-13 新增 PR 14–16**：你希望 bot 能把一个具体的定时任务做出来（你给脚本，或者让它在本机搜索后自己写），出错时及时告诉你，并和你讨论怎么修。在这之前 bot 没有任何能碰本机文件和命令的工具，只能跑 jobs.yaml 里写好的命令。你定下的四点：

- 能读整个用户目录 `~`，但密钥和登录凭据一律不能读：`~/.ssh`、`~/.gnupg`、`~/.aws`、`~/.config`、`~/.lark-cli`、`~/.kube`、`~/.docker`、`~/Library`、`~/.Trash`，任何 `.env`、`.env.*`、`*.pem`、`*.key`、`*.p12`、`id_rsa*` 之类的私钥、`.netrc`、`.npmrc`、`.pypirc`、`.git-credentials`、shell 历史，以及 larkBot 自己的 `data/`、`logs/` 和 `.env`。路径先解析符号链接再判断，链接指向禁区也不能读
- 每条命令都要你确认：卡片上显示完整命令和执行目录，确认后才跑。命令只继承 `PATH`、`HOME`、`LANG`，拿不到 larkBot 自己的密钥
- bot 写的脚本每次写入或修改都要你确认，卡片上显示完整脚本，修改时显示改了哪些行
- 任务连续失败的第一次自动诊断一次，后面连续失败不再重复诊断

实现时的调整（PR 14）：
- 命令确认没有沿用对话里原来的高危确认（文字回复「确认」，描述只显示前 30 个字，而且要先提交计划再确认一次），改成和新增任务一样的确认卡片：完整命令、执行目录、超时、按钮和确认码。`run_command` 本身只是提议，确认后由 bot 在后台执行，结果用卡片发给你，模型用 `get_command_results` 看输出再和你讨论
- 命令的确认流程放在原来管任务确认的 `bot/job_control.py` 里（同一个对话同时只有一条待确认的改动），所以定时任务没启用时也不能执行命令
- larkBot 退出时，正在跑的命令不会被停掉（后台线程随进程结束，子进程留在后台）
- 命令结果只留最近 10 条，在内存里，larkBot 重启后就没了
- 安全审查后加固：名字做 NFKC 和 casefold 后再比（APFS 不分大小写，`ſ` 也会当成 `s`）；用户目录第一层的点文件一律不读；打开文件后用真实路径再查一遍，从同一个文件句柄读；只读普通文件（命名管道不会卡住搜索），拒绝有多个硬链接的文件和内容里有私钥的文件；读取根只能在用户目录里；搜索限制条目数和总字节数；命令拒绝看不见的字符、超长、成片空白；交给模型的输出先打码
- 已知没解决、先接受的：别的 larkBot 副本或备份里的 `logs/` 能读（按名字拦不住）；`logs/tool_calls.*.jsonl` 会记下 local_read 输出的前 300 字和完整命令；模型以你的身份调用 `get_chat_history` 时可能读到确认卡片上的确认码，但没有以你的身份发消息的工具，所以用不上

实现时的调整（PR 15）：
- 脚本和任务分两步确认：先确认写脚本（`propose_script`），再确认新增任务（原来的新增确认）。这样每张卡片只管一件事，改脚本时也不用重新确认任务
- 「试跑一次」就是确认新增后自动点一次「立即运行」，只对指向自己脚本目录的任务生效；手动运行本来就会把成功或失败的结果发给你，所以不用另做结果通知
- 脚本放在 `data/` 下面，本机读取工具看不到，模型用 `get_script` 看；脚本名只能是一层文件名，不能带路径
- 安全审查后加固：读写脚本都不跟随符号链接，拒绝多个硬链接，临时文件用随机名；修改时卡片上同时有改动和全文（原文件可能不是经你确认写入的）；拒绝 U+2028 等隐形换行、成片空白、超过 200 字的行和像密钥的内容；试跑只认启用的、`command` 正好是解释器加自己目录里已有脚本的任务，新增卡片上会写明「确认新增后会立即试跑一次」；脚本和目录权限 700
- 共享的 `has_hidden_characters` 没有改严（任务 YAML 的规则和测试不变），脚本和命令改用更严的 `has_invisible_characters`

实现时的调整（PR 16）：
- 诊断卡片和失败提醒分开发：失败提醒照旧马上发，诊断跑完（通常几十秒）再单独发一张，不让诊断拖慢或吞掉失败提醒
- 「讨论修复」按钮以你的名义开一轮新对话，所以会打断当时正在进行的对话。安全审查指出：任务输出不可信（比如脚本抓的网页被注入），如果原样放进你的发言，等于替攻击者说话。所以消息里只放任务名和 run_id，输出和诊断由模型调 `get_job_runs` 取，以工具结果的身份出现，和你平时说「看看这个任务为什么失败」是同一个风险等级
- 讨论这一轮的工具集没有收窄（还有联网、改文档、发消息）：收窄要改冻结清单上的 agent/loop.py，放到 PR 17
- 重跑与否在提议时按改动后的配置算好，存进待确认的提议，卡片上写什么确认时就做什么；不在确认时重新算，免得卡片和行为对不上
- 同一个任务 6 小时内只诊断一次，避免时好时坏的任务一天诊断上百次
- 「修好后自动重跑」：任务上次运行失败时，确认修改任务配置或它在用的脚本后会立即重跑一次，确认卡片上写明；任务没失败时改动不触发运行
- 诊断只对命令任务做；agent 任务失败多半是模型或飞书接口的问题，读本机文件帮不上
- 诊断结果只在内存里留最近 20 条，重启后点旧卡片的「讨论修复」仍能讨论，只是没有诊断内容

**2026-12-13 新增 PR 17**：PR 16 的安全审查剩下两条要改冻结文件的建议，你同意单开一个 PR 做：

- 讨论修复模式：点「讨论修复」后这个对话只开放读本机文件（`local_*`）、看任务（`list_jobs`、`get_job_runs`、`get_script`、`get_command_results`）、提议修改（`propose_script`、`propose_job_change`、`run_command`，都要卡片确认）和 `submit_plan`；联网、文档、表格、邮件、消息、记忆召回都不开放，模型调用会被拦下并说明原因。系统提示里也写明这段对话有不可信内容。你说「结束讨论」或 30 分钟没说话后恢复；每说一句话就顺延 30 分钟（回复确认卡片不算）。结束或超时时，讨论里等确认的计划和对话历史一起作废。限制记在内存里，larkBot 重启后就没了（重启后恢复的历史里不含工具结果，任务输出不会跟着回来）
- 高危确认写明去向：发邮件列出全部收件人、抄送、主题、正文字数和开头；发消息写出会话 ID；回复写出原邮件或原消息 ID
- 先给 agent/loop.py、agent/gate.py 补特征测试，再清掉它们的 ruff 和 mypy 冻结项；loop.py 拆成按轮次类型的小函数，行为不变（特征测试改写前后都通过）。`classify_round` 去掉了从来没用过的 messages 参数
- 还没做：`doc_insert_media` 不经确认、可以插入本机任意路径的文件，要先确认 lark-cli 是否接受任意路径；讨论内容会进会话记忆，可能被抽成"事实"

**2026-12-13 新增 PR 18–19**：PR 17 合并后剩下的五个遗留项，你要求都做：

- PR 18：`doc_insert_media` 会把本机文件上传进飞书文档，等于往外发文件，但之前不经确认，路径也不检查。改成和其他文档写入一样先确认，确认提示写出文档和本机路径；路径必须写以 / 开头的完整路径（lark-cli 按自己的工作目录解析相对路径和 `~`，和读取规则对不上），解析符号链接后按本机读取的规则检查（在读取根里、不是密钥和凭据、larkBot 自己的 data 和 logs 不行），而且必须是只有一个硬链接的普通文件、不超过 20 MB、内容里没有私钥。一次确认只放行一次上传。检查放在每一轮执行前，确认后真正执行的那一轮也再查一次。安全审查发现 `drive_upload`、`drive_import`、`record_upload_attachment` 同样会上传本机文件，而且卡片上看不到路径（lark-cli 的工作目录是仓库根，相对路径 `.env` 就是 larkBot 自己的密钥），一起纳入；路径前后有空白或看不见的字符一律拒绝（检查的和 lark-cli 打开的必须是同一个字符串）。`tools/` 在冻结清单上，所以不改工具本身，检查放在已经解冻的 agent/loop.py、agent/gate.py
- PR 19：原计划还要把讨论绑定到单个任务、限制写盘、处理确认歧义和竞态。你认为一个私人 bot 做到这里已经过于复杂，按建议只保留两件：讨论期间的对话不写进会话库（不会被总结成事实）；PR 18 的安全审查发现 lark-cli 会把 `--text` 等参数里以 `@` 开头的内容当文件读（发一条正文为 `@.env` 的消息会把 larkBot 的密钥发出去），对话里的工具调用在执行前给这类参数加零宽空格。之后不再主动加防护层，用着不顺再改
- PR 20：实际用讨论修复时暴露三个问题。一是 PR 19 让讨论不写会话库后，每句新消息照旧清空内存里的对话历史、再从会话库恢复，讨论内容就丢了，bot 每句都像第一次听说；改成讨论期间不清空。二是计划闸门在讨论里也要求先 `submit_plan`，于是出现「执行计划（已自动开始）」和一串步骤，讨论变成按死板步骤走；讨论里每个改动本来就有确认卡片，所以不走计划。三是 bot 说「执行后我会读取结果」，但命令确认执行后只发结果卡片给你，模型不会被叫醒；改成命令跑完后在对话里补一句结果，让模型接着说
- PR 21：GitHub 同步失败那次，脚本把输出全写进了自己的日志，bot 拿到的输出是空的，诊断只能盲找；它还去读 larkBot 的 `data/jobs.yaml`，被拒后换路径反复试。只加两句提示：输出为空时提示去找脚本自己的日志；读 larkBot 自己的数据被拒时写明该用哪个工具。没采纳的：诊断轮数加到 12–15、诊断结果存数据库、给无人值守诊断开命令和联网、在提示词里写死某个任务的日志路径
- PR 22：你反馈「不能每次都是新对话」。原因是路由对每句新消息都清空内存里的对话，再从会话库恢复；恢复时为了避免接口报错只留文字，前面读过的文档、调过的工具都丢了，提示缓存的前缀也每轮都变。另外会话库满 4 小时（从开始算，不是从空闲算）换段时也清空对话；历史超长时从中间截断，可能截在工具调用和结果之间，接口报错后整段历史被清掉。改成：新消息不清空；每轮发出前整理历史（去掉没结果的工具调用、只从你的一句话处截断）；会话库换段不影响对话；说「新对话」等才清空；太长时把较早的部分用快模型压缩成摘要放在最前面（你要的是「基础的记忆系统：知道去哪搜、有缓存、能 compact」，搜索沿用已有的 `recall_memory`）；Claude 模型在最后一条消息上打缓存断点
- PR 23：你指出模型上下文有 1M，30 条就压缩太早。30 是沿用原来按条数丢历史的 `MAX_HISTORY`，而且 `agent.history.save` 每次还按 `MAX_HISTORY * 2` 条硬截断，压缩根本轮不到。改成按估算大小：超过 15 万 token 才压缩，保留最近约 4 万 token；`save` 不再截断（为此解冻 `agent/history.py`，补了特征测试）。没用满 1M 是因为每一轮工具调用都要把整段对话重新发一遍，太长时每轮又慢又贵，模型在超长上下文里也更容易漏看；15 万和 Anthropic 服务端压缩的默认触发点一致，需要时改常量即可

安全上的取舍：读本机文件和读网页在同一个对话里，被网页或邮件里的指令带偏的模型可能把读到的文件内容通过联网工具带出去。密钥和凭据已经排除在外，剩下的风险是普通文件内容外泄；无人值守的诊断不联网，所以没有这个风险。

每个 PR 都先写失败的测试，再写实现；提 PR 前跑完整的 ruff 和 pytest；PR 描述写清为什么改、改了什么、怎么验证的。提交作者沿用仓库历史里的 `ZiqingCheng <ziqcheng@outlook.com>`（只在本仓库设置）。

## 12. 决策建议（我的建议，等你拍板）

前提：**larkBot 只服务你一个人**。不是你本人发的消息一律丢弃；群聊不处理；不做多用户。

| # | 问题 | 我的建议 | 好处 | 代价 |
|---|---|---|---|---|
| 1 | 时区 | 固定按 `Asia/Shanghai` | 和现有日志的 +8 时区一致；不受那台 Mac 系统时区设置影响 | 你出差到别的时区时，任务仍按北京时间跑 |
| 2 | 提醒发到哪 | 先由 bot 私聊你；预留 `ALERT_CHAT_ID`，以后想换成只有你和 bot 的告警群时改一个配置就行 | 不用额外建群；和 bot 对话在同一个地方 | 告警和日常对话混在一起，没法单独设置免打扰 |
| 3 | 谁来监控 larkBot 自己 | 接 healthchecks.io 免费版；不配置 URL 时这个功能自动关闭 | 整台 Mac 断网、关机或卡死时，几分钟内就有邮件提醒，这是唯一能发现"彻底沉默"的办法 | 多一个第三方服务。它只收到定时 ping，不含任何内容，但能看到 ping 的时间和来源 IP |
| 3' | 备选：不接外部服务 | 把每天的日报当作"活着"的信号，早上没收到日报就说明出了问题 | 零依赖 | 最长要一天才能发现，而且得靠你自己留意"没收到" |
| 4 | 两个现有任务什么时候迁 | 分两步：X 数据刷新先迁（Vercel 上还有备份 cron 兜着）；showcase 同步在 larkBot 稳定运行一周后再迁 | 万一 larkBot 有问题，X 数据有 Vercel 兜底；showcase 没有备份，等验证稳定后再迁更稳妥 | 有一周时间两套调度并存，要分别看 |
| 4' | 备选：两个一起迁 | 部署当天一起切换 | 一步到位 | showcase 同步没有备份，larkBot 出问题时会直接停掉 |
| 5 | Docker | 删掉 Dockerfile 和 docker-compose | 只在那台 Mac 上用 launchd 运行，Docker 用不到；少维护一份 | 以后想搬到云服务器要重写，大概 15 行 |
| 6 | 幻灯片 | 这次不加强，保留现有的"新建幻灯片" | 你没提到幻灯片；幻灯片按 XML 逐页修改比较脆，测试成本高 | 要改幻灯片还得自己动手 |
| 7 | PRD 模板 | 你有模板就用你的；没有的话我按 `workflows/prd.py` 的结构在你飞书里建一份模板文档（建之前会先确认），链接写进配置 | 模板放在飞书里，你直接在飞书改模板就行，不用改代码；每份 PRD 的结构一致 | 要多维护一份模板文档 |
| 8 | `/undo` 时你在 bot 之后手动改过文档 | 先提醒你"这篇文档在 bot 改完后被手动改过，回滚会一起撤掉"，并附上被改动的段落，你确认后才回滚 | 不会悄悄丢掉你的修改 | 多一步确认 |
| 8' | 备选：只撤回 bot 改过的段落 | 按审计记录逐段还原 | 能保住你的手动修改 | 段落被移动或合并过就容易还原错，实现和测试都复杂，不推荐 |
| 9 | 添加协作者（`add_doc_member`） | 保留，每次都要你确认，确认消息里写清对方是谁、给什么权限 | 让 bot 把你的 PRD 或分析报告共享给同事时会用到 | 这是会把你的文档给别人看的操作，只能靠每次确认来把关 |
| 10 | 通过飞书对话新增或修改任务时的确认码 | 保留，即使只有你一个人用 | 能挡住网页或文档内容里的注入：agent 读了被污染的网页，最多只能"提议"一个任务，没有你的确认码改不了 | 每次改任务要多回一条消息 |
| 11 | 依赖管理 | 用 uv，提交 `uv.lock` | 安装快，依赖版本锁死，两台 Mac 装出来的环境一致 | 那台 Mac 要先 `brew install uv` |
| 12 | 模型 | 对话和巡检用 Sonnet 档，意图分类和日报汇总用 Haiku 档；具体型号 ID 实现时用 claude-api skill 核对 | 质量和成本比较均衡；小模型做分类又快又便宜 | 复杂的分析报告在 Sonnet 档质量可能不如 Opus；需要时可以按任务单独指定模型 |

还需要你提供：那台 Mac 上 `com.evalcases.x-stats-refresh` 和 `com.evalcases.github-showcase` 两个 plist 的内容，用来核对迁移命令。
