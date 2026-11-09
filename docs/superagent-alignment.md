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
Source ──Trigger──> Thread ──Eval──> Ticket + Mandate
                                      │
                                      ▼
                                 Assignment
                                      │
                                      ▼
                         Executor Session (现有 Thread)
                                      │
                                      ▼
                                   Report
                                      │
                                      ▼
                                   Channel
```

关键变化：

- **Ticket** 才是"授权工作的单位"，不是现有 Thread。
- 现有 Lofri Thread 降级为 **Executor Session**，一个 Assignment 对应一个 thread。
- 新增 **Source / Trigger / Eval / Policy / Mandate / Assignment / Subscription / Channel**。
- UI 从"任务列表"改为 **"需要人的事 + Ticket 历史 + 系统健康"** 的 panel。

## 2. 领域模型映射

### 2.1 DSH 概念 → Lofri 落地

| DSH 概念 | Lofri 落地 | 说明 |
| --- | --- | --- |
| Source | `superagent/sources/` + `sources` 表 | GitHub 先行；Feishu 后置；持有 read position 与 bot identity |
| Trigger | `triggers` 表 | 不可变事件；按 Source 的外部 id 幂等 |
| Thread | `sa_threads` + `thread_triggers` | Trigger 的时间序列；不是现有 `threads` |
| Eval | `evals` + `decisions` | gate（确定性）+ assessment（LLM） |
| Mandate | `mandates` | Policy 版本、scope、strength、规则、sender |
| **Ticket** | `tickets` | 授权工作单位；open → ended；可被人工消息 resume |
| Assignment | `assignments` | Ticket → Executor Session；pending/running/ended |
| Executor Session | **现有 `threads`** | 新增 `assignments.executor_thread_id` 关联 |
| Subscription | `subscriptions` | Ticket ↔ sa_thread；后续消息 fan-out |
| Channel | `channels` + outbound work | GitHub comment / review reply；Feishu 后置 |
| Report | `reports` | progress / waiting / ready / blocked / failed / dropped |
| Attention | `attentions` | 需要人的结构化问题 |
| Policy | `policies` + `policy_versions` | allowlist、admission、规则、accept mode |
| Main Session | 新的 orchestrator service/thread | 只路由，不实现技术决策 |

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

## 4. 状态机

### Ticket

```text
open ──ready(no PR)──> ended/completed
open ──dropped──> ended/dropped
open ──stop by person──> ended/stopped
ended ──human message on subscribed thread + revalidation──> open
```

Ticket stage（用于面板）按 DSH 003：

- `person/delivery` Input 投递失败
- `person/answer` 有 Attention
- `person/review` 最新 Report = ready
- `person/blocked` / `person/failed`
- `working/queued` 无 Assignment 或 pending
- `idle` 最新 Report = waiting，或 Assignment ended
- `working` 其他

### Assignment

```text
pending ──launch──> running ──report/end──> ended
pending/running ──retry──> new Assignment
```

### Report

`progress | waiting | ready | blocked | failed | dropped`

## 5. 数据模型（最小集）

迁移 `0004_superagent_core.sql`：

- `sources`：kind, name, config_json, read_position, enabled
- `triggers`：source_id, external_id, kind, actor, payload_json, dedupe_key, created_at
- `sa_threads`：source_id, external_key, title, state
- `thread_triggers`：thread_id, trigger_id, position
- `policies`：version, mode(off/observe/auto), rules_json, admission_json
- `source_policies`：source_id, version, allowed_json, bot_list_json
- `evals`：thread_id, policy_version, state, decision, reason, matched_rules_json
- `decisions`：trigger_id, eval_id, decision, strength, reason
- `mandates`：policy_version, scope_json, strength, rules_json, sender_json
- `tickets`：title, state, stage, outcome, mandate_id, source_id, created_at, ended_at
- `ticket_threads` / `subscriptions`：ticket_id, sa_thread_id
- `assignments`：ticket_id, executor_thread_id, state, started_at, ended_at
- `reports`：assignment_id, kind, summary, payload_json
- `attentions`：ticket_id, question, status, answered_by
- `channels`：kind, config_json
- `outbound_messages`：ticket_id, channel, payload, status, attempts

所有表只通过 `store/` repository 访问。

## 6. API 草案

```http
POST /api/v1/superagent/sources
POST /api/v1/superagent/sources/{id}/poll
POST /api/v1/superagent/triggers
POST /api/v1/superagent/evals
GET  /api/v1/superagent/tickets
GET  /api/v1/superagent/tickets/{id}
POST /api/v1/superagent/tickets/{id}/stop
POST /api/v1/superagent/tickets/{id}/retry
POST /api/v1/superagent/tickets/{id}/messages
POST /api/v1/superagent/tickets/{id}/reports
```

兼容策略：

- 现有 `/api/v1/threads` 保留，作为 Executor Session 调试接口。
- 新 Panel 只读 Superagent 领域 API。
- 现有 `/webhooks/github` 改为 **Source 的 intake adapter**，先落 Trigger 再进 Eval。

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

P1 的第一刀：

1. 新增 `0004_superagent_core.sql`
2. 新增 `lofri/superagent/` 包（domain + repositories + services）
3. 先写状态机测试（Ticket/Assignment/Report）
4. 再接一个手工 Trigger → Ticket → 现有 Thread 的最小 happy path

完成 P1 后再评估是否进入 GitHub Source。
