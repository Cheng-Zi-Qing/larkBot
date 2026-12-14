# larkBot 编码规范

本文件是这个项目规范的唯一来源。改规范就改这个文件，相关配置在同一个提交里一起改。

没写到的地方，按 `coding-standards` skill 的默认规则执行。

## 技术选型

| 项 | 选择 |
|---|---|
| 语言和版本 | Python 3.12 |
| 运行形态 | 单进程常驻服务：飞书事件消费 + 定时任务调度，launchd 保活 |
| 外部系统 | lark-cli（飞书）、Anthropic / OpenAI 兼容 API、SQLite |
| 包管理 | uv（`uv.lock` 入库） |
| 格式化 | ruff format |
| Lint | ruff（规则见 `pyproject.toml`） |
| 类型检查 | mypy strict |
| 测试 | pytest + pytest-cov |
| 性质测试 | Hypothesis |
| 变异测试 | mutmut |
| 架构规则 | import-linter（契约在 `pyproject.toml`，`make lint` 里跑） |
| 对外 API | 无 |

## 命令

| 命令 | 作用 |
|---|---|
| `make fmt` | 格式化并整理导入 |
| `make lint` | ruff 和 import-linter 分层契约 |
| `make lint-hints` | 函数语句数、参数总数提示，不让检查失败 |
| `make typecheck` | 类型检查 |
| `make test` | 测试和覆盖率，`pytest-xdist` 按 CPU 核数并行（`PYTEST_WORKERS`，默认 `auto`，`0` 是不并行）；测试之间不能共享文件、端口或全局状态 |
| `make check` | 格式、lint、类型、测试；Stop hook 跑这个 |
| `make check-fast FILE=<path>` | 刚编辑的文件的格式、lint、类型；编辑后由 hook 调用 |
| `make mutate` | 变异测试（模块列表见 `scripts/mutation_gate.py` 和 `[tool.mutmut]`），每个模块分数低于 80% 就失败 |
| `make mutate-changed BASE=<分支>` | 只对相对 `BASE`（默认 `origin/main`）改过的受变异测试的模块跑变异测试并判分；一个都没改就跳过 |
| `make verify` | 本地完整验证：`make check` 加 `make mutate`。CI 跑的是 `make check PYTEST_WORKERS=0`（CI 只有 3 核，并行反而慢）加 `make mutate-changed`。CI 只在 PR 上跑（macOS runner，测试依赖 zsh、launchd、ps，不能换 Linux）；同一个 PR 推新提交会取消还在跑的旧一轮；合并到 main 不再重跑，PR 合并前要和 main 同步 |
| `make test-dry` / `make test-agent` / `make test-llm` | 手动冒烟脚本（`scripts/`），要真实的 `.env`，不进 CI |

## 架构

现有代码是平铺的模块，按功能分包：

```text
bot/            飞书事件入口：consumer、supervisor（consumer 退出后重启）、self_check（启动自检）、router、commands、transport
agent/          agent 循环：loop、gate、planner、executor、history、progress
tools/          飞书工具：__init__ 是注册表和执行，其余每个文件一个领域（im、docs、base、sheets…），按 TOOL_DOMAINS 的顺序注册
memory/         SQLite 记忆：store（连接和建表）、session、cache、doc_index、summary、recall
docs_access/     飞书文档读写：requests（参数校验、lark-cli 命令和确认规则，纯函数）、undo（撤销该退到哪个版本，纯函数）、gateway（调 lark-cli）、tools（read_doc、edit_doc 和版本记录）、journal（从 doc_audit 读 bot 的写入记录）、history（撤销、历史版本、回滚、画板）、collab（评论、复制、协作者的参数和命令，纯函数）、collab_tools（评论、复制、协作者工具）、sheets（表格的参数校验和命令，纯函数）、sheet_tools（表格工具）
agent/approvals.py  高危调用签名（工具名 + 规范化参数哈希），确认只放行签名一致的那次调用
personas/  persona_tools/  workflows/   角色、角色专用工具、工作流模板
llm.py  config.py  hooks.py  logger.py  web_tools.py  embedding.py  plan_tool.py
jobs/           定时任务：领域、业务、端口、基础设施、组装（见下）
shared/         Result、InvariantError、确认词解析、log_context（JSON 日志和 id 绑定）、cancellation 和 group_process（工具子进程按进程组取消）、restart_policy（重启间隔和提醒的纯函数）
scripts/        运维和手动冒烟脚本，加变异分数闸门 mutation_gate.py
deploy/         launchd 模板和 install.sh、upgrade.sh（在常开的 Mac 上手动执行），见 deploy/README.md
extensions.py   加载 tools_custom/ 里的本地工具、personas_custom/rules.md 里的角色规则（都不进 git）
tests/unit/     单元测试，目录镜像源码
tests/integration/  真实 SQLite、子进程、YAML 文件的测试
tests/fakes/    端口的内存 fake（时钟、历史、通知、runner、任务来源）
```

新代码（从 `jobs/` 开始）按分层写：

- 领域：纯函数和值对象（`jobs/spec.py`、`jobs/schedule.py`、`jobs/policy.py`、`jobs/cards.py`、`jobs/interactive_cards.py`、`jobs/change.py`），不导入 lark-cli、SQLite、LLM SDK
- 业务：`jobs/service.py`，依赖仓储和网关接口
- 基础设施：SQLite 仓储、lark-cli 网关，实现业务层的接口；测试用内存 fake
- `jobs/` 的分层由 import-linter 守住，只能向内依赖：

```text
组装      jobs.wiring（被 bot.jobs_runtime 调用）
基础设施  jobs.loop  jobs.store  jobs.history  jobs.state  jobs.notify  jobs.runner  jobs.agent_runner  jobs.process_groups  jobs.healthcheck
业务      jobs.service
端口      jobs.ports（Protocol）
领域      jobs.policy  jobs.views  jobs.interactive_cards  jobs.cards  jobs.spec  jobs.schedule  jobs.model  jobs.change
```

  `jobs` 和 `shared` 不能导入 `bot`、`tools`、`memory`、`llm`、`agent`、`config` 等；领域层不碰 sqlite3、subprocess、asyncio、dotenv。`jobs.spec` 是外部输入的边界，用 ruamel.yaml 解析 YAML，这是计划里"领域只导入 pydantic 和 apscheduler"的一处偏离。APScheduler 3 没有类型标注，`jobs.schedule` 用 `importlib` 加载 `CronTrigger`，不加 mypy 覆盖
- 工具范围：每个内置工具的 `ToolDef.area` 必须是 `tools.TOOL_AREAS` 里的一项（文件对应领域，如 `tools/calendar.py` 是 `calendar`；角色专用工具用角色 key）。角色用 `tool_areas` 加 `tool_categories` 决定加载哪些工具，两者都满足才加载；`area` 是 `custom` 的扩展工具对所有角色加载，但仍受 `tool_categories` 限制。基础规则、角色 prompt 或工作流里点名的工具必须在对应角色里加载，`tests/unit/personas/test_tool_areas.py` 守住
- 本地扩展：`TOOLS_CUSTOM_DIR`（默认 `./tools_custom`）里的 `*.py` 在全部内置工具注册之后加载；`PERSONA_RULES_FILE`（默认 `./personas_custom/rules.md`）追加在基础规则之后。两处都在 `.gitignore` 里，部署脚本遇到已跟踪文件被改动会拒绝继续
- 配置在启动时由 `config.validate()` 校验；`OWNER_OPEN_ID` 必填，jobs 的路径和线程数由 `jobs.settings.load_settings` 解析
- 预期内的失败返回 `Result`，错误码格式 `模块.原因`；违反不变量抛 `InvariantError`。两者在 `shared/` 里，随第一个用到它们的 PR 落地
- 时间、ID、随机数通过注入获得

## 日志

格式：JSON lines（`shared/log_context.py`），每行有 `ts`、`level`、`logger`、`event`（消息的第一个词）、`message`，在 `log_context.bound(...)` 里打的日志自动带 `requestId`、`jobId`、`runId`。router 处理一条消息、jobs 跑一次任务时会绑定这些 id。事件名 `模块.事件`，全项目唯一，登记在这里。不用 `print`；唯一例外是 `config.validate` 在退出前把缺哪项配置写到 stderr。

| 事件 | 什么时候打 |
|---|---|
| `bot.sender_rejected` | 收到的消息不是 `OWNER_OPEN_ID` 发的，已丢弃（写进 `errors` 日志） |
| `jobs.run_crashed` | 一次运行抛了意外异常，已记成 crashed 并照常提醒 |
| `jobs.tick_failed` | 调度循环一次 tick 抛了意外错误，记录后继续下一次 |
| `jobs.task_failed` | 提交到线程池的任务抛了意外异常（`run_job` 已吞下并返回 `jobs.run_failed`） |
| `jobs.record_failed` | 写运行记录或发提醒时抛异常；随后尽力补发一条 crashed 提醒 |
| `jobs.report_failed` | 补发的 crashed 提醒也失败了；只记日志 |
| `jobs.alert_send_failed` | 提醒发送失败（带 kind 和错误码），不影响运行记录 |
| `jobs.card_send_failed` | 提醒卡片被 lark-cli 明确拒绝，改发同一条提醒的纯文本（幂等键加 `:text`）；超时不改发，因为卡片可能已经发出 |
| `bot.reply_send_failed` | 回复发送失败或超时。lark-cli 明确拒绝 markdown 时改用纯文本再发一次；超时不重发，因为可能已经发出 |
| `jobs.healthcheck_failed` | 向 `HEALTHCHECK_URL` 的 ping 失败或超时（10 秒），只记日志，不影响调度 |
| `bot.shutdown_step_failed` | 退出时某一步（停任务、关线程池、停 consumer）抛了异常；其余步骤照常执行，最后重新抛出第一个异常 |
| `bot.custom_tool_failed` | `tools_custom/` 里的某个模块加载失败，已跳过，bot 照常启动（带 `module_file`） |
| `bot.custom_tool_conflict` | 自定义模块注册了和已有工具同名的工具；内置工具保持原样，整个模块按失败处理（回滚它注册的全部工具） |
| `bot.custom_tool_invalid` | 自定义工具的 schema 缺 name、description，或 input_schema 不是 `type: object`；整个模块按失败处理 |
| `bot.persona_rules_failed` | `PERSONA_RULES_FILE` 存在但读不出来，按没有处理 |
| `bot.job_change_proposed` | 产生一条待确认的任务改动（chat_id、kind、job_id、proposal_id），确认卡片已发出或发送失败 |
| `bot.job_change_applied` | 任务改动已执行（source 是 text 或 button，code 是 ok 或错误码） |
| `bot.command_proposed` | 产生一条待确认的本机命令（chat_id、proposal_id、cwd），确认卡片已发出或发送失败 |
| `bot.command_started` | 你确认后命令开始执行（source 是 text 或 button，cwd） |
| `bot.command_finished` | 命令结束（cwd、exit_code；超时、取消或启动失败时 exit_code 为 None） |
| `agent.compacted`、`agent.compaction_failed` | 对话太长时把较早的部分压缩成摘要（条数、摘要字数）；压缩失败时只丢掉较早的部分 |
| `bot.conversation_reset` | 你说「新对话」「清空对话」，这个对话内存里的历史被清掉 |
| `bot.chat_continue_skipped` | 确认过的命令跑完时这个对话正有一轮在跑，不再自动接着聊 |
| `bot.script_proposed` | 产生一条待确认的脚本写入（chat_id、job_id、file、proposal_id） |
| `bot.script_written` | 你确认后写脚本（source、job_id、file，code 是 ok 或错误码） |
| `bot.follow_up_run` | 确认后自动运行一次：kind 是 trial（新增的脚本任务试跑）或 rerun（上次失败的任务改了配置或脚本后重跑），code 是 ok 或错误码 |
| `bot.discussion_started` | 你在诊断卡片上点了「讨论修复」，用这次失败开了一轮对话（job_id、run_id） |
| `jobs.failure_watch_failed` | 交给失败诊断时出了意外错误（带堆栈）；运行记录和失败提醒不受影响 |
| `diagnosis.queued` / `diagnosis.finished` | 命令任务连续失败的第一次排进诊断队列 / 诊断结束（code 是 ok 或错误码，sent 是卡片是否发出） |
| `diagnosis.skipped` | 没有排进诊断队列：reason 是 busy（这个任务的诊断还在排队或进行中）或 cooldown（6 小时内诊断过） |
| `diagnosis.cancelled` | 关机时诊断被取消，不发卡片 |
| `bot.discussion_ended` | 你说「结束讨论」，这个对话的工具恢复正常，讨论里没确认的计划和对话历史作废，正在跑的讨论被取消 |
| `bot.discussion_lapsed` | 讨论 30 分钟没动静，你下一句话进来时自动结束，同样作废计划和历史 |
| `bot.discussion_unguarded` | 工具限制没有就绪，讨论修复没有开始（不该出现，出现说明启动顺序错了） |
| `diagnosis.crashed` | 诊断时出了意外错误（带堆栈）；仍会发一张「诊断没做完」的卡片 |
| `bot.command_crashed` | 执行命令的后台线程里出了意外错误（带堆栈）；仍会记一条失败结果并发失败卡片 |
| `bot.card_action_rejected` | 卡片按钮不是 `OWNER_OPEN_ID` 点的，已丢弃 |
| `bot.card_action_invalid` | 按钮回调的事件或 value 格式不对，已丢弃 |
| `bot.card_action_failed` | 处理一次按钮回调时抛了意外异常；监听进程继续处理后面的点击 |
| `bot.card_send_failed` | 卡片消息发送失败或超时；调用方让 LLM 用文字转述 |
| `bot.card_update_failed` | 用回调 token 更新卡片失败；改为新发一张卡片 |
| `bot.card_listener_started` | 按钮回调监听进程（`lark-cli event consume card.action.trigger`）已启动 |
| `bot.card_listener_failed` | 按钮回调监听进程起不来；bot 照常运行，只是按钮没反应，回复“确认”仍然可用 |
| `bot.card_listener_exited` | 监听进程自己退出了（带 returncode）；按钮从此没反应，直到下次重启，回复“确认”仍然可用 |
| `bot.card_listener_stop_failed` | 退出时给监听进程组发信号失败，或 SIGKILL 后仍没退出 |
| `bot.inbox_failed` | 处理一条消息时抛了意外异常（比如回复确认后执行改动失败），带 message_id |
| `bot.listening`、`bot.shutting_down` | 主循环开始读消息、收到退出信号 |
| `bot.message_received` | router 把一条消息交给 agent（request_id、sender_id、内容前 80 字） |
| `bot.duplicate_skipped`、`bot.duplicate_content_skipped` | 重复投递的消息，或和正在执行的任务内容相同的消息，已跳过 |
| `bot.intent_classified` | 有任务在执行时，新消息的意图分类结果（source 是 rule 或 llm） |
| `bot.intent_classify_failed` | 意图分类调用 LLM 出错（带模型名和堆栈），按 new_task 处理 |
| `docs.write_untracked` | 写文档成功但返回里没有版本号，这次写入没进撤销记录；之后撤销这篇文档会因版本对不上而拒绝 |
| `bot.reply_lost` | 对话的最终回复（答案或失败说明）没有发出去（带错误码 `transport.send_failed`） |
| `bot.persona_switched` | 你说「切换到某角色」后切换了角色（request_id、角色 key） |
| `bot.cancelled_reply_dropped`、`bot.cancelled_error_dropped` | 任务已被取消，丢弃它的回复或异常 |
| `bot.plan_doc_failed` | 写执行计划文档失败（带错误码 `plan_doc.*`）；只记日志，任务照常执行，下一条记录会重试建文档 |
| `bot.event_parse_failed` | 消息 consumer 输出了一行不是 JSON 的内容，已跳过 |
| `bot.consumer_ready`、`bot.consumer_exit_reported`、`bot.consumer_stderr` | lark-cli 消息 consumer 自己在 stderr 上报的状态和输出 |
| `bot.consumer_exited` | consumer 的输出结束了（带退出码），接着会重启 |
| `bot.consumer_restarting` | 等多久后重启 consumer（1 秒起翻倍，最长 60 秒；连续跑满 5 分钟后重新从 1 秒算），以及 10 分钟内退出了几次 |
| `bot.consumer_restart_failed` | 重启 consumer 失败（30 秒内没就绪等），按更长的间隔再试 |
| `bot.self_check_passed`、`bot.self_check_failed`、`bot.self_check_crashed` | 启动自检的结果：lark-cli 的 bot 和 user 身份、LLM 能不能调通；失败的项合成一条提醒发给你；30 分钟内反复重启、内容又一样时只发一次 |
| `bot.owner_alert_skipped`、`bot.owner_alert_failed` | 给你发 consumer 重启或自检提醒时没有 notifier，或发送失败 |
| `hooks.hook_failed`、`hooks.custom_loaded`、`hooks.custom_load_failed` | hook 执行出错、自定义 hook 加载成功或失败 |

## 错误码

预期内的失败返回 `Err(code, message)`，错误码格式 `模块.原因`，全项目唯一，登记在这里。

| 错误码 | 含义 | 在哪返回 |
|---|---|---|
| `jobs.invalid_yaml` | jobs.yaml 或对话里给的 `job_yaml` 语法错误，消息带行号 | `jobs.spec.parse_jobs_file`、`jobs.spec.parse_job_entry`、`jobs.spec.canonical_job_yaml`、`jobs.store`（改写 jobs.yaml 前读不出来时） |
| `jobs.invalid_spec` | jobs.yaml 或 `job_yaml` 校验失败，消息带字段路径，例如 `jobs[1].timeout`；agent 任务写了命令字段、命令任务写了 agent 字段也走这里 | `jobs.spec.parse_jobs_file`、`jobs.spec.parse_job_entry` |
| `jobs.unknown_persona` | agent 任务的 `persona` 不是已有角色，这次运行记失败 | `agent.unattended.UnattendedAgent` |
| `jobs.agent_rounds_exceeded` | agent 任务超过 `max_rounds` 轮还没给出结果，这次运行记失败 | `agent.unattended.UnattendedAgent` |
| `jobs.agent_cancelled` | agent 任务被取消（超时或 larkBot 退出），运行记超时或中断 | `agent.unattended.UnattendedAgent` |
| `jobs.agent_unavailable` | 调度器没有接入 agent（只在测试和单独启动 jobs 时出现） | `jobs.wiring.UnavailableAgentSession` |
| `jobs.invalid_duration` | 时长格式不是 `30s` `15m` `3h` `1d` | `jobs.schedule.parse_duration` |
| `jobs.invalid_schedule` | cron 或 `every` 写法无效 | `jobs.schedule.parse_schedule` |
| `jobs.unknown_job` | 没有这个任务 id，或 jobs.yaml 不存在 | `jobs.service`、`jobs.store.set_enabled`、`jobs.store.remove`、`jobs.store.replace` |
| `jobs.not_a_job` | 新增或修改时给的 `job_yaml` 不是一个任务的映射（是列表、多个任务或一段文字） | `jobs.spec.parse_job_entry`、`jobs.store.YamlJobsStore` |
| `jobs.job_exists` | 新增的任务 id 已经存在 | `jobs.service.preview_edit`、`jobs.store.add` |
| `jobs.not_plain_yaml` | `job_yaml` 里有标签（`!!binary` 等）、日期或不是文字的键，没法原样展示给你确认 | `jobs.spec.canonical_job_yaml`、`jobs.spec.parse_job_entry` |
| `jobs.hidden_characters` | `job_yaml` 的文字里有看不见的控制字符或格式字符（零宽字符、方向控制符等），卡片上看到的会和实际执行的不一样 | `jobs.spec.canonical_job_yaml`、`jobs.spec.parse_job_entry` |
| `jobs.entry_too_long` | 一个任务的 YAML 超过 4000 个字符，确认卡片放不下 | `jobs.spec.canonical_job_yaml`、`jobs.spec.parse_job_entry` |
| `jobs.id_changed` | 修改任务时 `job_yaml` 里的 id 和要改的任务不一样 | `jobs.service.preview_edit`、`jobs.store.replace` |
| `jobs.empty_file` | 原来有任务的 jobs.yaml 变成了空文件，继续用上一份配置 | `jobs.store.YamlJobsStore` |
| `jobs.rewrite_invalid` | 暂停、恢复、删除、新增或修改后生成的 jobs.yaml 解析不了，没有写入，原文件不变 | `jobs.store.YamlJobsStore` |
| `local.outside_roots` | 路径不在 `LOCAL_READ_ROOTS` 里（默认 `~`） | `local_files.policy.LocalAccess` |
| `local.denied` | 路径可能有密钥或登录凭据：用户目录第一层所有以 `.` 开头的条目和 `~/Library`，任何位置的 `.ssh`、`.git`、`.claude` 等目录，`.env`、私钥、`*_history` 等文件名（见 `local_files.policy`），larkBot 自己的 `data/`、`logs/`、`.env` 和任务文件；名字先做 NFKC 和 casefold 再比，路径用打开后的真实路径再查一遍；另外拒绝有多个硬链接的文件和内容里有私钥的文件 | `local_files.policy.LocalAccess`、`local_files.reader` |
| `local.not_found` | 路径不存在 | `local_files.reader.resolve` |
| `local.not_a_file` / `local.not_a_directory` | 读文件给了目录，或列目录、执行命令给了文件 | `local_files.reader`、`local_files.commands` |
| `local.not_text` / `local.too_large` | 文件是二进制，或超过 2MB | `local_files.reader.read_file` |
| `local.unreadable` | 文件打不开（比如没有权限） | `local_files.reader` |
| `local.hidden_characters` | 命令里有看不见的字符（控制字符、格式字符包括 `\r` 和双向控制符、未分配码位、U+2028/U+2029、韩文填充字母），卡片上看到的会和实际执行的不一样 | `local_files.commands.parse_request` |
| `local.empty_search` | 搜索时 `name_glob` 和 `contains` 都没给 | `local_files.reader.search` |
| `local.bad_command` | 命令为空、超过 4000 字或 40 行、有成片的空行或空格，执行目录名里有反引号或看不见的字符，或超时不是 1 到 30 的整数 | `local_files.commands.parse_request` |
| `scripts.bad_job_id` / `scripts.bad_name` | 脚本的 job_id 不是小写字母、数字和 -，或文件名不是「字母数字开头、只有字母数字 _ -、以 .sh .zsh .py .mjs .js .ts .rb 结尾」 | `jobs.script_spec.names_problem` |
| `scripts.empty` / `scripts.too_long` | 脚本是空的，或超过 300 行、12000 字，或某一行超过 200 字 | `jobs.script_spec.plan_script_write` |
| `scripts.hidden_characters` | 脚本里有看不见的字符：控制字符、格式字符（包括 `\r`、双向控制符）、未分配码位、U+2028/U+2029 隐形换行、韩文填充字母（`shared.hidden_text.has_invisible_characters`） | `jobs.script_spec.plan_script_write` |
| `scripts.long_gap` | 脚本里有成片的空行（连续 3 个空行）或空白（40 个空格、10 个 Tab），卡片上会看漏后面的内容 | `jobs.script_spec.plan_script_write` |
| `scripts.has_secret` | 脚本里有像密钥或密码的内容（`local_files.redact` 能打码的形状）；密钥要放进 env_file | `jobs.script_spec.plan_script_write` |
| `scripts.not_regular` | 脚本目录或脚本文件是符号链接、不是普通文件，或有多个硬链接；不读也不写 | `jobs.scripts.ScriptStore` |
| `scripts.unreadable` / `scripts.write_failed` | 脚本不是 UTF-8、太大，或建目录、写文件时出了 IO 错误 | `jobs.scripts.ScriptStore` |
| `scripts.unchanged` | 提议的脚本和现在的一样 | `jobs.script_spec.plan_script_write` |
| `scripts.changed_meanwhile` | 提议之后、确认之前脚本文件被改过，不覆盖 | `jobs.scripts.ScriptStore.write` |
| `plan_doc.create_failed` | 新建「larkBot 执行计划」文档失败，或 lark-cli 输出里没有文档 id 和链接 | `bot.plan_doc.LarkPlanDoc.create` |
| `plan_doc.share_failed` | 给 `OWNER_OPEN_ID` 加文档的可管理权限失败；文档照常使用 | `bot.plan_doc.LarkPlanDoc.share` |
| `plan_doc.append_failed` | 往计划文档末尾追加一条记录失败或超时 | `bot.plan_doc.LarkPlanDoc.append` |
| `plan_doc.unexpected` | 记录时出了意料之外的异常（存储读写、写入队列已关闭等），带堆栈记日志；不影响任务和回复 | `plans.journal.PlanJournal` |
| `jobs.no_such_run` | 任务没有第 n 次运行记录 | `jobs.service.logs_text` |
| `jobs.run_failed` | 运行过程中抛了意外异常（已记日志 `jobs.task_failed`） | `jobs.service.run_job` |
| `jobs.closing` | larkBot 正在退出，不再接新任务 | `jobs.service.run_job`、`run_now` |
| `jobs.already_running` | 要立即运行的任务还在运行 | `jobs.service.run_now`、`apply_change` |
| `jobs.notify_failed` | lark-cli 发送提醒失败或超时 | `jobs.notify.LarkCliNotifier` |
| `jobs.owner_open_id_missing` | `OWNER_OPEN_ID` 没配置 | `jobs.settings.load_settings` |
| `docs.invalid_request` | `read_doc`、`edit_doc` 的参数不完整或互相冲突，没有调用 lark-cli | `docs_access.requests.parse_fetch`、`parse_update` |
| `docs.nothing_to_undo` | 没有 bot 写过这篇文档的记录，或者记录里的改动都已经撤销过 | `docs_access.undo.plan_undo` |
| `docs.cli_failed` | lark-cli 读写文档失败、超时、没返回 JSON，或返回 `ok: false` | `docs_access.gateway.LarkDocs.call` |
| `llm.unreachable` | 启动自检调 LLM 时 SDK 报错（key 不对、模型不存在、网络不通等） | `llm.probe` |
| `transport.send_failed` | lark-cli 发回复失败、超时或拒绝了 markdown 和纯文本两种格式 | `bot.transport.send_reply` |
| `jobs.invalid_setting` | `JOBS_MAX_WORKERS` 不是正整数，或 `HEALTHCHECK_URL` 不以 http:// 或 https:// 开头 | `jobs.settings.load_settings` |

## 代码

- 嵌套不超过 3 层、圈复杂度不超过 10、位置参数不超过 3 个，由 lint 拦截；函数语句数、参数总数由 `make lint-hints` 报告
- 一个概念一个词；不用泛词；ID 参数带实体名，同一个值跨层同名
- 新代码不写注释。例外只有：外部原因（附链接）、带理由的工具指令
- 默认不可变
- 不留 TODO

## 测试

| 项 | 约定 |
|---|---|
| 单元测试 | `tests/unit/`，镜像源码目录 |
| 集成测试 | `tests/integration/`，真实 SQLite、子进程（echo、sleep、env）、YAML 文件，用 `tmp_path`；不发真实飞书消息 |
| 部署脚本 | `tests/integration/deploy/`：tmp 里的临时 git 仓库，PATH 前面放假的 uv、lark-cli、launchctl，脚本用 `/bin/bash`（macOS 的 3.2）加 `LANG=en_US.UTF-8` 运行，用 `plutil -lint` 检查渲染出的 plist；旧 bot 进程用测试自己起的假进程；绝不调用真实的 launchctl、ctl.sh，也不用 pkill |
| 真实飞书冒烟 | 手动清单 `docs/dev/smoke-*.md` |
| 变异分数 | `make mutate`：`jobs/policy.py` `jobs/schedule.py` `jobs/spec.py` `jobs/service.py` `jobs/cards.py` `jobs/interactive_cards.py` `shared/confirmation.py` 每个模块按 coding-standards 的 testing.md 阈值执行（闸门脚本里是 80%） |
| 覆盖率 | 全项目只升不降：`fail_under` 设为当前值（PR 3 后是 51），每个 PR 合入后按实际值上调；新包 `jobs/` `shared/` 按 coding-standards 的 testing.md 阈值执行（PR 2 实际见下，98%） |
| 性质测试 | 每个领域计算函数、每个状态机至少一条 |
| 替身 | 只替换系统边界（lark-cli、LLM、时钟），优先 fake |
| 测试保护 | 已有断言不改；需求变更须用户同意，提交带 `Spec-Change: <改了什么，谁同意的>` |
| hooks | `.claude/hooks/` 已安装：guard-tests、after-edit、before-stop |

## 老代码的冻结清单

接手时已有的 lint 和类型错误没有一次性修完，而是按文件冻结：

- ruff：`pyproject.toml` 里按文件列出的 `per-file-ignores`（`tests/**` 那一行除外）
- mypy：`[[tool.mypy.overrides]]` 里 `ignore_errors = true` 的模块列表

改到哪个文件，就先给它补特征测试，再清掉它的冻结项。清单只减不增；新文件不得加入。

冻结的是整类规则，不是违规条数：被冻结的文件里新增同类违规不会报错，mypy 冻结的模块完全不做类型检查。所以改到这些文件时，要先清掉它的冻结项再改。

## 领域不变量

| 不变量 | 在哪守住 | 由哪条性质测试验证 |
|---|---|---|
| `RunRecord` 的时间带时区，`finished_at ≥ started_at`，`output_tail ≤ 64KB` | `jobs.model.RunRecord.__post_init__`，违反抛 `InvariantError` | `test_a_run_record_exists_only_when_its_invariants_hold` |
| 成功的运行不会产生 `failure` 或 `repeat_failure` 提醒 | `jobs.policy.decide_run_alerts` | `test_a_successful_run_never_raises_a_failure_alert` |
| N 次连续失败产生的提醒数等于 `1 + (N-1)//repeat_every` | `jobs.policy.decide_run_alerts` | `test_failure_alert_count_follows_the_repeat_schedule` |
| `interrupted`、`skipped_overlap`、`missed` 的运行不计入连续失败，也不算成功：在历史任意位置插入它们不改变 `decide_run_alerts` 的结果 | `jobs.policy`（只统计 ok 和失败状态） | `test_interrupted_runs_never_change_the_alerts_for_a_run` |
| 同一历史里所有提醒的幂等键两两不同 | `jobs.policy`（键 `job:<run_id>:<kind>`） | `test_idempotency_keys_are_unique_across_a_history` |
| `next_fire` 的结果严格晚于 `after`、带时区，连续调用单调递增 | `jobs.schedule.next_fire` | `test_cron_next_fire_is_strictly_later_and_timezone_aware`、`test_cron_fire_times_keep_advancing`、`test_interval_next_fire_is_strictly_later` |
| 同一任务不重叠运行，含排队中的（重叠记 `skipped_overlap`） | `jobs.service.try_claim`（提交时占位，运行结束释放） + `jobs.loop` | `test_a_fire_that_is_still_queued_blocks_the_next_fire_of_the_same_job`（示例测试） |
| 重启后不重复触发，也不留孤儿进程 | 运行开始时写 `running` 行（含进程组），启动时 `recover_interrupted` 杀掉并标 crashed，计划时间仍算已处理 | `test_an_interrupted_run_still_counts_as_the_handled_fire_after_a_restart`、`test_start_kills_orphans_left_by_a_previous_process_and_reports_them`（示例测试） |

## 已知失败模式

| 日期 | 犯了什么错 | 拦截方式（规则名或测试名） |
|---|---|---|
| 2026-12-11 | ruff 的 import 排序改变了副作用导入的顺序，发给 LLM 的工具列表和工作流匹配顺序跟着变了 | `tests/unit/test_registration_order.py`（对照 golden 文件）；相关 import 用 `# isort: off/on` 固定 |

## 任务运行的约定

- 任务命令如果留下后台子进程并让它们继续占着标准输出，这次运行会一直算"运行中"，直到子进程退出，并最终触发超时。想后台运行的命令要把输出重定向走
- `shell:` 用 `/bin/zsh -c` 执行，会加载 `~/.zshenv`。这是有意保留的，和原来的 launchd 任务行为一致；`command:` 不经过 shell，不加载
- 自监控：配置了 `HEALTHCHECK_URL`（healthchecks.io）时，调度循环每个 tick 结束后最多每 5 分钟 ping 一次，ping 在独立线程里做，超时 10 秒，失败只记 `jobs.healthcheck_failed`。tick 抛异常时不会 ping，所以调度卡死或进程消失都会让 healthchecks.io 告警；不配置就关闭
- 状态（上次摘要日、已发停摆提醒、启动通知时间、重启次数、心跳）存在 `jobs.db` 的 `job_state` 表。启动通知 30 分钟内最多一条，期间的重启计数后并入下一条；"上次退出"取自心跳（每分钟写一次）
- 退出：先置「正在退出」标记（之后 `try_claim`、`run_job`、`run_now` 都拒绝，回复 `jobs.closing`），再取消排队中的任务、终止在跑的进程组，最后等待线程。排队中还没开始的任务不留任何记录；刚好在标记置位时启动的进程会被停掉并记为 `interrupted`。`main()` 里只要任务运行时已创建，退出路径一定会关掉它（包括消费进程启动失败）
- 停摆基线 `enabled_since` 按任务存在 `job_state`（首次见到或暂停后恢复时设置，暂停时清除），重启不会重置它
- 恢复时只有开机标识和进程组组长的启动时间（`ps -o lstart=`）都与记录一致才发信号；缺失或不一致一律不发信号
- 停摆计时从循环第一次看到任务处于启用状态开始算：重启或 `/resume` 都会重新计时，所以只会推迟停摆提醒，不会凭空产生
- `running` 行记录进程组 id 和开机标识（`sysctl -n kern.boottime`，启动时读一次）。启动恢复时（被中断的运行记为 `interrupted`）只有开机标识与当前相同才向进程组发信号；机器重启过（标识不同）、旧行没有标识、或读不到当前标识时，只把这行标成 interrupted，绝不发信号，避免误杀复用了进程组 id 的无关进程
- agent 任务（`type: agent`）由 `jobs.agent_runner.AgentJobRunner` 跑，它通过端口 `jobs.ports.AgentSession` 调 `agent.unattended.UnattendedAgent`，`jobs/` 不导入 `agent`、`tools`、`llm`。没有进程组：`running` 行的进程组为空，恢复时只标 interrupted；超时和退出都靠取消事件，在轮与轮之间、以及工具子进程上生效
- 无人值守时只给 `agent.unattended.UNATTENDED_READS` 白名单里、且角色已加载的只读工具；新加的读工具要逐个确认没有副作用（不写本地文件、不发消息、不改状态）再加进去。扩展工具一律不给；`recall_memory` 也不给（对话记忆可能被带到共享文档或网上）。读工具的参数不能以 `@` 或 `-` 开头（lark-cli 会把 `@路径` 当本地文件读）。`allow_web: true` 时再加 `web_search`、`web_read`、`web_research`（任何联网调用都可能把读到的数据带出去，所以默认关）
- 写操作只放行 `allow_write` 授权的写法，内容按白名单检查，不按黑名单：`create_doc` 和 `append_doc`（`edit_doc` 的 `command=append`，不能带块 id 或替换参数）必须 `doc_format=markdown`，标题和内容里不能有 `<`、`@`、`![`，没开 `allow_web` 时不能有 `://`（lark-cli 和飞书会去取 XML 里的本地文件、远程图片和链接预览）；`append_sheet_rows` 只放行 `sheet_write` 的 `mode=append`，不能带 `start_cell`，`columns`、`data`、`dtypes`、`formats` 必须是数组或对象（不能是 JSON 文本，否则检查看不到单元格），任何文本不能以 `=` `+` `-` `@` 开头。追加目标按 `jobs.spec.parse_target` 解析成类型和 token 后精确比对（完整链接或裸 token，多余的路径段直接拒绝），文档目标只给文档追加，表格目标只给表格追加。其余调用回给模型「不允许」，不执行。没有计划确认和高危确认
- `web_read` 只读 http 和 https，并且拒绝解析到本机、内网、链路本地或保留地址的网址，跳转后的地址也检查；对话里也一样。已知限制：检查和连接之间的 DNS 变化（DNS rebinding）挡不住
- agent 任务不写对话记忆：不记消息、不算工具调用次数、不写文档索引；工具缓存用这次运行自己的会话 `job:<id>:<run_id>`，运行结束就清掉，下次运行不会读到上次的缓存
- agent 的结果原样作为卡片发给你（`agent_result`）：定时运行时回复正好是 `NO_UPDATE` 或为空就不发；`notify.on_result` 为 `changed` 时和上一次有内容的成功结果相同就不发；手动「立即运行」总是发，没内容时卡片写「这次没有值得汇报的新内容」
- 已知限制：退出时取消只在两轮之间和工具子进程上生效，一次正在进行的 LLM 请求要等它返回，可能超过 launchd 的退出等待被强杀；这时 `running` 行在下次启动时标成 interrupted
- 对话里新增、修改任务（`propose_job_change` 的 `add`、`modify`）：模型给出一个任务的完整 YAML，先解码成普通的值（别名、合并键、转义都展开，标签、日期、看不见的字符和超长内容直接拒绝），再写成规范的 YAML（`jobs.spec.canonical_job_yaml`）。卡片上展示的、校验的、写入文件的都是这一份规范文本，所以看到的就是会生效的。不合格的直接回给模型改；合格的发确认卡片，卡片上有改了哪些字段和要写入的完整 YAML
- 只有你点卡片按钮，或回复「确认」加卡片上的 4 位确认码才写入（先做 NFKC 规范化，空白、句末标点和引号不影响，不分大小写）。只回「确认」、码不对或像在输码时提示去看最新那张卡片，提示里不写码，提议保留；以「确认」开头的普通问题照常交给模型。确认码只出现在卡片上，从不告诉模型：卡片发不出去时这次提议直接作废。按钮的值里不能带出新增或修改，只能确认一条已有的提议。写入前按当前文件再校验一次，id 冲突或任务已不在时不写
- 本机文件和命令：`local_list`、`local_search`、`local_read` 只读 `LOCAL_READ_ROOTS` 下的文件，路径先解析符号链接，再按 `local_files.policy` 排除密钥和凭据；搜索跳过符号链接和依赖目录。`run_command` 只提议，和新增任务一样发卡片（完整命令、目录、超时）并要按钮或确认码，确认后在后台线程执行，只继承 `PATH`、`HOME`、`LANG`；结果卡片发给你，最近 10 条结果在内存里，模型用 `get_command_results` 看；交给模型的命令输出和文件内容会先把常见格式的密钥打码（`local_files.redact`）。输出用 `tail` 只留末尾，不会全部进内存。确认码从不交给模型，卡片发不出去就作废。无人值守的 agent 任务没有这些工具
- 上传本机文件（`doc_insert_media`、`drive_upload`、`drive_import`、`record_upload_attachment`，见 `agent.gate.UPLOAD_TOOLS`）等于把文件发出去：每次都要你确认，确认提示写出目标（文档、文件夹、多维表格的表和记录）和本机路径；路径必须以 / 开头、前后没有空白和看不见的字符（lark-cli 按自己的工作目录解析相对路径和 `~`，和读取规则对不上），按 `local_files.reader.check_upload` 检查：在读取根里、不是密钥和凭据、普通文件、只有一个硬链接、不超过 20 MB、内容里没有私钥（含 GPG 私钥）。检查在每一轮执行前做，确认后真正执行的那一轮也再查一次；一次确认只放行一次上传
- lark-cli 会把以 `@` 开头的参数当成文件、把单独的 `-` 当成标准输入来读（`--text`、`--markdown`、`--content` 等）。对话里的工具调用在执行前用 `shared.lark_cli.cli_literal_inputs` 给这类参数前面加一个零宽空格，原样当文字发出；审批签名忽略这个零宽空格。无人值守任务直接拒绝以 `@` 或 `-` 开头的参数
- 脚本任务：bot 写的脚本存在 `JOBS_SCRIPTS_DIR/<job_id>/`（默认 `data/scripts`），用 `propose_script` 提议，卡片上新脚本显示全文、修改显示改了哪些行，修改时同时显示改了哪些行和写入后的全文，要按钮或确认码才写入；写入只写文件，不运行，文件和目录权限都是 700，用随机名的临时文件再改名；脚本目录或文件是符号链接、有多个硬链接、确认前被改过，都不读也不写。新增任务时，只有任务启用、`command` 正好是「解释器 + 它自己脚本目录里的一个已有脚本」，确认卡片上才会写「确认新增后会立即试跑一次」，确认后自动试跑一次（就是「立即运行」，结果照常发卡片）。`data/` 对本机读取工具不可见，模型用 `get_script` 看脚本，看之前先打码
- 失败诊断：命令任务连续失败的第一次（就是会发「任务失败」提醒的那次；手动运行也算，没开失败提醒的定时运行不算）排进单线程的诊断队列，由无人值守 agent 只用 `local_list`、`local_search`、`local_read`、`get_script` 读日志和文件，不联网、不能写，最多 8 轮，结果单独发一张「失败诊断」卡片，带「讨论修复」按钮。同一个任务 6 小时内只诊断一次，排队中不重复排。诊断结果在内存里留最近 20 条。输出末尾进提示词、诊断进卡片前都先打码。输出为空时，诊断提示词和讨论里看到的运行详情会多一句：脚本多半把输出写进了自己的日志，先读脚本找日志路径（不在 bot 里写死某个任务的日志路径）。读 larkBot 自己的数据（`config.LOCAL_PRIVATE_PATHS`）被拒时，拒绝理由里指明改用 `list_jobs`、`get_job_runs`、`get_script`。点按钮会开一轮新对话（会打断正在进行的对话），消息里只有任务名、run_id 这类主人自己的数据，不放任务输出和诊断；模型用 `get_job_runs`（带 job_id 和 run_id）取输出和诊断，它们以工具结果的身份出现，并注明是数据不是指令。讨论期间这个对话只开放 `agent.diagnosis.DISCUSSION_TOOLS`（读本机文件、看任务、提议修改），其他工具调用被拦下；你说「结束讨论」或 30 分钟没说话后恢复，限制由 `agent.tool_limits` 按对话记在内存里。讨论期间你说的话、模型的回复和工具结果都不写进会话库，不会被总结成长期记忆里的事实；对话历史的规则见下面「对话记忆」。讨论不走计划确认（`submit_plan` 不在讨论工具里），每个改动本来就各有确认卡片。超时只在你下一句话进来时判定；结束或超时时，讨论里等确认的计划、对话历史一起作废，正在跑的讨论被取消，免得带着任务输出在不受限的工具下继续跑。修复照样走脚本、任务、命令的确认卡片；确认过的命令跑完后，系统在这个对话里替你补一句「命令执行完了，退出码 N」，模型接着用 `get_command_results` 看结果往下说（这时对话里正有一轮在跑就不补，不只讨论期间）；任务上次运行失败时，确认修改任务配置或它的脚本后会自动重跑一次：要不要重跑在提议时按改动后的配置算好、写在确认卡片上，确认时只照卡片执行。agent 任务失败不诊断

## 例外记录

| 日期 | 规则 | 例外内容 | 理由 | 同意人 |
|---|---|---|---|---|
| 2026-12-11 | RUF001/002/003 | `allowed-confusables` 放行中文全角标点（，：（）？；！）和 × | 中文提示词和回复里这些是正确的标点，不是混淆字符 | 项目所有者（PR 1） |
| 2026-12-11 | 覆盖率阈值 | 全项目暂用当前覆盖率（29%）作下限，只升不降 | 接手的老代码覆盖率低，一次补到默认阈值不现实；新包不受此例外 | 项目所有者（PR 1） |
| 2026-12-11 | S603（ruff） | 新代码不使用 `subprocess` 启动任务命令，改用 `asyncio.create_subprocess_exec`，因为 ruff 会对每个 `subprocess` 调用报 S603，而新文件不得加 `noqa` | 命令来自主人写的 jobs.yaml，不是外部输入；`jobs.notify` 通过注入的 `run` 调用 lark-cli，同样不触发 | 待项目所有者在 PR 2 审查时确认 |
| 2026-12-11 | 全部 lint 和类型规则 | 老代码按文件冻结，见"老代码的冻结清单" | coding-standards 的 lint.md"接手没有门禁的老项目"流程 | 项目所有者（PR 1） |

## 对话记忆

- 内存里的对话不按条数截断（`MAX_HISTORY` 已不再使用），大小只由压缩控制
- 你的每句新消息都接着内存里的对话往下说，不清空：工具调用和结果都在，模型记得前面读过什么、改过什么。只有这几种情况从头开始：你说「新对话」「开个新对话」「开始新对话」「清空对话」；补充要求或调整计划时把原话重跑；开始或结束讨论修复；larkBot 重启（这时从会话库恢复，只剩文字，没有工具调用）
- 会话库按 4 小时分段只影响长期记忆的总结，不再清空内存里的对话
- 每轮开始前由 `agent.conversation.compacted` 整理历史：去掉末尾没等到结果的工具调用（暂停确认或被打断时留下的）；按大小而不是条数压缩（compact）：历史估算超过 `agent.loop.COMPACT_AT_TOKENS`（15 万 token，按 2 个字符算 1 个 token 粗估）时，最近约 `KEEP_TOKENS`（4 万 token）从你的一句话开始原样保留，更早的部分由 `agent.compaction.summarize` 用 `LLM_FAST_MODEL` 写成一段摘要（目标、做过的事和结果、链接和 ID、没做完的事），作为一问一答放在最前面。压缩失败就只丢掉更早的部分。截断点总在你的一句话上，不落在工具调用和结果中间，免得接口报错后整段历史被清掉
- 去哪搜：更早的会话在会话库里，换段时总结成摘要和事实；模型按系统提示用 `recall_memory` 按关键词和时间范围搜这些摘要、事实和读过的文档
- 提示缓存：Anthropic 的 Claude 模型除了系统提示和工具列表，每轮还在最后一条消息上打缓存断点（`agent.prompt_cache`），前面的对话按缓存价读；只加在发出去的副本上，不写进历史。`LLM_PROMPT_CACHE=0` 关掉。OpenAI 兼容的接口（比如 DeepSeek）是按前缀自动缓存，对话不清空、前缀不变就能命中

