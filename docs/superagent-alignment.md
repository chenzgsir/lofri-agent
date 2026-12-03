# Lofri × DSH Superagent 对齐设计

> 目标：按 **B 路线**，把 Lofri 从 "project → thread/task" 的 coding agent runtime，
> 升级为 DSH Superagent 式的 **ticket-centric、proactive、human-attention-oriented** 系统。
>
> 参考规范：<https://github.com/deepseek-ai/dsh-superagent-prototype>
> 注意：该仓库是 **research prototype / reference only**，不是官方产品规范；本设计是
> "按该原型的设计思想对齐"，不是逐行复刻。

## 1. 结论先行

### 复用什么

Lofri 已有的 **Executor 内核**保留，不重写：

- 持久执行（thread/events/steps/leases/checkpoints）
- 子进程 worker + LLM RPC
- 工具、审批、沙箱、MCP
- worktree / 仓库执行环境
- 审计、备份、离线交付

### 新增什么

新增 **Superagent 编排层**：

```text
Source(webhook / poll)
  → Trigger → SAThread → Candidate
  → Main Session（长驻 + 历史回放，read/note/reply/route）
  → Eval gate + RouteDecision → Ticket + Mandate
  → Effect(launch/delivery/relay) → Assignment → Executor Session（现有 Thread）
  → Report → Attention / Channel Outbound
  → PR merged|closed（或无 PR 的 ready）→ Ticket ended
```

关键变化：

- **Ticket** 才是"授权工作的单位"，不是现有 Thread。
- 现有 Lofri Thread 降级为 **Executor Session**，一个 Assignment 对应一个 thread。
- 新增 **Source / Trigger / Eval / Policy / Mandate / Assignment / Subscription / Channel**。
- Router 层新增 **Candidate / RouteDecision / Effect / Input**；PR 生命周期新增 **PullRequest**。
- **Main Session 已持久化**（`sa_main_sessions` / `sa_main_messages`），长驻并回放历史，不是一次性调用。
- UI 从"任务列表"改为 **"需要人的事 + Ticket 历史 + 系统健康"** 的 panel。

## 2. 领域模型映射

### 2.1 DSH 概念 → Lofri 落地

| DSH 概念 | Lofri 落地 | 说明 |
| --- | --- | --- |
| Source | `superagent/poller.py` + `sa_sources` 表 | GitHub 先行（webhook + 轮询）；Feishu 后置；持有 read position 与 bot identity |
| Trigger | `sa_triggers` 表 | 不可变事件；按 Source 的外部 id 幂等 |
| Thread | `sa_threads` + `sa_thread_triggers` | Trigger 的时间序列；不是现有 `threads` |
| Candidate | `sa_candidates` | 待路由事件；priority + aging + 过期 |
| Main Session | `sa_main_sessions` + `sa_main_messages` | 长驻 orchestrator；只 read/note/reply/route，不做技术决策 |
| RouteDecision | `sa_route_decisions` | Main Session 的路由结论，仍须过 Eval gate |
| Effect | `sa_effects` | launch / delivery / relay；stored-work-first，退避重试 |
| Input | `sa_inputs` | 送达 Ticket 的人工消息、policy 变更、Attention 答案 |
| Eval | `sa_evals` + `sa_decisions` | gate（确定性）+ assessment（LLM） |
| Mandate | `sa_mandates` | Policy 版本、scope、strength、规则、sender；不可变 |
| **Ticket** | `sa_tickets` | 授权工作单位；open → ended；可被人工消息 resume |
| Assignment | `sa_assignments` | Ticket → Executor Session；pending/running/ended |
| Executor Session | **现有 `threads`** | `sa_assignments.executor_thread_id` 关联 |
| Subscription | `sa_subscriptions` | Ticket ↔ sa_thread；后续消息 fan-out |
| PullRequest | `sa_pull_requests` | opened/closed/reopened/merged；决定 Ticket 何时 ended |
| Channel | `sa_channels` + outbound work | GitHub comment / review reply；默认 dry-run；Feishu 后置 |
| Report | `sa_reports` | progress / waiting / ready / blocked / failed / dropped |
| Attention | `sa_attentions` | 需要人的结构化问题；`answer` 持久化并回传 Executor |
| Policy | `sa_policies` + `sa_source_policies` | allowlist、admission、规则、accept mode |
| Watchdog | `superagent/watchdog.py` + `semantic_watchdog.py` | 确定性扫描 + 独立模型会话；只执行白名单基础设施修复，语义漂移升级人工 |

### 2.2 与现有 Lofri 模型的关系

```text
现有: Project 1──N Thread (task)
目标: Project 1──N Source / Executor Environment
      Source 1──N Trigger 1──N SAThread 1──N Ticket
      Ticket 1──N Assignment 1──1 Executor Thread (现有)
```

- **Project 仍保留**，但含义变为 workspace / execution environment。
- 现有 Thread 不再直接由用户创建；由 Assignment 创建。
- 现有 Thread 的 `title/goal` 由 Ticket 的 title/scope 派生。
- 现有 webhook `review` 流程保留，作为 Executor 的一种任务模板。

## 3. 不变量（硬约束）

1. 只有 Eval 能创建 Ticket；人工不能直接创建 Ticket。
2. 每个 Ticket 必须有 Mandate；Mandate 不可变，记录 Policy 版本。
3. 一个 Ticket 可以有多个 Assignment，但同一时刻最多一个 running。
4. Assignment 的 Executor Session 是现有 Lofri Thread。
5. Ticket ended 后，人工在订阅 Thread 上留言可 resume；不需要新 Ticket。
6. Bot / CI 消息不能 resume ended Ticket，也不能产生 explicit request。
7. Policy 变化不能立即撤销 live Mandate；重新评估发生在 resume 前。
8. Report 只描述 Assignment 状态，Ticket 状态独立。
9. 所有外部副作用必须有 Channel 记录，且可审计。
10. 不允许 Story/Concept 膨胀：一个业务需求要么是现有概念的字段，要么是 prompt 文本。
11. **Router 的 accept 不是授权**：Main Session 决定接单后仍须重算 gate/strength；配置了 LLM 也不能绕过 allowlist。
12. **`ready` 不结束 Ticket**：只有 PR merged/closed，或该 Ticket 无 PR，才 ended。
13. **Watchdog 修复受限**：独立持久会话判断进展与目标漂移；仅可重试有上限的幂等 Effect、恢复过期租约、为已有执行项目的已授权 Ticket 建 Assignment。禁止自动批准工具、修改预算/Policy/提示词或重放未知副作用；漂移只创建 Attention。
14. **人类请求专用额外 slot**：只有 origin Eval strength = explicit 的 Ticket 可用，主动工作不得占用。
15. **stored-work-first**：Effect / Outbound 先落库再执行，退避重试，同 Ticket 保序。

## 4. 状态机

### Ticket

```text
open ──ready + 无开放 PR──> ended/completed
open ──ready + 开放 PR──> person/review（等人合并/关闭，Ticket 不结束）
open ──PR merged──> ended/pr_merged
open ──PR closed──> ended/pr_closed
open ──dropped──> ended/dropped
open ──stop by person──> ended/stopped
ended ──human message on subscribed thread + revalidation──> open
ended ──PR reopened──> open/person/review
```

`ready` 只是把活交回给人（DSH 003），**不等于 Ticket 结束**；结束条件是 PR merged/closed，
或该 Ticket 根本没有 PR。Bot/CI 消息不能 resume ended Ticket。

Ticket stage（用于面板）按 DSH 003：

- `person/delivery` Input 投递失败
- `person/answer` 有未回答的 Attention
- `person/review` 最新 Report = ready 且 PR 仍开放
- `person/blocked` / `person/failed`
- `working/queued` 无 Assignment 或 pending
- `idle` 最新 Report = waiting，或 Assignment ended
- `working` 其他
- `ended` Ticket 已结束

### Assignment

```text
pending ──launch──> running ──report/end──> ended
pending ──cancel──> ended
running ──fail──> ended
pending/running ──retry──> new Assignment
```

### Report

`progress | waiting | ready | blocked | failed | dropped`

`progress` 保持 Assignment running；其余都结束当前 Assignment。
`blocked` 带 question 时创建 Attention，stage 转 `person/answer`。

### Effect / Outbound

```text
pending ──执行成功──> done
pending ──执行失败──> pending（退避重试：effect 2s→翻倍→60s；channel 5s→300s）
连续 3 次失败 ──> system.problem（进 Watchdog 报告）
```

同一 Ticket 的 Effect 按序执行；stored-work-first，崩溃后可重放。

## 5. 数据模型

当前 schema **v14**（`lofri/store/migrations/`）。

`0004_superagent_core.sql`：

- `sa_sources`：kind, name, config_json, read_position, enabled
- `sa_triggers`：source_id, external_id, kind, actor, payload_json, dedupe_key, created_at
- `sa_threads`：source_id, external_key, title, state
- `sa_thread_triggers`：thread_id, trigger_id, position
- `sa_policies`：version, mode(off/observe/auto), rules_json, admission_json
- `sa_source_policies`：source_id, version, allowed_json, bot_list_json
- `sa_evals`：thread_id, policy_version, state, decision, reason, matched_rules_json
- `sa_decisions`：trigger_id, eval_id, decision, strength, reason
- `sa_mandates`：policy_version, scope_json, strength, rules_json, sender_json
- `sa_tickets`：title, state, stage, outcome, mandate_id, source_id, origin_eval_id, created_at, ended_at
- `sa_subscriptions`：ticket_id, sa_thread_id
- `sa_assignments`：ticket_id, executor_thread_id, state, started_at, ended_at
- `sa_reports`：assignment_id, kind, summary, payload_json
- `sa_attentions`：ticket_id, question, status, answered_by
- `sa_channels`：kind, config_json
- `sa_outbound_messages`：ticket_id, channel, payload, status, attempts
- `sa_events`：只追加的领域事件日志

`0005_router_core.sql`（Router / Main Session）：

- `sa_main_sessions`、`sa_main_messages`：长驻 Main Session 与持久化对话
- `sa_candidates`：待路由事件队列
- `sa_route_decisions`：路由结论
- `sa_effects`：launch / delivery / relay 的 stored work（attempts、due_at、state）
- `sa_inputs`：送达 Ticket 的人工消息 / policy 变更 / Attention 答案

后续增量：

- `0006`：`sa_candidates.priority`（高优先级先路由）
- `0007` / `0008`：Executor Thread 的 workspace / 依赖环境
- `0009`：`sa_attentions.answer`（答案持久化，回传 Executor）
- `0010`：`sa_pull_requests`（repo, number, ticket_id, state, merged, html_url）
- `0011`：Executor Thread `max_steps`
- `0012` / `0013`：GoalPlanner 状态与 Thread 持续迭代
- `0014`：`async_tool_jobs` 持久化异步工具作业

所有表只通过 `store/` repository 访问。

## 6. API（已实现）

Intake：

```http
POST /api/v1/webhooks/github                      # Source intake adapter（HMAC 签名）
POST /api/v1/superagent/sources/{id}/poll         # 手动轮询一个 Source
GET  /api/v1/superagent/sources
POST /api/v1/superagent/sources
```

Router / Main Session：

```http
GET  /api/v1/superagent/router
POST /api/v1/superagent/router/run                # 跑一轮 Main Session
POST /api/v1/superagent/router/route              # 对单个 candidate 路由
GET  /api/v1/superagent/candidates
POST /api/v1/superagent/candidates
POST /api/v1/superagent/candidates/{id}/deliver   # 人工投递 follow-up
GET  /api/v1/superagent/route-decisions
GET  /api/v1/superagent/stream                    # SSE
```

Ticket / Execution：

```http
GET  /api/v1/superagent/tickets
GET  /api/v1/superagent/tickets/{id}
POST /api/v1/superagent/tickets/{id}/stop
POST /api/v1/superagent/tickets/{id}/retry
POST /api/v1/superagent/assignments/{id}/run
POST /api/v1/superagent/assignments/{id}/restart
POST /api/v1/superagent/assignments/{id}/reports
GET  /api/v1/superagent/attentions
POST /api/v1/superagent/attentions/{id}/answer
POST /api/v1/superagent/recover
```

Policy / 观测：

```http
GET  /api/v1/superagent/policy
PUT  /api/v1/superagent/policy
GET  /api/v1/superagent/threads
GET  /api/v1/superagent/threads/{id}
GET  /api/v1/superagent/evals
GET  /api/v1/superagent/watchdog                  # 扫描 + 语义巡检
POST /api/v1/superagent/watchdog/run              # 强制语义巡检
GET  /api/v1/superagent/watchdog/session          # 独立会话历史
POST /api/v1/superagent/watchdog/ask              # 自然语言询问原因
GET  /api/v1/superagent/attention-metrics         # 注意力指标
POST /api/v1/superagent/passes                    # 手动触发后台 pass
```

长驻 pass 间隔：effect 1s、Router 5s、recovery 15s、watchdog 60s、source poll 60s
（仅 `config.poll` 为真的 Source）。

兼容策略：

- 现有 `/api/v1/threads` 保留，作为 Executor Session 调试接口。
- 新 Panel 只读 Superagent 领域 API。
- 现有 `/webhooks/github` 是 **Source 的 intake adapter**，先落 Trigger 再进 Candidate/Eval；
  轮询入口复用同一 `handle_github_event`，gate/dedup/fan-out 行为一致。

## 7. Panel（UI）信息架构

按 DSH 005 的三问：

1. 现在有事情需要我吗？
2. 系统健康、在做正确的事吗？
3. 某件工作的历史是什么？

Tabs：

- **Overview**：待处理 Ticket、Attention、系统问题、24h 活动
- **Source**：GitHub/Feishu 状态、read position、错误
- **Trigger**：Thread 列表 + Trigger 时间线 + Decision
- **Eval**：Decision、reason、matched rules
- **Execution**：Ticket 列表 / stage / Assignment / Executor Session 链接
- **Settings**：Policy、accept mode、allowlist、rules、executor、prompts

设计原则：

- 健康状态不占空间；只显示需要人的事。
- Ticket stage 用"在等谁、等什么"的业务语言，不显示内部 status code。
- 一个概念只放一个 tab；Overview 只汇总 + 链接。
- 破坏性操作二次确认。

## 8. 分阶段实施

当前状态（2026-11-26，schema v14 / 453 tests）：

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| P0 设计对齐 | 完成 | 本文档 + ADR |
| P1 领域核心 | 完成 | 状态机 / 事件 / 审计 / 故障注入测试 |
| P2 GitHub Source | 完成 | webhook + 轮询双入口，共用同一 intake |
| P3 Eval/Policy | 完成 | gate + assessment、off/observe/auto、Mandate revalidation |
| P4 Execution 深度 | 完成 | retry/recovery、slot、Report、Attention、steer、独立语义 Watchdog |
| P5 Panel | 完成 | Overview/Source/Trigger/Eval/Execution/Router/Settings |
| P6 后置 | 部分 | 注意力指标已做；Feishu / 多 Executor 调度 / 自动合并未做 |

评估后补齐的对齐缺口（P0–P4 修订）：

1. Router accept 路径必须重算 gate/strength，配置了 LLM 也不能绕过 allowlist。
2. 订阅 fan-out：后续人工消息作为 Input 真正送达 Worker；Attention 答案回传 Executor。
3. Effect/Outbound stored-work-first + 退避重试 + 同 Ticket 顺序；Eval 超时→unavailable；candidate 过期。
4. PR 生命周期决定 Ticket 结束（`ready` 不结束）；独立语义 Watchdog + 白名单修复；Source 轮询 + read_position。
5. Main Session 长驻 + 历史回放（条数与字符预算）；人类请求专用额外 slot；注意力指标。

### 高级能力实施边界（2026-11-26）

依据官方文章与 `deepseek-ai/dsh-superagent-prototype@8c32a9d` 核对，文章设计不等于公开仓库已实现：

- **异步工具**：文章定义 start/stop 与完成事件；仓库依赖外部 DSH Jobs 的 list/wait/kill。Lofri 已增加父进程持久化作业与 `async_exec(start/status/wait/stop)`，status 作为本项目的查询扩展，不宣称仓库已有同名协议。启动沿用 shell 审批与沙箱策略；完成、超时和停止写高级事件，租约丢失或进程中断置 `unknown` 且不自动重放。
- **Inline/Spill 与链式召回**：仓库 `resources.ts` 已实现摘要、`read` 指针、分页和会话权限隔离；Lofri 将同一语义扩展到工具结果，并保留关联 ID 供有界多跳召回。
- **投机执行**：仓库未实现推测结果回滚或副作用隔离；Lofri 仅允许策略门控的只读预研，不推测性写入、发送或审批。
- **计算/环境分离**：文章主张无状态 Loop 与本地重状态 daemon；仓库仍是单机 Runtime + SQLite。Lofri 先分离执行与环境接口，不把本地沙箱包装成远端弹性计算。
- **Channel**：仓库 `SourceKind.channel` 定义 allowed/send/link，Outbox 负责幂等与重试；Lofri 复用现有 Effect/Outbound 管线，不新增平行发送内核。

### P0（本次）设计对齐

- 本文档
- ADR：为什么复用现有 Thread 作为 Executor Session
- 数据模型/状态机评审

**验收**：你能指出哪些概念要保留/删除/改名。

### P1 领域核心（后端，无 UI）

- `0004_superagent_core.sql`
- domain services：SourceService / TriggerService / EvalService / TicketService / AssignmentService
- 状态机 + 事件 + 审计
- 单元/状态迁移测试

**验收**：手工构造 Trigger → Eval → Ticket → Assignment → 现有 Thread 跑完 → Report → Ticket ended；人工消息可 resume。

### P2 GitHub Source 垂直切片

- GitHub Issue/PR comment → Trigger → Thread
- 显式 allowlist 请求 → Eval → Ticket
- Assignment 创建 worktree + Executor Thread
- 完成后通过 Channel 回 PR/Issue
- 端到端测试

**验收**：真实 GitHub Issue 触发一条完整链路。

### P3 Eval/Policy

- gate（allowlist/admission/bot）
- assessment（LLM rules）
- accept mode：off/observe/auto
- Mandate + revalidation on resume
- Policy 版本与变更通知

**验收**：observe 模式只记录不执行；auto 模式可主动接单；resume 重新校验。

### P4 Execution 深度

- Assignment/retry/restart/recovery
- 后台任务、slot、并发
- Report 状态机、Attention
- 取消/暂停/恢复

**验收**：崩溃、重启、重试、人工接管都可恢复。

### P5 Panel

- Overview/Source/Trigger/Eval/Execution/Settings
- 替换现有任务列表为主入口
- Executor Session 详情保留

**验收**：打开 panel 能回答三问；不需要新建"任务"。

### P6 后置

- Feishu Source
- 多 Executor / 并发调度
- 自动合并策略
- 指标、成本、评测

## 9. 非目标（先不做）

- 不重写现有 worker/工具/沙箱/审批内核。
- 不在 P1 做主动 Eval（先显式请求）。
- 不在 P1 做 Feishu。
- 不在 P1 改 UI。
- 不追求与 DSH 原型逐行一致；以领域语义一致为准。

## 10. 风险与决策点

1. **现有 Thread 是否直接当 Executor Session？**
   建议是。新增 `assignments.executor_thread_id`；不复制执行内核。
2. **一个 SA Thread 是否允许多个 Ticket？**
   DSH 允许；P1 先允许，但 UI 默认折叠历史 Ticket。
3. **Eval 的 LLM 用哪个 Session？**
   建议新增独立 `orchestrator` LLM 调用，不占用 Executor thread；后续再决定是否持久化 Main Session。
4. **现有 Project 如何处理？**
   保留为 workspace/execution environment；Source 可绑定 project。
5. **现有任务 UI 是否保留？**
   P5 前保留为调试入口；P5 后降级为 "Executor Sessions" 详情页。

## 11. 下一步

P1–P5 已落地，验收方式见 `docs/superagent-acceptance.md`。剩余工作按优先级：

1. **CI check 状态建模**：PR 的 checks 失败应转 `person/blocked`，目前只看 merged/closed。
2. **Feishu Source / Channel**：复用同一 intake + Effect 管线，不新增领域概念。
3. **多 Executor 并发调度**：当前是 project 级 slot + 人类专用额外 slot；跨 project 调度未做。
4. **自动合并策略**：需要显式 Policy 授权，默认仍由人合并。
5. **成本 / 评测指标**：注意力指标已有，token 成本与路由质量评测未做。

新增领域概念前先回到 §3 不变量与 §10 决策点；不允许 Story/Concept 膨胀。
