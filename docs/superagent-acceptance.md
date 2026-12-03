# Superagent 验收指南

> 当前版本：schema v14 / 453 tests（2026-11-26）

## 启动

```powershell
cd E:\project\SlomwAgent
$env:LOFRI_HOME='E:\project\SlomwAgent\.ui-home'
$env:LOFRI_LLM_PROVIDER='opencode-go'
$env:LOFRI_LLM_MODEL='deepseek-v4.1-flash'
$env:GITHUB_WEBHOOK_SECRET='dev-secret'
uv run lofri web --host 127.0.0.1 --port 8420
```

打开：<http://127.0.0.1:8420/superagent>

## 当前能力

```text
Source(webhook / poll) → Trigger → Candidate → Main Session（长驻 + 历史回放）
  → Eval gate + RouteDecision → Ticket → Mandate → Assignment
  → Effect(launch/delivery/relay/outbound，退避重试) → Executor Thread → Report
  → ready + 开放 PR → person/review → PR merged/closed → Ticket ended
  → Attention（答案回传 Executor）/ Outbound / Watchdog 巡检
```

- Main Session 持久化并长驻（5s pass），决策时回放历史并按字符预算裁剪；Router tab 通过 SSE 刷新
- 显式 candidate 由 LLM Main Session 决策；推断 candidate 走 Eval gate + LLM assessor
- **授权 Gate 单一来源**：Router 的 accept 路径也会重算 gate，非白名单 actor 即使配了 LLM 也被拒
- **订阅扇出**：ended Ticket 收到人类留言自动 resume 并生成 Input；bot/CI 与 stopped Ticket 不唤醒
- Attention 答案作为 `attention_answer` Input 回传 Executor，形成连续闭环
- Effect/outbound 持久重试：2s→翻倍→60s（channel 5s→300s），按 Ticket 保序，3 次失败写 `system.problem`
- Eval 失败重排队 2 次后置 unavailable；delivered candidate 超过 deadline 自动过期
- Policy 变更通知 live Ticket 并重校验 Mandate（失效则要求交回人工）
- **PR 生命周期**：`ready` 且存在开放 PR → `person/review`；merged/closed 才结束 Ticket
- **语义 Watchdog**：确定性扫描 + 独立持久模型会话；仅白名单修复幂等 Effect、过期租约和已有项目的已授权 Ticket，目标漂移只创建 Attention
- **Source 轮询 + read_position**：首轮建立基线不回灌历史；拉取失败游标不前进，下轮重试同一窗口
- Candidate priority + aging
- Project 级 worker slot；人类显式请求额外保留 1 个专用 slot，主动工作不得占用
- 注意力指标：open/answered/cancelled 与按 Ticket 的待回答分布
- Approval 风险分类；destructive 需 `ack_destructive`
- **异步工具**：`async_exec` 支持 start/status/wait/stop；启动不绕过 shell 审批，作业与事件持久化，超时/停止终止进程树，中断结果置 `unknown` 且不自动重放
- Steer 支持运行中 worker
- GitHub Channel 默认 dry-run

## 新增接口

```http
GET  /api/v1/superagent/watchdog            # 扫描 + 语义巡检
POST /api/v1/superagent/watchdog/run        # 强制语义巡检
GET  /api/v1/superagent/watchdog/session    # 独立会话历史
POST /api/v1/superagent/watchdog/ask        # 自然语言询问
GET  /api/v1/superagent/attention-metrics   # 注意力指标
POST /api/v1/superagent/sources/{id}/poll   # 手动轮询一个 Source
```

长驻 pass：effect 1s、Router 5s、recovery 15s、watchdog 60s、source poll 60s（仅 `config.poll` 为真的 Source）。

## 可体验路径

### 1. Overview

- Open Tickets / 需要人 / Open Attention / Sources
- “需要你处理”列出 person/* stage
- “待回答的问题”可直接回答

### 2. Execution

- Ticket 列表、stage、outcome
- 详情：Assignment、Executor Thread、Attention、Reports
- blocked/failed 可重试；open 可停止
- 回答 Attention 后回到 `working/queued`

### 3. Router

- Main Session 消息 / Candidates / Route Decisions
- “运行 Main Session”“运行 Passes”
- SSE 自动刷新

### 4. Source

- Source 配置、allowlist、candidate priority
- 新建 Source：repo / project / worktree root / allowlist / inferred / priority

### 5. Settings / Trigger / Eval

- Policy mode + rules JSON
- Trigger 列表、Eval Decisions、matched rules、reason

## 本机签名 webhook

```powershell
$body='{"action":"opened","issue":{"id":900001,"number":43,"title":"Acceptance: docs","body":"Please update docs","user":{"login":"alice"}},"repository":{"full_name":"acceptance/demo"}}'
$bytes=[Text.Encoding]::UTF8.GetBytes($body)
$hmac=[Security.Cryptography.HMACSHA256]::new([Text.Encoding]::UTF8.GetBytes('dev-secret'))
$sig='sha256='+([BitConverter]::ToString($hmac.ComputeHash($bytes)) -replace '-','').ToLower()
Invoke-WebRequest 'http://127.0.0.1:8420/api/v1/webhooks/github' -Method Post `
  -Body $bytes -ContentType 'application/json' `
  -Headers @{'x-github-event'='issues';'x-github-delivery'='acceptance-delivery-2';'x-hub-signature-256'=$sig}
```

前提：存在 repo 匹配的 Source，allowlist 含 sender。

## 自动化验证

```powershell
uv run ruff check .
uv run mypy lofri
uv run pytest -q                  # 453 passed
uv run lofri selfcheck
cd web; pnpm build
```

### 2026-11-26 语义 Watchdog 真实链路

- 隔离 Home：`.watchdog-live-home`；官方 `opencode-go` 端点，未替换代理或目标 URL。
- `hungerg-free` 首次真实请求在客户端 3 次退避重试后仍返回 429，未计为成功；同一端点的 `deepseek-v4.1-flash` 返回正常。
- 通过应用自身 API 完成 idle 报告、强制巡检和两次自然语言询问：3 次真实模型评估均为 `healthy`、`actions=[]`，独立 `kind=watchdog` 会话持久化。
- 真实回放发现同毫秒消息乱序，已改为插入顺序；复核结果按 snapshot → assessment → action results 排列。
- 证据：[health](../.watchdog-live-home/health.json)、[forced run](../.watchdog-live-home/run.json)、[ask](../.watchdog-live-home/ask-fixed.json)、[session](../.watchdog-live-home/session-after-fixed.json)。

### 2026-11-26 异步工具真实 Worker 链路

- `tests/test_async_jobs.py` 使用真实 Worker 子进程、真实本地沙箱子进程和脚本化父进程 LLM，完成 `start → status → wait → finish`。
- 可见 `async_exec` 调用与内部 `shell_exec` intent 分账；作业结果、stdout 和 `tool_job.started/completed` 事件均持久化。
- 同组测试覆盖停止幂等、超时终止、跨 Thread 隔离、非 owner 拒绝、租约丢失 fencing、Worker 在 start 后被强制 kill、崩溃恢复置 `unknown` 与副作用不重放。
- 本地沙箱仍明确标注“不是安全边界”；Docker 异步路径复用同一容器参数和停止接口，是否可用由本机 Docker 环境决定。

## 已知限制

1. 公网 GitHub webhook 需要公网 URL；本机使用同格式 HMAC 签名请求。无公网时可用 Source 轮询（`config.poll=true`）作为主动性入口。
2. PR 生命周期已建模（opened/closed/reopened + merged）；CI check 状态仍未建模。
3. recovery pass 会重启可恢复的 Executor；`at_most_once` 工具恢复后置 `unknown`，绝不自动重试。
4. GitHub Channel 默认 dry-run；无 Feishu/IM adapter。
5. Main Session 工具集有限：read/note/reply/route，尚无完整 eval 工具。
6. Worker 仍可能生成额外文件；goal 明确限制路径时工具层会拒绝越界写入，通用任务仍需人工检查产物。
7. Docker 可用、OS sandbox 不可用时按 fail-closed 选择。
8. Watchdog 自动修复仅限白名单基础设施操作；outbound、未知副作用、工具审批、预算/Policy/提示词变更均不会自动执行。
9. Source 轮询按 `read_position` 增量拉取，单轮默认最多 50 个 thread（`poll_max_threads` 可调）；游标只在整窗 ingest 成功后前进。
