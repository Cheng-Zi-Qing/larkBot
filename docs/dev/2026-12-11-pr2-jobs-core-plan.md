# PR 2 实现计划：jobs 核心（命令任务）

属于 `docs/dev/2026-12-11-scheduler-and-hardening.md` 第 11 节的 PR 2。设计以那份文档第 2–6 节为准；本文件只把它落到文件、接口和测试顺序上。两者冲突时以设计文档为准，并在 PR 描述里写出来。

## 范围

做：
- `shared/`：`Ok`、`Err`、`Result`、`InvariantError`
- `jobs/` 全部模块，只支持 `type: command`
- 斜杠命令 `/jobs` `/job` `/logs` `/run` `/pause` `/resume` `/digest`
- 每日日报、启动通知、停摆检测、成功报告（`notify.on_success`）
- S1：`OWNER_OPEN_ID` 必填，不是 owner 发的消息一律丢弃
- 人设基础提示词加一句职责边界（见第 8 步）
- import-linter 分层契约、jobs 的变异测试

不做（留给后面的 PR）：`type: agent`、`propose_job_change` 和确认码、`list_jobs`/`get_job_runs` 工具、launchd 部署、结构化日志改造（R8）。`type: agent` 在 spec 里直接校验失败，错误信息写"agent 任务还没支持"。

## 依赖

`uv add pydantic "ruamel.yaml" "apscheduler>=3.10,<4"`，`uv.lock` 一起提交。

## 配置（`config.py`）

| 变量 | 默认 | 说明 |
|---|---|---|
| `OWNER_OPEN_ID` | 无，必填 | `config.validate()` 缺失时报错退出 |
| `JOBS_FILE` | `./data/jobs.yaml` | 文件不存在时调度器空跑，不报错 |
| `JOBS_DB_PATH` | `./data/jobs.db` | 运行记录，独立于 memory.db |
| `JOBS_LOG_DIR` | `./data/job-logs` | 完整输出，保留 30 天 |
| `JOBS_MAX_WORKERS` | `4` | |

`.env.example` 同步加上这几项（只写占位值）。`config.py` 是冻结文件，加代码前先按 CONVENTIONS"老代码的冻结清单"处理：能清掉的冻结项清掉；清不掉就把新增的配置读取放进新文件 `jobs/settings.py`，`config.validate()` 只调用它。优先后者，改动小。

## 模块和接口

分层（import-linter 契约写进 `pyproject.toml`，`make lint` 里跑 `lint-imports`）：

```text
领域：jobs.spec  jobs.schedule  jobs.policy  jobs.model   ← 只能导入 shared、标准库、pydantic、apscheduler
业务：jobs.service                                        ← 只能导入领域层和 jobs.ports
端口：jobs.ports（Protocol）
基础设施：jobs.store  jobs.history  jobs.notify  jobs.runner  jobs.loop
组装：jobs.wiring（被 bot 调用）
```

`bot`、`tools`、`memory`、`llm`、`agent` 都不能被 `jobs` 导入（`jobs.wiring` 除外，它只导入 `config`）。

### `shared/result.py`、`shared/errors.py`

```python
@dataclass(frozen=True)
class Ok(Generic[T]):
    value: T


@dataclass(frozen=True)
class Err:
    code: str
    message: str


type Result[T] = Ok[T] | Err


class InvariantError(Exception): ...
```

错误码全部登记在 `docs/CONVENTIONS.md` 新增的"错误码"表里，格式 `jobs.<原因>`。

### `jobs/model.py`（领域值）

- `RunStatus`（StrEnum）：`ok failed timeout skipped_overlap missed crashed`
- `RunTrigger`（StrEnum）：`schedule manual catchup`
- `RunRecord`（frozen）：`run_id job_id trigger status scheduled_at started_at finished_at exit_code output_tail`；时间都是带时区的 `datetime`。`__post_init__` 守住：`finished_at >= started_at`，`output_tail` 不超过 64KB（`OUTPUT_TAIL_BYTES`）
- `AlertKind`（StrEnum）：`failure repeat_failure recovery success_report stalled overlap digest startup config_invalid`
- `Alert`（frozen）：`kind job_id text idempotency_key`

### `jobs/spec.py`（外部输入边界，pydantic v2）

- `NotifySpec`：`on_failure=True on_recovery=True on_success=False repeat_every=6`（≥1）
- `JobSpec`：`id`（`^[a-z0-9-]+$`）`name type schedule command shell cwd env_file env timeout expect_success_within notify enabled`
  - `command`（argv 列表）和 `shell`（字符串）恰好一个
  - `timeout` 默认 `30m`；时长写法 `30s` `15m` `3h` `1d`，解析成 `timedelta`
  - `schedule`：五段 cron 或 `every: 15m`。校验时就用 `jobs.schedule` 解析一次，非法直接报错
- `JobsFile`：`timezone="Asia/Shanghai" digest_at="09:00" jobs`，id 唯一
- `parse_jobs_file(text: str) -> Result[JobsFile]`：YAML 语法错误返回 `jobs.invalid_yaml`（消息带行号），校验错误返回 `jobs.invalid_spec`（消息带字段路径，例如 `jobs[1].timeout`）

### `jobs/schedule.py`（领域，纯函数）

- `parse_schedule(text) -> Result[Schedule]`：`Schedule` 是 `CronSchedule(expr)` 或 `IntervalSchedule(every: timedelta)`
- `next_fire(schedule, *, after: datetime, timezone: str) -> datetime`：cron 用 APScheduler 3 的 `CronTrigger.from_crontab(expr, timezone=...)` 的 `get_next_fire_time(None, after)`，结果严格大于 `after`；interval 为 `after + every`
- 性质测试：结果严格大于 `after`；对 cron，`next_fire(after=next_fire(x)) > next_fire(x)`；结果带时区

### `jobs/policy.py`（领域，纯函数，重点做性质测试和变异测试）

```python
def decide_run_alerts(run: RunRecord, *, previous: Sequence[RunRecord], job: JobSpec) -> list[Alert]
def decide_stall_alert(job: JobSpec, *, last_success_at: datetime | None, stalled_since_alerted: bool, now: datetime) -> Alert | None
def build_digest(jobs: Sequence[JobSpec], *, runs_24h: Sequence[RunRecord], now: datetime) -> Alert
def build_startup_notice(*, version: str, last_stop_at: datetime | None, missed: Sequence[RunRecord]) -> Alert
```

规则照设计文档第 5 节，加上：
- `previous` 是同一任务按时间倒序的历史，不含本次
- 失败指 `failed timeout crashed`；`skipped_overlap missed` 不算成功也不算失败，不打断连续失败计数
- 连续失败第 1 次发 `failure`；第 `1 + k*repeat_every` 次发 `repeat_failure`，文字带"已连续失败 N 次"
- 上一次计入的结果是失败、这次成功：`on_recovery` 时发 `recovery`，文字带中断时长（从第一次失败的 `started_at` 到这次 `finished_at`）
- 这次成功且 `on_success`：发 `success_report`：任务名、耗时、输出最后 15 行（`SUCCESS_REPORT_LINES`）。和 `recovery` 同时满足时两条都发
- `skipped_overlap`：发 `overlap`，但同一任务一小时内最多一次（依据 `previous` 里最近一次 overlap 的时间）
- 失败提醒文字：任务名、状态、退出码、耗时、输出最后 30 行、run_id
- 幂等键 `job:<run_id>:<kind>`；日报 `digest:<日期>`；启动 `startup:<启动时间>`
- 性质测试至少：任何成功的 run 不会产生 `failure`；N 次连续失败产生的提醒数等于 `1 + (N-1)//repeat_every`；幂等键全局唯一（同一 run 的不同 kind 不重复）

### `jobs/ports.py`

```python
class RunHistory(Protocol):
    def save(self, run: RunRecord) -> None: ...
    def recent(self, job_id: str, *, limit: int) -> list[RunRecord]: ...  # 时间倒序
    def since(self, started_after: datetime) -> list[RunRecord]: ...
    def last_scheduled_at(self, job_id: str) -> datetime | None: ...
    def last_success_at(self, job_id: str) -> datetime | None: ...


class Notifier(Protocol):
    def send(self, alert: Alert) -> Result[None]: ...


class CommandRunner(Protocol):
    def run(
        self, job: JobSpec, *, run_id: str, trigger: RunTrigger, scheduled_at: datetime
    ) -> RunRecord: ...


class JobsSource(Protocol):
    def current(self) -> JobsFile: ...
    def set_enabled(self, job_id: str, *, enabled: bool) -> Result[None]: ...


class Clock(Protocol):
    def now(self) -> datetime: ...
```

每个端口在 `tests/fakes/` 有内存 fake。

### 基础设施

- `jobs/history.py`：`SqliteRunHistory(db_path)`，表 `job_runs`，列同 `RunRecord`；时间存 ISO 字符串。用一个连接加锁，`check_same_thread=False`
- `jobs/notify.py`：`LarkCliNotifier(owner_open_id, run=subprocess.run)`，命令 `lark-cli im +messages-send --as bot --user-id <owner> --text <text> --idempotency-key <key>`，超时 15s；失败返回 `Err("jobs.notify_failed", stderr 前 200 字)`。幂等键超过 lark-cli 长度上限时用 sha1 截断（先查 `lark-cli im +messages-send --help` 确认上限）
- `jobs/runner.py`：`SubprocessCommandRunner(log_dir, clock)`
  - `start_new_session=True`，stdout 和 stderr 合并，逐块写入 `log_dir/<job_id>/<run_id>.log`，内存只留最后 64KB
  - 环境只给 `PATH HOME LANG`，再叠加 `env_file`（`dotenv_values`）和 `env`；不继承 larkBot 自己的环境变量
  - `command` 里以 `~` 开头的参数、`cwd`、`env_file` 做 `expanduser`；`shell` 用 `["/bin/zsh", "-c", shell]`
  - 超时：`killpg SIGTERM`，5 秒后还在就 `SIGKILL`，状态 `timeout`
  - 启动失败（命令不存在等）：状态 `crashed`，`output_tail` 写异常信息
  - 清理超过 30 天的日志文件（每次运行后顺手清这个任务的目录）
- `jobs/store.py`：`YamlJobsStore(path, on_invalid: Callable[[Err], None])`
  - `current()`：按 mtime 热加载；新内容校验失败时继续用上一份有效配置，并对同一个 mtime 只回调一次 `on_invalid`；文件不存在返回空的 `JobsFile`
  - `set_enabled()`：ruamel.yaml round-trip 改 `enabled`，保留注释；写临时文件再 `os.replace`；任务不存在返回 `jobs.unknown_job`
- `jobs/loop.py`：`SchedulerLoop(source, history, runner, service, clock, submit)`
  - `tick(now)`：对每个启用的任务维护 `next_fire`；首次见到任务时，从 `history.last_scheduled_at` 算下一次（没有历史就从 `now` 算）
  - 到点：在运行中 → 记 `skipped_overlap`；`now - due <= MISFIRE_GRACE (10m)` → 提交运行（`due` 早于本次 tick 超过一个 tick 间隔的算 `catchup`）；超出宽限 → 记 `missed`。多次错过只处理最后一次，其余不补
  - 每次 tick 还调用 `service.check_stalls(now)` 和 `service.maybe_send_digest(now)`
  - `run_forever(stop: threading.Event)`：每 `TICK_SECONDS = 15` 秒 tick 一次；`submit` 注入（生产用 `ThreadPoolExecutor(JOBS_MAX_WORKERS).submit`，测试同步执行）
  - 测试全部用假时钟和同步 submit：重叠、错过、补跑、暂停、热加载后新任务、删除任务

### `jobs/service.py`（业务）

`JobsService(source, history, notifier, runner, clock, new_run_id)`：
- `run_job(job_id, *, trigger, scheduled_at) -> RunRecord`：跑、存、按 policy 发提醒
- `record_skip(job, *, status, scheduled_at)`
- `check_stalls(now)`：停摆提醒；"已提醒"状态放内存，成功后清掉
- `maybe_send_digest(now)`：到 `digest_at` 且今天没发过就发（今天发没发过靠幂等键，内存里也记一份）
- `startup_notice(version)`
- 斜杠命令的文字输出：`list_text() job_text(job_id) logs_text(job_id, *, nth) pause(job_id) resume(job_id) run_now(job_id) digest_now()`，任务不存在时返回 `jobs.unknown_job` 的中文提示
- `/run` 走 `submit` 异步执行，先回复"已开始，run_id=…"，跑完结果按提醒规则发；手动运行无论成败都发一条结果（视同 `on_success` 和 `on_failure` 都开）

### 接入 bot

- `bot/commands.py`：`handle(content, chat_id, request_id, *, sender_id="")` 新增 jobs 命令分支，交给 `bot/jobs_commands.py` 里一个小函数，避免让冻结文件变复杂。jobs 命令拿不到 service（调度器没启动）时回复"定时任务未启用"
- `bot/router.py`：`handle_message` 开头 `sender_id != config.OWNER_OPEN_ID` 时直接返回，并 `logger` 记一条 `bot.sender_rejected`
- `bot/__init__.py` `main()`：`config.validate()` 后组装 `jobs.wiring.start(...)`，启动调度线程，发启动通知；`finally` 里停调度器。`test_registration_order` 必须仍然通过（jobs 不注册工具）
- 冻结文件（`bot/router.py`、`bot/commands.py`、`bot/__init__.py`、`config.py`）：改之前先补对应特征测试，再按 CONVENTIONS 清冻结项；清不掉的只做最小改动，并在 PR 描述里说明

### 第 8 步：人设职责边界

在 `personas/base.py` 的 `BASE_RULES` 末尾加（运行时系统提示词由 `personas.build_system_prompt` 用 `BASE_RULES` 拼出，`config._BASE_PROMPT` 不动）：

> 你不能自己安排定时执行或定时汇报，也不能在对话结束后主动发消息。定时任务和定时汇报只由 data/jobs.yaml 定义，用户用 /jobs 查看、/pause /resume 暂停恢复。用户要求定时做某事时，告诉他把任务写进 jobs.yaml（给出可直接粘贴的 YAML 片段），不要说"已记下"或答应以后主动汇报。

## 测试和门禁

- 测试目录：`tests/unit/jobs/`、`tests/unit/shared/`、`tests/fakes/`；`tests/integration/jobs/` 放真实 SQLite、真实子进程（`sleep`、`echo`、`false`）、真实 YAML 文件的测试，用 `tmp_path`
- 顺序：每个模块先写失败的测试并确认失败，再实现。由内到外：shared → model → schedule → spec → policy → fakes → service → store → history → runner → notify → loop → bot 接入
- 覆盖率：新包 `jobs/`、`shared/` 按 coding-standards testing.md 的阈值；全项目 `fail_under` 合并后按实际值上调
- 变异测试：mutmut 只跑 `jobs/policy.py jobs/schedule.py jobs/spec.py jobs/service.py`，阈值按 testing.md；加 `make mutate`，`make verify` 包含它
- `make check` 全绿；不新增任何冻结项；新文件不加 `noqa` / `type: ignore`，除非附理由写进 CONVENTIONS 例外表
- CONVENTIONS.md 更新：架构一节写 jobs 分层；"领域不变量"表填上 RunRecord 和 policy 的不变量；新增"错误码"表；`make mutate` 写进命令表
