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
| 架构规则 | import-linter（`jobs/` 落地时加分层契约） |
| 对外 API | 无 |

## 命令

| 命令 | 作用 |
|---|---|
| `make fmt` | 格式化并整理导入 |
| `make lint` | lint |
| `make lint-hints` | 函数语句数、参数总数提示，不让检查失败 |
| `make typecheck` | 类型检查 |
| `make test` | 测试和覆盖率 |
| `make check` | 格式、lint、类型、测试；Stop hook 跑这个 |
| `make check-fast FILE=<path>` | 刚编辑的文件的格式、lint、类型；编辑后由 hook 调用 |
| `make verify` | CI 跑这个；`jobs/` 落地后加变异测试 |
| `make test-dry` / `make test-agent` / `make test-llm` | 手动冒烟脚本（`scripts/`），要真实的 `.env`，不进 CI |

## 架构

现有代码是平铺的模块，按功能分包：

```text
bot/            飞书事件入口：consumer、router、commands、transport
agent/          agent 循环：loop、gate、planner、executor、history、progress
tools.py        飞书工具注册表（第 2 个 PR 拆成 tools/ 包）
memory.py       SQLite 记忆（第 2 个 PR 拆成 memory/ 包）
personas/  persona_tools/  workflows/   角色、角色专用工具、工作流模板
llm.py  config.py  hooks.py  logger.py  web_tools.py  embedding.py  plan_tool.py
scripts/        运维和手动冒烟脚本
tests/unit/     单元测试，目录镜像源码
```

新代码（从 `jobs/` 开始）按分层写：

- 领域：纯函数和值对象（`jobs/spec.py`、`jobs/schedule.py`、`jobs/policy.py`），不导入 lark-cli、SQLite、LLM SDK
- 业务：`jobs/service.py`，依赖仓储和网关接口
- 基础设施：SQLite 仓储、lark-cli 网关，实现业务层的接口；测试用内存 fake
- 配置在启动时由 `config.validate()` 校验
- 预期内的失败返回 `Result`，错误码格式 `模块.原因`；违反不变量抛 `InvariantError`。两者在 `shared/` 里，随第一个用到它们的 PR 落地
- 时间、ID、随机数通过注入获得

## 日志

目标格式（可靠性 PR 的 R8 落地）：JSON lines，自动带 `requestId`、`jobId`、`runId`；事件名 `模块.事件`，全项目唯一，登记在这里。

| 事件 | 什么时候打 |
|---|---|
| | |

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
| 集成测试 | `tests/integration/`（需要时再建） |
| 真实飞书冒烟 | 手动清单 `docs/dev/smoke-*.md` |
| 变异分数 | `jobs/` 的领域层和业务层按 coding-standards 的 testing.md 阈值执行 |
| 覆盖率 | 全项目只升不降：`fail_under` 设为当前值，每个 PR 合入后按实际值上调；新包按 coding-standards 的 testing.md 阈值执行 |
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
| | | |

## 已知失败模式

| 日期 | 犯了什么错 | 拦截方式（规则名或测试名） |
|---|---|---|
| 2026-12-11 | ruff 的 import 排序改变了副作用导入的顺序，发给 LLM 的工具列表和工作流匹配顺序跟着变了 | `tests/unit/test_registration_order.py`（对照 golden 文件）；相关 import 用 `# isort: off/on` 固定 |

## 例外记录

| 日期 | 规则 | 例外内容 | 理由 | 同意人 |
|---|---|---|---|---|
| 2026-12-11 | RUF001/002/003 | `allowed-confusables` 放行中文全角标点（，：（）？；！）和 × | 中文提示词和回复里这些是正确的标点，不是混淆字符 | 项目所有者（PR 1） |
| 2026-12-11 | 覆盖率阈值 | 全项目暂用当前覆盖率（29%）作下限，只升不降 | 接手的老代码覆盖率低，一次补到默认阈值不现实；新包不受此例外 | 项目所有者（PR 1） |
| 2026-12-11 | 全部 lint 和类型规则 | 老代码按文件冻结，见"老代码的冻结清单" | coding-standards 的 lint.md"接手没有门禁的老项目"流程 | 项目所有者（PR 1） |
