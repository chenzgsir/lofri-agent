# Lofri 自我升级能力评估（2026-11-09）

## 任务与结果

| # | 任务 | 结果 | 步数 | Tokens | 产出 |
| --- | --- | --- | --- | --- | --- |
| A | 开放式产品优化：Assignment goal 带上 Ticket 描述 | FAILED | 15 | 55,688 | 无代码改动 |
| B | Superagent 产品链：本地 webhook 创建 docs Ticket 并由 Executor 执行 | FAILED | 10 | 22,139 | 创建了 Ticket/Assignment/worktree，Executor 未写文件 |
| C | 精确补丁：同样的 goal 修复，由 Lofri 执行一次 fs_edit | COMPLETED | 4 | 5,135 | 7 行代码，15 tests + ruff 通过 |

线程：

- A: `th_01M6ZEDY9VAPAZXJ6ZR2087T65`
- B Executor: `th_01M6ZEG3SHW010GERY137TKSWC`
- C: `th_01M6ZERY1X77R7CGM4HNPEGKDJ`

## B 产品链验证

通过本地 HMAC 签名 `issues` webhook 创建：

- Source: `src_01M6ZEG3KRR8XTS4NZ31YQ2CCY`
- Ticket: `tkt_01M6ZEG3PADS8E9FSP5M0W34EV`
- Worktree: `.ui-home/sa-dogfood/tkt_01M6ZEG3PADS8E9FSP5M0W34EV`
- Assignment: `asg_01M6ZEG3SHMJ5Y345EZJRRAPWR`
- Executor Thread: `th_01M6ZEG3SHW010GERY137TKSWC`

确认可用：

- Source → Trigger → Eval → Ticket → Assignment → worktree/Executor Thread 全链路创建成功。
- 但 Executor 10 步后 FAILED，未创建目标 docs 文件。
- 已通过 `/assignments/{id}/reports` 上报 `failed`，Ticket 当前 `person/failed`，可 retry。

观察到的异常：

- 该 webhook HTTP 请求 60s 未返回，Ticket/Assignment 已落库；请求被转为后台后取消。根因未确认，可能是 worktree/Thread 创建后的响应路径或客户端 keepalive；需要单独排查。

## 结论

### 能做

- 精确、单文件、明确 old/new 的补丁：4 步完成，测试通过。
- 创建 Ticket/Assignment/worktree；Executor 运行链路本身可用。
- 有审批、工具、测试、状态机保护。

### 不能稳定做

- 开放式“帮我优化产品”任务：会长时间探索，不落地代码。
- 需要跨文件理解 + 测试的完整修复：容易超步数。
- 产品链中的 Executor 当前缺少足够的任务上下文与失败恢复闭环。

## 关键产品缺陷（已确认）

1. **Assignment goal 不包含 Ticket 描述**：旧 `assign_ticket` 只传 title；C 任务已用精确补丁修复（7 行，未合并主分支）。
2. **Executor 没有自动 Report 桥接**：worker 完成后不会自动写 `ready/failed`，需要 API/人工上报。
3. **max_steps 偏小**：开放式任务 10–15 步不够；精确任务 4 步足够。
4. **webhook 响应路径异常**：请求挂起 60s，虽然数据已落库。

## 建议

1. 合并 C 的 goal 补丁，并补一个测试断言 Executor goal 包含 Issue body。
2. 给 Superagent Executor 增加“任务提示词模板”：title + body + acceptance criteria；限制探索工具。
3. 增大 Manager/Executor 步数预算，或增加“写前检查”门槛。
4. 增加 worker → Report 自动桥接（completed/failed → ready/failed）。
5. 排查 webhook 请求挂起。
6. 在能力达标前，自我升级保持“精确补丁 + 人工合并”，不要完全无人值守。

## 当前判定

**L2.5 / 半自主**：能可靠执行小范围精确修改与产品链创建，但不能独立完成开放式产品优化。

---

## 逐条解决（2026-11-09 收尾）

### 1. Goal 包含 Ticket 描述

- 已合并 `0ed49d4 fix(superagent): include ticket body in executor goal`。
- 新增测试 `test_assignment_goal_includes_trigger_body_and_acceptance`。
- 进一步改成结构化模板：

```text
Work on Superagent ticket ...
Requirement:
<body>
Acceptance criteria:
<acceptance or default>
```

### 2. 步数预算与任务提示词

- 新增 `POST /superagent/assignments/{id}/run`，默认 `max_steps=32`。
- Panel Execution 详情新增“运行”按钮。
- 任务提示词现在包含标题、描述、验收标准；不再只传标题。

### 3. Worker 完成/失败自动 Report

- `RunManager._execute` 增加 `_report_superagent`：
  - Executor Thread COMPLETED → Superagent `ready`
  - FAILED/CANCELLED → Superagent `failed`
- 新增测试 `test_superagent_executor_run_reports_ready`。
- 实测：Ticket 自动变为 `ended/completed`，有 1 条 `ready` Report。

### 4. Webhook 挂起排查

- 用 `curl.exe` 重放同格式 HMAC webhook：
  - HTTP 202，耗时 **0.129s**
- 结论：**服务端没有阻塞**；此前 60s 挂起来自 PowerShell `Invoke-WebRequest` 客户端路径，不是产品 bug。

### 5. 产品链复测

使用新 Ticket：

- Ticket: `tkt_01M6ZJZRR3SG3GF9G5B1Q94A28`
- Assignment: `asg_01M6ZJZRVDVHANKTWH31AXA43Q`
- Executor Thread: `th_01M6ZJZRVEX6E1VFGDJGNV4649`
- 结果：**COMPLETED**，14 steps，26,784 tokens
- 产出：`docs/webhook-smoke.md`（内容 `smoke ok`）
- 自动 Report：`ready`
- Ticket：`ended/completed`

说明：修复后，Source → Trigger → Eval → Ticket → Assignment → Executor → Report → Ticket ended 已经可以端到端跑通。

### 6. 仍存在的限制

- Executor 会在 worktree 根目录留下一个多余的 `webhook-smoke.md`（agent 路径选择问题），但目标文件正确。
- Assessment 已升级为 **LLM assessor + keyword fallback**（P6.2）；provider 失败仍安全回退关键词。关键词规则仍是默认 fallback。
- PR/CI 生命周期、admission table 编辑仍未完成。
- 开放式“产品优化”仍需精确提示/人工 gate；全自动自升级还不成立。

---

## LLM Assessor 实测（P6.3）

构造条件：

- Policy v3，`mode=auto`
- rule：`health-doc`，**只有 instruction，没有 keywords**
- actor：`bob`（不在 allowlist）
- Source：`admission.unlisted=inferred`

结果：

- Webhook：HTTP 202，耗时 **2.67s**（真实 LLM 调用）
- Eval：`decision=accept`，`strength=inferred`，`matched_rules=["health-doc"]`
- Ticket：`tkt_01M6ZMYEDSBFWKBE0H1WZQTVKH`
- Assignment：`asg_01M6ZMYEH7GAXEK3ZSCEGNXGMK`
- Executor：`th_01M6ZMYEH7MW8WK8D23APQFV6D`

结论：

- **LLM assessor 已实际生效**：关键词 fallback 不可能匹配这个无 keywords 规则，只有 LLM 语义匹配才会接受。
- 过程中发现并修复了一个装配 bug：webhook 分支绕过统一 `_superagent()` 工厂，导致 assessor 一直回退 keyword；改为复用工厂后 LLM 生效。

同一 Ticket 的 Executor 仍然失败：

- 33 步 / 123,515 tokens / max steps exceeded
- 未创建目标 `docs/healthcheck.md`
- Ticket 被自动上报为 `person/failed`

因此当前瓶颈已从“Eval 是否智能”转移到“Executor 能否在有限步数内完成任务”。


